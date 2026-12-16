"""The pages of the main window (Practice lives in ``practice_ui.py``).

Each ``build_*`` function receives the :class:`ui.MainWindow` and, like V1's
``_build_left`` / ``_build_right``, stores every control on it under its V1
attribute name (``win.delay_spin``, ``win.human_check`` ...) so the window's
logic reads the same widgets as before. Layout is cards with collapsible
sections; nothing here sets a colour or a raw pixel size - spacing comes from
``style.manager`` and colours from the theme.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractItemView, QBoxLayout, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QScrollArea, QTreeWidget, QVBoxLayout,
                               QWidget)

import paths
import version
from containers import Card, Drawer, FlowLayout, Ruler, TabHost, ThemeGrid
from editor_tools import FindBar, SheetEditor, SyntaxLegend
from library_ui import LibraryPanel, QueuePanel
from hud_layout import SIZE_PRESETS, VARIANT_LABELS, VARIANTS
from layout_modes import MODES
from style import manager
from tokens import SCALE_STEPS
from ui_helpers import hbox as _hbox, label as _label
from widgets import (AccentSlider, Button, Chip, Combo, DSpin, SettingRow, Segmented, Spin, Stat,
                     Toggle, field)
import phase3_ui

if TYPE_CHECKING:
    from ui import MainWindow

TRANSPOSE_LABELS = ("-3", "-2", "-1", "0", "+1", "+2", "+3")

SCALE_CHOICES = ("Auto",) + tuple(f"{round(s * 100)}%" for s in SCALE_STEPS)


def scale_choice_value(index: int) -> str | float:
    """The UI-scale value behind item ``index`` of the scale combo (``'auto'`` or a factor)."""
    return "auto" if index <= 0 else SCALE_STEPS[min(index - 1, len(SCALE_STEPS) - 1)]


def scale_choice_index(value: str | float) -> int:
    """Combo index of the item closest to ``value``."""
    if value == "auto":
        return 0
    best = min(range(len(SCALE_STEPS)), key=lambda i: abs(SCALE_STEPS[i] - float(value)))
    return best + 1


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


class _FitText(QObject):
    """Caps wrapped labels at the visible width of their page.

    The appearance page is wider than the default 800 px window (the theme grid
    and the Layout/HUD cards), so a wrapped label inside it would lay out
    against the full page width and run past the right edge, where only
    sideways scrolling could reach it. Following the viewport keeps the text
    readable where it starts.
    """

    def __init__(self, viewport: QWidget, labels: tuple[QLabel, ...], margin: int = 24) -> None:
        super().__init__(viewport)
        self._viewport = viewport
        self._labels = labels
        self._margin = margin
        viewport.installEventFilter(self)
        self._apply()

    def _apply(self) -> None:
        limit = max(200, self._viewport.width() - self._margin)
        for label in self._labels:
            label.setMaximumWidth(limit)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._viewport and event.type() == QEvent.Type.Resize:
            self._apply()
        return False


class _FitWidth(QObject):
    """Keeps the Play drawer's content inside its viewport.

    A long value or an unbreakable label can make a card's minimum width wider
    than the panel. Without this cap the scroll area grows its content to that
    minimum and the card's right edge is clipped offscreen. The cap makes the
    card lay out against the visible width instead; wrapped labels then use the
    space they actually have.
    """

    def __init__(self, area: QScrollArea, inner: QWidget) -> None:
        super().__init__(area)
        self._area, self._inner = area, inner
        area.viewport().installEventFilter(self)
        self._apply()

    def _apply(self) -> None:
        try:
            width = self._area.viewport().width()
            if width > 0:
                self._inner.setMaximumWidth(width)
        except RuntimeError:
            pass                             # the window is being torn down

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        try:
            viewport = self._area.viewport()
        except RuntimeError:
            return False                     # the window is being torn down
        if watched is viewport and event.type() == QEvent.Type.Resize:
            self._apply()
        return False


def _scroll(inner: QWidget, horizontal: bool = False,
            fit: tuple[QLabel, ...] = (), cap_width: bool = False) -> QScrollArea:
    """A page/drawer scroll area, vertical unless a page really needs sideways scrolling.

    ``cap_width`` is for the Play drawer: it keeps the content at the visible
    width, so a long value or a wider font cannot push a card's right edge
    outside the window. Only the main editor and the Appearance page ask for a
    horizontal fallback; every other page is vertical-only. ``fit`` labels are
    additionally kept inside the visible width, so wide pages stay readable.
    """
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if horizontal
                                      else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(inner)
    if fit:
        _FitText(area.viewport(), fit)
    if cap_width:
        area._fit_width = _FitWidth(area, inner)  # type: ignore[attr-defined]
    return area


def _column(spacing: float = 2) -> tuple[QWidget, QVBoxLayout]:
    host = QWidget()
    lay = QVBoxLayout(host)
    manager.spaced(lay, (0, 0, 1, 1), spacing)
    return host, lay


class _StackedColumns(QWidget):
    """Two equal columns, stacked vertically when the page is too narrow for them.

    A fixed two-column row clipped the right-hand cards at the smallest supported
    window (1040 px); stacking keeps every card reachable instead of hiding it
    behind a horizontal scrollbar that the Studio page never had.
    """

    def __init__(self, left: QWidget, right: QWidget, breakpoint: int = 900) -> None:
        super().__init__()
        self._breakpoint = breakpoint
        self._stacked: bool | None = None
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        manager.spaced(self._box, (0, 0, 1, 1), 2)
        self._box.addWidget(left, 1)
        self._box.addWidget(right, 1)
        self._apply()

    def _apply(self) -> None:
        stacked = self.width() < manager.metrics.px(self._breakpoint)
        if stacked != self._stacked:
            self._stacked = stacked
            self._box.setDirection(QBoxLayout.Direction.TopToBottom if stacked
                                   else QBoxLayout.Direction.LeftToRight)

    def is_stacked(self) -> bool:
        return bool(self._stacked)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply()


class _TransportRow(QWidget):
    """Play/Pause/Stop on the left, Repeat/Tune on the right, stacked when narrow.

    Five large buttons need about 450 px, which is wider than the Play column at
    the 1040 px minimum window; a plain row then forces a horizontal scrollbar.
    Below the breakpoint the Repeat/Tune group moves to its own line, so every
    control stays reachable.
    """

    def __init__(self, left: list[QWidget], right: list[QWidget], breakpoint: int = 520) -> None:
        super().__init__()
        self._left, self._right = tuple(left), tuple(right)
        self._breakpoint = breakpoint
        self._stacked: bool | None = None
        self._grid = QGridLayout(self)
        manager.spaced(self._grid, 0, 1)
        self._arrange()

    def _arrange(self) -> None:
        stacked = self.width() < manager.metrics.px(self._breakpoint)
        if stacked == self._stacked:
            return
        self._stacked = stacked
        for w in self._left + self._right:
            self._grid.removeWidget(w)
        cols = max(len(self._left), len(self._right)) + 1
        for c in range(cols + 1):
            self._grid.setColumnStretch(c, 0)
        if stacked:
            for i, w in enumerate(self._left):
                self._grid.addWidget(w, 0, i)
            for i, w in enumerate(self._right):
                self._grid.addWidget(w, 1, i)
            self._grid.setColumnStretch(cols, 1)
        else:
            for i, w in enumerate(self._left):
                self._grid.addWidget(w, 0, i)
            self._grid.setColumnStretch(len(self._left), 1)
            for i, w in enumerate(self._right):
                self._grid.addWidget(w, 0, len(self._left) + 1 + i)
        self._grid.invalidate()

    def is_stacked(self) -> bool:
        return bool(self._stacked)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange()


def _spin(lo: int, hi: int, value: int, suffix: str = "") -> Spin:
    spin = Spin()
    spin.setRange(lo, hi)
    spin.setValue(value)
    spin.setKeyboardTracking(False)
    if suffix:
        spin.setSuffix(suffix)
    manager.sized(spin, min_w=88)
    return spin


def _setting(card: Card, title: str, hint: str = "", **kw) -> SettingRow:
    """Add a :class:`SettingRow` to ``card`` and return it (the card owns it)."""
    row = SettingRow(title, hint, **kw)
    card.add(row)
    return row


def _remember(win: "MainWindow", card: Card) -> Card:
    """Restore a collapsible card's state and save it when it changes."""
    card.set_collapsed(win._prefs.card_collapsed(card.key), animate=False)
    card.collapsedChanged.connect(lambda c, k=card.key: win._prefs.set_card_collapsed(k, c))
    return card


# --------------------------------------------------------------------------
# Play
# --------------------------------------------------------------------------


def build_play_page(win: "MainWindow") -> QWidget:
    """Sheet editor, transport and the (slide-in) Song / Tempo / Loop panel."""
    from ui import DEFAULT_TABS, IDLE_SCRUBBER

    page = QWidget()
    row = QHBoxLayout(page)
    manager.spaced(row, 0, 2)

    # ---- main column: sheet + transport
    main = QVBoxLayout()
    manager.spaced(main, 0, 2)
    sheet = Card("Sheet", icon="note")
    win.tabs = TabHost()
    win.editors = []
    for i, text in enumerate(DEFAULT_TABS, 1):
        ed = SheetEditor(text)
        ed.pasted.connect(win._on_paste)
        ed.textChanged.connect(win._schedule_stats)
        win.editors.append(ed)
        win.tabs.addTab(ed, f"Track {i}")
    win.tabs.currentChanged.connect(win._on_tab_change)
    for ed in win.editors:
        ed.playRequested.connect(win._play_from)
    sheet.add(win.tabs, 1)
    win.find_bar = FindBar()
    sheet.add(win.find_bar)
    # Two independent rows: ten controls in one row were wider than the editor
    # at 1280 px and clipped their right edge.
    # Rows of buttons wrap instead of forcing a horizontal scrollbar: the
    # preferred width of these rows changes with the font and the UI scale.
    tools_top = FlowLayout()
    manager.spaced(tools_top, 0, 1)
    win.practice_btn = Button("Practice", "practice")
    win.practice_btn.setToolTip("Learn this sheet one key at a time on the Practice page; "
                                  "nothing is sent to the game")
    win.practice_btn.clicked.connect(win.practice_current_sheet)
    win.find_btn = Button("Find", "search")
    win.find_btn.setToolTip("Find and replace (Ctrl+F)")
    win.quantize_btn = Button("Chord quantizer", "wand")
    win.format_btn = Button("Format", "queue")
    win.format_btn.setToolTip("Reflow the sheet to N steps per line. Only line breaks change, never the timing.")
    win.midi_btn = phase3_ui.midi_button(win)
    win.open_song_btn = Button("Open song", "import")
    win.open_song_btn.setToolTip("Open one song for editing, or add several files to your library at once "
                                 "(.txt, .json, .zip, .mid); you can also drop files on the window")
    win.open_song_btn.clicked.connect(win._open_dialog)
    for button in (win.practice_btn, win.find_btn, win.quantize_btn, win.format_btn,
                   win.open_song_btn):
        tools_top.addWidget(button)
    sheet.add(tools_top)

    tools_transpose = FlowLayout()
    manager.spaced(tools_transpose, 0, 1)
    tools_transpose.addWidget(_label("Transpose", "hint"))
    win.transpose_btns = []
    for text, semis in (("-12", -12), ("-1", -1), ("+1", 1), ("+12", 12)):
        tb = Button(text, variant="ghost")
        tb.setToolTip(f"Shift the selection by {semis:+d} semitone(s); the whole sheet if nothing is selected")
        win.transpose_btns.append((tb, semis))
        tools_transpose.addWidget(tb)
    tools_transpose.addWidget(win.midi_btn)
    sheet.add(tools_transpose)
    play_from = FlowLayout()
    manager.spaced(play_from, 0, 1)
    win.play_cursor_btn = Button("From cursor", "play")
    win.play_cursor_btn.setToolTip("Play from the text cursor to the end")
    win.play_sel_btn = Button("Selection", "play")
    win.play_sel_btn.setToolTip("Play only the selected text")
    win.loop_sel_btn = Button("Loop A\u2013B", "repeat")
    win.loop_sel_btn.setToolTip("Select a stretch of the sheet and loop it until you press Stop")
    for b_ in (win.play_cursor_btn, win.play_sel_btn, win.loop_sel_btn):
        play_from.addWidget(b_)
    sheet.add(play_from)
    win.legend = SyntaxLegend()
    sheet.add(win.legend)
    main.addWidget(sheet, 1)

    transport = Card()
    win.play_btn = Button("Play", "play", variant="primary", hint="F4", size="lg")
    win.pause_btn = Button("Pause", "pause", hint="F3", size="lg")
    win.stop_btn = Button("Stop", "stop", hint="F5", size="lg")
    win.play_btn.clicked.connect(win.play)
    win.pause_btn.clicked.connect(win.toggle_pause)
    win.stop_btn.clicked.connect(win.stop)
    win.rpt_check = Toggle("Repeat")
    win.tune_btn = Button("Tune", "tune", size="lg")
    win.tune_btn.setCheckable(True)
    r1 = _TransportRow([win.play_btn, win.pause_btn, win.stop_btn],
                       [win.rpt_check, win.tune_btn])
    transport.add(r1)

    r2 = _hbox(2)
    win.current_song = _label("No File Loaded", "song")
    win.active_note = _label("Trigger: None", "accent")
    win.progress_label = _label("Progress: Idle")
    r2.addWidget(win.current_song, 1)
    r2.addWidget(win.active_note)
    r2.addWidget(win.progress_label)
    transport.add(r2)
    win.ruler = Ruler()
    transport.add(win.ruler)
    win.scrubber = _label(IDLE_SCRUBBER, "scrubber")
    win.scrubber.setAlignment(Qt.AlignmentFlag.AlignCenter)
    transport.add(win.scrubber)

    r3 = _hbox(4)
    win.stat_notes = Stat("Notes")
    win.stat_chords = Stat("Chords")
    win.stat_duration = Stat("Est. duration", "0s")
    for s in (win.stat_notes, win.stat_chords, win.stat_duration):
        r3.addWidget(s)
    r3.addStretch(1)
    win.diag = _label("", "dim")
    win.diag.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    win.diag.setWordWrap(True)
    r3.addWidget(win.diag, 2)
    transport.add(r3)
    main.addWidget(transport)
    main_host = QWidget()
    main_host.setLayout(main)
    win.main_scroll = _scroll(main_host, horizontal=True)
    # At 720 px tall the transport is slightly taller than the page; let the
    # main column scroll vertically instead of hiding its bottom 47 px.
    win.main_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    win.main_scroll.setMinimumWidth(0)       # the drawer must never be pushed offscreen
    row.addWidget(win.main_scroll, 1)

    # ---- side panel: song / tempo / loop
    host, col = _column(2)
    song = _remember(win, Card("Song", icon="save", collapsible=True, key="song"))
    win.song_name = QLineEdit("New Track")
    win.song_name.textChanged.connect(lambda _t: win._push_hud_context())
    song.add(field("Title", win.song_name))
    win.category_combo = Combo()
    win.category_combo.setEditable(True)
    win.category_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    win.category_combo.addItem("General")
    win.category_combo.setToolTip("Saved with the song when you press Save new or Update current")
    song.add(field("Category", win.category_combo, "Type a new name to start a new category."))
    win.song_note = QLineEdit()
    win.song_note.setPlaceholderText("For example: this game needs +1 octave")
    win.song_note.setMaxLength(200)
    win.song_note.setClearButtonEnabled(True)
    win.song_note.setToolTip("Your own note about this song. It is saved in the song header; "
                              "V1 ignores that line and plays the file exactly as before.")
    song.add(field("Note", win.song_note, "Saved with the song. It comes back when you load it."))
    win.save_btn = Button("Save", "save", variant="primary")
    win.save_btn.setToolTip("Save this sheet into the song you loaded (or name it the first time)")
    win.save_btn.clicked.connect(win._save)
    win.save_copy_btn = Button("Save a copy", "copy")
    win.save_copy_btn.setToolTip("Save as a new file; the loaded original is left exactly as it is")
    win.save_copy_btn.clicked.connect(win._save_copy)
    br = _hbox(1)
    br.addWidget(win.save_btn, 1)
    br.addWidget(win.save_copy_btn, 1)
    song.add(br)
    win.export_btn = Button("Export", "export")
    win.export_btn.setToolTip("Sheet .txt, project .json, song pack .zip or MIDI")
    win.export_btn.clicked.connect(win._export_menu)
    win.copy_btn = Button("Copy", "copy")
    win.copy_btn.setToolTip("Copy the sheet (or the V1 text) to the clipboard")
    win.copy_btn.clicked.connect(win._copy_menu)
    ex = _hbox(1)
    ex.addWidget(win.export_btn, 1)
    ex.addWidget(win.copy_btn, 1)
    song.add(ex)
    win.new_btn = Button("New")
    win.new_btn.setToolTip("Start a new, empty song")
    win.new_btn.clicked.connect(win._new_song)
    win.open_btn = Button("Open")
    win.open_btn.setToolTip("Open a .txt, project .json, song pack .zip or .mid")
    win.open_btn.clicked.connect(win._open_dialog)
    win.import_btn = Button("Import")
    win.import_btn.setToolTip("Import from a file or from the clipboard; drop files on the window too")
    win.import_btn.clicked.connect(win._import_menu)
    io = _hbox(1)
    for button in (win.new_btn, win.open_btn, win.import_btn):
        io.addWidget(button, 1)
    song.add(io)
    win.browse_btn = Button("Browse", "globe")
    win.browse_btn.setToolTip("Open SheetMusicGo's Roblox piano library in your browser; "
                               "then press Copy on a song")
    win.browse_btn.clicked.connect(win._browse_sheets)
    win.paste_btn = Button("Paste", "import")
    win.paste_btn.setToolTip("Load the sheet text you copied from SheetMusicGo into this track, "
                              "then press Paste timing in the Tempo card")
    win.paste_btn.clicked.connect(win._paste_sheet)
    web = _hbox(1)
    web.addWidget(win.browse_btn, 1)
    web.addWidget(win.paste_btn, 1)
    song.add(web)
    win.song_link_edit = QLineEdit()
    win.song_link_edit.setPlaceholderText("Paste a SheetMusicGo song link")
    win.song_link_edit.setClearButtonEnabled(True)
    win.song_link_edit.setToolTip("Paste a link to one song on SheetMusicGo, then press Open. "
                                  "The app opens it in your browser; the link is saved with the song.")
    win.song_link_edit.returnPressed.connect(win._open_song_link)
    win.open_link_btn = Button("Open", "globe")
    win.open_link_btn.setToolTip("Open the SheetMusicGo song link in your browser")
    win.open_link_btn.clicked.connect(win._open_song_link)
    link = _hbox(1)
    link.addWidget(win.song_link_edit, 1)
    link.addWidget(win.open_link_btn)
    song.add(link)
    win.history_btn = Button("Version history", "history")
    win.history_btn.setToolTip("Earlier saved versions of this song")
    song.add(win.history_btn)
    col.addWidget(song)

    tempo = _remember(win, Card("Tempo", icon="sliders", collapsible=True, key="tempo"))
    win.mode_seg = Segmented(["ms", "BPM"])
    win.mode_seg.currentIndexChanged.connect(lambda i: win._set_mode("bpm" if i else "ms"))
    tempo.add(field("Timing mode", win.mode_seg))
    grid = QGridLayout()
    manager.spaced(grid, 0, 1)
    win.delay_spin = _spin(1, 60000, 120)
    win.delay_spin.valueChanged.connect(lambda _v: win._on_tempo_edit("ms"))
    win.delay_spin.setToolTip("Step length in ms mode, where the 35 ms key hold is added to it "
                              "(like the AHK); in BPM mode this shows the real step length.")
    win.bpm_spin = DSpin()
    win.bpm_spin.setRange(1.0, 9999.0)
    win.bpm_spin.setDecimals(2)
    win.bpm_spin.setValue(120.0)
    win.bpm_spin.setKeyboardTracking(False)
    win.bpm_spin.valueChanged.connect(lambda _v: win._on_tempo_edit("bpm"))
    win.bpm_spin.setToolTip("The BPM printed on a sheet: typing it switches to BPM mode, where a "
                            "step is exactly one division of the beat and Humanize / Fatigue "
                            "are skipped, so it plays at this tempo with an even grid.")
    win.div_combo = Combo()
    win.div_combo.addItems(["4", "8", "16"])
    win.div_combo.currentIndexChanged.connect(lambda _i: win._on_tempo_edit("div"))
    win.div_combo.setToolTip("What one step of the sheet is: 4 = quarter notes (a step per "
                             "beat), 8 = eighth notes, 16 = sixteenth notes.")
    # One column: two columns need more width than the narrow side drawer has.
    grid.addWidget(field("Delay (ms)", win.delay_spin), 0, 0)
    bpm_row = QWidget()
    bpm_lay = QHBoxLayout(bpm_row)
    manager.spaced(bpm_lay, 0, 1)
    bpm_lay.addWidget(field("Target BPM", win.bpm_spin), 1)
    win.tap_btn = Button("Tap", "tune")
    win.tap_btn.setToolTip("Tap the beat a few times (or press Ctrl+T); the median sets the "
                           "Target BPM after the second tap.")
    win.tap_btn.clicked.connect(win.tap_target_bpm)
    bpm_lay.addWidget(win.tap_btn)
    grid.addWidget(bpm_row, 1, 0)
    grid.addWidget(field("Division", win.div_combo,
                        "4 = 1/4 notes, 8 = 1/8 notes, 16 = 1/16 notes per step."), 2, 0)
    win.swing_spin = _spin(0, 60, 0, "%")
    win.swing_spin.setKeyboardTracking(False)
    win.swing_spin.valueChanged.connect(win._on_swing_changed)
    win.swing_spin.setToolTip("Swing is for ms mode: the first step of each pair waits longer and "
                              "the second starts sooner, keeping the pair's total length unless the "
                              "player's 25 ms floor is reached. BPM mode ignores it so the grid stays exact.")
    grid.addWidget(field("Swing", win.swing_spin,
                        "0 % is straight; 25 % gives a light shuffle. Saved with the song."), 3, 0)
    win.length_edit = QLineEdit()
    win.length_edit.setPlaceholderText("e.g. 3:06")
    win.length_edit.setToolTip("The time printed next to a sheet (mm:ss). Type it and press Enter "
                               "to set the BPM so the whole sheet lasts exactly that long.")
    win.length_edit.editingFinished.connect(win._on_length_edit)
    grid.addWidget(field("Match length", win.length_edit,
                        "Press Enter to fit the BPM to a printed length."), 4, 0)
    win.paste_timing_btn = Button("Paste timing", "copy")
    win.paste_timing_btn.setToolTip("Copy the site's time and BPM (for example 01:29 120 BPM), "
                                    "then click this. Match length and Target BPM are filled in.")
    win.paste_timing_btn.clicked.connect(win.paste_timing)
    win.undo_timing_btn = Button("Undo", "history")
    win.undo_timing_btn.setToolTip("Restore the tempo and length from before the last Paste timing")
    win.undo_timing_btn.setEnabled(False)
    win.undo_timing_btn.clicked.connect(win.undo_paste_timing)
    timing = QWidget()
    timing_lay = QHBoxLayout(timing)
    manager.spaced(timing_lay, 0, 1)
    timing_lay.addWidget(win.paste_timing_btn, 2)
    timing_lay.addWidget(win.undo_timing_btn, 1)
    grid.addWidget(timing, 5, 0)
    grid.setColumnStretch(0, 1)
    tempo.add(grid)
    win.start_note = _label("", "hint")
    win.start_note.setWordWrap(True)
    win.start_note.setVisible(False)             # a tempo change at step 0 overrides Target BPM
    tempo.add(win.start_note)
    # Tempo changes belong beside the BPM they change, not three cards down in
    # Studio: set the cursor, set the BPM for that section, add it.
    tempo.add(_label("Tempo changes", "rowtitle"))
    tempo_hint = _label("Add a BPM change at the text cursor in the active track. It is saved with "
                        "that song, and V1 ignores it (the sheet itself is unchanged).", "hint")
    tempo_hint.setWordWrap(True)
    tempo.add(tempo_hint)
    win.tempo_here = DSpin()
    win.tempo_here.setRange(10.0, 3000.0)
    win.tempo_here.setDecimals(2)
    win.tempo_here.setValue(120.0)
    win.tempo_here.setKeyboardTracking(False)
    win.tempo_here.setToolTip("The BPM a new tempo change should use. It follows the cursor but does "
                              "not change the song's base tempo until you add it.")
    tempo.add(field("BPM at the cursor", win.tempo_here,
                    "Set the BPM the section should use, then Add at cursor."))
    win.tempo_add_btn = Button("Add at cursor", "tag")
    win.tempo_add_btn.setToolTip("Save the BPM above as a tempo change at the text cursor. The same "
                                 "action is in the sheet's right-click menu.")
    tempo.add(win.tempo_add_btn)
    win.tempo_empty = _label("No tempo changes in this track yet.", "hint")
    win.tempo_empty.setWordWrap(True)
    tempo.add(win.tempo_empty)
    win.tempo_marks_list = QListWidget()
    win.tempo_marks_list.setMaximumHeight(112)
    win.tempo_marks_list.setToolTip("Tempo changes in this track. Double-click one to jump to it.")
    tempo.add(win.tempo_marks_list)
    win.tempo_edit_box = QWidget()
    tempo_edit = QVBoxLayout(win.tempo_edit_box)
    manager.spaced(tempo_edit, 0, 1)
    win.tempo_mark_bpm = DSpin()
    win.tempo_mark_bpm.setRange(10.0, 3000.0)
    win.tempo_mark_bpm.setDecimals(2)
    win.tempo_mark_bpm.setKeyboardTracking(False)
    win.tempo_mark_bpm.setToolTip("Change the BPM of the selected tempo change.")
    tempo_edit.addWidget(field("Selected change", win.tempo_mark_bpm,
                               "Changing this edits the selected tempo change."))
    tempo_row = _hbox(1)
    win.tempo_go_btn = Button("Go to", "search", variant="ghost")
    win.tempo_remove_btn = Button("Remove", "trash", variant="danger")
    tempo_row.addWidget(win.tempo_go_btn)
    tempo_row.addWidget(win.tempo_remove_btn)
    tempo_row.addStretch(1)
    tempo_edit.addLayout(tempo_row)
    tempo.add(win.tempo_edit_box)
    win.tempo_marks_list.currentRowChanged.connect(win._on_tempo_mark_selected)
    win.tempo_marks_list.itemDoubleClicked.connect(lambda _item: win.go_to_tempo_mark())
    win.tempo_mark_bpm.valueChanged.connect(win._on_tempo_mark_bpm)
    win.tempo_add_btn.clicked.connect(win.add_tempo_mark)
    win.tempo_go_btn.clicked.connect(win.go_to_tempo_mark)
    win.tempo_remove_btn.clicked.connect(win.remove_tempo_mark)
    for ed in win.editors:
        ed.cursorPositionChanged.connect(
            lambda widget=ed: win._sync_tempo_here() if widget is win.editor else None)
    win.space_check = _setting(tempo, "Spaces separate notes",
                              "How a space is read: a rest step (off) or just a gap between notes "
                              "(on). Sheets copied from a website use spaces as gaps.").toggle
    win.space_check.toggled.connect(lambda _c: (win._refresh_marks(), win._recalc_stats()))
    win.space_note = _label("", "hint")
    win.space_note.setWordWrap(True)
    win.space_note.setVisible(False)             # says what both readings cost, when it matters
    tempo.add(win.space_note)
    sp = _hbox(1)
    sp.addWidget(_label("Speed"))
    win.speed_label = _label("1.0x", "value")
    sp.addWidget(win.speed_label)
    win.speed_slider = AccentSlider()
    win.speed_slider.setRange(5, 30)
    win.speed_slider.setValue(10)
    win.speed_slider.valueChanged.connect(win._on_speed)
    sp.addWidget(win.speed_slider, 1)
    tempo.add(sp)
    win.speed_note = _label("", "hint")
    win.speed_note.setWordWrap(True)
    win.speed_note.setVisible(False)             # says what the Speed slider does to tempo / length
    tempo.add(win.speed_note)
    col.addWidget(tempo)

    loop = _remember(win, Card("Loop range", icon="repeat", collapsible=True, key="loop"))
    lr = _hbox(1)
    win.loop_start = _spin(0, 100, 0, " %")
    win.loop_end = _spin(0, 100, 100, " %")
    for spin in (win.loop_start, win.loop_end):
        spin.valueChanged.connect(lambda _v: win._recalc_stats())
    lr.addWidget(field("Start", win.loop_start), 1)
    lr.addWidget(field("End", win.loop_end), 1)
    loop.add(lr)
    col.addWidget(loop)
    col.addWidget(phase3_ui.focus_card(win))
    col.addWidget(phase3_ui.stats_card(win))
    col.addWidget(phase3_ui.marks_card(win))
    col.addWidget(phase3_ui.game_card(win))
    col.addStretch(1)

    # Keep the original panel width and make the scroll area vertical-only,
    # capped to the viewport: long values in the lower cards used to widen the
    # content and push the right edge offscreen behind a horizontal scrollbar.
    win.drawer = Drawer(_scroll(host, cap_width=True), 360)
    row.addWidget(win.drawer)
    return page


def build_practice_page(win: "MainWindow") -> QWidget:
    """Practice: learn the active sheet one key at a time (see ``practice_ui``)."""
    from practice_ui import PracticePage
    win.practice_page = PracticePage(win)
    return win.practice_page


# --------------------------------------------------------------------------
# Studio
# --------------------------------------------------------------------------


def build_studio_page(win: "MainWindow") -> QWidget:
    """Humanize and the instrument DSP rack, grouped by what they change."""
    from ui import PROFILES  # noqa: F401 - the profiles module fills the combo at startup

    host = QWidget()
    outer = QVBoxLayout(host)
    manager.spaced(outer, (0, 0, 1, 1), 2)
    left, lcol = _column(2)
    right, rcol = _column(2)
    columns = _StackedColumns(left, right)
    win.studio_columns = columns
    outer.addWidget(columns)
    feel = Card("Humanize", icon="move", collapsible=True, key="humanize")
    win.human_spin = _spin(0, 500, 15, " ms")
    win.strum_spin = _spin(0, 500, 10, " ms")
    r1 = SettingRow("Humanize engine", "Random timing jitter of up to this many ms on every step "
                                        "(ms timing mode).", trailing=win.human_spin)
    r2 = SettingRow("Micro-strum chords", "Chord notes start a few ms apart, up to this gap.",
                    trailing=win.strum_spin)
    r3 = SettingRow("Fatigue", "In the second half of a song, steps drift 3-12 ms late "
                                "(ms timing mode).")
    win.human_check, win.chord_check, win.fatigue_check = r1.toggle, r2.toggle, r3.toggle
    for chk in (win.human_check, win.chord_check, win.fatigue_check):
        chk.setChecked(True)
    for r in (r1, r2, r3):
        feel.add(r)
    win.profile_combo = Combo()
    win.profile_combo.addItems([p[0].replace("Profile Preset: ", "") for p in PROFILES])
    win.profile_combo.currentIndexChanged.connect(win._on_profile)
    feel.add(field("Profile preset", win.profile_combo, "Sets the humanize and strum values above."))
    feel.add(phase3_ui.profile_buttons(win))
    lcol.addWidget(feel)

    # Preview is a sound setting, so it lives with Humanize and the DSP rack
    # instead of at the bottom of the Play drawer, where it was easy to miss.
    lcol.addWidget(_remember(win, phase3_ui.preview_card(win)))

    pitch = Card("Pitch", icon="keyboard", collapsible=True, key="pitch")
    win.trans_combo = Segmented(TRANSPOSE_LABELS)
    win.trans_combo.setCurrentIndex(3)
    win.trans_combo.currentIndexChanged.connect(lambda _i: win._recalc_stats())
    pitch.add(field("Octave shift", win.trans_combo, "Transposes every key by whole octaves."))
    win.invert_check = _setting(pitch, "Mirror case", "Swaps upper and lower case before playing.").toggle
    rcol.addWidget(pitch)

    chords = Card("Chords", icon="queue", collapsible=True, key="chords")
    win.arp_check = _setting(chords, "Arpeggiator", "Plays chords as a fixed 15 ms roll instead of a strum.").toggle
    win.pedal_check = _setting(chords, "Sustain simulation", "Makes every delay 1.25x longer, like a held pedal.").toggle
    win.poly_spin = _spin(1, 32, 8)
    _setting(chords, "Polyphony voices", "Most keys played in one chord; extra notes are dropped.",
             toggle=False, trailing=win.poly_spin)
    for t in (win.arp_check, win.pedal_check):
        t.toggled.connect(lambda _c: win._recalc_stats())
    win.poly_spin.valueChanged.connect(lambda _v: win._recalc_stats())
    rcol.addWidget(chords)

    notation = Card("Notation", icon="edit", collapsible=True, key="notation")
    win.dash_check = _setting(notation, "Treat '-' as a rest",
                              "A dash waits for a step instead of pressing the - key.").toggle
    win.dash_check.toggled.connect(lambda _c: win._recalc_stats())
    rcol.addWidget(notation)

    for card in (feel, pitch, chords, notation):
        _remember(win, card)
    lcol.addStretch(1)
    rcol.addStretch(1)
    return _scroll(host)


# --------------------------------------------------------------------------
# Library
# --------------------------------------------------------------------------


def build_library_page(win: "MainWindow") -> QWidget:
    """Searchable song table with favorites, recents and variants, plus the queue and setlists."""
    page = QWidget()
    row = QHBoxLayout(page)
    manager.spaced(row, 0, 2)

    songs = Card("Songs", icon="library")
    win.library_panel = LibraryPanel()
    win.library_panel.importRequested.connect(win._import_dialog)
    win.tree = win.library_panel.tree
    win.load_btn = win.library_panel.load_btn
    win.delete_btn = win.library_panel.delete_btn
    win.add_songs_btn = win.library_panel.add_btn
    songs.add(win.library_panel, 1)
    row.addWidget(songs, 1)

    side, col = _column(2)
    queue = Card("Queue", icon="queue")
    win.queue_box = queue
    win.queue_panel = QueuePanel(win.tree)
    win.play_queue_btn = win.queue_panel.play_btn
    queue.add(win.queue_panel, 1)
    col.addWidget(queue, 1)

    backup = Card("Backup and history", icon="archive")
    bb = Button("Archive library backup", "archive")
    bb.clicked.connect(win._backup)
    backup.add(_label("Backup copies every song into a timestamped folder.", "hint"))
    backup.add(bb)
    win.history_spin = _spin(1, 100, win._prefs.history_keep)
    backup.add(field("Versions kept per song", win.history_spin,
                     "Older copies live in the hidden .history folder."))
    col.addWidget(backup)
    win.library_side = side
    win._apply_library_side()
    manager.changed.connect(win._apply_library_side)
    row.addWidget(side)
    return page


# --------------------------------------------------------------------------
# Appearance
# --------------------------------------------------------------------------


def build_appearance_page(win: "MainWindow") -> QWidget:
    """Themes (with the editor), layout mode, UI scale, corner rounding and the HUD."""
    host = QWidget()
    v = QVBoxLayout(host)
    manager.spaced(v, (0, 0, 1, 1), 2)

    theme = Card("Theme", icon="palette", collapsible=True, key="themes")
    win.theme_card = theme                            # the header chip opens this card
    win.theme_grid = ThemeGrid()
    win.theme_grid.themeClicked.connect(win._on_theme_clicked)
    theme.add(win.theme_grid)
    tr = _hbox(1)
    win.theme_new_btn = Button("New theme", "plus")
    win.theme_edit_btn = Button("Edit current", "edit")
    win.theme_import_btn = Button("Import JSON", "import")
    win.theme_export_btn = Button("Export JSON", "export")
    win.theme_delete_btn = Button("Delete", "trash", variant="danger")
    win.theme_new_btn.clicked.connect(win._new_theme)
    win.theme_edit_btn.clicked.connect(win._edit_theme)
    win.theme_import_btn.clicked.connect(win._import_theme)
    win.theme_export_btn.clicked.connect(win._export_theme)
    win.theme_delete_btn.clicked.connect(win._delete_theme)
    for b in (win.theme_new_btn, win.theme_edit_btn, win.theme_import_btn, win.theme_export_btn,
              win.theme_delete_btn):
        tr.addWidget(b)
    tr.addStretch(1)
    theme.add(tr)
    win.theme_hint = _label("", "hint")
    theme.add(win.theme_hint)
    v.addWidget(_remember(win, theme))

    two = QHBoxLayout()
    manager.spaced(two, 0, 2)

    layout = Card("Layout", icon="layout_full", collapsible=True, key="layout")
    win.layout_seg = Segmented([(m.label, m.icon) for m in MODES.values()])
    win.layout_seg.currentIndexChanged.connect(lambda i: win.set_layout_mode(list(MODES)[i]))
    layout.add(field("Layout mode", win.layout_seg,
                     "Full Studio, a smaller Compact window, or a tiny always-on-top Mini Player."))
    win.scale_combo = Combo()
    win.scale_combo.addItems(SCALE_CHOICES)
    win.scale_combo.currentIndexChanged.connect(win._on_scale_choice)
    layout.add(field("UI scale", win.scale_combo, "Auto picks a size from your screen."))
    win.corner_slider = AccentSlider()
    win.corner_slider.setRange(0, 15)
    win.corner_slider.setValue(win._radius)
    win.corner_slider.valueChanged.connect(win._on_corner)
    win.corner_value = _label(str(win._radius), "value")
    cr = _hbox(1)
    cr.addWidget(win.corner_slider, 1)
    cr.addWidget(win.corner_value)
    cbox = QWidget()
    cbox.setLayout(cr)
    layout.add(field("Corner rounding", cbox))
    win.top_btn = _setting(layout, "Keep window on top", "Stays above the game window.").toggle
    win.top_btn.toggled.connect(win._toggle_top)
    win.motion_check = _setting(layout, "Animations", "Fades, slides and hover effects.").toggle
    win.motion_check.toggled.connect(win._on_motion_toggled)
    two.addWidget(_remember(win, layout), 1, Qt.AlignmentFlag.AlignTop)

    hud = Card("HUD overlay", icon="hud", collapsible=True, key="hud")
    win.hud_btn = _setting(hud, "Show HUD overlay", "A click-through overlay on top of the game.").toggle
    win.hud_btn.toggled.connect(win._toggle_hud)
    win.hud_edit_btn = _setting(hud, "Edit position and size", "Drag to move, drag the corner to resize.").toggle
    win.hud_edit_btn.toggled.connect(win._toggle_hud_edit)
    win.hud_variant_seg = Segmented([VARIANT_LABELS[v] for v in VARIANTS])
    win.hud_variant_seg.currentIndexChanged.connect(win._on_hud_variant)
    hud.add(field("Style", win.hud_variant_seg, "Full, a slim bar, the keyboard only, or a falling roll."))
    win.hud_size_seg = Segmented(list(SIZE_PRESETS))
    win.hud_size_seg.setCurrentIndex(1)
    win.hud_size_seg.currentIndexChanged.connect(win._on_hud_size)
    win.hud_size_note = _label("", "hint")
    hud.add(field("Size", win.hud_size_seg))
    hud.add(win.hud_size_note)
    win.hud_skin_note = _label("", "hint")
    win.hud_skin_note.setWordWrap(True)
    hud.add(win.hud_skin_note)
    win.opacity_slider = AccentSlider()
    win.opacity_slider.setRange(20, 100)
    win.opacity_slider.setValue(int(round(win._hud.windowOpacity() * 100)) or 85)
    win.opacity_slider.valueChanged.connect(lambda v: win._hud.set_opacity(v / 100))
    hud.add(field("Opacity", win.opacity_slider))
    two.addWidget(_remember(win, hud), 1, Qt.AlignmentFlag.AlignTop)
    v.addLayout(two)

    about = Card("About and help", icon="note", collapsible=True, key="about")
    win.about_version = _label(version.version_text(), "rowtitle")
    win.about_version.setWordWrap(True)     # a long version line must not widen the card
    about.add(win.about_version)
    win.about_build = _label(f"Build {version.BUILD}", "hint")
    win.about_build.setWordWrap(True)
    about.add(win.about_build)
    win.about_author = _label(f"Owner and publisher: {version.AUTHOR}", "hint")
    about.add(win.about_author)
    win.about_fullscreen = _label("Press F11 in this window for full screen. Press Esc to return.",
                                  "hint")
    win.about_fullscreen.setWordWrap(True)
    about.add(win.about_fullscreen)
    win.about_folder = _label(paths.describe(), "hint")
    win.about_folder.setWordWrap(True)
    about.add(win.about_folder)
    win.install_state = _label("", "hint")
    win.install_state.setWordWrap(True)
    about.add(win.install_state)
    # One action per row, left-aligned: a two-column grid kept its natural width
    # (the labels are wide) and the right column sat outside the page at the
    # default 800 px window, where the page cannot scroll sideways.
    ar = QVBoxLayout()
    ar.setSpacing(manager.metrics.sp(1))
    win.update_check_btn = Button("Check for updates", "refresh")
    win.update_check_btn.setToolTip("Opens the Releases page in your browser (this app never updates itself)")
    win.update_check_btn.clicked.connect(win.check_for_updates)
    win.diag_copy_btn = Button("Copy diagnostics", "copy")
    win.diag_copy_btn.setToolTip("Version, data folder and the last crash, ready to paste into a bug report")
    win.diag_copy_btn.clicked.connect(win.copy_diagnostics)
    win.folder_open_btn = Button("Open songs folder", "library")
    win.folder_open_btn.clicked.connect(win.open_data_folder)
    win.desktop_shortcut_btn = Button("Create desktop shortcut", "save")
    win.desktop_shortcut_btn.setToolTip("Puts a shortcut to this copy of Auto Piano Studio on your Desktop")
    win.desktop_shortcut_btn.clicked.connect(win.create_desktop_shortcut)
    win.install_btn = Button("Install for this PC", "save")
    win.install_btn.setToolTip("Copies the app to your user folder and adds it to the Start menu and "
                               "to Settings > Apps, with an Uninstall button")
    win.install_btn.clicked.connect(win.install_for_this_pc)
    win.uninstall_btn = Button("Uninstall", "trash", variant="danger")
    win.uninstall_btn.setToolTip("Removes the installed program and its shortcuts; your songs and "
                                 "settings stay")
    win.uninstall_btn.clicked.connect(win.uninstall_for_this_pc)
    win.welcome_btn = Button("Show welcome", variant="ghost")
    win.welcome_btn.clicked.connect(lambda: win.maybe_welcome(force=True))
    for button in (win.update_check_btn, win.diag_copy_btn, win.folder_open_btn,
                   win.desktop_shortcut_btn, win.install_btn, win.uninstall_btn,
                   win.welcome_btn):
        ar.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
    about.add(ar)
    v.addWidget(_remember(win, about))
    v.addStretch(1)
    # The theme grid and the Layout/HUD cards make this page wider than a
    # default window. The text follows the viewport so it is readable without
    # scrolling, and the horizontal bar reaches the rest of the page.
    return _scroll(host, horizontal=True,
                   fit=(win.about_version, win.about_build, win.about_author, win.about_fullscreen,
                        win.about_folder, win.install_state))


# --------------------------------------------------------------------------
# Hotkeys
# --------------------------------------------------------------------------


def build_hotkeys_page(win: "MainWindow") -> QWidget:
    """The global hotkeys (editable since Phase 3) and the suspend switch."""
    host = QWidget()
    v = QVBoxLayout(host)
    manager.spaced(v, (0, 0, 1, 1), 2)

    keys = Card("Global hotkeys", icon="keyboard")
    sr = _hbox(1.5)
    win.suspend_btn = Button("Suspend hotkeys", "power", hint="F8")
    win.suspend_btn.setEnabled(win._hotkeys is not None)
    win.suspend_btn.clicked.connect(win._toggle_suspend)
    win.suspend_chip = Chip("Hotkeys active", "ok")
    sr.addWidget(win.suspend_btn)
    sr.addWidget(win.suspend_chip)
    win.retry_keys_btn = Button("Retry keys", "repeat", variant="ghost")
    win.retry_keys_btn.setToolTip("Try the F-keys another program owns again now")
    win.retry_keys_btn.setEnabled(False)
    win.retry_keys_btn.clicked.connect(win.retry_hotkeys)
    sr.addWidget(win.retry_keys_btn)
    sr.addStretch(1)
    keys.add(sr)
    keys.add(phase3_ui.hotkey_bindings(win))
    v.addWidget(keys)

    tips = Card("Good to know", icon="eye")
    tips.add(_label("If the game runs as administrator, Windows ignores keys sent by a normal program. "
                    "Run Auto Piano Studio as administrator too.", "hint"))
    tips.add(_label("The HUD sits on top of windowed and borderless games. Exclusive fullscreen can hide overlays.",
                    "hint"))
    tips.add(_label("F11 full screen and Esc to return work while this window has the focus. "
                    "F11 is not a global hotkey and cannot be assigned to one, so the game's "
                    "own F11 is unchanged.", "hint"))
    for lab in tips.findChildren(QLabel):
        lab.setWordWrap(True)
    v.addWidget(tips)
    v.addStretch(1)
    return _scroll(host)
