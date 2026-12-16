"""Main window.

The window only reads widgets, builds a ``PlaySettings`` snapshot and asks the
``Engine`` to play; it never sends input itself. Everything the engine does
reaches it through Qt signals (queued onto the UI thread).

V2 wraps the V1 logic in a sidebar shell: six pages (see ``pages.py`` and
``practice_ui.py``), three layout modes (Full Studio, Compact, Mini Player), a UI-scale setting,
live theme switching with a crossfade, and remembered theme / layout / window size.
"""

from __future__ import annotations

import random
import re
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Protocol

import math
import os
import sys
import time

from PySide6.QtCore import QPoint, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QMainWindow, QMenu, QMessageBox, QSizePolicy, QVBoxLayout, QWidget)

import app_install
import categories as cat
import command_palette
import engine as eng
import feel
import focus_guard
import game_profiles
import history
import library as lib
import marks as mark_mod
import pages
import paths
import safety
import shortcut
import song_export
import storage
import version
import welcome as welcome_mod
import win_chrome
from audio import AudioOutput, SwitchBackend
from containers import FlowLayout, PageStack, Sidebar, crossfade, finish_crossfade
from editor_tools import SheetEditor
from engine import (PAUSED, PLAYING, STOPPED, Engine, Job, PlaybackClock,
                    PlayInfo, PlaySettings, StepInfo, bpm_to_ms, build_plan, format_clock,
                    ms_to_bpm, parse_sheet, quantize_sheet, scrubber_text, sheet_stats)
import hotkey_ui
from hotkey_ui import FULLSCREEN_KEY
from hud import HudOverlay
from library_ui import HistoryDialog, ask_category
from hud_layout import SIZE_PRESETS, VARIANTS, preset_for_size, valid_variant
from icons import brand_icon
from layout_modes import MODE_KEYS, MODES, fit_size, main_mode, valid_mode
from miniplayer import MiniPlayer
from phase3 import Phase3Mixin
from prefs import Prefs
from style import manager
from theme_editor import ThemeEditor
from themes import (Theme, ThemeRegistry, delete_custom_theme, export_json, import_json,
                    load_custom_themes, save_custom_theme)
from tokens import auto_scale
from widgets import AccentStripe, Button, KeyCap, ThemeChip

APP_TITLE = version.APP_TITLE

#: What drag-and-drop and Open/Import accept.
OPEN_SUFFIXES = (".txt", ".json", ".zip", ".mid", ".midi")
OPEN_FILTER = ("Songs and packs (*.txt *.json *.zip *.mid);;Sheet text (*.txt);;Project (*.json);;"
               "Song pack (*.zip);;MIDI (*.mid);;All files (*.*)")

# Same starting text as the AHK tab memory blocks.
DEFAULT_TABS = (
    "=== Track Tab 1 Active ===\n[ceg] [dfa] [egb]",
    "=== Track Tab 2 Active ===\nInsert alternative sheet music here...",
    "=== Track Tab 3 Active ===\nInsert scratchpad / mashup notes here...",
)
PLACEHOLDER_MARKERS = ("Insert alternative sheet music", "Insert scratchpad")

TRANSPOSE_ITEMS = ("-3 Octaves", "-2 Octaves", "-1 Octave", "None", "+1 Octave", "+2 Octaves",
                   "+3 Octaves")
PROFILES = (("Profile Preset: Balanced", 15, 10),
            ("Profile Preset: Flawless Robot", 0, 0),
            ("Profile Preset: Concert Pianist", 32, 22))
IDLE_SCRUBBER = "Timeline idle"
PAGES = (("Play", "play"), ("Practice", "practice"), ("Library", "library"),
         ("Studio", "sliders"), ("Appearance", "palette"), ("Hotkeys", "keyboard"))
#: The stock V1.3.6 skin, and the V1.4 skin a stock profile is moved to once.
V14_STOCK_THEME = "Cosmic"
V14_SIGNATURE_THEME = "Cobalt"

#: One quiet line under each page title, so a page says what it is for.
PAGE_HINTS = ("Load a sheet, set the timing, then press Play.",
              "Load a song or paste a sheet, then play the lit keys. Nothing is sent to the game.",
              "Search, favourite and queue the songs in your library.",
              "Shape the feel: humanize, pitch, chords and the preview synth.",
              "Themes, layout, UI scale and the HUD overlay.",
              "Global hotkeys, safe mode and what to do when a game owns a key.")
HEADER_KEYS = (("F4", "Play"), ("F5", "Stop"), ("F3", "Pause"), ("F2", "Preview"),
               ("F6", "Panic"), ("F7", "HUD"), ("F8", "Suspend"), ("F9", "Theme"),
               ("F10", "HUD edit"), (FULLSCREEN_KEY, "Full screen"))
#: The action behind each header cap, in the same order as ``HEADER_KEYS``.
HEADER_ACTIONS = ("play", "stop", "pause", "preview", "panic", "hud", "suspend", "theme",
                  "hud_edit", "fullscreen")
assert len(HEADER_ACTIONS) == len(HEADER_KEYS), "one action per header cap"
assert len(PAGE_HINTS) == len(PAGES), "each page needs exactly one hint"


class HotkeyController(Protocol):
    """What the window needs from the global-hotkey manager (see main.py)."""

    def toggle_suspend(self) -> None: ...


def is_placeholder(text: str) -> bool:
    """True for empty text or the untouched 'Insert ... here' tab placeholders."""
    return not text.strip() or any(m in text for m in PLACEHOLDER_MARKERS)


class _Root(QWidget):
    """The window's background: opaque and theme-coloured.

    A transparent root let every child repaint reach the native window, which
    fills itself from the palette before Qt paints.  That full repaint was the
    white flash.  This root paints every pixel, so a repaint stops here.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(event.rect(), QColor(manager.palette.bg))
        p.end()
        super().paintEvent(event)


def set_window_topmost(window: QWidget, on: bool) -> None:
    """Set the topmost state in place, without recreating the native window.

    ``setWindowFlag(WindowStaysOnTopHint)`` destroys and recreates the native
    window, and Windows briefly paints it white.  ``SetWindowPos`` changes only
    the z-order of the handle that is already there, so nothing flashes.  The Qt
    flag is still the fallback off Windows (and on the offscreen test platform).
    """
    if sys.platform == "win32" and QApplication.platformName() == "windows":
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            wintypes.UINT)
            user32.SetWindowPos.restype = wintypes.BOOL
            # HWND_TOPMOST is (HWND)-1, HWND_NOTOPMOST is (HWND)-2.
            # SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE: keep the place and the focus.
            if user32.SetWindowPos(wintypes.HWND(int(window.winId())),
                                   wintypes.HWND(-1 if on else -2), 0, 0, 0, 0,
                                   0x0002 | 0x0001 | 0x0010):
                return
        except Exception:                       # pragma: no cover - depends on the Windows API
            pass
    if bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) != on:
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        if window.isVisible():
            window.show()


class _HeaderItem(QWidget):
    """One F-key hint. Clicking it does the same thing as pressing that key."""

    clicked = Signal(str)

    def __init__(self, action: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._action = action
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if (event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit(self._action)
        super().mouseReleaseEvent(event)


class _HeaderStrip(QFrame):
    """The hotkey caps in a wrapping row, so every label stays readable.

    A single fixed row squeezed the labels as soon as the window was narrower
    than all the hints (or the UI scale made them wider).  The flow layout gives
    each cap-and-label pair its own width and moves the extra pairs to the next
    row.  The strip also follows a rebound key, so the top line never lies.
    """

    action = Signal(str)

    def __init__(self, pairs, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("hintbar")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._flow = FlowLayout(self, spacing=manager.metrics.sp(1))
        manager.spaced(self._flow, (1, 0.5, 1, 0.5), 1)
        self._caps: dict[str, KeyCap] = {}
        self._pairs: dict[str, tuple[QWidget, str]] = {}
        self._labels: dict[str, QLabel] = {}
        self._items: dict[str, _HeaderItem] = {}
        for (cap, label), action in zip(pairs, HEADER_ACTIONS):
            item = _HeaderItem(action, self)
            row = QHBoxLayout(item)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(manager.metrics.sp(0.75))
            key = KeyCap(cap, item)
            text = QLabel(label, item)
            text.setObjectName("hint")
            for child in (key, text):                # the pair is the click target
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row.addWidget(key)
            row.addWidget(text)
            item.setToolTip(self._tip(action, cap, label))
            item.clicked.connect(self.action.emit)
            self._flow.addWidget(item)
            self._caps[action] = key
            self._pairs[action] = (item, label)
            self._labels[action] = text
            self._items[action] = item

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._flow.heightForWidth(width)

    def set_bindings(self, bindings: dict[str, str]) -> None:
        """Show the keys that are in use now (a preset or a rebind), then re-wrap."""
        for action, cap in self._caps.items():
            text = bindings.get(action, "")
            if text:
                cap.setText(text)
            item, _label = self._pairs[action]
            item.setToolTip(self._tip(action, text or cap.text(), self.caption(action)))
        self._flow.invalidate()
        self.updateGeometry()
        self.update()

    def cap_text(self, action: str) -> str:
        """The cap text for one action (used by the tests)."""
        return self._caps[action].text()

    def set_caption(self, action: str, text: str) -> None:
        """Change the label beside one cap (for example ``Preview on``)."""
        item, _label = self._pairs[action]
        widget = self._labels[action]
        if widget.text() == text:
            return
        widget.setText(text)
        item.setToolTip(self._tip(action, self._caps[action].text(), text))
        self._flow.invalidate()
        self.updateGeometry()
        self.update()

    def caption(self, action: str) -> str:
        """The label beside one cap (used by the tests)."""
        return self._labels[action].text()

    def _tip(self, action: str, cap: str, label: str) -> str:
        """The tooltip for one cap (F11 is local to this window)."""
        if action == "fullscreen":
            return (f"{cap}: Full screen. Click here to toggle full screen while this window "
                    "has the focus. Plain F11 is kept for this window.")
        return f"{cap}: {label}. Click here to {label.lower()}."


@dataclass(frozen=True)
class _TimingUndo:
    """The tempo and length to restore after one Paste timing."""

    mode: str
    bpm: float
    delay: int
    div: int
    length: str
    match: float | None


class MainWindow(Phase3Mixin, QMainWindow):
    """Auto Piano Studio main window."""

    def __init__(self, engine: Engine, hud: HudOverlay, folder: Path, settings: QSettings,
                 hotkeys: HotkeyController | None = None, *, audio: AudioOutput | None = None,
                 switch: SwitchBackend | None = None, safe_mode: bool = False) -> None:
        super().__init__()
        self._engine = engine
        self._hud = hud
        self._folder = Path(folder)
        self._settings = settings
        self._hotkeys = hotkeys
        self._audio = audio              # preview / metronome output (None without QtMultimedia)
        self._switch = switch            # keys to the game, or to the synth in Preview
        self._prefs = Prefs(settings)
        self._safe_mode = bool(safe_mode)   # --safe-mode: no hotkeys, no tray, always opens

        self._registry = ThemeRegistry()
        customs, problems = load_custom_themes(self._folder)
        for theme in customs:
            self._registry.add_custom(theme)
        self._theme_index = self._registry.index_of(self._prefs.theme)
        self._radius = self._prefs.radius
        self._scale_pref = self._prefs.scale
        self._layout_mode = valid_mode(self._prefs.layout_mode)
        self._last_main = main_mode(self._prefs.last_main_mode)
        self._editor_dialog: ThemeEditor | None = None
        self._mode = "ms"                      # AHK TimingMode 1 = ms, 2 = bpm
        self._loaded_filename = ""             # exact file loaded (Update Current target)
        self._saved_flags: dict[str, bool] = {}  # sheet text -> the space reading its file uses
        self._saved_marks = ""                      # encoded marks that belong to the saved/loaded state
        self._tab_index = 0
        self._tab_marks: dict[int, list] = {}       # each sheet's own tempo changes/bookmarks
        self._tab_saved_marks: dict[int, str] = {}  # each tab's saved marks line
        self._tab_loaded: dict[int, tuple[str, str]] = {}  # each tab's (file name, category)
        self._tab_names: dict[int, str] = {}        # each tab's title field
        self._tab_swing: dict[int, int] = {}        # each tab's swing percent
        self._tab_saved_swing: dict[int, int] = {}  # swing that is already saved per tab
        self._tab_tempo: dict[int, tuple[float, int, str, int]] = {}       # BPM/delay/mode/div per tab
        self._tab_saved_tempo: dict[int, tuple[float, int, str, int]] = {}  # saved timing per tab
        self._tab_source: dict[int, str] = {}       # each tab's SheetMusicGo link
        self._tab_length: dict[int, str] = {}       # each tab's Match length text
        self._tab_note: dict[int, str] = {}         # each tab's own note
        self._tab_saved_source: dict[int, str] = {}  # link at the tab's last save/load
        self._tab_saved_length: dict[int, str] = {}  # length at the tab's last save/load
        self._tab_saved_note: dict[int, str] = {}    # note at the tab's last save/load
        self._palette = None                         # the open Ctrl+K palette
        self._pending_start = None                    # a Preview run waiting for its keys
        self._pending_keys = ""
        self._mark_texts: dict[int, OrderedDict[str, list]] = {}  # recent text states, for undo/redo
        self._match_target: float | None = None  # length typed into Match length, until tempo changes
        self._timing_undo: _TimingUndo | None = None
        self._loaded_category = "General"
        self._library = lib.LibraryIndex(self._folder)
        self._lib_state = lib.LibraryState.load(self._folder)
        self._play_offset = 0                  # editor offset of the text the engine is playing
        self._taps: list[float] = []           # Ctrl+T timestamps for tap tempo
        self._clock = PlaybackClock()
        self._plan: eng.Plan | None = None
        self._play_info: PlayInfo | None = None
        self._play_editor: SheetEditor | None = None
        self._pending_step: StepInfo | None = None
        self._last_recovery = ""
        self._diag_text = "Idle"
        self._admin_hint = ""
        self._welcome_dialog = None
        self._hotkey_restarts = 0
        self._export_dir: Path | None = None
        self._active_game = ""
        self._interactive = False        # the real window asks before dropping unsaved work
        self._topmost = False            # re-applied on every show (Mini Player -> window)
        self._fullscreen_was_max = False  # F11 remembers the window state it came from
        self._started_at = time.time()
        safety.configure(self._folder)
        safety.shared().attach_qt(QApplication.instance())
        safety.register_input(engine.backend)      # every exit path can release its keys

        hud.restore_geometry(settings)
        hud.geometry_changed.connect(self._on_hud_geometry)
        self.setWindowTitle(APP_TITLE)
        manager.configure(self.theme, scale=self._effective_scale(), radius=self._radius,
                          density=MODES[self._layout_mode].density, animations=self._prefs.animations,
                          apply=False)
        self._build_ui()
        QShortcut(QKeySequence(FULLSCREEN_KEY), self, activated=self.toggle_fullscreen)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.open_command_palette)
        self._wire_engine()
        self._start_timers()
        self._on_dash_toggled(self.dash_check.isChecked())      # highlighters (timers must exist first)
        self._on_space_toggled(self.space_check.isChecked())
        self._apply_theme(animate=False)
        self._refresh_theme_grid()
        self._apply_v14_look()
        self._setup_library()
        self._set_mode("ms")                       # also syncs BPM display, stats and HUD context
        self._sync_appearance_controls()
        self._apply_layout_mode(self._layout_mode, initial=True)
        self._phase3_ready = False
        self.setup_phase3()
        if problems:
            self._set_diag(f"Skipped {len(problems)} invalid theme file(s): {problems[0]}")
        QTimer.singleShot(0, self._offer_recovery)

    # ------------------------------------------------------------ UI building

    def _build_ui(self) -> None:
        root = _Root()
        root.setObjectName("root")
        self.setCentralWidget(root)
        self.setAcceptDrops(True)                  # drop songs / packs / projects onto the window
        shell = QVBoxLayout(root)                  # V1.4 signature stripe above the shell
        manager.spaced(shell, 0, 0)
        shell.setSpacing(0)
        self.stripe = AccentStripe()
        shell.addWidget(self.stripe)
        outer = QHBoxLayout()
        manager.spaced(outer, 0, 0)
        shell.addLayout(outer, 1)

        self.sidebar = Sidebar()
        for label, icon in PAGES:
            self.sidebar.add_page(label, icon)
        self.hud_nav = self.sidebar.add_action("HUD overlay", "hud", checkable=True)
        self.mini_nav = self.sidebar.add_action("Mini player", "layout_mini")
        self.sidebar.currentChanged.connect(self._on_page)
        self.hud_nav.toggled.connect(self._toggle_hud)
        self.mini_nav.clicked.connect(lambda _c=False: self.set_layout_mode("mini"))
        outer.addWidget(self.sidebar)

        content = QVBoxLayout()
        manager.spaced(content, (3, 2.5, 3, 2.5), 2)
        top = QWidget()
        top_lay = QVBoxLayout(top)
        manager.spaced(top_lay, 0, 0.5)
        head = QHBoxLayout()
        manager.spaced(head, 0, 1.5)
        self.page_title = QLabel(PAGES[0][0])
        self.page_title.setObjectName("display")
        head.addWidget(self.page_title)
        head.addStretch(1)
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("warn")
        head.addWidget(self.subtitle)
        top_lay.addLayout(head)
        # The hotkey hints sit in one quiet "keyboard strip" of their own, so a
        # narrow window or a large UI scale wraps them instead of clipping them.
        self.chip_box = _HeaderStrip(HEADER_KEYS, top)
        self.chip_box.action.connect(self.on_hotkey)
        top_lay.addWidget(self.chip_box)
        hint_row = QHBoxLayout()
        manager.spaced(hint_row, 0, 1)
        self.page_hint = QLabel(PAGE_HINTS[0])
        self.page_hint.setObjectName("pagesub")
        hint_row.addWidget(self.page_hint, 1)
        self.command_btn = Button("", "search", variant="ghost", size="sm")
        self.command_btn.setToolTip("Search pages, actions and songs (Ctrl+K)")
        self.command_btn.setAccessibleName("Command palette")
        self.command_btn.clicked.connect(self.open_command_palette)
        hint_row.addWidget(self.command_btn, 0, Qt.AlignmentFlag.AlignRight)
        self.theme_chip = ThemeChip()               # every page: the skin, one click away
        self.theme_chip.clicked.connect(self._open_theme_page)
        hint_row.addWidget(self.theme_chip, 0, Qt.AlignmentFlag.AlignRight)
        top_lay.addLayout(hint_row)
        content.addWidget(top)

        self.stack = PageStack(opaque=True)          # the page area fills itself
        self.stack.addWidget(pages.build_play_page(self))
        self.stack.addWidget(pages.build_practice_page(self))
        self.stack.addWidget(pages.build_library_page(self))
        self.stack.addWidget(pages.build_studio_page(self))
        self.stack.addWidget(pages.build_appearance_page(self))
        self.stack.addWidget(pages.build_hotkeys_page(self))
        self.refresh_install_state()          # the About card's Install/Uninstall state
        content.addWidget(self.stack, 1)
        outer.addLayout(content, 1)

        self._wire_editor_tools()
        self.drawer.openChanged.connect(self._on_drawer)
        self.tune_btn.toggled.connect(lambda on: self.drawer.set_open(on))
        self._set_diag("Idle")
        self._update_subtitle(False)

        self.mini = MiniPlayer(self)
        self.mini.moved.connect(lambda: self._prefs.set_mini_pos(self.mini.x(), self.mini.y()))
        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(500)
        self._size_timer.timeout.connect(self._save_window_geometry)

    # ------------------------------------------------------------- wiring

    def _wire_engine(self) -> None:
        sig = self._engine.signals
        sig.started.connect(self._on_started)
        sig.step.connect(self._on_step)
        sig.state_changed.connect(self._on_state)
        sig.finished.connect(self._on_finished)
        sig.message.connect(lambda m: self._set_diag(m))
        sig.started.connect(self._hud.on_started)
        sig.step.connect(self._hud.on_step)
        sig.state_changed.connect(self._hud.on_state)
        sig.keys.connect(self._hud.on_keys)

    def _start_timers(self) -> None:
        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(120)
        self._stats_timer.timeout.connect(self._recalc_stats)

        self._flush_timer = QTimer(self)             # ~30 fps editor highlight / scrubber
        self._flush_timer.setInterval(33)
        self._flush_timer.timeout.connect(self._flush_step)

        self._live_timer = QTimer(self)              # live countdown + diagnostics
        self._live_timer.setInterval(250)
        self._live_timer.timeout.connect(self._live_tick)
        self._live_timer.start()

        self._watchdog = QTimer(self)                # AHK AutoRecoveryDaemon watchdog half
        self._watchdog.setInterval(1000)
        self._watchdog.timeout.connect(self._watchdog_tick)
        self._watchdog.start()

        self._autosave = QTimer(self)                # often enough to survive a crash mid-typing
        self._autosave.setInterval(5000)
        self._autosave.timeout.connect(self._autosave_tick)
        self._autosave.start()

        self._pending_start_timer = QTimer(self)     # starts a run once its Retro keys are ready
        self._pending_start_timer.setInterval(25)
        self._pending_start_timer.timeout.connect(self._poll_pending_start)

    # ------------------------------------------------------------- helpers

    @property
    def _queue(self) -> list[str]:
        """The queued song names, in order (the queue list is the single source of truth)."""
        return self.queue_panel.names()

    @property
    def hud(self) -> HudOverlay:
        return self._hud

    @property
    def editor(self) -> SheetEditor:
        return self.editors[self.tabs.currentIndex()]

    def _set_diag(self, text: str) -> None:
        self._diag_text = text
        self.diag.setText(f"{text}  \u00b7  Queue {len(self._queue)}")

    def _update_subtitle(self, suspended: bool) -> None:
        banner = getattr(self, "_hotkey_banner", "")
        if self._safe_mode:
            text = "Safe mode: no global hotkeys, no tray"
        elif banner:
            text = banner
        elif suspended:
            text = "Hotkeys suspended \u2013 press F8 to resume"
        else:
            text = ""
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))

    def _settings_from_ui(self) -> PlaySettings:
        swing = (self.swing_spin.value() / 100.0
                 if self._mode == "ms" and hasattr(self, "swing_spin") else 0.0)
        return PlaySettings(
            delay_ms=self.delay_spin.value(),
            tempo_exact=self._mode == "bpm",        # BPM mode plays the exact tempo you typed
            swing=swing,
            speed=self.speed_slider.value() / 10.0,
            humanize_on=self.human_check.isChecked(),
            humanize_ms=self.human_spin.value(),
            strum_on=self.chord_check.isChecked(),
            strum_ms=self.strum_spin.value(),
            fatigue_on=self.fatigue_check.isChecked(),
            sustain=self.pedal_check.isChecked(),
            arpeggio=self.arp_check.isChecked(),
            polyphony=self.poly_spin.value(),
            invert_case=self.invert_check.isChecked(),
            transpose_octaves=self.trans_combo.currentIndex() - 3,
            dash_is_rest=self.dash_check.isChecked(),
            space_is_separator=self.space_check.isChecked(),
            loop_start_pct=float(self.loop_start.value()),
            loop_end_pct=float(self.loop_end.value()),
            tempo_changes=self._tempo_changes(),
        ).normalized()

    def _preview_settings(self, st: PlaySettings) -> PlaySettings:
        """Preview sends no keys, so the 35 ms keyboard hold is not part of its step."""
        check = getattr(self, "preview_check", None)
        if check is not None and check.isChecked():
            return replace(st, key_hold_ms=0).normalized()
        return st

    def _playback_settings(self) -> PlaySettings:
        return self._preview_settings(self._settings_from_ui())

    def _push_hud_context(self) -> None:
        st = self._settings_from_ui()
        delay = eng.effective_delay_ms(st.delay_ms, st.speed, st.sustain)
        self._hud.set_context(self.song_name.text().strip() or "Untitled", max(eng.MIN_DELAY_MS, delay),
                              st.speed, int(self.div_combo.currentText()))

    @staticmethod
    def _silent(widget: QWidget, fn) -> None:
        """Run ``fn`` with the widget's signals blocked (set a control without side effects)."""
        widget.blockSignals(True)
        try:
            fn()
        finally:
            widget.blockSignals(False)

    # ------------------------------------------------------------- tempo

    def _block(self, widget: QWidget, value) -> None:
        widget.blockSignals(True)
        try:
            widget.setValue(value)
        finally:
            widget.blockSignals(False)

    def _on_swing_changed(self, value: int) -> None:
        """Swing is per track: remember the spinner's value for this tab and refresh stats."""
        self._tab_swing[self._tab_index] = int(value)
        self._recalc_stats()

    def _on_tempo_edit(self, source: str) -> None:
        if source == "bpm" and self._mode != "bpm":
            self._set_mode("bpm")            # typing the BPM is asking for the exact BPM
            return
        self._sync_tempo(source)

    def _tempo_state(self) -> tuple[float, int, str, int]:
        return (self.bpm_spin.value(), self.delay_spin.value(), self._mode,
                int(self.div_combo.currentText()))

    def _sync_tempo(self, source: str) -> None:
        """Keep delay (ms), BPM and division consistent (BPM is the truth in BPM mode)."""
        div = int(self.div_combo.currentText())
        if self._mode == "bpm":
            self._block(self.delay_spin, bpm_to_ms(self.bpm_spin.value(), div))
        else:
            self._block(self.bpm_spin, round(ms_to_bpm(self.delay_spin.value(), div), 2))
        self._tab_tempo[self._tab_index] = self._tempo_state()
        self.update_metronome()
        self._recalc_stats()
        self._push_hud_context()
        self._sync_tempo_here()          # the base BPM is what a spot before the first mark uses

    def _restore_tempo(self, state: tuple[float, int, str, int]) -> None:
        """Put a tab's own BPM/delay/mode/division back without normalising the saved values."""
        bpm, delay, mode, div = state
        self._mode = mode
        self.mode_seg.set_current_silent(1 if mode == "bpm" else 0)
        self.delay_spin.setEnabled(mode == "ms")
        self.bpm_spin.setEnabled(True)
        self._silent(self.div_combo, lambda: self.div_combo.setCurrentText(str(div)))
        if hasattr(self, "swing_spin"):
            self.swing_spin.setEnabled(mode == "ms")
        self._silent(self.bpm_spin, lambda: self.bpm_spin.setValue(bpm))
        self._silent(self.delay_spin, lambda: self.delay_spin.setValue(delay))
        self._tab_tempo[self._tab_index] = self._tempo_state()
        self.update_metronome()
        self._recalc_stats()
        self._push_hud_context()
        self._sync_tempo_here()

    def _toggle_mode(self) -> None:
        self._set_mode("bpm" if self._mode == "ms" else "ms")

    def tap_target_bpm(self) -> None:
        """Ctrl+T: tap the beat; the median of up to eight taps sets Target BPM."""
        if self.stack.currentIndex() != 0:      # the shortcut belongs to the Play page
            return
        now = time.monotonic()
        if self._taps and now - self._taps[-1] > feel.MAX_GAP_S:
            self._taps.clear()                    # a long pause starts a new attempt
        self._taps.append(now)
        self._taps = self._taps[-feel.MAX_TAPS:]
        bpm = feel.tap_tempo(self._taps)
        if bpm is None:
            self._set_diag("Tap again to set the BPM (Ctrl+T or the Tap button).")
            return
        self._silent(self.bpm_spin, lambda: self.bpm_spin.setValue(bpm))
        if self._mode != "bpm":
            self._set_mode("bpm")                 # the detected tempo is a BPM, not a delay
        else:
            self._sync_tempo("tap")
        self._set_diag(f"Tap tempo: {bpm:g} BPM from {len(self._taps)} taps")

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self.mode_seg.set_current_silent(1 if mode == "bpm" else 0)
        self.delay_spin.setEnabled(mode == "ms")
        self.bpm_spin.setEnabled(True)           # a typed BPM switches the mode itself
        swing = getattr(self, "swing_spin", None)
        if swing is not None:
            swing.setEnabled(mode == "ms")        # BPM mode keeps the even grid
        self._sync_tempo("mode")

    def _on_speed(self, value: int) -> None:
        speed = value / 10.0
        self.speed_label.setText(f"{speed}x")
        self._engine.set_speed(speed)            # live, like the AHK slider
        self._recalc_stats()
        self._push_hud_context()

    @staticmethod
    def _parse_length(text: str) -> float | None:
        """Seconds from ``mm:ss``, ``m:ss``, ``h:mm:ss`` or plain seconds (``186``), else None."""
        text = text.strip().replace(",", ".")
        if not text:
            return None
        parts = text.split(":")
        if len(parts) > 3:
            return None
        try:
            secs = 0.0
            for part in parts:
                secs = secs * 60 + float(part or 0)
        except ValueError:
            return None
        return secs if secs > 0 else None

    @staticmethod
    def _length_text(seconds: float) -> str:
        """Format seconds as the ``mm:ss`` text Match length accepts."""
        total = int(round(seconds))
        hours, rest = divmod(total, 3600)
        minutes, secs = divmod(rest, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"

    def _site_timing_values(self, text: str) -> tuple[list[float], list[float]]:
        """Return the distinct lengths and BPM values in a copied site line."""
        lengths: list[float] = []
        for match in re.finditer(r"\b(?:(\d{1,2}):)?(\d{1,3}):([0-5]\d)\b", text):
            value = self._parse_length(match.group(0))
            if value is not None and value not in lengths:
                lengths.append(value)
        bpms: list[float] = []
        for match in re.finditer(r"(?<![\d.])(\d{1,4}(?:\.\d+)?)\s*BPM\b", text, re.IGNORECASE):
            value = float(match.group(1))
            if 1.0 <= value <= 9999.0 and value not in bpms:
                bpms.append(value)
        return lengths, bpms

    def paste_timing(self) -> bool:
        """Fill Match length and Target BPM from a copied site line."""
        text = QApplication.clipboard().text().strip()
        if not text:
            self._set_diag("Paste timing: copy the site's time and BPM first.")
            return False
        lengths, bpms = self._site_timing_values(text)
        if len(lengths) > 1 or len(bpms) > 1:
            self._set_diag("Paste timing: copy only the site's time and BPM line, not the page.")
            return False
        secs = lengths[0] if lengths else None
        bpm = bpms[0] if bpms else None
        if secs is None and bpm is None:
            self._set_diag("Paste timing: no time or BPM found. Copy a line like 01:29 120 BPM.")
            return False
        before = _TimingUndo(self._mode, self.bpm_spin.value(), self.delay_spin.value(),
                             int(self.div_combo.currentText()), self.length_edit.text(),
                             self._match_target)
        if bpm is not None:
            self._silent(self.bpm_spin, lambda: self.bpm_spin.setValue(bpm))
            self._set_mode("bpm")
        if secs is not None:
            self.length_edit.setText(self._length_text(secs))
            fitted = self._on_length_edit()
            head = (f"Site timing {self._fmt_duration(secs)} / {bpm:g} BPM." if bpm is not None
                    else f"Site length {self._fmt_duration(secs)}.")
            self._set_diag(f"{head} {self._diag_text}" if fitted
                           else f"{head} Add notes first; Match length needs a sheet to fit.")
        else:
            self.length_edit.clear()
            self._match_target = None
            self._set_diag(f"Site BPM {bpm:g}. Type the site's length in Match length if it has one.")
        self._timing_undo = before
        if hasattr(self, "undo_timing_btn"):
            self.undo_timing_btn.setEnabled(True)
        self._tab_length[self._tab_index] = self.length_edit.text()
        return True

    def _clear_timing_undo(self) -> None:
        """Forget the one-step timing undo (after a song or track change)."""
        self._timing_undo = None
        button = getattr(self, "undo_timing_btn", None)
        if button is not None:
            button.setEnabled(False)

    def _reset_song_fields(self) -> None:
        """Forget the link, length, match target and timing undo of the old sheet."""
        if hasattr(self, "song_link_edit"):
            self.song_link_edit.clear()
        if hasattr(self, "length_edit"):
            self.length_edit.clear()
        if hasattr(self, "song_note"):
            self.song_note.clear()
        self._tab_source[self._tab_index] = ""
        self._tab_length[self._tab_index] = ""
        self._tab_note[self._tab_index] = ""
        self._match_target = None
        self._clear_timing_undo()

    def undo_paste_timing(self) -> bool:
        """Restore the tempo and length from before the last Paste timing."""
        snap = self._timing_undo
        if snap is None:
            self._set_diag("Paste timing: nothing to undo.")
            return False
        self._restore_tempo((snap.bpm, snap.delay, snap.mode, snap.div))
        self.length_edit.setText(snap.length)
        self._match_target = snap.match
        self._tab_length[self._tab_index] = snap.length
        self._clear_timing_undo()
        self._set_diag("Paste timing undone: the previous tempo and length are back.")
        return True

    def _open_url(self, url: str, title: str) -> bool:
        """Open ``url`` in the default browser; warn when Windows refuses."""
        if QDesktopServices.openUrl(QUrl(url)):
            return True
        QMessageBox.warning(self, title,
                            "Could not open your browser. Open this page yourself:\n" + url)
        return False

    def _open_song_link(self) -> bool:
        """Open one SheetMusicGo song link in the default browser."""
        raw = self.song_link_edit.text().strip()
        if not raw:
            self._set_diag("Song link: paste a SheetMusicGo song link first.")
            return False
        url = version.sheet_url(raw)
        if not url:
            self._set_diag("Song link: use a sheetmusicgo.com link only.")
            return False
        self.song_link_edit.setText(url)
        self._tab_source[self._tab_index] = url
        if not self._open_url(url, "Song link"):
            return False
        self._set_diag("Opened the song link in your browser.")
        return True

    def _on_length_edit(self) -> bool:
        """Set the BPM so the sheet lasts as long as the length printed next to it."""
        self._match_target = None                    # this edit replaces the old match
        st = self._settings_from_ui()
        parsed = parse_sheet(self.editor.toPlainText(), st.dash_is_rest, st.space_is_separator)
        full = replace(st, loop_start_pct=0.0, loop_end_pct=100.0)   # the printed length is the sheet's
        steps = len(build_plan(parsed, full).steps) if parsed.events else 0
        target = self._parse_length(self.length_edit.text())
        if target is None or not steps:
            self._set_diag("Match length: type the sheet's length as mm:ss (for example 3:06).")
            return False
        div = self._best_division(steps, target, st)
        if div != int(self.div_combo.currentText()):
            self._silent(self.div_combo, lambda: self.div_combo.setCurrentText(str(div)))
        bpm, _delay = eng.fit_length_bpm(steps, target, st, div)
        self._silent(self.bpm_spin, lambda: self.bpm_spin.setValue(bpm))
        self._set_mode("bpm")                        # exact grid: Humanize / Fatigue are skipped
        st = self._settings_from_ui()
        full = replace(st, loop_start_pct=0.0, loop_end_pct=100.0)
        achieved = build_plan(parsed, full).duration_s(full)   # the whole sheet, not just a loop
        step_ms = eng.effective_delay_ms(st.delay_ms, st.speed, st.sustain)
        miss = "" if abs(achieved - target) <= max(1.0, target * 0.01) else (
            f"; the step cannot go that far, so it plays {self._fmt_duration(achieved)}")
        self._set_diag(f"Match length {self._fmt_duration(target)}: {bpm:g} BPM, Division {div}, "
                       f"{step_ms} ms per step, {self._fmt_duration(achieved)}{miss}")
        self._match_target = target
        return True

    def _best_division(self, steps: int, seconds: float, st: PlaySettings) -> int:
        """The grid whose fitted BPM lands closest to the Target BPM on screen."""
        div = int(self.div_combo.currentText())
        if st.delay_ms <= 0:
            return div
        target, best = eng.ms_to_bpm(st.delay_ms, div), None
        for option in (4, 8, 16):
            bpm, _ms = eng.fit_length_bpm(steps, seconds, st, option)
            gap = abs(math.log(bpm / target))
            if best is None or gap < best:
                div, best = option, gap
        return div

    def _on_paste(self, whole: bool, site_copy: bool = False) -> None:
        """A whole new sheet drops the old link and length; a site copy reads spaces as separators."""
        if not whole:
            return                                # a snippet in a saved song never changes its reading
        self._reset_song_fields()
        if getattr(self, "_marks", None):
            self._marks = []                      # a new sheet has new notes: old offsets mean nothing
            self._refresh_marks()
        text = self.editor.toPlainText()
        if self.space_check.isChecked():
            return
        st = self._settings_from_ui()
        steps = len(build_plan(parse_sheet(text, st.dash_is_rest, st.space_is_separator), st).steps)
        if not site_copy and not self._looks_like_site_copy(text, steps):
            return
        self._silent(self.space_check, lambda: self.space_check.setChecked(True))
        if self.mode_seg.currentIndex() == 1:         # BPM grid: the site's groups are eighth notes
            self._silent(self.div_combo, lambda: self.div_combo.setCurrentText("8"))
            self._sync_tempo("div")                   # keep the step (and the stats) in sync
        self.editor.set_space_is_separator(True)      # highlight this tab as the site reads it
        self._recalc_stats()
        if self.mode_seg.currentIndex() == 1:
            self._set_diag("Pasted sheet: spaces only separate the notes, and its groups are eighth "
                           "notes (Division 8). Type its printed length in Match length for that time.")
        else:
            self._set_diag("Pasted sheet: spaces only separate the notes. Type its printed length in "
                           "Match length for the exact time.")

    @staticmethod
    def _looks_like_site_copy(text: str, steps: int) -> bool:
        """True when most of the sheet's steps are spaces, the way a site copy writes them."""
        return steps > 40 and text.count(" ") >= max(20, steps * 0.3)

    def _explain_space_reading(self, text: str, st: PlaySettings, plan: eng.Plan) -> None:
        """Say what both readings of an unsaved sheet cost, for the range that will play."""
        if not plan.steps or text.strip() in self._saved_flags:
            self.space_note.setVisible(False)     # a saved song keeps the reading it was made with
            return
        if not self._looks_like_site_copy(text, len(plan.steps)):
            self.space_note.setVisible(False)
            return
        alt_st = replace(st, space_is_separator=not st.space_is_separator)
        alt = build_plan(parse_sheet(text, st.dash_is_rest, alt_st.space_is_separator), alt_st)
        this = f"{len(plan.steps)} steps, {self._fmt_duration(plan.duration_s(st))}"
        other = f"{len(alt.steps)} steps, {self._fmt_duration(alt.duration_s(alt_st))}"
        if st.space_is_separator:
            self.space_note.setText(f"On, spaces only separate the notes: {this}. "
                                    f"Off, every space is a rest: {other}.")
        else:
            self.space_note.setText(f"Off, every space is a rest: {this}. "
                                    f"On, they only separate the notes: {other}.")
        self.space_note.setVisible(True)

    def _on_profile(self, index: int) -> None:
        """A profile preset changes the humanize / strum values and its own switches."""
        self.apply_profile(index)

    # ------------------------------------------------------------- stats

    def _schedule_stats(self) -> None:
        self._stats_timer.start()

    def _remap_marks(self, old: str) -> None:
        """Keep the tempo marks and bookmarks on the same notes after an edit."""
        if not getattr(self, "_marks", None):
            return
        new = self.editor.toPlainText()
        if new != old:
            self._marks = mark_mod.remap_for_text_change(self._marks, old, new)
            self._refresh_marks()

    def _on_editor_contents(self, widget, pos: int, removed: int, added: int) -> None:
        """Move marks with ordinary typing and deletions in the active sheet.

        Whole-sheet replacements (load, format, transpose, replace all) set the editor's bulk
        flag and remap the marks themselves, so this only sees typing, a snippet paste,
        and undo/redo.
        """
        if widget is not self.editor:
            return
        if widget.is_bulk_replacing():
            return
        before = list(getattr(self, "_marks", ()))
        new_text = widget.toPlainText()
        recalled = self._recall_marks(new_text)
        if recalled is not None:                     # undo/redo lands on a text we already knew
            self._marks = list(recalled)
        else:
            self._marks = mark_mod.shift_marks(self._marks, pos, removed, added)
        if self._marks != before:
            self._refresh_marks()
        self._remember_marks(new_text)

    def _recalc_stats(self) -> None:
        self.ruler.set_loop(float(self.loop_start.value()), float(self.loop_end.value()))
        text = self.editor.toPlainText()
        if not text:
            self.stat_notes.set_value("0")
            self.stat_chords.set_value("0")
            self.stat_duration.set_value("0s")
            self.space_note.setVisible(False)
            self.speed_note.setVisible(False)
            self.start_note.setVisible(False)
            if self._engine.state == STOPPED:          # a live run owns the labels while it plays
                self.refresh_song_stats("", self._settings_from_ui())
            return
        if self._engine.state != STOPPED:
            return                                # the live countdown owns the label while playing
        st = self._settings_from_ui()
        self._update_start_note(st)
        parsed = parse_sheet(text, st.dash_is_rest, st.space_is_separator)
        plan = build_plan(parsed, st)
        self._explain_space_reading(text, st, plan)
        stats = sheet_stats(parsed.events)
        self.stat_notes.set_value(str(stats.notes))
        self.stat_chords.set_value(str(stats.chords))
        secs = plan.duration_s(st)
        whole = secs
        if st.loop_start_pct > 0.0 or st.loop_end_pct < 100.0:
            full = replace(st, loop_start_pct=0.0, loop_end_pct=100.0)
            whole = build_plan(parsed, full).duration_s(full)
            self.stat_duration.set_value(f"{self._fmt_duration(secs)} of {self._fmt_duration(whole)}")
        else:
            self.stat_duration.set_value(self._fmt_duration(secs))
        self._update_speed_note(st, whole)
        if self._match_target is not None:            # the match is the whole sheet, whatever the loop
            if abs(whole - self._match_target) > max(1.0, self._match_target * 0.01):
                self._set_diag(f"Match length was {self._fmt_duration(self._match_target)}; these "
                               f"settings play {self._fmt_duration(whole)} - type the length again.")
        self.refresh_song_stats(text, st, parsed)  # reuses the parse above

    @staticmethod
    def _fmt_duration(seconds: float) -> str:
        s = int(round(seconds))
        return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02d}s"

    def _update_start_note(self, st: PlaySettings) -> None:
        """Say when step 0 starts at a different BPM than Target BPM (a tempo change at 0)."""
        base = ms_to_bpm(max(1, st.delay_ms), int(self.div_combo.currentText()))
        for m in getattr(self, "_marks", ()):
            if m.kind == mark_mod.TEMPO and m.offset == 0:
                show = abs(m.bpm - base) >= 0.05
                if show:
                    self.start_note.setText(f"Starts at {m.bpm:g} BPM: the tempo change at the "
                                            "first step overrides Target BPM.")
                self.start_note.setVisible(show)
                return
        self.start_note.setVisible(False)

    def _update_speed_note(self, st: PlaySettings, secs: float) -> None:
        """Say what the Speed slider does to the tempo and the length (hidden at 1.0x)."""
        if abs(st.speed - 1.0) < 1e-6:
            self.speed_note.setVisible(False)
            return
        div = int(self.div_combo.currentText())
        start_delay = st.delay_ms
        for offset, ms in st.tempo_changes:      # the first step may come from a tempo change
            if offset == 0:
                start_delay = ms
                break
        base = ms_to_bpm(max(1, start_delay), div)
        played = ms_to_bpm(max(1, eng.effective_delay_ms(start_delay, st.speed, st.sustain)), div)
        self.speed_note.setText(f"1.0x: {base:.0f} BPM. At {st.speed:g}x: about {played:.0f} BPM "
                                f"and {self._fmt_duration(secs)}.")
        self.speed_note.setToolTip("The song's own tempo and length are for 1.0x; \"Match length\" "
                                   "fits the whole sheet at the current speed.")
        self.speed_note.setVisible(True)

    def _on_tab_change(self, index: int) -> None:
        old = getattr(self, "_tab_index", index)
        if old != index:
            self._tab_marks[old] = list(getattr(self, "_marks", ()))
            self._tab_saved_marks[old] = getattr(self, "_saved_marks", "")
            self._tab_loaded[old] = (self._loaded_filename, self._loaded_category)
            self._tab_names[old] = self.song_name.text()
            if hasattr(self, "swing_spin"):
                self._tab_swing[old] = self.swing_spin.value()
            if hasattr(self, "bpm_spin"):
                self._tab_tempo[old] = self._tempo_state()
            if hasattr(self, "song_link_edit"):
                self._tab_source[old] = self.song_link_edit.text()
                self._tab_length[old] = self.length_edit.text()
            if hasattr(self, "song_note"):
                self._tab_note[old] = self.song_note.text()
            self._taps.clear()                 # a tap attempt belongs to the track it was made on
            self.song_name.setText(self._tab_names.get(index, "New Track"))
            if hasattr(self, "song_note"):
                self._silent(self.song_note, lambda: self.song_note.setText(
                    self._tab_note.get(index, "")))
        self._tab_index = index
        if hasattr(self, "_marks"):
            self._marks = list(self._tab_marks.get(index, ()))
            self._saved_marks = self._tab_saved_marks.get(index, "")
        self._loaded_filename, self._loaded_category = self._tab_loaded.get(
            index, ("", cat.DEFAULT_CATEGORY))
        if hasattr(self, "song_link_edit"):
            self.song_link_edit.setText(self._tab_source.get(index, ""))
            self.length_edit.setText(self._tab_length.get(index, ""))
        self._match_target = None              # the shown length belongs to the song, not a new fit
        self._clear_timing_undo()
        if hasattr(self, "swing_spin"):
            self._silent(self.swing_spin, lambda: self.swing_spin.setValue(
                self._tab_swing.get(index, 0)))
        if hasattr(self, "bpm_spin"):
            state = self._tab_tempo.get(index)
            if state is None:
                state = self._tempo_state()       # a fresh tab starts from what is shown now
                self._tab_tempo[index] = state
            self._restore_tempo(state)
        if hasattr(self, "current_song"):
            self.current_song.setText(Path(self._loaded_filename).stem
                                      if self._loaded_filename else "No File Loaded")
        check = getattr(self, "space_check", None)      # not built yet during the first tab
        if check is not None:
            saved = self._saved_flags.get(self.editor.toPlainText().strip())
            if saved is not None and saved != check.isChecked():
                self._silent(check, lambda: check.setChecked(saved))
                self.editor.set_space_is_separator(saved)    # this sheet's own reading
        self._refresh_marks()
        self._recalc_stats()
        self._refresh_find()

    # ------------------------------------------------------------- playback

    def _waiting_for_keys(self) -> bool:
        """True while a Preview run waits for its keys; say that on the status line."""
        if self._pending_start is None:
            return False
        self._set_diag("Preparing the piano sound...")
        return True

    def play(self) -> None:
        """F4 / PLAY: play the active sheet (after the 3-2-1 when it is on)."""
        practice = getattr(self, "practice_page", None)
        if practice is not None and practice.is_running() and self.stack.currentWidget() is practice:
            self._set_diag("Practice is open, so no key was sent to the game.")
            return
        if self._engine.state != STOPPED or self.count_in_pending():
            return
        if self._waiting_for_keys():
            return
        self._check_admin_hint()
        if is_placeholder(self.editor.toPlainText()):
            self._set_diag("Canceled Run. Active Sheet Block Empty.")
            return
        if self.start_count_in(self._play_now):
            return
        self._play_now()

    def _play_now(self) -> None:
        """Start the active sheet (the count-in has already run)."""
        text = self.editor.toPlainText()
        if is_placeholder(text):
            self._set_diag("Canceled Run. Active Sheet Block Empty.")
            return
        st = self._game_adjusted_settings(self._playback_settings())
        title = self.song_name.text().strip() or "Untitled"
        plan = build_plan(parse_sheet(text, st.dash_is_rest, st.space_is_separator), st)
        if not plan.steps:
            self._set_diag("Canceled Run. Nothing to play in the Loop Start/End range.")
            return
        if not self.preview_ready():
            return
        # Every key this run will use must be ready before the engine starts.
        # Cached keys start at once; missing Retro notes warm in the background
        # and the run starts when they are ready, so the window never freezes.
        keys = "".join(step.keys for step in plan.steps)
        editor = self.editor
        repeat = self.rpt_check.isChecked()
        loaded = self._loaded_filename

        def begin() -> None:
            self._play_editor, self._play_offset = editor, 0
            self._play_mode = "cursor"
            self._engine.start([Job(title, text, st, from_editor=True)], repeat)
            self._touch_recent(loaded[:-4] if loaded else "")

        self._start_preview_run(keys, begin)

    def play_queue(self) -> None:
        """Play the queued tracks in order, each at its own saved tempo."""
        if self._engine.state != STOPPED or self.count_in_pending() or not self._queue:
            return
        if self._waiting_for_keys():
            return
        if self.start_count_in(self._play_queue_now):
            return
        self._play_queue_now()

    def _song_play_settings(self, song: storage.SongData, base: PlaySettings) -> PlaySettings:
        """Apply a song header's timing to a base snapshot (queue, setlist and probes)."""
        div = song.beat_div if song.beat_div in (4, 8, 16) else int(self.div_combo.currentText())
        return replace(
            base,
            delay_ms=song.resolved_delay() or base.delay_ms,
            tempo_exact=song.exact_tempo,        # a legacy/ms file keeps the AHK delay it was tuned with
            speed=song.speed if song.speed is not None else base.speed,
            transpose_octaves=song.transpose if song.transpose is not None else base.transpose_octaves,
            humanize_ms=song.humanize if song.humanize is not None else base.humanize_ms,
            strum_ms=song.strum if song.strum is not None else base.strum_ms,
            space_is_separator=(song.space_is_separator if song.space_is_separator is not None
                                else base.space_is_separator),
            swing=feel.swing_percent(song.extras.get("swing", 0)) / 100.0,
            tempo_changes=mark_mod.tempo_changes_for(mark_mod.from_extras(song.extras), div),
        ).normalized()

    def _play_queue_now(self) -> None:
        """The queue's own start (the wrapper ran the count-in)."""
        if self._engine.state != STOPPED:
            return
        if not self._queue:
            self._set_diag("Queue is empty. Select a track and use Add To Queue.")
            return
        base = self._game_adjusted_settings(self._playback_settings())
        jobs: list[Job] = []
        for name in self._queue:
            path = storage.song_path(self._folder, name)
            try:
                song = storage.read_song(path)
            except OSError:
                self._set_diag(f"Skipped missing track '{name}'.")
                continue
            st = self._song_play_settings(song, base)
            jobs.append(Job(name, song.sheet, st, from_editor=False))
        if not jobs:
            return
        if not self.preview_ready():
            return
        warm = "".join(step.keys for job in jobs
                       for step in build_plan(parse_sheet(job.sheet, job.settings.dash_is_rest,
                                                          job.settings.space_is_separator),
                                              job.settings).steps)
        repeat = self.rpt_check.isChecked()

        def begin() -> None:
            self._play_editor, self._play_offset = None, 0
            self._engine.start(jobs, repeat)

        self._start_preview_run(warm, begin)

    def stop(self) -> None:
        """F5 / STOP, and the palette's Stop (it also cancels a count-in)."""
        self.cancel_count_in()
        self.cancel_resume()
        pending = self.cancel_pending_start()
        self._engine.stop()
        if pending and self._engine.state == STOPPED:
            self._set_diag("Stopped before the run started.")

    def toggle_pause(self) -> None:
        """F3 / PAUSE: pause or resume (only while a run is active)."""
        if self._engine.state != STOPPED:
            self._engine.toggle_pause()

    def on_hotkey(self, name: str) -> None:
        """Slot for the global hotkey manager."""
        {"play": self.play, "stop": self.stop, "pause": self.toggle_pause,
         "preview": self.toggle_preview, "theme": self.cycle_theme, "hud": self.toggle_hud,
         "panic": self.panic, "hud_edit": self.toggle_hud_edit_hotkey,
         "suspend": self._toggle_suspend, "fullscreen": self.toggle_fullscreen
         }.get(name, lambda: None)()

    def toggle_hud(self) -> None:
        """F7: show or hide the HUD overlay."""
        on = not self._hud.isVisible()
        self._toggle_hud(on)
        self._set_diag("HUD on" if on else "HUD off")

    def on_hotkeys_suspended(self, suspended: bool) -> None:
        self._update_subtitle(suspended)
        self.suspend_btn.setText("Resume hotkeys" if suspended else "Suspend hotkeys")
        self.suspend_chip.set_state("Hotkeys suspended" if suspended else "Hotkeys active",
                                    "warn" if suspended else "ok")

    def on_hotkey_failed(self, names: str) -> None:
        """A key is owned by another program: say so, and try again for a while."""
        self._set_diag(f"Could not register hotkey(s): {names} (used by another program?). "
                       "Retrying for about a minute; press Retry keys on the Hotkeys page after "
                       "that. The F-keys still work while this window has the focus.")
        button = getattr(self, "retry_keys_btn", None)
        if button is not None:
            button.setEnabled(True)
        manager = self._hotkeys
        if manager is not None and hasattr(manager, "retry_failed"):
            self._hotkey_retry_left = 12
            self._hotkey_retry.start()

    def on_hotkey_recovered(self, names: str) -> None:
        """The retry won the key back (or the other program let it go)."""
        self._hotkey_retry.stop()
        button = getattr(self, "retry_keys_btn", None)
        if button is not None:
            button.setEnabled(False)
        self._set_diag(f"Hotkey(s) work again: {names}")

    def retry_hotkeys(self) -> None:
        """Try failed F-keys again now, for another minute, without a restart."""
        manager = self._hotkeys
        if manager is None or not hasattr(manager, "retry_failed"):
            self._set_diag("Hotkeys are off, so there is nothing to retry.")
            return
        if not manager.retry_failed():
            self._set_diag("Nothing to retry right now. Every hotkey is registered, or hotkeys "
                           "are suspended or off.")
            return
        self._hotkey_retry_left = 12
        self._hotkey_retry.start()
        self._set_diag("Trying the failed hotkeys again for about a minute. The F-keys still "
                       "work while this window has the focus.")

    def _retry_hotkeys(self) -> None:
        """Ask the hotkey thread to register the failed keys again, a few times."""
        manager = self._hotkeys
        self._hotkey_retry_left -= 1
        if (manager is None or not hasattr(manager, "retry_failed")
                or not manager.retry_failed()):
            self._hotkey_retry.stop()
            return
        if self._hotkey_retry_left <= 0:
            self._hotkey_retry.stop()
            self._set_diag("The hotkey is still used by another program. Close it, then press "
                           "Retry keys on the Hotkeys page.")

    def _toggle_suspend(self) -> None:
        if self._hotkeys is not None:
            self._hotkeys.toggle_suspend()

    # ---- engine signal slots (UI thread) ----

    def _on_started(self, info: PlayInfo) -> None:
        self._play_info = info
        self._plan = info.plan
        self._clock.on_started(info)
        self.restart_metronome()
        self._pending_step = None
        if info.track_count > 1:
            self._set_diag(f"Queue {info.track_index + 1}/{info.track_count}: {info.title}")
        self.current_song.setText(info.title)
        self.queue_panel.set_playing(info.track_index if (info.track_count > 1 and not info.from_editor) else -1)
        if not info.from_editor:
            self._touch_recent(info.title)
        self._flush_timer.start()

    def _on_step(self, step: StepInfo) -> None:
        self._clock.on_step(step)
        self._pending_step = step
        self.metro_follow(step)                   # the clicks follow tempo marks

    def _on_state(self, state: str) -> None:
        if state == STOPPED and self._engine.state != STOPPED:
            return                                   # stale: a new run already started
        self._clock.on_state(state)
        playing = state != STOPPED
        self.play_btn.setEnabled(not playing)
        self.play_queue_btn.setEnabled(not playing)
        self.pause_btn.setText("Resume" if state == PAUSED else "Pause")
        self.pause_btn.set_icon_name("play" if state == PAUSED else "pause")
        if state == PAUSED:
            self.progress_label.setText("Paused")
        elif state == PLAYING:
            self._flush_timer.start()
        elif state == STOPPED:
            self._reset_play_ui()
        if state == STOPPED and self._pending_preview is not None:
            pending, self._pending_preview = self._pending_preview, None
            self.on_preview(pending)             # the run has released its keys: switch now

    def _on_finished(self, reason: str) -> None:
        text = {"completed": "Finished.", "stopped": "Stopped.", "empty": "Nothing to play.",
                "watchdog": "Fixed Deadlock Macro Freeze State.", "error": "Stopped after an error."}
        self._set_diag(text.get(reason, reason))

    def _reset_play_ui(self) -> None:
        """What the AHK StopSong label did."""
        self._flush_timer.stop()
        self._pending_step = None
        self._plan = None
        self._play_info = None
        for ed in self.editors:
            ed.clear_highlight()
        self._play_editor = None
        self.queue_panel.set_playing(-1)
        self.ruler.set_progress(0.0, False)
        self.progress_label.setText("Progress: Idle")
        self.active_note.setText("Trigger: None")
        self.scrubber.setText(IDLE_SCRUBBER)
        self.current_song.setText(self._loaded_filename[:-4] if self._loaded_filename else "No File Loaded")
        self._recalc_stats()

    def _flush_step(self) -> None:
        """Apply the newest step to the editor highlight, scrubber and labels (~30 fps)."""
        step, plan = self._pending_step, self._plan
        if step is None or plan is None or step.index >= len(plan.steps):
            return
        self._pending_step = None
        ev = plan.steps[step.index]
        self.scrubber.setText(scrubber_text(plan.cleaned, ev.start, ev.end))
        if ev.keys:
            self.active_note.setText(f"Trigger: {ev.keys}")
        if self._play_editor is not None and self._play_info and self._play_info.from_editor:
            self._play_editor.highlight(ev.src_start + self._play_offset, ev.src_end + self._play_offset)

    def _live_tick(self) -> None:
        if self._engine.state == STOPPED or self._clock.step is None:
            return
        step = self._clock.step
        frac = self._clock.progress()
        pct = round(frac * 100)
        self.ruler.set_progress(frac, True)
        if self._engine.state == PLAYING:
            self.progress_label.setText(f"Progress: {pct}%")
        self.stat_duration.set_value(self._fmt_duration(self._clock.remaining()))
        if self._engine.state == PLAYING:
            self._set_diag(f"Engine NPS: {step.nps:.2f} | Timing error avg {step.avg_late_ms:.1f} ms, "
                           f"max {step.max_late_ms:.1f} ms | Step {step.index + 1}/{step.total}")

    def _watchdog_tick(self) -> None:
        """Free a stalled playback thread; the timeout is always longer than one chord."""
        if self._engine.state != PLAYING:
            return
        timeout = safety.watchdog_seconds(self._settings_from_ui())
        if self._engine.heartbeat_age() > timeout:
            self._engine.force_reset()
            safety.release_all("watchdog")

    # ------------------------------------------------------------- recovery

    def _autosave_tick(self) -> None:
        text = self.editor.toPlainText()
        if text and text != self._last_recovery:
            try:
                storage.write_recovery(self._folder, text)
                self._last_recovery = text
            except OSError as exc:
                self._set_diag(f"Autosave failed: {exc}")

    def _offer_recovery(self) -> None:
        # Only a sheet from an earlier run is a crash: this session's own autosave is not.
        try:
            if (self._folder / storage.RECOVERY_NAME).stat().st_mtime >= self._started_at - 1.0:
                return
        except OSError:
            pass
        text = storage.read_recovery(self._folder)
        if text is None:
            return
        if is_placeholder(text) or text.strip() == DEFAULT_TABS[0].strip():
            storage.clear_recovery(self._folder)
            return
        box = QMessageBox(self)
        box.setWindowTitle("Auto-Recovery")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("The last session ended without a clean exit.\n"
                    f"An autosaved sheet ({len(text)} characters) was found.\n\n"
                    "Restore it into Track Tab 1?")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if box.exec() == QMessageBox.StandardButton.Yes:
            self.tabs.setCurrentIndex(0)
            self.editors[0].replace_text(text)
            self._set_diag("Recovered the autosaved sheet into Track Tab 1.")
        else:
            storage.clear_recovery(self._folder)

    # ------------------------------------------------------------- library

    def _setup_library(self) -> None:
        """Connect the library table and the queue, restore the remembered view, fill both."""
        panel = self.library_panel
        panel.set_model(self._library, self._lib_state)
        panel.group_toggle.setChecked(self._prefs.library_group)
        panel.filter_seg.set_current_silent(self._prefs.library_filter)
        key, desc = self._prefs.library_sort()
        panel.set_sort(key, desc)
        panel.action.connect(self._on_library_action)
        panel.selectionChanged.connect(self._on_library_selection)
        panel.viewChanged.connect(self._remember_library_view)
        panel.categoryAction.connect(self._on_category_action)
        queue = self.queue_panel
        queue.changed.connect(lambda: self._set_diag(self._diag_text))
        queue.playRequested.connect(self.play_queue)
        queue.setlistSave.connect(self._setlist_save)
        queue.setlistLoad.connect(self._setlist_load)
        queue.setlistDelete.connect(self._setlist_delete)
        self.history_btn.clicked.connect(lambda: self._show_history(None))
        self.history_spin.valueChanged.connect(lambda v: setattr(self._prefs, "history_keep", v))
        self._refresh_tree()
        self._refresh_setlists()

    def _song_duration(self, name: str) -> float | None:
        info = self._library.get(name)
        return info.duration_s if info else None

    def _remember_library_view(self) -> None:
        panel = self.library_panel
        self._prefs.library_group = panel.group_toggle.isChecked()
        self._prefs.library_filter = panel.filter_seg.currentIndex()
        self._prefs.set_library_sort(*panel.sort_state())

    def _show_new_songs(self, names: list[str]) -> None:
        """Select songs that were just written, clearing a filter that would hide them."""
        if not names:
            return
        self.library_panel.show_all()
        self._refresh_tree(names)

    def _refresh_tree(self, select: str | list[str] | None = None) -> None:
        """Rescan the folder (only changed files are re-read) and rebuild the table."""
        self._library.refresh()
        self.queue_panel.set_duration_lookup(self._song_duration)
        self.library_panel.rebuild(select)
        self._refresh_category_choices()
        if self._library.problems:
            self._set_diag(f"Could not read {len(self._library.problems)} song file(s): {self._library.problems[0]}")

    def _selected_name(self) -> str | None:
        names = self.library_panel.selected_names()
        return names[0] if names else None

    def _on_library_selection(self, names: list[str]) -> None:
        if len(names) == 1 and self._engine.state == STOPPED:
            self.current_song.setText(names[0])

    def _on_tree_select(self) -> None:
        self._on_library_selection(self.library_panel.selected_names())

    def _touch_recent(self, name: str) -> None:
        if name and self._library.get(name) is not None:
            self._lib_state.touch_recent(name)
            self._lib_state.save()

    def _on_library_action(self, action: str, names: list[str]) -> None:
        if action == "load":
            if self._confirm_discard("load another song"):
                self._load_name(names[0])
        elif action == "practice":
            self.practice_song(names[0])
        elif action == "export_pack":
            self._export_songs(names, song_export.PACK)
        elif action == "export_sheets":
            self._export_songs(names, song_export.SHEET)
        elif action == "queue":
            self.queue_panel.add(names)
            self._set_diag(f"Added {len(names)} song(s) to the queue")
        elif action == "favorite":
            self._toggle_favorites(names)
        elif action == "category":
            self._set_category_for(names)
        elif action == "rename":
            self._rename_song(names[0])
        elif action == "history":
            self._show_history(names[0])
        elif action == "delete":
            self._delete_songs(names)

    def _toggle_favorites(self, names: list[str]) -> None:
        on = not all(self._lib_state.is_favorite(n) for n in names)
        for n in names:
            self._lib_state.set_favorite(n, on)
        self._lib_state.save()
        self.library_panel.rebuild(names)

    @staticmethod
    def _safe_source(text: str) -> str:
        """A safe SheetMusicGo URL from ``text``, or "" for another site."""
        return version.sheet_url(text or "") or ""

    def _valid_length(self, text: str) -> str:
        """The Match length in ``text`` when it is readable, or ""."""
        text = (text or "").strip()
        return text if self._parse_length(text) is not None else ""

    def _source_from_ui(self) -> str:
        """The link box as a safe SheetMusicGo URL; "" when it is empty or another site."""
        edit = getattr(self, "song_link_edit", None)
        return self._safe_source(edit.text()) if edit is not None else ""

    def _length_from_ui(self) -> str:
        """The Match length text when it is valid; "" when it is empty or unreadable."""
        edit = getattr(self, "length_edit", None)
        return self._valid_length(edit.text()) if edit is not None else ""

    def _comment_from_ui(self) -> str:
        """The song note as it will be saved (one trimmed line, at most 200 chars)."""
        edit = getattr(self, "song_note", None)
        return (edit.text().strip()[:storage.MAX_NOTE] if edit is not None else "")

    def _song_from_ui(self, category: str) -> storage.SongData:
        extras = dict(self.song_extras())
        source = self._source_from_ui()
        if source:
            extras[storage.SOURCE_KEY] = source
        else:
            extras.pop(storage.SOURCE_KEY, None)
        length = self._length_from_ui()
        if length:
            extras[storage.LENGTH_KEY] = length
        else:
            extras.pop(storage.LENGTH_KEY, None)
        note = self._comment_from_ui()
        if note:
            extras[storage.NOTE_KEY] = note
        else:
            extras.pop(storage.NOTE_KEY, None)
        return storage.SongData(
            sheet=self.editor.toPlainText(), delay_ms=self.delay_spin.value(), category=category,
            bpm=self.bpm_spin.value(), beat_div=int(self.div_combo.currentText()), mode=self._mode,
            speed=self.speed_slider.value() / 10.0, transpose=self.trans_combo.currentIndex() - 3,
            humanize=self.human_spin.value(), strum=self.strum_spin.value(),
            space_is_separator=self.space_check.isChecked(), extras=extras)

    def _snapshot_history(self, path: Path) -> None:
        """Keep the file's current bytes in ``.history`` before it is overwritten."""
        try:
            history.snapshot(self._folder, path, self._prefs.history_keep)
        except OSError as exc:
            self._set_diag(f"Could not save a history copy: {exc}")

    def _save_new(self) -> None:
        raw = self.song_name.text()
        if not raw.strip():
            return                                   # AHK: empty title -> do nothing
        name = storage.sanitize_filename(raw)
        if not name:
            QMessageBox.warning(self, "Save New", "That title cannot be used as a file name.")
            return
        category = self._valid_category()
        if category is None:
            return
        path = storage.song_path(self._folder, name)
        if path.exists():
            answer = QMessageBox.question(self, "Save New", f"'{path.name}' already exists. Overwrite it?")
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._snapshot_history(path)
        try:
            storage.write_song(path, self._song_from_ui(category))
        except OSError as exc:
            QMessageBox.critical(self, "Save New", f"Could not save the file:\n{exc}")
            return
        self._loaded_filename, self._loaded_category = path.name, category
        self._saved_flags[self.editor.toPlainText().strip()] = self.space_check.isChecked()
        self._mark_saved()
        self._show_new_songs([name])
        self._set_diag(f"File cataloged into local repository: {path.name}")

    def _update_current(self) -> None:
        target = self._loaded_filename
        if not target:
            name = self.song_name.text().strip()
            if not name or name == "New Track":
                QMessageBox.warning(self, "Update Warning",
                                    "No active database file has been loaded to update yet. "
                                    "Use 'Save New' first.")
                return
            target = f"{name}.txt"
        category = self._valid_category()
        if category is None:
            return
        path = self._folder / target
        self._snapshot_history(path)
        try:
            storage.write_song(path, self._song_from_ui(category))
        except OSError as exc:
            QMessageBox.critical(self, "Update Current", f"Could not save the file:\n{exc}")
            return
        self._loaded_category = category
        self._saved_flags[self.editor.toPlainText().strip()] = self.space_check.isChecked()
        self._mark_saved()
        self._refresh_tree(path.stem)
        self._set_diag(f"Context rewritten to {target}")

    # ------------------------------------------------------ save / export / import

    def _ask_name(self, title: str, prompt: str, default: str = "") -> str:
        name, ok = QInputDialog.getText(self, title, prompt, text=default)
        return name if ok else ""

    def _save(self) -> None:
        """The Song card's Save: update the loaded file, or name and save a new song."""
        if self._loaded_filename:
            self._update_current()
            return
        raw = self.song_name.text().strip()
        if not raw or raw == "New Track":
            raw = self._ask_name("Save song", "Name for this song:", raw or "New Track")
            if not raw.strip():
                return
            self.song_name.setText(raw)
        self._save_new()

    def _save_copy(self) -> None:
        """Save the sheet as a new file; the loaded original is never touched."""
        base = self.song_name.text().strip() or "New Track"
        if not base.casefold().endswith(" copy"):
            base = f"{base} copy"
        name = self._ask_name("Save a copy", "Name for the copy:", base)
        if not name.strip():
            return
        stem = storage.sanitize_filename(name)
        if not stem:
            QMessageBox.warning(self, "Save a copy", "That name cannot be used as a file name.")
            return
        category = self._current_category()
        path = storage.song_path(self._folder, stem)
        if path.exists():
            if QMessageBox.question(self, "Save a copy",
                                    f"'{path.name}' already exists. Overwrite it?") \
                    != QMessageBox.StandardButton.Yes:
                return
            self._snapshot_history(path)
        try:
            storage.write_song(path, self._song_from_ui(category))
        except OSError as exc:
            QMessageBox.critical(self, "Save a copy", f"Could not save the file:\n{exc}")
            return
        self._loaded_filename, self._loaded_category = path.name, category
        self._saved_flags[self.editor.toPlainText().strip()] = self.space_check.isChecked()
        self._mark_saved()
        self.song_name.setText(stem)
        self.current_song.setText(stem)
        self._show_new_songs([stem])
        self._set_diag(f"Saved a copy: {path.name} (the earlier file was left as it was)")

    def _export_dir_start(self) -> Path:
        if self._export_dir is None:
            last = self._prefs.text("export/last_dir")
            self._export_dir = Path(last) if last and Path(last).is_dir() else paths.exports_dir()
        return self._export_dir

    def _remember_export_dir(self, path: Path) -> None:
        self._export_dir = Path(path)
        self._prefs.set_text("export/last_dir", str(self._export_dir))

    def song_for_export(self) -> storage.SongData:
        """The song to export: while playing, the file on disk (never half-typed text)."""
        if self._engine.state != STOPPED and self._loaded_filename:
            try:
                song = storage.read_song(self._folder / self._loaded_filename)
                song.name = Path(self._loaded_filename).stem
                return song
            except OSError:
                pass
        song = self._song_from_ui(self._current_category())
        song.name = self.song_name.text().strip() or (
            Path(self._loaded_filename).stem if self._loaded_filename else "song")
        return song

    def _export_menu(self) -> None:
        menu = QMenu(self)
        for kind in song_export.KINDS:
            menu.addAction(song_export.KIND_LABELS[kind], lambda k=kind: self._export_current(k))
        menu.exec(QCursor.pos())
        menu.deleteLater()

    def _export_current(self, kind: str) -> Path | None:
        song = self.song_for_export()
        folder = self._export_dir_start()
        chosen, _filter = QFileDialog.getSaveFileName(
            self, f"Export {song_export.KIND_LABELS[kind]}",
            str(folder / song_export.filename_for(song, kind)), song_export.FILTERS[kind])
        if not chosen:
            return None
        return self._export_to(Path(chosen), kind, song)

    def _export_to(self, path: Path, kind: str,
                   song: storage.SongData | None = None) -> Path | None:
        """Write one export (asking before an overwrite); returns the path or ``None``."""
        song = song or self.song_for_export()
        if path.exists() and QMessageBox.question(
                self, "Export", f"'{path.name}' already exists. Overwrite it?") \
                != QMessageBox.StandardButton.Yes:
            return None
        try:
            written = song_export.export_song(song, kind, path.parent, name=path.name,
                                              overwrite=True)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Export", f"Could not export:\n{exc}")
            self._set_diag(f"Export failed: {exc}")
            return None
        self._remember_export_dir(path.parent)
        self._set_diag(f"Exported {written.name} to {written.parent}")
        return written

    def _copy_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Sheet text (paste into a piano site)", lambda: self._copy("sheet"))
        menu.addAction("V1 text (delay + category + sheet)", lambda: self._copy("v1"))
        menu.exec(QCursor.pos())
        menu.deleteLater()

    def _copy(self, kind: str = "sheet") -> str:
        """Copy the sheet (``sheet``) or the whole V1 file text (``v1``) to the clipboard."""
        song = self.song_for_export()
        text = song_export.sheet_text(song) if kind == "sheet" else song_export.v1_text(song)
        QApplication.clipboard().setText(text)
        self._set_diag("Copied the sheet to the clipboard" if kind == "sheet"
                       else "Copied the V1 text to the clipboard")
        return text

    def _remember_tab_file(self) -> None:
        self._tab_loaded[self._tab_index] = (self._loaded_filename, self._loaded_category)

    def _mark_saved(self) -> None:
        """Record the marks and file that belong to the current saved/loaded song and tab."""
        self._saved_marks = mark_mod.encode(getattr(self, "_marks", ()))
        self._tab_saved_marks[self._tab_index] = self._saved_marks
        if hasattr(self, "swing_spin"):
            self._tab_saved_swing[self._tab_index] = self.swing_spin.value()
        self._tab_tempo[self._tab_index] = self._tempo_state()
        self._tab_saved_tempo[self._tab_index] = self._tempo_state()
        if hasattr(self, "song_link_edit"):
            self._tab_source[self._tab_index] = self.song_link_edit.text()
            self._tab_saved_source[self._tab_index] = self._source_from_ui()
        if hasattr(self, "length_edit"):
            self._tab_length[self._tab_index] = self.length_edit.text()
            self._tab_saved_length[self._tab_index] = self._length_from_ui()
        if hasattr(self, "song_note"):
            self._tab_note[self._tab_index] = self._comment_from_ui()
            self._tab_saved_note[self._tab_index] = self._comment_from_ui()
        self._remember_tab_file()
        self._remember_marks(self.editor.toPlainText())

    def _remember_marks(self, text: str) -> None:
        """Remember this text's marks so undo/redo can restore the exact same map."""
        if not hasattr(self, "_tab_index"):
            return
        states = self._mark_texts.setdefault(self._tab_index, OrderedDict())
        states[text] = list(getattr(self, "_marks", ()))
        states.move_to_end(text)
        while len(states) > 40:
            states.popitem(last=False)

    def _recall_marks(self, text: str) -> list | None:
        states = self._mark_texts.get(getattr(self, "_tab_index", 0), {})
        return states.get(text)

    def _tab_source_value(self, index: int) -> str:
        """The link this tab would save (the live box on the active tab)."""
        if index == self._tab_index and hasattr(self, "song_link_edit"):
            return self._source_from_ui()
        return self._safe_source(self._tab_source.get(index, ""))

    def _tab_length_value(self, index: int) -> str:
        """The Match length this tab would save (the live box on the active tab)."""
        if index == self._tab_index and hasattr(self, "length_edit"):
            return self._length_from_ui()
        return self._valid_length(self._tab_length.get(index, ""))

    def _tab_note_value(self, index: int) -> str:
        """The note this tab would save (the live box on the active tab)."""
        if index == self._tab_index and hasattr(self, "song_note"):
            return self._comment_from_ui()
        return self._tab_note.get(index, "")[:storage.MAX_NOTE]

    def _tab_is_dirty(self, index: int) -> bool:
        """True when this tab's text, reading, timing or saved fields differ from its save."""
        ed = self.editors[index]
        text = ed.toPlainText()
        if not text.strip() or is_placeholder(text):
            return False
        saved_space = self._saved_flags.get(text.strip())
        if saved_space is None:
            return True
        if saved_space != ed.space_is_separator:
            return True
        if self._tab_swing.get(index, 0) != self._tab_saved_swing.get(index, 0):
            return True
        saved_tempo = self._tab_saved_tempo.get(index)
        if saved_tempo is not None and self._tab_tempo.get(index) != saved_tempo:
            return True
        if self._tab_saved_source.get(index, "") != self._tab_source_value(index):
            return True
        if self._tab_saved_length.get(index, "") != self._tab_length_value(index):
            return True
        if self._tab_saved_note.get(index, "") != self._tab_note_value(index):
            return True
        return (mark_mod.encode(self._tab_marks.get(index, ()))
                != self._tab_saved_marks.get(index, ""))

    def _is_dirty(self) -> bool:
        """True when any track has changes that are not saved."""
        return any(self._tab_is_dirty(i) for i in range(len(getattr(self, "editors", ()))))

    def _confirm_discard(self, action: str = "continue") -> bool:
        """Ask before throwing away unsaved work. Closing checks every track; other actions
        check the active one so they never switch tabs behind the user."""
        if not self._interactive:
            return True
        if action == "close":
            dirty = [i for i in range(len(getattr(self, "editors", ()))) if self._tab_is_dirty(i)]
        else:
            current = self.tabs.currentIndex()
            dirty = [current] if self._tab_is_dirty(current) else []
        for index in dirty:
            if self.tabs.currentIndex() != index:
                self.tabs.setCurrentIndex(index)      # show the track that is about to be lost
            box = QMessageBox(self)
            box.setWindowTitle("Unsaved changes")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(f"Track {index + 1} has changes that are not saved.")
            box.setInformativeText(f"Do you want to save them before you {action}?")
            box.setStandardButtons(QMessageBox.StandardButton.Save
                                   | QMessageBox.StandardButton.Discard
                                   | QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(QMessageBox.StandardButton.Save)
            choice = box.exec()
            if choice == QMessageBox.StandardButton.Save:
                self._save()
                if self._tab_is_dirty(index):
                    return False                  # a cancelled name dialog keeps the sheet
            elif choice != QMessageBox.StandardButton.Discard:
                return False
        return True

    def _new_song(self) -> bool:
        """Empty editor for a new song (asking before dropping unsaved text)."""
        self._taps.clear()
        text = self.editor.toPlainText()
        if not is_placeholder(text):
            if self._is_dirty():
                if not self._confirm_discard("start a new song"):
                    return False
            elif QMessageBox.question(self, "New song",
                                      "Clear the editor and start a new song?") \
                    != QMessageBox.StandardButton.Yes:
                return False
        self._loaded_filename = ""
        self._loaded_category = cat.DEFAULT_CATEGORY
        self._match_target = None
        self.editor.replace_text("")
        self._saved_flags.clear()
        self.song_name.setText("New Track")
        self.current_song.setText("No File Loaded")
        self.category_combo.setEditText(cat.DEFAULT_CATEGORY)
        if hasattr(self, "song_link_edit"):
            self.song_link_edit.clear()
            self.length_edit.clear()
        if hasattr(self, "song_note"):
            self.song_note.clear()
        self._tab_source[self._tab_index] = ""
        self._tab_length[self._tab_index] = ""
        self._tab_note[self._tab_index] = ""
        self._tab_saved_source[self._tab_index] = ""
        self._tab_saved_length[self._tab_index] = ""
        self._tab_saved_note[self._tab_index] = ""
        self._clear_timing_undo()
        self._marks = []
        self._saved_marks = ""
        self._tab_saved_marks[self._tab_index] = ""
        self._tab_loaded[self._tab_index] = ("", cat.DEFAULT_CATEGORY)
        if hasattr(self, "swing_spin"):
            self._silent(self.swing_spin, lambda: self.swing_spin.setValue(0))
            self._tab_swing[self._tab_index] = 0
            self._tab_saved_swing[self._tab_index] = 0
        self._refresh_marks()
        self._set_mode("ms")
        self._tab_tempo[self._tab_index] = self._tempo_state()
        self._tab_saved_tempo[self._tab_index] = self._tempo_state()
        self._recalc_stats()
        self._set_diag("New song: type or paste a sheet, then Save")
        return True

    def _load_song_data(self, song: storage.SongData, name: str = "") -> None:
        """Put a song that is not (yet) a library file into the editor."""
        self._taps.clear()
        self._loaded_filename = ""
        self._loaded_category = song.category
        self.category_combo.setEditText(cat.normalize_category(song.category))
        self.editor.replace_text(song.sheet)
        self._saved_flags[self.editor.toPlainText().strip()] = bool(song.space_is_separator)
        label = name or song.name or "New Track"
        self.song_name.setText(label)
        self.current_song.setText(label)
        self._apply_song_settings(song)
        self._mark_saved()
        self._recalc_stats()
        note = song.tempo_note()
        self._set_diag(f"Opened {label} - press Save to keep it in your library"
                       + (f" ({note})" if note else ""))

    def _open_dialog(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileNames(
            self, "Open songs or packs", str(self._export_dir_start()), OPEN_FILTER)
        if not chosen:
            return
        paths = [Path(p) for p in chosen]
        if len(paths) == 1:
            self._open_path(paths[0])
        else:
            self._import_paths(paths)

    def _import_dialog(self) -> None:
        """The Library's Add songs button: everything chosen is copied into the library."""
        chosen, _filter = QFileDialog.getOpenFileNames(
            self, "Add songs to your library", str(self._export_dir_start()), OPEN_FILTER)
        if chosen:
            self._import_paths([Path(p) for p in chosen])

    def _import_paths(self, paths: list[Path]) -> int:
        """Add ``.txt`` / ``.json`` / ``.zip`` files to the library and select them.

        Unlike :meth:`_open_path` (one sheet, opened in the editor without being
        copied), this is the bulk path: every readable song is written into the
        library, and a song that is already there is selected instead of being
        duplicated under a ``(2)`` name. Files that cannot be read are reported
        together, so one bad file does not hide the rest.
        """
        pending: list[storage.SongData] = []
        kept: list[str] = []
        errors: list[str] = []
        for path in paths:
            suffix = path.suffix.lower()
            if suffix in (".mid", ".midi"):
                errors.append(f"{path.name}: MIDI files are opened one at a time (use Open song).")
                continue
            try:
                songs = song_export.load_any(path)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            for song in songs:
                name = storage.sanitize_filename(song.name or path.stem)
                if not name:
                    errors.append(f"{path.name}: the song has no usable name.")
                elif storage.song_path(self._folder, name).exists():
                    kept.append(name)
                else:
                    song.name = name
                    pending.append(song)
        written: list[Path] = []
        if pending:
            try:
                written = song_export.import_songs(pending, self._folder)
            except OSError as exc:
                QMessageBox.critical(self, "Import", f"Could not add the songs:\n{exc}")
                return 0
        names = [p.stem for p in written] + kept
        # The Library remembers a Favorites/Recent filter and the search box; a new
        # song would be imported and invisible, which is exactly the "they don't
        # show up" report. Select the new rows with the whole library showing.
        self._show_new_songs(names)
        if written:
            message = f"Imported {len(written)} song{'s' if len(written) != 1 else ''} into your library"
            if kept:
                message += f"; {len(kept)} already {'were' if len(kept) != 1 else 'was'} there"
            self._set_diag(message + ".")
        elif kept:
            if len(kept) == 1:
                self._set_diag("That song is already in your library.")
            else:
                self._set_diag(f"Those {len(kept)} songs are already in your library.")
        elif not errors:
            self._set_diag("Nothing to add.")
        if errors:
            shown = errors[:8]
            more = f"\n\u2026and {len(errors) - len(shown)} more." if len(errors) > len(shown) else ""
            QMessageBox.warning(self, "Could not add some files", "\n".join(shown) + more)
        return len(written)

    def _open_path(self, path: Path) -> bool:
        """Open/import a dropped or chosen file (``.txt``, ``.json``, ``.zip``, ``.mid``)."""
        if not self._confirm_discard("open another file"):
            return False
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix in (".mid", ".midi"):
            import midi_ui
            dialog = midi_ui.MidiDialog(self, self._folder)
            try:
                dialog.load_path(path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Open MIDI", str(exc))
                return False
            if dialog.exec() != midi_ui.MidiDialog.DialogCode.Accepted:
                return False
            result = dialog.result_data()
            if result is None:
                return False
            self._apply_import_result(result)
            return True
        try:
            songs = song_export.load_any(path)
        except ValueError as exc:
            QMessageBox.warning(self, "Open song", str(exc))
            return False
        if suffix == ".zip" or len(songs) > 1:
            try:
                written = song_export.import_songs(songs, self._folder)
            except OSError as exc:
                QMessageBox.critical(self, "Import", f"Could not add the songs:\n{exc}")
                return False
            self._show_new_songs([p.stem for p in written])
            self._set_diag(f"Imported {len(written)} song(s) into your library")
            if written:
                self._load_name(written[0].stem)
            return True
        song = songs[0]
        if song.legacy and suffix == ".txt" and \
                storage.song_path(self._folder, path.stem).exists():
            self._load_name(path.stem)      # the same song, read from the library folder
            return True
        self._load_song_data(song, path.stem)
        return True

    def _import_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("From a file\u2026 (.txt, .json, .zip, .mid)", self._open_dialog)
        menu.addAction("From the clipboard", self._import_clipboard)
        menu.exec(QCursor.pos())
        menu.deleteLater()

    def _import_clipboard(self, site_copy: bool = False) -> bool:
        """Load the clipboard as a song; ``site_copy`` marks the Play card's Paste button."""
        text = QApplication.clipboard().text()
        if not text.strip():
            self._set_diag("The clipboard is empty.")
            return False
        if not self._confirm_discard("paste over this sheet"):
            return False
        song = song_export.song_from_sheet_text(text)
        self._load_song_data(song, "Pasted sheet")
        self._on_paste(True, site_copy=site_copy)
        self._set_diag(f"Pasted {len(song.sheet)} characters - press Save to keep it")
        return True

    def _paste_sheet(self) -> bool:
        """The Play card's Paste button: a SheetMusicGo copy always reads spaces as separators."""
        return self._import_clipboard(site_copy=True)

    def _browse_sheets(self) -> bool:
        """Open the Roblox piano sheet library in the default browser."""
        if not self._open_url(version.SHEET_SITE_URL, "Browse sheets"):
            return False
        self._set_diag("Opening SheetMusicGo. Press Copy on a song, then click Paste.")
        return True

    def _export_songs(self, names: list[str], kind: str = song_export.PACK) -> Path | None:
        """Batch export from the Library (a pack, or one sheet .txt per song)."""
        songs: list[storage.SongData] = []
        for name in names:
            try:
                songs.append(storage.read_song(storage.song_path(self._folder, name)))
            except OSError:
                continue
        if not songs:
            self._set_diag("Select the songs to export first.")
            return None
        folder = self._export_dir_start()
        if kind == song_export.PACK:
            default = folder / f"song pack ({len(songs)}).autopiano.zip"
            chosen, _filter = QFileDialog.getSaveFileName(
                self, "Export song pack", str(default), song_export.FILTERS[song_export.PACK])
            if not chosen:
                return None
            target = Path(chosen)
            if target.exists() and QMessageBox.question(
                    self, "Export", f"'{target.name}' already exists. Overwrite it?") \
                    != QMessageBox.StandardButton.Yes:
                return None
            try:
                written = song_export.export_pack(songs, target.parent, target.stem, overwrite=True)
            except (OSError, ValueError) as exc:
                QMessageBox.critical(self, "Export", f"Could not export:\n{exc}")
                return None
        else:
            directory = QFileDialog.getExistingDirectory(self, "Export sheet files", str(folder))
            if not directory:
                return None
            written = self._export_sheets_to(Path(directory), songs)
        self._remember_export_dir(written.parent)
        self._set_diag(f"Exported {len(songs)} song(s) to {written.parent}")
        return written

    def _export_sheets_to(self, folder: Path, songs: list[storage.SongData]) -> Path:
        """One ``.txt`` per song (never overwriting: a clash becomes ``Name (2)``)."""
        folder.mkdir(parents=True, exist_ok=True)
        for song in songs:
            stem = song_export.unique_name(folder, song_export.default_name(song))
            song_export.export_song(song, song_export.SHEET, folder, name=f"{stem}.txt")
        return folder

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt's own name
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if any(Path(u.toLocalFile()).suffix.lower() in OPEN_SUFFIXES for u in urls):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()[:12]]
        paths = [p for p in paths if p.suffix.lower() in OPEN_SUFFIXES]
        if len(paths) == 1:
            self._open_path(paths[0])
        elif paths:
            self._import_paths(paths)
        event.acceptProposedAction()

    # ------------------------------------------------------ welcome / help / data

    def maybe_welcome(self, force: bool = False) -> None:
        """Show the 3-step welcome on the first run (or when asked from About)."""
        if self._safe_mode and not force:
            return
        if not force and not welcome_mod.should_show(self._prefs):
            return
        welcome_mod.show(self)

    def open_data_folder(self) -> bool:
        ok = paths.open_folder(self._folder)
        self._set_diag(f"Opened {self._folder}" if ok else f"Could not open {self._folder}")
        return ok

    def _demo_source(self) -> tuple[str, Path] | None:
        """The bundled demo (never a random song from the user's folder)."""
        folder = paths.demo_dir()
        if folder is not None:
            demos = sorted(folder.glob("Demo *.txt"))
            if demos:
                # Twinkle is the one everybody recognises: the welcome's demo is a tune,
                # not an abstract chord study.
                tune = next((p for p in demos if p.stem == "Demo Twinkle"), demos[0])
                return tune.stem, tune
        names = storage.list_songs(self._folder)
        if names:
            return names[0], storage.song_path(self._folder, names[0])
        return None

    def start_demo(self) -> bool:
        """Play the demo through the speakers: **Preview only**, never a key."""
        source = self._demo_source()
        if source is None:
            self._set_diag("No songs yet: import one, or drop a .txt onto the window.")
            return False
        name, path = source
        if self._audio is None or self._switch is None:
            self._set_diag("The demo needs the audio output; the rest of the app still works.")
            return False
        if not self._confirm_discard("play the demo"):
            return False
        try:
            song = storage.read_song(path)
        except OSError as exc:
            self._set_diag(f"Could not read the demo ({path.name}): {exc}")
            return False
        self._loaded_filename = path.name if path.parent == self._folder else ""
        self._tab_loaded[self._tab_index] = (self._loaded_filename, song.category)
        self.category_combo.setEditText(cat.normalize_category(song.category))
        self.editor.replace_text(song.sheet)
        self.song_name.setText(name)
        self.current_song.setText(name)
        self._apply_song_settings(song)
        self._recalc_stats()
        if not self.preview_check.isChecked():
            self.preview_check.setChecked(True)
        if not self.preview_check.isChecked():
            self._set_diag("Preview could not start, so no keys were sent.")
            return False
        self.play()                           # _play_now warms the transformed demo plan
        self._set_diag(f"Playing the demo '{name}' through the speakers (no keys are sent)")
        return True

    def _warm_plan(self, plan) -> None:
        """Warm the transformed keys the plan will actually press, not the raw sheet."""
        self._warm_preview("".join(step.keys for step in plan.steps))

    def _warm_preview(self, keys: str) -> None:
        """Render every note the run will use before Preview starts.

        Rendering a cold note takes 60-130 ms; doing that inside the engine would
        delay the next step and break the tempo of the first play.  This is the
        synchronous fallback for mixers without the gentle background warmer.
        """
        if not keys or self._switch is None or not getattr(self._switch, "use_preview", False):
            return
        warm = getattr(self._audio, "warm_keys", None)
        if callable(warm):
            QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
            try:
                warm(keys)
            finally:
                QApplication.restoreOverrideCursor()

    def _refresh_preview_sound_status(self) -> None:
        update = getattr(self, "update_preview_sound_status", None)
        if callable(update):
            update()

    def _start_preview_run(self, keys: str, start) -> None:
        """Start a Preview run now, or when its missing Retro notes are ready.

        The window stays live while a background worker builds the notes, then
        the saved ``start`` callback opens the run.
        """
        if not keys or self._switch is None or not getattr(self._switch, "use_preview", False):
            start()
            return
        mixer = getattr(getattr(self, "_audio", None), "mixer", None)
        missing = getattr(mixer, "missing_keys", None)
        warmer = getattr(mixer, "warm_keys_async", None)
        todo = None
        if callable(missing) and callable(warmer):
            try:
                todo = missing(keys)
            except Exception:
                todo = None
        if todo is None:
            self._warm_preview(keys)              # fake or older mixer: old path
            start()
            return
        if not todo:
            start()
            return
        self.cancel_pending_start()
        try:
            warmer(keys)
        except Exception:
            self._set_diag("Could not prepare the piano sound. Nothing was started.")
            return
        self._pending_start = start
        self._pending_keys = keys
        self._pending_start_timer.start()
        self._set_diag("Preparing the piano sound...")
        self._refresh_preview_sound_status()

    def cancel_pending_start(self) -> bool:
        """Forget a Preview run that is still waiting for its notes."""
        had = self._pending_start is not None
        timer = getattr(self, "_pending_start_timer", None)
        if timer is not None:
            timer.stop()
        self._pending_start = None
        self._pending_keys = ""
        if had:
            self._refresh_preview_sound_status()
        return had

    def _poll_pending_start(self) -> None:
        """Open the waiting Preview run as soon as every key is ready."""
        action = self._pending_start
        if action is None:
            self._pending_start_timer.stop()
            return
        keys = self._pending_keys
        if (self._engine.state != STOPPED or self.count_in_pending()
                or getattr(self, "_sound_waiting", False)
                or self._switch is None or not getattr(self._switch, "use_preview", False)):
            self.cancel_pending_start()
            return
        mixer = getattr(getattr(self, "_audio", None), "mixer", None)
        missing = getattr(mixer, "missing_keys", None)
        if callable(missing):
            try:
                if missing(keys):
                    return
            except Exception:
                self.cancel_pending_start()
                self._set_diag("Could not prepare the piano sound. Nothing was started.")
                return
        ready = getattr(self, "preview_ready", None)
        if callable(ready):
            try:
                if not ready():
                    self.cancel_pending_start()
                    return
            except Exception:
                self.cancel_pending_start()
                self._set_diag("Could not start the run.")
                return
        self.cancel_pending_start()
        try:
            action()
        except Exception as exc:
            self._set_diag(f"Could not start the run: {exc}")

    def copy_diagnostics(self) -> str:
        """Put the diagnostics (version, data folder, last crash ...) on the clipboard."""
        text = safety.diagnostics()
        QApplication.clipboard().setText(text)
        self._set_diag("Diagnostics copied to the clipboard")
        return text

    def create_desktop_shortcut(self) -> bool:
        """Put a shortcut to this copy on the Desktop (standalone builds too)."""
        ok, message = shortcut.create_desktop_shortcut()
        self._set_diag(message)
        return ok

    # ------------------------------------------------------------- installed app

    def refresh_install_state(self) -> None:
        """Describe (and enable) Install / Uninstall for this copy of the app."""
        info = app_install.installed()
        installed = bool(info and info.exe.is_file())
        self.install_btn.setEnabled(app_install.can_install() and not installed)
        self.uninstall_btn.setEnabled(installed)
        if not paths.is_frozen():
            text = ("Running from source: installing is for the packaged Windows build (the .exe "
                    "or the portable folder).")
        elif paths.portable():
            text = ("Portable mode (portable.txt next to the app): nothing is installed. Delete "
                    "its folder to remove it.")
        elif installed:
            text = (f"Installed for this PC in {info.location}. Windows lists it in the Start menu "
                    "and in Settings > Apps, where it can be uninstalled.")
        else:
            text = (f"This copy runs from {paths.exe_dir()}. Install it for this PC to add a Start "
                    "menu entry and an Uninstall button in Settings > Apps.")
        self.install_state.setText(text)

    def install_for_this_pc(self, confirm: bool = True) -> bool:
        """Copy this packaged build into place and register it as an installed app."""
        info = app_install.installed()
        if info is not None and info.exe.is_file():
            self._set_diag(f"{version.APP_NAME} is already installed in {info.location}")
            return True
        if confirm:
            answer = QMessageBox.question(
                self, f"Install {version.APP_NAME}",
                f"Install {version.APP_NAME} for this PC?\n\n"
                f"It is copied to:\n{app_install.target_dir()}\n\n"
                "You get a Start menu entry (so Windows Search finds it) and an entry in "
                "Settings > Apps with an Uninstall button. Your songs and settings are not moved.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, message = app_install.install()
        finally:
            QApplication.restoreOverrideCursor()
        self._set_diag(message)
        self.refresh_install_state()
        if not ok:
            QMessageBox.warning(self, f"Could not install {version.APP_NAME}", message)
        else:
            QMessageBox.information(self, f"{version.APP_NAME} is installed", message)
        return ok

    def uninstall_for_this_pc(self) -> bool:
        """Remove the installed program; songs and settings stay where they are."""
        info = app_install.installed()
        if info is None:
            self._set_diag("Nothing to uninstall: this copy is not installed for this PC.")
            self.refresh_install_state()
            return False
        answer = QMessageBox.question(
            self, f"Uninstall {version.APP_NAME}",
            f"Uninstall {version.APP_NAME} from this PC?\n\n"
            f"The program in {info.location} and its shortcuts are removed. "
            f"Your songs and settings stay in {self._folder}.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        inside = app_install.running_from_install()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # This window *is* the running copy (and holds the single-instance
            # lock), so there can be no other copy for the check to protect.
            ok, message = app_install.uninstall(allow_running_self=True)
        finally:
            QApplication.restoreOverrideCursor()
        self._set_diag(message)
        self.refresh_install_state()
        if not ok:
            QMessageBox.warning(self, "Could not uninstall", message)
            return False
        QMessageBox.information(self, f"{version.APP_NAME} was uninstalled", message)
        if inside:
            QApplication.quit()          # the folder is deleted after this process exits
        return True

    def maybe_offer_install(self) -> bool:
        """Offer once to turn this downloaded copy into a normal installed app."""
        if not app_install.can_install() or app_install.is_installed():
            return False
        if self._prefs.flag(app_install.OFFER_KEY):
            return False
        self._prefs.set_flag(app_install.OFFER_KEY, True)   # asked once, never nagged about
        answer = QMessageBox.question(
            self, f"Install {version.APP_NAME}?",
            f"Make {version.APP_NAME} a normal Windows app?\n\n"
            "Windows will list it in the Start menu (so Search finds it) and in Settings > Apps, "
            "where it can be uninstalled like any other program.\n\n"
            f"Your songs and settings stay in:\n{self._folder}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        return self.install_for_this_pc(confirm=False)

    def check_for_updates(self) -> bool:
        """Open the Releases page (manual check only; the app never updates itself)."""
        QDesktopServices.openUrl(QUrl(version.RELEASES_URL))
        self._set_diag(f"Opened the Releases page for {version.REPO_SLUG} in your browser")
        return True

    def about_text(self) -> str:
        reason = paths.fallback_reason()
        return (f"{version.version_text()}\n\nData folder: {self._folder}\n"
                + (f"{reason}\n" if reason else "")
                + f"\nUpdates: {version.RELEASES_URL}\n"
                "No telemetry, no network on startup. Check for updates and Browse open a page "
                "only when you click them.")

    def show_migration_notice(self, report: paths.MigrationReport | None = None,
                              demos: int = 0) -> bool:
        """Tell the user where an old install's songs went (never moves or deletes)."""
        if report is None or not report.total:
            return False
        box = QMessageBox(self)
        box.setWindowTitle("Your songs were copied")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(report.summary())
        box.setInformativeText(f"They live in:\n{self._folder}\n\n"
                               "Both copies of a clashing file were kept. Nothing was deleted.")
        open_btn = box.addButton("Open songs folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            self.open_data_folder()
        return True

    def _check_admin_hint(self) -> bool:
        """If the picked game (or the front window) is elevated, say so.

        A game is usually behind this window when Play is clicked, so checking
        only the foreground looked at this app and missed the game. The picked
        title is checked first; the foreground is the fallback when that window
        is not found. The app never elevates itself.
        """
        app_elevated = focus_guard.is_process_elevated()
        edit = getattr(self, "focus_target", None)
        target = edit.text().strip() if edit is not None else ""
        game_elevated = focus_guard.elevated_for_title(target) if target else None
        if game_elevated is None:
            game_elevated = focus_guard.foreground_is_elevated()
        hint = focus_guard.elevated_hint(app_elevated, game_elevated)
        if hint:
            self._admin_hint = hint
            self._set_diag(hint)
            return False
        if self._admin_hint:                  # the old warning is no longer true
            if self._diag_text == self._admin_hint:
                self._set_diag("Keys can reach the picked game.")
            self._admin_hint = ""
        return True

    def _load_selected(self) -> None:
        name = self._selected_name()
        if name and self._confirm_discard("load another song"):
            self._load_name(name)

    def _load_name(self, name: str) -> None:
        self._taps.clear()
        path = storage.song_path(self._folder, name)
        if not path.exists():
            return
        try:
            song = storage.read_song(path)
        except OSError as exc:
            QMessageBox.critical(self, "Load Selected", f"Could not read the file:\n{exc}")
            return
        self._loaded_filename = path.name
        self._match_target = None                     # a new song is not the old match
        self._loaded_category = song.category
        self.category_combo.setEditText(cat.normalize_category(song.category))
        self.editor.replace_text(song.sheet)
        self._saved_flags[self.editor.toPlainText().strip()] = bool(song.space_is_separator)
        self.song_name.setText(name)
        self._apply_song_settings(song)
        self._mark_saved()
        self.current_song.setText(name)
        self._recalc_stats()
        self._touch_recent(name)
        note = song.tempo_note()
        self._set_diag(song.warnings[0] if song.warnings else
                       f"Loaded {path.name} ({'legacy' if song.legacy else 'new'} format)"
                       + (f" - {note}" if note else ""))

    def _apply_song_settings(self, song: storage.SongData) -> None:
        """Restore tempo (never lose it) and, for new-format files, the saved extras."""
        self._match_target = None                     # a loaded song is not the previous length match
        on = bool(song.space_is_separator)               # a file without the key was made with rests
        self._silent(self.space_check, lambda: self.space_check.setChecked(on))
        self.editor.set_space_is_separator(on)          # each tab keeps its own reading
        bpm, div = song.display_tempo()                   # a step rate is read as a real tempo
        self._silent(self.div_combo, lambda: self.div_combo.setCurrentText(str(div)))
        if song.mode == "bpm" and song.bpm and song.beat_div:
            self._block(self.bpm_spin, bpm)
            self._set_mode("bpm")                    # delay is derived from bpm + division
        else:
            if song.delay_ms:
                self._block(self.delay_spin, song.delay_ms)
            self._set_mode("ms")
        if song.speed is not None:
            self.speed_slider.setValue(int(round(song.speed * 10)))
        else:
            # A V1 file has no speed: play it at 1.0x, not at the speed left on from another song.
            self.speed_slider.setValue(10)
        if song.transpose is not None:
            self.trans_combo.setCurrentIndex(song.transpose + 3)
        if song.humanize is not None:
            self.human_spin.setValue(song.humanize)
        if song.strum is not None:
            self.strum_spin.setValue(song.strum)
        self.apply_song_extras(song)
        source = self._safe_source(song.extras.get(storage.SOURCE_KEY, ""))
        length = self._valid_length(song.extras.get(storage.LENGTH_KEY, ""))
        if hasattr(self, "song_link_edit"):
            self.song_link_edit.setText(source)
        self.length_edit.setText(length)
        note = str(song.extras.get(storage.NOTE_KEY, "") or "").strip()[:storage.MAX_NOTE]
        if hasattr(self, "song_note"):
            self._silent(self.song_note, lambda: self.song_note.setText(note))
        self._tab_source[self._tab_index] = source
        self._tab_length[self._tab_index] = length
        self._tab_note[self._tab_index] = note
        self._tab_saved_note[self._tab_index] = note
        self._clear_timing_undo()

    def _rename_song(self, name: str) -> None:
        new, ok = QInputDialog.getText(self, "Rename song", f"New name for '{name}':", text=name)
        if not ok:
            return
        stem = storage.sanitize_filename(new)
        if not stem or stem == name:
            if not stem:
                QMessageBox.warning(self, "Rename song", "That name cannot be used as a file name.")
            return
        src, dst = storage.song_path(self._folder, name), storage.song_path(self._folder, stem)
        if dst.exists() and dst.resolve() != src.resolve():
            QMessageBox.warning(self, "Rename song", f"A song called '{stem}' already exists.")
            return
        try:
            os.replace(src, dst)                     # the file's bytes are untouched, only its name changes
        except OSError as exc:
            QMessageBox.critical(self, "Rename song", f"Could not rename the file:\n{exc}")
            return
        history.rename_history(self._folder, name, stem)
        self._lib_state.rename(name, stem)
        self._lib_state.save()
        self.queue_panel.rename_name(name, stem)
        practice_page = getattr(self, "practice_page", None)
        if practice_page is not None:
            practice_page.rename_record(name, stem)
        if self._loaded_filename == src.name:
            self._loaded_filename = dst.name
            self._remember_tab_file()
            if self.song_name.text() == name:
                self.song_name.setText(stem)
            self.current_song.setText(stem)
        self._refresh_tree(stem)
        self._set_diag(f"Renamed {src.name} to {dst.name}")

    def _delete_selected(self) -> None:
        self._delete_songs(self.library_panel.selected_names())

    def _delete_songs(self, names: list[str]) -> None:
        if not names:
            return
        if len(names) == 1:
            text = f"Delete '{storage.song_path(self._folder, names[0]).name}' permanently?"
        else:
            text = (f"Delete {len(names)} songs permanently?\n\n" + "\n".join(names[:8])
                    + ("\n..." if len(names) > 8 else ""))
        if QMessageBox.question(self, "Delete File", text) != QMessageBox.StandardButton.Yes:
            return
        failed: list[str] = []
        practice_page = getattr(self, "practice_page", None)
        for name in names:
            path = storage.song_path(self._folder, name)
            try:
                storage.delete_song(path)
            except OSError as exc:
                failed.append(f"{name}: {exc}")
                continue
            if self._loaded_filename == path.name:
                self._loaded_filename = ""
                self._remember_tab_file()
            self._lib_state.remove(name)
            self.queue_panel.remove_name(name)
            if practice_page is not None:
                practice_page.forget_record(name)
        self._lib_state.save()
        self._refresh_tree()
        if failed:
            QMessageBox.critical(self, "Delete File", "Could not delete:\n" + "\n".join(failed))
        else:
            self._set_diag(f"Deleted {len(names)} file(s)" if len(names) > 1 else f"Deleted {names[0]}.txt")

    def _backup(self) -> None:
        try:
            count = storage.backup_library(self._folder)
        except OSError as exc:
            QMessageBox.critical(self, "Archive Library Backup", f"Backup failed:\n{exc}")
            return
        self._set_diag(f"Sync Complete: {count} files archived to {storage.BACKUP_DIR}/")

    # ---- categories

    def _category_choices(self) -> list[str]:
        """Every category in use, plus ``General``, alphabetically."""
        found = {info.category for info in self._library.all()} | {cat.DEFAULT_CATEGORY}
        return sorted(found, key=str.casefold)

    def _refresh_category_choices(self) -> None:
        combo = self.category_combo
        keep = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(self._category_choices())
        combo.setEditText(keep or cat.DEFAULT_CATEGORY)
        combo.blockSignals(False)

    def _current_category(self) -> str:
        """The Category field, tidied and matched to an existing category's spelling."""
        return cat.canonical_category(self.category_combo.currentText(), self._category_choices())

    def _valid_category(self) -> str | None:
        """The Category field if it can be saved; otherwise warn and return ``None``."""
        name = self._current_category()
        problem = cat.category_error(name)
        if problem:
            QMessageBox.warning(self, "Category", problem)
            return None
        return name

    def _set_category_for(self, names: list[str]) -> None:
        """Library: move the selected songs into a category (existing or new)."""
        infos = [i for i in (self._library.get(n) for n in names) if i is not None]
        if not infos:
            return
        choices = self._category_choices()
        used = {i.category for i in infos}
        start = next(iter(used)) if len(used) == 1 else cat.DEFAULT_CATEGORY
        text, ok = ask_category(self, "Set category", f"Category for {len(infos)} song(s):", choices, start)
        if not ok:
            return
        name = cat.canonical_category(text, choices)
        problem = cat.category_error(name)
        if problem:
            QMessageBox.warning(self, "Set category", problem)
            return
        targets = [i.name for i in infos if i.category != name]
        if not targets:
            self._set_diag(f"Already in '{name}'.")
            return
        if self._confirm_category_change(len(targets), name):
            self._apply_category(targets, name)

    def _on_category_action(self, kind: str, category: str) -> None:
        if kind == "rename":
            self._rename_category(category)

    def _rename_category(self, old: str) -> None:
        """Library: rename a category for every song in it (or merge it into another category)."""
        songs = [i.name for i in self._library.all() if i.category.casefold() == old.casefold()]
        if not songs:
            return
        text, ok = QInputDialog.getText(self, "Rename category",
                                        f"New name for '{old}'  ({len(songs)} song(s)):", text=old)
        if not ok:
            return
        others = [c for c in self._category_choices() if c.casefold() != old.casefold()]
        name = cat.canonical_category(text, others)
        problem = cat.category_error(name)
        if problem:
            QMessageBox.warning(self, "Rename category", problem)
            return
        if name == old:
            return
        merging = any(c.casefold() == name.casefold() for c in others)
        if self._confirm_category_change(len(songs), name, merging):
            self._apply_category(songs, name)

    def _confirm_category_change(self, count: int, name: str, merging: bool = False) -> bool:
        extra = f"\n\nThe category '{name}' already exists; these songs will join it." if merging else ""
        return QMessageBox.question(
            self, "Change category",
            f"Move {count} song file(s) to the category '{name}'?{extra}\n\n"
            "Only the category line of each file changes. The previous version of each file is kept "
            "in its version history.") == QMessageBox.StandardButton.Yes

    def _apply_category(self, names: list[str], category: str) -> int:
        """Rewrite just the category line of each song (old file saved to history first)."""
        done, failed = 0, []
        for name in names:
            path = storage.song_path(self._folder, name)
            try:
                before = path.read_bytes()
                if cat.edit_category_bytes(before, category) == before:
                    continue
                self._snapshot_history(path)
                if cat.edit_category(path, category):
                    done += 1
            except (OSError, ValueError) as exc:
                failed.append(f"{name}: {exc}")
        loaded = self._loaded_filename[:-4] if self._loaded_filename else ""
        if loaded in names and not any(f.startswith(loaded + ":") for f in failed):
            self._loaded_category = category
            self._remember_tab_file()
            self.category_combo.setEditText(category)
        self._refresh_tree(names)
        if failed:
            QMessageBox.warning(self, "Change category", "Could not change:\n" + "\n".join(failed[:8]))
        self._set_diag(f"Moved {done} song(s) to '{category}'" if done else "No category was changed")
        return done

    # ---- queue and setlists

    def _queue_add(self) -> None:
        names = self.library_panel.selected_names()
        if names:
            self.queue_panel.add(names)
            self._set_diag("Setlist Linked")

    def _queue_clear(self) -> None:
        self.queue_panel.clear()
        self._set_diag("Idle")

    def _refresh_setlists(self, select: str = "") -> None:
        self.queue_panel.set_setlists(lib.list_setlists(self._folder), select)

    def _setlist_save(self) -> None:
        names = self._queue
        if not names:
            self._set_diag("The queue is empty - nothing to save.")
            return
        name, ok = QInputDialog.getText(self, "Save setlist", "Setlist name:")
        clean = storage.sanitize_filename(name) if ok else ""
        if not ok:
            return
        if not clean:
            QMessageBox.warning(self, "Save setlist", "That name cannot be used as a file name.")
            return
        if clean in lib.list_setlists(self._folder):
            if QMessageBox.question(self, "Save setlist", f"A setlist called '{clean}' exists. Replace it?") \
                    != QMessageBox.StandardButton.Yes:
                return
        try:
            lib.save_setlist(self._folder, clean, names)
        except OSError as exc:
            QMessageBox.critical(self, "Save setlist", f"Could not save the setlist:\n{exc}")
            return
        self._refresh_setlists(clean)
        self._set_diag(f"Saved setlist '{clean}' ({len(names)} songs)")

    def _setlist_load(self, name: str) -> None:
        try:
            songs = lib.load_setlist(self._folder, name)
        except ValueError as exc:
            QMessageBox.warning(self, "Load setlist", str(exc))
            return
        have = set(self._library.names())
        present = [s for s in songs if s in have]
        self.queue_panel.set_names(present)
        missing = len(songs) - len(present)
        self._set_diag(f"Loaded setlist '{name}' ({len(present)} songs"
                       + (f", {missing} missing song(s) skipped)" if missing else ")"))

    def _setlist_delete(self, name: str) -> None:
        if QMessageBox.question(self, "Delete setlist", f"Delete the setlist '{name}'?") \
                != QMessageBox.StandardButton.Yes:
            return
        lib.delete_setlist(self._folder, name)
        self._refresh_setlists()

    # ---- version history

    def _show_history(self, name: str | None) -> None:
        if name is None:
            name = self._loaded_filename[:-4] if self._loaded_filename else ""
            if not name:
                self._set_diag("Load or save a song first to see its history.")
                return
        dlg = HistoryDialog(self._folder, name, self)
        dlg.restored.connect(lambda song, n=name: self._restore_version(song, n))
        dlg.exec()

    def _restore_version(self, song: storage.SongData, name: str) -> None:
        """Put an old version into the editor; nothing is written until Update current."""
        if not self._confirm_discard("restore an earlier version"):
            return
        self._loaded_filename = storage.song_path(self._folder, name).name
        self._loaded_category = song.category
        self.category_combo.setEditText(cat.normalize_category(song.category))
        self.editor.replace_text(song.sheet)
        self._saved_flags[self.editor.toPlainText().strip()] = bool(song.space_is_separator)
        self.song_name.setText(name)
        self.current_song.setText(name)
        self._apply_song_settings(song)
        self._mark_saved()
        self._recalc_stats()
        self._set_diag(f"Restored an earlier version of '{name}' into the editor. "
                       "Press Update current to keep it.")

    # ------------------------------------------------------------- editor tools

    def _wire_editor_tools(self) -> None:
        self.quantize_btn.clicked.connect(self._quantize)
        self.format_btn.clicked.connect(self._format_steps)
        self.find_btn.clicked.connect(self._open_find)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._open_find)
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self.tap_target_bpm)
        bar = self.find_bar
        bar.changed.connect(self._on_find_changed)
        bar.findNext.connect(lambda: self._find_step(True))
        bar.findPrev.connect(lambda: self._find_step(False))
        bar.replaceOne.connect(self._replace_one)
        bar.replaceAll.connect(self._replace_all)
        bar.closed.connect(lambda: self.editor.setFocus())
        for btn, semis in self.transpose_btns:
            btn.clicked.connect(lambda _c=False, n=semis: self._transpose(n))
        self.play_cursor_btn.clicked.connect(lambda: self._play_from("cursor"))
        self.play_sel_btn.clicked.connect(lambda: self._play_from("selection"))
        self.loop_sel_btn.clicked.connect(lambda: self._play_from("loop"))
        self._silent(self.dash_check, lambda: self.dash_check.setChecked(self._prefs.notation_dash))
        self.dash_check.toggled.connect(self._on_dash_toggled)
        self._silent(self.space_check, lambda: self.space_check.setChecked(self._prefs.notation_spaces))
        self.space_check.toggled.connect(self._on_space_toggled)
        for ed in self.editors:
            ed.textChanged.connect(self._on_editor_text)
            ed.document().contentsChange.connect(
                lambda pos, removed, added, widget=ed:
                    self._on_editor_contents(widget, pos, removed, added))
            ed.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            ed.customContextMenuRequested.connect(
                lambda pos, widget=ed: self._editor_menu(widget, pos))

    def _editor_menu(self, ed, pos) -> None:
        """Right-click menu: the normal edit actions plus Save / Export / Copy."""
        menu = ed.createStandardContextMenu(pos)
        menu.addSeparator()
        menu.addAction("New song", self._new_song)
        menu.addAction("Open\u2026", self._open_dialog)
        menu.addAction("Import\u2026", self._import_menu)
        menu.addSeparator()
        menu.addAction("Add tempo change at cursor", self.add_tempo_mark)
        menu.addSeparator()
        menu.addAction("Save", self._save)
        menu.addAction("Save a copy\u2026", self._save_copy)
        menu.addAction("Export\u2026", self._export_menu)
        menu.addAction("Copy sheet text", lambda: self._copy("sheet"))
        menu.addAction("Copy V1 text", lambda: self._copy("v1"))
        menu.exec(ed.mapToGlobal(pos))
        menu.deleteLater()

    def _on_dash_toggled(self, on: bool) -> None:
        self._prefs.notation_dash = on
        for ed in self.editors:
            ed.set_dash_is_rest(on)

    def _on_space_toggled(self, on: bool) -> None:
        self._prefs.notation_spaces = on                  # remembered across restarts
        for ed in self.editors:
            ed.set_space_is_separator(on)

    def _quantize(self) -> None:
        ed = self.editor
        old = ed.toPlainText()
        ed.replace_text(quantize_sheet(old))
        self._remap_marks(old)
        self._recalc_stats()

    def _format_steps(self) -> None:
        n, ok = QInputDialog.getInt(self, "Format sheet", "Steps per line:", self._prefs.format_steps, 1, 64)
        if not ok:
            return
        self._prefs.format_steps = n
        old = self.editor.toPlainText()
        self.editor.format_steps(n)
        self._remap_marks(old)
        self._recalc_stats()
        self._set_diag(f"Reflowed to {n} steps per line (only line breaks changed, timing is identical)")

    def _transpose(self, semitones: int) -> None:
        ed = self.editor
        a, b = ed.selection_range()
        scope = "selection" if a != b else "whole sheet"
        old = ed.toPlainText()
        changed, wrapped = ed.transpose(semitones)
        self._remap_marks(old)
        if not changed:
            self._set_diag("Nothing to transpose.")
            return
        msg = f"Transposed the {scope} by {semitones:+d} semitone(s)"
        if wrapped:
            msg += f" - {wrapped} note(s) left the 61-key range and moved by an octave"
        self._set_diag(msg)
        self._recalc_stats()

    # ---- find / replace

    def _open_find(self) -> None:
        self.show_page(0)
        self.find_bar.open_bar(self.editor.selected_text())

    def _on_find_changed(self, term: str, case: bool) -> None:
        count = 0
        for ed in self.editors:
            n = ed.set_find_term(term if ed is self.editor else "", case)
            if ed is self.editor:
                count = n
        self.find_bar.set_count(count)

    def _refresh_find(self) -> None:
        bar = self.find_bar
        term = bar.find_edit.text() if not bar.isHidden() else ""
        self._on_find_changed(term, bar.case_btn.isChecked())

    def _on_editor_text(self) -> None:
        if not self.find_bar.isHidden():
            self._refresh_find()

    def _find_step(self, forward: bool) -> None:
        if not self.editor.find_step(forward):
            self.find_bar.set_count(0)

    def _replace_one(self, replacement: str) -> None:
        old = self.editor.toPlainText()
        self.editor.replace_current(replacement)
        self._remap_marks(old)
        self._refresh_find()

    def _replace_all(self, replacement: str) -> None:
        old = self.editor.toPlainText()
        n = self.editor.replace_all_matches(replacement)
        if n:
            self._remap_marks(old)
        self._refresh_find()
        self._set_diag(f"Replaced {n} occurrence(s)" if n else "Nothing to replace")

    # ---- play from the editor (cursor / selection / A-B loop)

    def _play_from(self, mode: str) -> None:
        """Play from the cursor, play the selection, or loop the selection until Stop."""
        if self._engine.state != STOPPED or self.count_in_pending():
            return
        if self._waiting_for_keys():
            return
        if is_placeholder(self.editor.toPlainText()):
            self._set_diag("Canceled Run. Active Sheet Block Empty.")
            return
        a, b = self.editor.selection_range()
        if mode != "cursor" and a == b:
            self._set_diag("Select the part of the sheet you want to play first.")
            return
        if self.start_count_in(lambda: self._play_from_now(mode)):
            return
        self._play_from_now(mode)

    def _play_from_now(self, mode: str) -> None:
        """Start the chosen part (the wrapper ran the count-in)."""
        ed = self.editor
        text = ed.toPlainText()
        if is_placeholder(text):
            self._set_diag("Canceled Run. Active Sheet Block Empty.")
            return
        a, b = ed.selection_range()
        if mode == "cursor":
            start, part, suffix, repeat = ed.textCursor().position(), text[ed.textCursor().position():], \
                " (from cursor)", False
        else:
            if a == b:
                self._set_diag("Select the part of the sheet you want to play first.")
                return
            start, part, repeat = a, text[a:b], mode == "loop"
            suffix = " (loop)" if repeat else " (selection)"
        st = self._preview_settings(self.slice_settings(start, start + len(part)))  # marks stay relative
        plan = build_plan(parse_sheet(part, st.dash_is_rest, st.space_is_separator), st)
        if not part.strip() or not plan.steps:
            self._set_diag("Nothing to play in that part of the sheet.")
            return
        if not self.preview_ready():
            return
        title = (self.song_name.text().strip() or "Untitled") + suffix
        keys = "".join(step.keys for step in plan.steps)

        def begin() -> None:
            self._play_editor, self._play_offset = ed, start
            self._play_mode = mode
            self._engine.start([Job(title, part, st, from_editor=True)], repeat)

        self._start_preview_run(keys, begin)

    # ------------------------------------------------------------- navigation

    def _on_page(self, index: int) -> None:
        practice = getattr(self, "practice_page", None)
        if practice is not None and index != 1:
            practice.stop()                     # a lesson belongs to its page, not to a hidden tab
        self.stack.setCurrentIndex(index)
        self.page_title.setText(PAGES[index][0])
        self.page_hint.setText(PAGE_HINTS[index])

    def show_page(self, index: int) -> None:
        """Switch the sidebar and the page stack to page ``index``."""
        self.sidebar.set_current(index)

    # ------------------------------------------------------------- palette (Ctrl+K)

    def _palette_specs(self) -> list[tuple[str, str, str, Callable[[], None]]]:
        """The one table of palette ids, labels, hints and callbacks."""
        preview = "Turn Preview off" if self.preview_check.isChecked() else "Turn Preview on"
        return [
            ("play", "Play the sheet", "Start the active sheet (F4)", self.play),
            ("stop", "Stop", "Stop playback and release every key (F5)", self.stop),
            ("pause", "Pause / resume", "Pause or continue the run (F3)", self.toggle_pause),
            ("preview", preview, "Preview through the speakers; no key is sent",
             self.toggle_preview),
            ("hud", "Show / hide the HUD", "The always-on-top overlay (F7)", self.toggle_hud),
            ("theme", "Next theme", f"Switch to the next of {len(self._registry)} themes",
             self.cycle_theme),
            ("fullscreen", "Full screen", "Use the whole screen (F11)", self.toggle_fullscreen),
            ("new", "New song", "Clear the editor and start again", self._new_song),
            ("save", "Save the song", "Save the loaded song, or name it first", self._save),
            ("open", "Open a song", "Open a .txt, project, pack or MIDI file", self._open_dialog),
            ("import_midi", "Import MIDI", "Turn a .mid file into a sheet", self._import_midi),
            ("practice", "Practice the active sheet", "Nothing is sent to the game",
             self.practice_current_sheet),
            ("folder", "Open songs folder", str(self._folder), self.open_data_folder),
            ("backup", "Back up the library", "Copy every song into Backup_Archive",
             self._backup),
            ("random", "Load a random song", "Load a random song from the Library",
             self.play_random_song),
            ("mini", "Mini player", "Switch to the small always-on-top window",
             lambda: self.set_layout_mode("mini")),
        ]

    def _palette_actions(self) -> list[tuple[str, str, str]]:
        """The commands (id, label, hint) the Ctrl+K palette offers."""
        return [(key, label, hint) for key, label, hint, _run in self._palette_specs()]

    def open_command_palette(self) -> None:
        """Ctrl+K: search pages, actions and every Library song."""
        commands = command_palette.build_commands(
            self._library.names(), self._palette_actions(), [name for name, _icon in PAGES])
        if self._palette is not None:
            self._palette.close()
        palette = command_palette.CommandPalette(commands, self)
        palette.chosen.connect(self._run_palette_command)
        palette.finished.connect(self._palette_closed)
        self._palette = palette
        palette.show()
        palette.raise_()
        palette.activateWindow()

    def _palette_closed(self, _result: int = 0) -> None:
        palette = self._palette
        self._palette = None
        if palette is not None:
            palette.deleteLater()

    def _run_palette_command(self, command) -> None:
        """Run the row picked in the palette."""
        if command.kind == "song":
            if self._confirm_discard("load another song"):
                self._load_name(command.value)
            return
        if command.kind == "page":
            try:
                self.show_page(int(command.value))
            except (TypeError, ValueError):
                pass
            return
        for key, _label, _hint, run in self._palette_specs():
            if key == command.value:
                run()
                return

    def play_random_song(self) -> None:
        """Palette: load one Library song at random (an easy surprise set)."""
        names = self._library.names()
        if not names:
            self._set_diag("The Library is empty. Add songs on the Library page first.")
            return
        name = random.choice(names)
        if self._confirm_discard("load another song"):
            self._set_diag(f"Random pick: {name}")
            self._load_name(name)

    def practice_library_names(self) -> list[str]:
        """Every song in the Library, sorted for the Practice picker."""
        return sorted((name for name in self._library.names() if name), key=str.casefold)

    def practice_song(self, name: str) -> None:
        """Load one Library song into Practice without touching the Play editor."""
        path = storage.song_path(self._folder, name)
        try:
            song = storage.read_song(path)
        except OSError as exc:
            self._set_diag(f"Could not read '{name}': {exc}")
            return
        if not song.sheet.strip():
            self._set_diag(f"'{name}' has no notes to practice.")
            return
        self.stop()                              # no run (and no count-in) may send a key now
        self.practice_page.load_sheet(song.sheet, title=name)
        self.show_page(1)
        self.practice_page.focus_start()
        self._touch_recent(name)
        self._set_diag(f"Practice: {name}. Nothing is sent to the game.")

    def practice_current_sheet(self) -> None:
        """Send the active Play sheet to the Practice page and show it."""
        text = self.editor.toPlainText()
        if is_placeholder(text) or text.strip() == DEFAULT_TABS[0].strip():
            self._set_diag("Paste a sheet or load a song before Practice.")
            return
        self.stop()                              # no run (and no count-in) may send a key now
        self.practice_page.load_sheet(text)
        self.show_page([name for name, _icon in PAGES].index("Practice"))
        self.practice_page.focus_start()
        self._set_diag("Practice: every key waits for you, and no key is sent to the game.")

    # ------------------------------------------------------------- theme

    @property
    def theme(self) -> Theme:
        return self._registry.themes[self._theme_index % len(self._registry)]

    def cycle_theme(self) -> None:
        """F9: next theme (built-in themes first, then your custom ones)."""
        self._theme_index = self._registry.next_index(self._theme_index)
        self._apply_theme()

    def _on_theme_clicked(self, name: str) -> None:
        self._theme_index = self._registry.index_of(name)
        self._apply_theme()

    def _on_corner(self, value: int) -> None:
        self._radius = value
        self.corner_value.setText(str(value))
        self._prefs.radius = value
        self._apply_theme(animate=False)

    def _apply_theme(self, animate: bool = True, override: Theme | None = None) -> None:
        """Apply the current theme (or a live-preview ``override``) to the app and the HUD."""
        th = override or self.theme

        def apply() -> None:
            manager.configure(th, radius=self._radius)
            pal = manager.palette
            self._apply_window_icon(pal)
            for ed in self.editors:
                ed.set_colors(pal.accent, pal.on_accent)
            self._hud.set_theme(th, self._radius)
            if self.isVisible():
                self._apply_title_bar()

        if animate and self.isVisible():
            crossfade(self.centralWidget(), apply)
        else:
            apply()
        if override is None:
            self._prefs.theme = th.name
            self.theme_grid.set_current(th.name)
            self.theme_chip.set_theme(th)
            skin = th.hud
            if getattr(self, "hud_skin_note", None) is not None:
                self.hud_skin_note.setText(
                    f"HUD skin: {skin.note_style} notes, "
                    f"{int(round(max(0.4, min(1.0, skin.panel_alpha)) * 100))}% panel - it follows the theme.")
            custom = self._registry.is_custom(th.name)
            self.theme_delete_btn.setEnabled(custom)
            self.theme_hint.setText(f"{th.name}" + (" (custom theme)" if custom else "")
                                    + f" \u00b7 {len(self._registry)} themes \u00b7 F9 cycles.")

    def _apply_v14_look(self) -> None:
        """Give a stock V1.3.6 profile the V1.4 signature skin once, so the update is seen."""
        if self._prefs.v14_look:
            return
        self._prefs.v14_look = True
        if (self.theme.name.casefold() != V14_STOCK_THEME.casefold()
                or self._registry.is_custom(self.theme.name)):
            return                                   # they already chose a skin: leave it
        self._theme_index = self._registry.index_of(V14_SIGNATURE_THEME)
        self._apply_theme(animate=False)
        self._set_diag(f"V1.4 look: Cobalt. F9 cycles all {len(self._registry)} themes.")

    def _refresh_theme_grid(self) -> None:
        self.theme_grid.set_themes(list(self._registry.themes), self.theme.name)

    # ---- theme editor, import / export

    def _open_editor(self, theme: Theme) -> None:
        if self._editor_dialog is not None:
            self._editor_dialog.close()
        original = self._theme_index
        dlg = ThemeEditor(theme, self, self._folder)
        dlg.previewed.connect(lambda t: self._apply_theme(animate=False, override=t))
        dlg.saved.connect(self._save_custom_theme)
        dlg.cancelled.connect(lambda: self._revert_theme(original))
        dlg.finished.connect(lambda _r: setattr(self, "_editor_dialog", None))
        self._editor_dialog = dlg
        dlg.show()

    def _revert_theme(self, index: int) -> None:
        self._theme_index = index
        self._apply_theme(animate=False)

    def _new_theme(self) -> None:
        base = replace(self.theme, name=self._registry.unique_name(self.theme.name + " copy"), builtin=False)
        self._open_editor(base)

    def _edit_theme(self) -> None:
        th = self.theme
        if self._registry.is_custom(th.name):
            self._open_editor(th)
        else:                                          # built-in skins stay exactly as shipped
            self._open_editor(replace(th, name=self._registry.unique_name(th.name + " custom"), builtin=False))

    def _save_custom_theme(self, theme: Theme) -> None:
        stored = self._registry.add_custom(theme)
        try:
            save_custom_theme(self._folder, stored)
        except OSError as exc:
            QMessageBox.critical(self, "Save theme", f"Could not save the theme file:\n{exc}")
        self._theme_index = self._registry.index_of(stored.name)
        self._refresh_theme_grid()
        self._apply_theme(animate=False)
        self._set_diag(f"Saved theme '{stored.name}' to {self._folder.name}/Custom_Themes")

    def _import_theme(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import theme", str(self._folder), "Theme files (*.json)")
        if not path:
            return
        try:
            theme = import_json(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import theme", str(exc))
            return
        self._save_custom_theme(replace(theme, name=self._registry.unique_name(theme.name)))

    def _export_theme(self) -> None:
        th = self.theme
        path, _ = QFileDialog.getSaveFileName(self, "Export theme", str(self._folder / f"{th.name}.json"),
                                              "Theme files (*.json)")
        if not path:
            return
        try:
            Path(path).write_text(export_json(th), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Export theme", f"Could not write the file:\n{exc}")
            return
        self._set_diag(f"Exported theme '{th.name}'")

    def _delete_theme(self) -> None:
        th = self.theme
        if not self._registry.is_custom(th.name):
            return
        if QMessageBox.question(self, "Delete theme", f"Delete the custom theme '{th.name}'?") \
                != QMessageBox.StandardButton.Yes:
            return
        self._registry.remove_custom(th.name)
        delete_custom_theme(self._folder, th.name)
        self._theme_index = 0
        self._refresh_theme_grid()
        self._apply_theme(animate=False)

    # ------------------------------------------------------------- scale

    def _effective_scale(self) -> float:
        if self._scale_pref == "auto":
            screen = QApplication.primaryScreen()
            return auto_scale(screen.size().height()) if screen is not None else 1.0
        return float(self._scale_pref)

    def _on_scale_choice(self, index: int) -> None:
        self._scale_pref = pages.scale_choice_value(index)
        self._prefs.scale = self._scale_pref
        self.apply_scale(self._effective_scale())

    def apply_scale(self, scale: float) -> None:
        """Change the UI scale live (fonts, spacing, icons and window minimum)."""
        old = manager.metrics.scale
        manager.configure(scale=scale)
        if self._layout_mode != "mini" and abs(scale - old) > 1e-6:
            ratio = scale / old
            # While maximized this only refreshes the minimum size; the resize itself
            # is skipped so a scale change never un-maximizes the window.
            self._apply_window_size(size=(round(self.width() * ratio), round(self.height() * ratio)))
        self.stack.currentWidget().updateGeometry()

    def _on_motion_toggled(self, on: bool) -> None:
        manager.configure(animations=on, apply=False)
        self.motion_check.snap()          # the knob moved with the old flag; land it at once
        self._prefs.animations = on
        if not on:                        # stop any whole-page fade that is still running
            self.stack.finish_transition()
            finish_crossfade(self.centralWidget())

    # ------------------------------------------------------------- layout modes

    def _screen_avail(self) -> tuple[int, int]:
        screen = self.screen() or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        return geo.width(), geo.height()

    def _apply_window_size(self, size: tuple[int, int] | None = None, restore_pos: bool = False) -> None:
        if self.isFullScreen():
            return                                   # full screen owns the state until it is left
        mode = self._layout_mode
        avail = self._screen_avail()
        scale = manager.metrics.scale
        self.setMinimumSize(*fit_size(mode, scale, avail, (0, 0)))
        saved = size or self._prefs.window_size(mode)
        if not self.isMaximized():
            self.resize(*fit_size(mode, scale, avail, saved))   # a maximized window resizes itself
        pos = self._prefs.window_pos() if restore_pos else None
        if pos is not None:
            point = QPoint(*pos)
            if any(s.availableGeometry().contains(point + QPoint(60, 30)) for s in QApplication.screens()):
                self.move(point)

    def set_layout_mode(self, mode: str) -> None:
        """Switch between Full Studio, Compact and the Mini Player."""
        self._apply_layout_mode(valid_mode(mode))

    def _apply_layout_mode(self, mode: str, initial: bool = False) -> None:
        if not initial and mode == self._layout_mode:
            return
        if not initial and self._layout_mode != "mini" and self.isVisible():
            self._save_window_geometry()
        self._layout_mode = mode
        self._prefs.layout_mode = mode
        self.layout_seg.set_current_silent(MODE_KEYS.index(mode))
        spec = MODES[mode]
        if mode == "mini":
            if not initial:
                self.hide()
                self.mini.place(self._prefs.mini_pos())
                self.mini.show()
            return
        self._last_main = mode
        self._prefs.last_main_mode = mode
        if not initial:
            self.mini.hide()
        manager.configure(density=spec.density)
        self._apply_library_side()
        self.sidebar.set_expanded(spec.sidebar_expanded, animate=not initial)
        self.chip_box.setVisible(spec.show_chips)
        self.tune_btn.setVisible(not spec.drawer_pinned)
        self._silent(self.tune_btn, lambda: self.tune_btn.setChecked(False))
        self.drawer.set_open(spec.drawer_pinned, animate=not initial)
        if not initial and (self.isMaximized() or self.isMinimized() or self.isFullScreen()):
            # A mode change owns the window state: a hidden frame must go back to
            # normal before it is resized, or leaving the Mini Player painted only
            # a corner of a maximized window. A UI-scale change must not do this.
            self.setWindowState(Qt.WindowState.WindowNoState)
        self._apply_window_size(restore_pos=initial)
        if not initial:
            if self._prefs.window_maximized(mode):
                self.showMaximized()
            else:
                self.show()
            self.raise_()
            self._relayout_after_show()

    def _relayout_after_show(self) -> None:
        """Lay the shell out again after a hidden resize (Mini Player -> window)."""
        self._relayout_shell()
        # The window manager may resize us once more after show. The receiver makes
        # Qt drop the call if the window is closed before it runs.
        QTimer.singleShot(0, self, self._relayout_shell)

    def _relayout_shell(self) -> None:
        if not self.isVisible():
            return
        central = self.centralWidget()
        lay = central.layout()
        if lay is not None:
            lay.activate()
        central.updateGeometry()
        self.stack.updateGeometry()
        self.update()

    def _open_theme_page(self) -> None:
        """Header theme chip -> the Appearance page with its Theme card open."""
        self.sidebar.set_current([name for name, _icon in PAGES].index("Appearance"))
        card = getattr(self, "theme_card", None)
        if card is not None:
            card.set_collapsed(False)
        self._set_diag(f"Theme: {self.theme.name}. Click a skin to try it; F9 cycles through all "
                       f"{len(self._registry)}.")

    def show_initial(self) -> None:
        """Show what the remembered layout mode asks for (main window, or just the Mini Player)."""
        if self._layout_mode == "mini":
            self.mini.place(self._prefs.mini_pos())
            self.mini.show()
        elif self._prefs.window_maximized(self._layout_mode):
            self.showMaximized()
            self._relayout_after_show()
        else:
            self.show()

    def leave_mini(self) -> None:
        """Mini Player -> back to the last windowed mode."""
        self.set_layout_mode(self._prefs.last_main_mode)

    def mini_snapshot(self) -> tuple[str, str, float, float, float]:
        """(state, title, progress 0..1, elapsed s, remaining s) for the Mini Player."""
        state = self._engine.state
        if state == STOPPED or self._clock.step is None:
            title = self.current_song.text() if self.current_song.text() != "No File Loaded" \
                else (self.song_name.text().strip() or "No song loaded")
            return STOPPED, title, 0.0, 0.0, 0.0
        title = self._play_info.title if self._play_info else self.current_song.text()
        return (state, title, round(self._clock.progress(), 3), round(self._clock.elapsed(), 1),
                round(self._clock.remaining(), 1))

    def _apply_library_side(self) -> None:
        """Queue column of the Library page: slimmer in Compact so the song table keeps its room."""
        side = getattr(self, "library_side", None)
        if side is not None:
            side.setFixedWidth(manager.metrics.px(260 if self._layout_mode == "compact" else 340))

    def _on_drawer(self, is_open: bool) -> None:
        self._silent(self.tune_btn, lambda: self.tune_btn.setChecked(is_open))
        tight = is_open and not MODES[self._layout_mode].drawer_pinned
        for btn, hint in ((self.play_btn, "F4"), (self.pause_btn, "F3"), (self.stop_btn, "F5")):
            btn.set_hint("" if tight else hint)      # key caps would not fit next to the open panel
        if tight and self.isVisible() and not self.isFullScreen():
            need = round(MODES["compact"].min_size[0] * 1.3 * manager.metrics.scale)
            if self.width() < need:                  # make room instead of squeezing the sheet
                self.resize(min(need, self._screen_avail()[0]), self.height())

    def _save_window_geometry(self) -> None:
        if (self.isFullScreen() or self._layout_mode == "mini"
                or not self.isVisible()):
            return
        self._prefs.set_window_maximized(self._layout_mode, self.isMaximized())
        geo = self.normalGeometry() if self.isMaximized() else self.geometry()
        self._prefs.set_window_size(self._layout_mode, geo.width(), geo.height())
        self._prefs.set_window_pos(geo.x(), geo.y())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.isVisible():
            self._size_timer.start()

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        if self.isVisible():
            self._size_timer.start()

    # ------------------------------------------------------------- HUD + window toggles

    def toggle_fullscreen(self) -> None:
        """F11: use the whole screen, or return to the window (Esc also leaves)."""
        if self.isFullScreen():
            self.leave_fullscreen()
            return
        if not self.isVisible() or self._layout_mode == "mini":
            return
        self._fullscreen_was_max = self.isMaximized()
        self._size_timer.stop()
        self.showFullScreen()

    def leave_fullscreen(self) -> None:
        """Leave full screen and restore the window, or its maximized state."""
        if not self.isFullScreen():
            return
        if self._fullscreen_was_max:
            self.showMaximized()
        else:
            self.showNormal()
        self._apply_window_size()          # a scale change made in full screen applies now
        self._relayout_after_show()

    def _apply_window_icon(self, pal=None) -> None:
        """Draw the app mark in the active theme for the title bar and taskbar."""
        pal = pal or manager.palette
        icon = brand_icon(pal.accent, pal.accent2, pal.on_accent)
        self.setWindowIcon(icon)
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(icon)

    def _apply_title_bar(self) -> None:
        """Paint the native Windows caption in the theme colours (Win11)."""
        if not win_chrome.supported():
            return
        pal = manager.palette
        win_chrome.apply(int(self.winId()), dark=not pal.light, caption=pal.bg,
                         text=pal.text, border=pal.border)

    def _sync_appearance_controls(self) -> None:
        self.scale_combo.blockSignals(True)
        self.scale_combo.setCurrentIndex(pages.scale_choice_index(self._scale_pref))
        self.scale_combo.blockSignals(False)
        self._silent(self.motion_check, lambda: self.motion_check.setChecked(manager.animations))
        self._silent(self.corner_slider, lambda: self.corner_slider.setValue(self._radius))
        self.corner_value.setText(str(self._radius))
        self._sync_hud_controls()

    def _sync_hud_controls(self) -> None:
        self.hud_variant_seg.set_current_silent(VARIANTS.index(self._hud.variant))
        preset = self._hud.size_preset()
        if preset in SIZE_PRESETS:
            self.hud_size_seg.set_current_silent(SIZE_PRESETS.index(preset))
            self.hud_size_note.setText("")
        else:
            self.hud_size_note.setText(f"Custom size: {self._hud.width()} x {self._hud.height()} px")
        self.hud_size_note.setVisible(bool(self.hud_size_note.text()))

    def _on_hud_geometry(self) -> None:
        self._hud.save_geometry(self._settings)
        self._sync_hud_controls()

    def _on_hud_variant(self, index: int) -> None:
        variant = valid_variant(VARIANTS[index])
        kw, kh = self._hud._size_keys(variant)
        size = None
        if self._settings.contains(kw) and self._settings.contains(kh):
            try:
                size = (int(self._settings.value(kw)), int(self._settings.value(kh)))
            except (TypeError, ValueError):
                size = None
        self._hud.set_variant(variant, size)
        self._hud.save_geometry(self._settings)
        self._sync_hud_controls()

    def _on_hud_size(self, index: int) -> None:
        self._hud.set_size_preset(SIZE_PRESETS[index])
        self._hud.save_geometry(self._settings)
        self._sync_hud_controls()

    def _toggle_top(self, on: bool) -> None:
        """Keep window on top: change the z-order in place (no recreate, no white flash)."""
        self._topmost = bool(on)
        set_window_topmost(self, self._topmost)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's own name
        super().showEvent(event)
        if self._topmost:
            set_window_topmost(self, True)
        self._apply_title_bar()

    def _local_action(self, event) -> str:
        """The action a window-local F-key means (the global hotkey may be unavailable)."""
        key = event.key()
        if not (Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24):
            return ""
        vk = hotkey_ui.VK_F1 + (key - Qt.Key.Key_F1)
        mods = 0
        mask = event.modifiers()
        if mask & Qt.KeyboardModifier.ControlModifier:
            mods |= hotkey_ui.MOD_CONTROL
        if mask & Qt.KeyboardModifier.AltModifier:
            mods |= hotkey_ui.MOD_ALT
        if mask & Qt.KeyboardModifier.ShiftModifier:
            mods |= hotkey_ui.MOD_SHIFT
        for action, text in getattr(self, "_hotkey_bindings", {}).items():
            if hotkey_ui.parse_binding(text) == (mods, vk):
                return action
        return ""

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's own name
        if event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.leave_fullscreen()
            event.accept()
            return
        # A global hotkey swallows its key before this window sees it.  When
        # another program owns F2 (or hotkeys are suspended), the same key still
        # works while this window has the focus, and the palette can always run.
        action = "" if event.isAutoRepeat() else self._local_action(event)
        if action:
            self.on_hotkey(action)
            event.accept()
            return
        super().keyPressEvent(event)

    def _toggle_hud(self, on: bool) -> None:
        self._hud.setVisible(on)
        self._silent(self.hud_btn, lambda: self.hud_btn.setChecked(on))
        self._silent(self.hud_nav, lambda: self.hud_nav.setChecked(on))

    def _toggle_hud_edit(self, on: bool) -> None:
        self._hud.set_edit_mode(on)

    # ------------------------------------------------------------- shutdown

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._confirm_discard("close"):
            event.ignore()
            return
        self.cancel_pending_start()
        self._engine.stop()
        safety.release_all("window close")
        self._engine.join(1.0)
        self._save_window_geometry()
        if self._editor_dialog is not None:
            self._editor_dialog.close()
        self.mini.hide()
        self._hud.save_geometry(self._settings)
        if hasattr(self, "practice_page"):
            self.practice_page.shutdown()
        self._lib_state.save()
        self._hud.close()
        self._settings.sync()
        storage.clear_recovery(self._folder)         # clean exit: nothing to recover
        super().closeEvent(event)
        QApplication.quit()
