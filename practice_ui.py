"""The Practice page: paste a sheet and learn it one key at a time.

``practice.PracticeSession`` decides what is right; this module only shows it and
turns key presses into answers. The page has no clock: it waits for the learner,
which is exactly what separates practice from playback. Every key is local to
this window - no key is ever sent to a game here.
"""

from __future__ import annotations

import json
import threading

import focus_guard
import paths
import piano_sound
import practice_records
from PySide6.QtCore import (QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QFontMetrics, QKeyEvent, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QPlainTextEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from containers import Card
from engine import CHROMATIC, STOPPED, WHITE_KEYS
from paintutil import draw_focus_ring, qc
from practice import PracticeSession, is_piano_key, key_name, note_name
from practice_global import GlobalKeyWatcher
from practice_hud import PracticeOverlay
from style import manager
from themes import mix
from widgets import AccentSlider, Button, Combo, SettingRow, Spin, Stat, field

_WHITE = frozenset(WHITE_KEYS)

#: One wording for the in-game rule: the game plays the keys, not the app.
_QUIET_IN_GAME = "Keys you press in the game stay silent here, because the game plays them."


def _readable_ink(fill: QColor) -> QColor:
    """Black or white text, whichever reads better on ``fill`` (WCAG-style luminance)."""
    luminance = 0.2126 * fill.redF() + 0.7152 * fill.greenF() + 0.0722 * fill.blueF()
    return QColor("#101216") if luminance > 0.55 else QColor("#ffffff")


class PressPulse:
    """One 1 -> 0 press value, shared by the key cap and the piano keys.

    With ``manager.animations`` off the value holds for a moment and jumps back,
    so a press still shows but nothing moves. Turning motion off during a press
    stops the fall at once.
    """

    def __init__(self, owner: QWidget) -> None:
        self._owner = owner
        self.t = 0.0
        self._anim = QVariantAnimation(owner)
        self._anim.setDuration(260)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._tick)
        self._anim.finished.connect(self.reset)
        self._timer = QTimer(owner)
        self._timer.setSingleShot(True)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self.reset)

    def begin(self) -> None:
        """Start the pulse at fully pressed."""
        self._timer.stop()
        self._anim.stop()
        self.t = 1.0
        self._owner.update()
        if manager.animations:
            self._anim.start()
        else:
            self._timer.start()

    def reset(self) -> None:
        """Let the press go."""
        self._timer.stop()
        self.t = 0.0
        self._owner.update()

    def stop(self) -> None:
        """Clear the pulse now; the caller repaints."""
        self._anim.stop()
        self._timer.stop()
        self.t = 0.0

    def is_moving(self) -> bool:
        """True while the smooth fall is running."""
        return self._anim.state() == QVariantAnimation.State.Running

    def motion_changed(self) -> None:
        """Stop a running fall when the user turns animations off."""
        if not manager.animations and self.is_moving():
            self._anim.stop()
            self._timer.start()

    def _tick(self, value) -> None:
        self.t = float(value)
        if not manager.animations and self.is_moving():
            self._anim.stop()
            self._timer.start()
        self._owner.update()


class KeyChips(QWidget):
    """The computer keys for the current step, drawn as caps."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._keys: tuple[str, ...] = ()
        self._done: set[str] = set()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(manager.metrics.px(132))
        self.setMaximumWidth(manager.metrics.px(320))
        manager.changed.connect(self._on_style)
        self._on_style()

    def _on_style(self) -> None:
        self.setFixedHeight(manager.metrics.px(44))
        self.update()

    def set_keys(self, keys: tuple[str, ...], done: set[str] | None = None) -> None:
        self._keys = tuple(keys)
        self._done = set(done or ())
        label = "Press " + "  ".join(key_name(key) for key in self._keys) if self._keys \
            else "The keys to press appear here."
        self.setAccessibleName(label)
        self.setToolTip(label if self._keys else "")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        if not self._keys:
            p.setFont(manager.font("small"))
            p.setPen(qc(pal.dim))
            p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignLeft
                       | Qt.AlignmentFlag.AlignVCenter, "Keys appear here")
            p.end()
            return
        font = manager.font("body", mono=True, semibold=True)
        p.setFont(font)
        fm = QFontMetrics(font)
        x, height = 0.0, float(m.px(30))
        y = (self.height() - height) / 2
        for index, key in enumerate(self._keys):
            label = key_name(key)
            label = fm.elidedText(label, Qt.TextElideMode.ElideRight, m.px(96))
            chip = fm.horizontalAdvance(label) + m.px(18)
            if x + chip > self.width() - m.px(4):
                more = len(self._keys) - index
                p.setBrush(qc(pal.raised))
                p.setPen(QPen(qc(pal.border), 1))
                p.drawRoundedRect(QRectF(x, y, m.px(42), height), m.px(6), m.px(6))
                p.setPen(qc(pal.dim))
                p.drawText(QRectF(x, y, m.px(42), height), Qt.AlignmentFlag.AlignCenter,
                           f"+{more}")
                break
            done = key in self._done
            fill = qc(pal.ok if done else pal.accent_soft)
            p.setBrush(fill)
            p.setPen(QPen(qc(pal.ok if done else pal.accent), 1))
            p.drawRoundedRect(QRectF(x, y, chip, height), m.px(6), m.px(6))
            p.setPen(_readable_ink(fill) if done else qc(pal.text))
            p.drawText(QRectF(x, y, chip, height), Qt.AlignmentFlag.AlignCenter, label)
            x += chip + m.px(6)
        p.end()


class KeyCap(QWidget):
    """The computer key you pressed last, drawn as a key cap above the piano."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = ""
        self._pulse = PressPulse(self)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("No computer key pressed yet")
        manager.changed.connect(self._on_style)
        self._on_style()

    def _on_style(self) -> None:
        self.setFixedHeight(manager.metrics.px(30))
        self._fit()
        self._pulse.motion_changed()
        self.update()

    def _fit(self) -> None:
        """Width follows the label, with room for the tallest single key."""
        m = manager.metrics
        fm = QFontMetrics(manager.font("caption", mono=True, semibold=True))
        text = self._text or "K"
        self.setFixedWidth(max(m.px(46), fm.horizontalAdvance(text) + m.px(22)))

    def label(self) -> str:
        """The key cap text, e.g. ``K`` or ``SHIFT+C``."""
        return self._text

    def press(self, key: str) -> None:
        """Show ``key`` pressed, then let the cap spring back."""
        text = key_name(key).upper()
        if text != self._text:
            self._text = text
            self._fit()
        self.setAccessibleName(f"You pressed {text}")
        self._pulse.begin()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        t = self._pulse.t
        down = m.px(2) * t
        face = QRectF(self.rect()).adjusted(m.px(1), m.px(2) + down,
                                            -m.px(1), -m.px(5) + down)
        radius = m.r("control")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(mix(pal.bg, "#000000", 0.18)))
        p.drawRoundedRect(face.translated(0, m.px(3)), radius, radius)
        fill = QColor(mix(pal.raised, pal.accent, 0.55 * t))
        p.setBrush(fill)
        p.setPen(QPen(qc(mix(pal.border, pal.accent, t)), 1))
        p.drawRoundedRect(face, radius, radius)
        if t > 0:
            glow = QColor(pal.accent)
            glow.setAlphaF(0.35 * t)
            p.setPen(QPen(glow, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(face.adjusted(-0.5, -0.5, 0.5, 0.5), radius, radius)
        p.setFont(manager.font("caption", mono=True, semibold=True))
        p.setPen(_readable_ink(fill) if t > 0.15 else qc(pal.dim))
        p.drawText(face, Qt.AlignmentFlag.AlignCenter, self._text or "\u2014")
        p.end()


class PianoKeyboard(QWidget):
    """A painted 61-key piano that lights the keys of the current step.

    A click on a key plays that note; a click elsewhere gives it the keyboard
    focus, so the learner can also play on the computer keyboard. ``keyPressed``
    carries the character of every piano key pressed.
    """

    keyPressed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._next: tuple[str, ...] = ()
        self._done: set[str] = set()
        self._wrong = ""
        self._names = True
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.setInterval(360)
        self._flash.timeout.connect(self._clear_wrong)
        self._press_key = ""
        self._pulse = PressPulse(self)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Practice keyboard")
        self.setToolTip("Click a key, or click here and press the lit keys on your keyboard.")
        manager.changed.connect(self._on_style)
        self._on_style()

    def _on_style(self) -> None:
        self.setFixedHeight(manager.metrics.px(170))
        self._pulse.motion_changed()
        self.update()

    # ---- what to show -------------------------------------------------------

    def set_step(self, keys: tuple[str, ...], done: set[str] | None = None) -> None:
        """Light ``keys``; keys in ``done`` show as already pressed."""
        self._next = tuple(keys)
        self._done = set(done or ())
        self.update()

    def clear(self) -> None:
        """Remove every highlight."""
        self._next = ()
        self._done.clear()
        self._wrong = ""
        self._pulse.stop()
        self._press_key = ""
        self.update()

    def set_show_names(self, on: bool) -> None:
        """Show or hide the note name on the lit keys."""
        on = bool(on)
        if on != self._names:
            self._names = on
            self.update()

    def flash_wrong(self, key: str) -> None:
        """Flash one key in the danger colour for a moment."""
        self._wrong = key
        self._flash.start()
        self.update()

    def _clear_wrong(self) -> None:
        self._wrong = ""
        self.update()

    def press(self, key: str) -> None:
        """Show ``key`` pressed down for a moment, even when it is not a step."""
        if key not in CHROMATIC:
            return
        self._press_key = key
        self._pulse.begin()

    def pressed_key(self) -> str:
        """The key that looks pressed now, or ``""``."""
        return self._press_key if self._pulse.t > 0 else ""

    def _press_offset(self, key: str, black: bool) -> float:
        """How far the key face moves down while it is pressed."""
        if key != self._press_key or self._pulse.t <= 0:
            return 0.0
        return self._pulse.t * manager.metrics.px(4 if black else 6)

    def _draw_press_glow(self, p: QPainter, key: str, rect: QRectF) -> None:
        """A soft accent ring around the key while it is pressed."""
        if key != self._press_key or self._pulse.t <= 0:
            return
        glow = QColor(manager.palette.accent)
        glow.setAlphaF(0.5 * self._pulse.t)
        p.setPen(QPen(glow, manager.metrics.px(2)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), 4, 4)

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if event.button() == Qt.MouseButton.LeftButton:
            key = self._key_at(event.position())
            if key:
                self.keyPressed.emit(key)
        event.accept()

    def _key_at(self, point: QPointF) -> str:
        """The key under ``point``; black keys sit above the white ones."""
        rects = self._key_rects()
        for key in CHROMATIC:
            if key not in _WHITE and rects[key].contains(point):
                return key
        for key in CHROMATIC:
            if key in _WHITE and rects[key].contains(point):
                return key
        return ""

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.isAutoRepeat():
            event.accept()
            return
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                | Qt.KeyboardModifier.AltModifier
                                | Qt.KeyboardModifier.MetaModifier):
            super().keyPressEvent(event)          # Ctrl+F and friends are not notes
            return
        text = event.text()
        key = event.key()
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            # Caps Lock must not turn the natural keys into the black ones: the
            # sheet's lowercase letters are the white keys. A real Shift still does.
            letter = chr(key).lower()
            text = letter.upper() if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else letter
        if is_piano_key(text):
            self.keyPressed.emit(text)
            event.accept()
            return
        super().keyPressEvent(event)

    # ---- painting -----------------------------------------------------------

    def _key_rects(self) -> dict[str, QRectF]:
        """Every key's rectangle, white keys first, in pitch order."""
        width, height = float(self.width()), float(self.height())
        white_width = width / len(WHITE_KEYS)
        black_width, black_height = white_width * 0.62, height * 0.62
        rects: dict[str, QRectF] = {}
        white_index = 0
        for key in CHROMATIC:
            if key in _WHITE:
                rects[key] = QRectF(white_index * white_width, 0, white_width, height)
                white_index += 1
            else:
                rects[key] = QRectF(white_index * white_width - black_width / 2, 0,
                                    black_width, black_height)
        return rects

    def _fill(self, key: str, black: bool):
        pal = manager.palette
        if key == self._wrong:
            base = qc(pal.danger)
        elif key in self._next:
            base = qc(pal.ok if key in self._done else pal.accent)
        else:
            # A piano stays white and black in every theme: the keys must read at a glance.
            base = QColor("#15161a") if black else QColor("#f4f1ea")
        if (key == self._press_key and key not in self._next and key != self._wrong
                and self._pulse.t > 0):
            # In free play no key is lit, so the pressed key lights itself.
            base = QColor(mix(base.name(), pal.accent, 0.55 * self._pulse.t))
        return base

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rects = self._key_rects()
        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(qc(pal.border), 1))
        p.setBrush(qc(mix(pal.surface, pal.bg, 0.45)))
        p.drawRoundedRect(body, m.r("control"), m.r("control"))
        white_font = manager.font("caption", mono=True)
        small_font = manager.font("caption", mono=True, semibold=True)
        faces: dict[str, QRectF] = {}
        # White keys first, then the black keys on top of them, as on a real piano.
        for key in CHROMATIC:
            if key not in _WHITE:
                continue
            rect = rects[key]
            face = rect.adjusted(0.5, 0.5 + self._press_offset(key, False), -0.5, -0.5)
            faces[key] = face
            self._draw_press_glow(p, key, rect)
            p.setPen(QPen(QColor("#c9c5ba"), 1))
            p.setBrush(self._fill(key, False))
            p.drawRoundedRect(face, 3, 3)
        for key in CHROMATIC:
            if key in _WHITE:
                continue
            rect = rects[key]
            face = rect.adjusted(0.5, 0.5 + self._press_offset(key, True), -0.5, -0.5)
            faces[key] = face
            self._draw_press_glow(p, key, rect)
            p.setPen(QPen(QColor("#000000"), 1))
            p.setBrush(self._fill(key, True))
            p.drawRoundedRect(face, 2, 2)
        # Labels: the character to press on every key, and the note name on lit keys.
        for key in CHROMATIC:
            rect = faces[key]
            black = key not in _WHITE
            lit = key in self._next or key == self._wrong or key == self._press_key
            fill = self._fill(key, black)
            fg = _readable_ink(fill) if lit else QColor("#d9d6cc" if black else "#3b3f46")
            # The character sits at the bottom of each key, clear of the black keys' labels.
            if black:
                char_rect = QRectF(rect.left(), rect.top() + rect.height() * 0.60,
                                   rect.width(), rect.height() * 0.36)
            else:
                char_rect = QRectF(rect.left(), rect.top() + rect.height() * 0.80,
                                   rect.width(), rect.height() * 0.18)
            p.setFont(small_font if lit else white_font)
            p.setPen(fg)
            text = key                     # the prompt spells out Shift; the key is one character
            if (self._names and key in self._next and not black
                    and self.width() / len(WHITE_KEYS) >= 18):
                # Below the black keys (62 % of the height), so a black key never covers it.
                name_rect = QRectF(rect.left(), rect.top() + rect.height() * 0.64,
                                   rect.width(), rect.height() * 0.16)
                p.setFont(manager.font("caption", mono=True, semibold=True))
                p.drawText(name_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                           note_name(key))
                char_rect = QRectF(rect.left(), rect.top() + rect.height() * 0.80,
                                   rect.width(), rect.height() * 0.18)
                p.setFont(small_font)
                p.setPen(fg)
            p.drawText(char_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                       text)
        if self.hasFocus():
            draw_focus_ring(p, body.adjusted(1, 1, -1, -1), m.r("control"), pal.focus, 1.5)
        p.end()


class LibraryPicker(QDialog):
    """Pick a song from the Library without pasting its sheet."""

    def __init__(self, names: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Practice a library song")
        self.setMinimumSize(380, 420)
        self._names = sorted(names, key=str.casefold)
        lay = QVBoxLayout(self)
        manager.spaced(lay, 0, 1.5)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search songs")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        row.addStretch(1)
        self.cancel_btn = Button("Cancel", "close", variant="ghost")
        self.cancel_btn.clicked.connect(self.reject)
        self.choose_btn = Button("Practice", "practice", variant="primary")
        self.choose_btn.clicked.connect(self.accept)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.choose_btn)
        lay.addLayout(row)
        self._fill(self._names)

    def _fill(self, names: list[str]) -> None:
        self.list.clear()
        self.list.addItems(names)
        if names:
            self.list.setCurrentRow(0)

    def _filter(self, text: str) -> None:
        wanted = text.casefold().strip()
        self._fill([name for name in self._names if wanted in name.casefold()])

    def selected_name(self) -> str:
        item = self.list.currentItem()
        return item.text() if item is not None else ""


class PracticePage(QWidget):
    """The page the sidebar shows as *Practice*."""

    def __init__(self, win, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._win = win
        self._session = PracticeSession("")
        self._running = False
        self._sheet_total = 0
        self._title = ""
        self._records = practice_records.load(self._win._folder)
        self._loading = False
        self._overlay: PracticeOverlay | None = None
        self._game_active = False
        self._global = GlobalKeyWatcher()
        self._foreground_title = focus_guard.foreground_title
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setInterval(35)
        self._overlay_timer.timeout.connect(self._poll_global)
        self._build()
        target_edit = getattr(self._win, "focus_target", None)
        if target_edit is not None:
            target_edit.textChanged.connect(lambda _text: self._refresh_game_target())
        self._refresh_game_target()
        self.keyboard.set_show_names(self.names_check.isChecked())
        self._sheet_timer = QTimer(self)
        self._sheet_timer.setSingleShot(True)
        self._sheet_timer.setInterval(150)
        self._sheet_timer.timeout.connect(self._analyse_sheet)
        self.sheet_edit.textChanged.connect(self._on_sheet_changed)
        self._refresh_idle()
        self._refresh_record()

    # ---- construction -------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        manager.spaced(outer, 0, 0)
        inner = QWidget()
        body = QVBoxLayout(inner)
        manager.spaced(body, 0, 2)
        body.addWidget(self._build_sheet_card(), 0)
        main = QHBoxLayout()
        manager.spaced(main, 0, 2)
        left = QVBoxLayout()
        manager.spaced(left, 0, 2)
        left.addWidget(self._build_keyboard_card(), 0)
        left.addStretch(1)
        right = QVBoxLayout()
        manager.spaced(right, 0, 2)
        right.addWidget(self._build_progress_card(), 0)
        right.addWidget(self._build_records_card(), 0)
        right.addWidget(self._build_range_card(), 0)
        right.addWidget(self._build_aids_card(), 0)
        right.addStretch(1)
        main.addLayout(left, 3)
        main.addLayout(right, 2)
        body.addLayout(main, 1)
        body.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(inner)
        outer.addWidget(area)

    def _build_sheet_card(self) -> Card:
        card = Card("Song sheet", icon="note")
        self.sheet_edit = QPlainTextEdit()
        self.sheet_edit.setPlaceholderText("Paste a sheet here, or load one from the Library. "
                                           "Rests are skipped.")
        self.sheet_edit.setTabChangesFocus(True)
        self.sheet_edit.setMinimumHeight(manager.metrics.px(58))
        self.sheet_edit.setMaximumHeight(manager.metrics.px(68))
        self.sheet_edit.setAccessibleName("Practice sheet")
        card.add(self.sheet_edit, 1)
        self.source_label = QLabel("Paste a sheet, or load one from your Library.")
        self.source_label.setObjectName("hint")
        self.source_label.setWordWrap(False)
        self.source_label.setMinimumWidth(0)
        self.source_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        self.library_btn = Button("Library", "library")
        self.library_btn.setToolTip("Pick a song from your Library and practice it, without pasting")
        self.library_btn.clicked.connect(self.choose_library_song)
        self.use_play_btn = Button("From Play", "import")
        self.use_play_btn.setToolTip("Copy the sheet on the Play page here and start learning it")
        self.use_play_btn.clicked.connect(self.use_play_sheet)
        self.clear_btn = Button("Clear", "trash", variant="ghost")
        self.clear_btn.clicked.connect(self.sheet_edit.clear)
        self.start_btn = Button("Start practice", "play", variant="primary")
        self.start_btn.setToolTip("Start (or restart) this sheet from the first step of the range")
        self.start_btn.clicked.connect(self.start)
        row.addWidget(self.source_label, 1)
        for button in (self.library_btn, self.use_play_btn, self.clear_btn):
            row.addWidget(button)
        row.addWidget(self.start_btn)
        card.add(row)
        return card

    def _build_keyboard_card(self) -> Card:
        card = Card("Your turn", icon="practice")
        hero = QHBoxLayout()
        manager.spaced(hero, 0, 2)
        left = QVBoxLayout()
        manager.spaced(left, 0, 0.4)
        self.eyebrow = QLabel("READY")
        self.eyebrow.setObjectName("hint")
        left.addWidget(self.eyebrow)
        self.prompt_label = QLabel("Paste a sheet above.")
        self.prompt_label.setObjectName("display")
        self.prompt_label.setWordWrap(True)
        self.prompt_label.setMinimumHeight(manager.metrics.px(30))
        left.addWidget(self.prompt_label)
        self.meta_label = QLabel("No notes yet.")
        self.meta_label.setObjectName("hint")
        self.meta_label.setWordWrap(True)
        left.addWidget(self.meta_label)
        hero.addLayout(left, 1)
        self.key_chips = KeyChips()
        hero.addWidget(self.key_chips, 0, Qt.AlignmentFlag.AlignVCenter)
        card.add(hero)
        press_row = QHBoxLayout()
        manager.spaced(press_row, 0, 1)
        pressed_caption = QLabel("You pressed")
        pressed_caption.setObjectName("hint")
        press_row.addWidget(pressed_caption)
        self.pressed_cap = KeyCap()
        self.pressed_cap.setToolTip("The computer key you pressed last")
        press_row.addWidget(self.pressed_cap, 0, Qt.AlignmentFlag.AlignVCenter)
        press_row.addStretch(1)
        card.add(press_row)
        self.keyboard = PianoKeyboard()
        self.keyboard.keyPressed.connect(self._on_key)
        card.add(self.keyboard)
        self.play_hint = QLabel("Click any key on the piano to play and hear it.")
        self.play_hint.setObjectName("hint")
        self.play_hint.setWordWrap(True)
        card.add(self.play_hint)
        self.state_label = QLabel("")
        self.state_label.setObjectName("hint")
        self.state_label.setWordWrap(True)
        card.add(self.state_label)
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        self.listen_btn = Button("Listen", "play", variant="ghost")
        self.listen_btn.setToolTip("Play the current step through the speakers, then play it yourself")
        self.listen_btn.clicked.connect(self.listen)
        self.skip_btn = Button("", "chevron_right", variant="ghost")
        self.skip_btn.setAccessibleName("Skip step")
        self.skip_btn.setToolTip("Skip step: move on without counting a mistake")
        self.skip_btn.clicked.connect(self.skip)
        self.stop_btn = Button("", "stop", variant="ghost")
        self.stop_btn.setAccessibleName("Stop")
        self.stop_btn.setToolTip("Stop: end this pass and let the sheet be edited again")
        self.stop_btn.clicked.connect(self.stop)
        self.restart_btn = Button("", "repeat", variant="ghost")
        self.restart_btn.setAccessibleName("Restart")
        self.restart_btn.setToolTip("Restart: start this pass again from its first step")
        self.restart_btn.clicked.connect(self.restart)
        self.pick_game_btn = Button("Game", "search", variant="ghost")
        self.pick_game_btn.setAccessibleName("Pick game window")
        self.pick_game_btn.setToolTip("Pick the game window the Practice HUD listens to")
        self.pick_game_btn.clicked.connect(self._pick_game_window)
        for button in (self.listen_btn, self.skip_btn, self.stop_btn, self.restart_btn,
                       self.pick_game_btn):
            row.addWidget(button)
        row.addStretch(1)
        self.move_btn = Button("Move HUD", "move", variant="ghost")
        self.move_btn.setAccessibleName("Move the game overlay")
        self.move_btn.setToolTip("Drag the Practice HUD where it does not cover the game keys")
        self.move_btn.clicked.connect(self._toggle_overlay_edit)
        row.addWidget(self.move_btn)
        card.add(row)
        sep = QFrame()
        sep.setObjectName("sep")
        sep.setFrameShape(QFrame.Shape.HLine)
        card.add(sep)
        self.game_row = SettingRow(
            "Practice over the game",
            "Show the next keys over Roblox. Use windowed or borderless mode; nothing is sent.")
        self.game_check = self.game_row.toggle
        self.game_row.setToolTip("If Roblox runs as administrator, start this app as administrator "
                                 "too, or Windows hides the keys from it.")
        card.add(self.game_row)
        return card

    def _build_progress_card(self) -> Card:
        card = Card("Your progress", icon="history")
        stats = QHBoxLayout()
        manager.spaced(stats, 0, 1)
        self.step_stat = Stat("Step", "0 / 0")
        self.accuracy_stat = Stat("Accuracy", "-")
        self.streak_stat = Stat("Streak", "0")
        self.best_stat = Stat("Best streak", "0")
        for stat in (self.step_stat, self.accuracy_stat, self.streak_stat, self.best_stat):
            stats.addWidget(stat)
        stats.addStretch(1)
        card.add(stats)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("hint")
        self.progress_label.setWordWrap(True)
        card.add(self.progress_label)
        return card

    def _build_records_card(self) -> Card:
        """The best finished pass for the Library song that is loaded."""
        card = Card("Practice records", icon="star")
        self.record_label = QLabel("Load a song from the Library to keep its best score.")
        self.record_label.setObjectName("hint")
        self.record_label.setWordWrap(True)
        card.add(self.record_label)
        self.record_clear_btn = Button("Clear record", "trash", variant="ghost")
        self.record_clear_btn.setToolTip("Forget this song's best score; the sheet is not changed")
        self.record_clear_btn.clicked.connect(self.clear_record)
        card.add(self.record_clear_btn)
        return card

    def _build_range_card(self) -> Card:
        card = Card("Range", icon="repeat")
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        self.from_spin = Spin()
        self.to_spin = Spin()
        for spin in (self.from_spin, self.to_spin):
            spin.setRange(1, 1)
            spin.setValue(1)
            spin.setKeyboardTracking(False)
        row.addWidget(field("First", self.from_spin), 1)
        row.addWidget(field("Last", self.to_spin), 1)
        card.add(row)
        self.whole_btn = Button("Whole song", "queue", variant="ghost")
        self.whole_btn.setToolTip("Teach every step of the sheet")
        self.whole_btn.clicked.connect(self._whole_song)
        card.add(self.whole_btn)
        self.from_spin.setToolTip("Steps count notes, not rests")
        self.to_spin.setToolTip("Steps count notes, not rests; one hard part can repeat on its own")
        return card

    def _build_aids_card(self) -> Card:
        card = Card("Learning aids", icon="tune")
        volume_row = QHBoxLayout()
        manager.spaced(volume_row, 0, 1)
        volume_cap = QLabel("Volume")
        volume_cap.setObjectName("hint")
        volume_row.addWidget(volume_cap)
        self.volume_slider = AccentSlider()
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setToolTip("Practice sound level; Retro uses the same setting")
        volume_row.addWidget(self.volume_slider, 1)
        self.volume_label = QLabel("70%")
        self.volume_label.setObjectName("hint")
        self.volume_label.setMinimumWidth(manager.metrics.px(34))
        volume_row.addWidget(self.volume_label)
        self.sound_test_btn = Button("Test sound", variant="secondary", size="sm")
        self.sound_test_btn.setToolTip("Play a test chord; raises the Volume if it is 0")
        self.sound_test_btn.clicked.connect(self._test_sound)
        volume_row.addWidget(self.sound_test_btn)
        card.add(volume_row)
        self.volume_slider.installEventFilter(self)
        self.audio_hint = QLabel("")
        self.audio_hint.setObjectName("hint")
        self.audio_hint.setWordWrap(True)
        self.audio_hint.setVisible(False)
        card.add(self.audio_hint)
        self.volume_slider.valueChanged.connect(self._on_practice_volume)
        self._volume_source = None
        self._audio_error = ""
        self.keys_hint = QLabel("Every key you press in the app sounds, right or wrong; a wrong "
                                f"key is softer. {_QUIET_IN_GAME} Volume 0 is silent.")
        self.keys_hint.setObjectName("hint")
        self.keys_hint.setWordWrap(True)
        card.add(self.keys_hint)
        sound_row = QHBoxLayout()
        manager.spaced(sound_row, 0, 1)
        sound_cap = QLabel("Piano sound")
        sound_cap.setObjectName("hint")
        sound_row.addWidget(sound_cap)
        self.sound_combo = Combo()
        self.sound_combo.setToolTip("Pick a key folder (a soundfont); Retro plays the "
                                    "built-in sound")
        self.sound_combo.setMinimumWidth(manager.metrics.px(84))
        self.sound_combo.setMaximumWidth(manager.metrics.px(190))
        self.sound_combo.setVisible(False)
        self.sound_combo.currentIndexChanged.connect(self._on_sound_choice)
        sound_row.addWidget(self.sound_combo)
        self.sound_label = QLabel("Retro")
        self.sound_label.setObjectName("hint")
        self.sound_label.setWordWrap(True)
        sound_row.addWidget(self.sound_label, 1)
        card.add(sound_row)
        sound_buttons = QHBoxLayout()
        manager.spaced(sound_buttons, 0, 1)
        self.sound_folder_btn = Button("Folder", variant="secondary", size="sm")
        self.sound_folder_btn.setToolTip("Open the folder where your key samples or piano file go")
        self.sound_folder_btn.clicked.connect(self._open_sound_folder)
        self.sound_reload_btn = Button("Reload", "refresh", variant="secondary", size="sm")
        self.sound_reload_btn.setToolTip("Read the sound folder again: use its recorded keys or "
                                         "copy its piano tone")
        self.sound_reload_btn.clicked.connect(self._reload_piano_sound)
        self.sound_default_btn = Button("Use Retro", variant="ghost", size="sm")
        self.sound_default_btn.setToolTip("Use the built-in piano; this choice is saved for the "
                                          "next start")
        self.sound_default_btn.clicked.connect(self._use_studio_sound)
        for button in (self.sound_folder_btn, self.sound_reload_btn, self.sound_default_btn):
            sound_buttons.addWidget(button)
        sound_buttons.addStretch(1)
        card.add(sound_buttons)
        self.sound_hint = QLabel("")
        self.sound_hint.setObjectName("hint")
        self.sound_hint.setWordWrap(True)
        card.add(self.sound_hint)
        self._sound_reader = None
        self._sound_token = 0
        self._sound_loader = None
        self._sound_combo_busy = True
        self._sound_sets = []
        self._known_sounds = self._load_known_sounds()
        piano_sound.changed_signal().connect(self._on_sound_name_changed)
        _path, self._sound_profile = piano_sound.current()
        loader = piano_sound.active_loader()
        if loader is not None:
            self._attach_loader(loader)
        self._rebuild_sound_menu()
        self._remember_sound_sets()
        self._refresh_sound()
        self.auto_row = SettingRow("Listen to each step")
        self.auto_row.setToolTip("Hear the next step when it appears")
        self.auto_check = self.auto_row.toggle
        card.add(self.auto_row)
        self.names_row = SettingRow("Show note names")
        self.names_row.setToolTip("Write the note name on each lit white key")
        self.names_check = self.names_row.toggle
        card.add(self.names_row)
        prefs = getattr(self._win, "_prefs", None)
        for check, key, default in ((self.auto_check, "practice/auto_listen", False),
                                    (self.names_check, "practice/show_names", True),
                                    (self.game_check, "practice/game_hud", False)):
            check.setChecked(prefs.flag(key, default) if prefs is not None else default)
            if check is self.game_check:
                check.toggled.connect(self._toggle_game_hud)
            else:
                check.toggled.connect(lambda on, k=key: self._toggle_aid(k, on))
        self._refresh_audio_hint()
        return card

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._connect_volume()
        if not self._running and not self.sheet_edit.hasFocus():
            self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """After a Volume drag, put the keys back under the learner's fingers."""
        if obj is self.volume_slider and event.type() == QEvent.Type.MouseButtonRelease:
            self._return_keyboard_focus()
        return super().eventFilter(obj, event)

    def _return_keyboard_focus(self) -> None:
        """Put the keys back under the learner's fingers unless the sheet is being edited."""
        if self.isVisible() and not self.sheet_edit.hasFocus():
            self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)

    def _connect_volume(self) -> None:
        """Link to the Studio volume once the page is shown."""
        studio = getattr(self._win, "volume_slider", None)
        if studio is None or studio is self._volume_source:
            return
        self._volume_source = studio
        self.volume_slider.setValue(studio.value())
        studio.valueChanged.connect(self._sync_volume)

    def _sync_volume(self, value: int) -> None:
        """Follow the Studio volume slider without echoing the change back."""
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(int(value))
        self.volume_slider.blockSignals(False)
        self.volume_label.setText(f"{int(value)}%")
        self._refresh_audio_hint()

    def _on_practice_volume(self, value: int) -> None:
        """Use one volume for Practice and the Preview synth."""
        self.volume_label.setText(f"{int(value)}%")
        self._refresh_audio_hint()
        studio = getattr(self._win, "volume_slider", None)
        if studio is not None:
            studio.setValue(int(value))          # its on_volume saves and applies the level
            return
        audio = getattr(self._win, "_audio", None)
        if audio is not None:
            audio.set_volume(value / 100.0)
        prefs = getattr(self._win, "_prefs", None)
        if prefs is not None:
            prefs.set_text("audio/volume", str(int(value)))

    def _toggle_aid(self, key: str, on: bool) -> None:
        """Save a learning-aid switch and keep the keys on the piano after the click."""
        prefs = getattr(self._win, "_prefs", None)
        if prefs is not None:
            prefs.set_flag(key, on)
        if key == "practice/show_names":
            self._redraw_names()
        self._return_keyboard_focus()

    def game_target(self) -> str:
        """The game window title the Practice HUD must see in front."""
        edit = getattr(self._win, "focus_target", None)
        return edit.text().strip() if edit is not None else ""

    def _refresh_game_target(self) -> None:
        """Say which game the HUD listens to, or that one must be picked."""
        target = self.game_target()
        if target:
            self.game_row.hint.setText(
                f"Reads keys only while a window titled '{target}' has the focus. Nothing is "
                f"sent. {_QUIET_IN_GAME}")
        else:
            self.game_row.hint.setText(
                "Pick the game window first; then the keys you press there show here. Nothing is sent.")
            if self._running and self.game_check.isChecked():
                self._end_game_mode()
                self._set_state("Practice HUD is off: pick the game window with Game, then try again.")

    def _pick_game_window(self) -> None:
        """Open the existing game-window picker from the Practice page."""
        picker = getattr(self._win, "pick_focus_window", None)
        if picker is None:
            self._set_state("Open Play > Game focus and pick the game window first.")
            return
        picker()
        self._refresh_game_target()
        if self._running and self.game_check.isChecked() and self.game_target():
            self._start_game_mode()
            self._set_state(f"Practice HUD follows '{self.game_target()}'. Nothing is sent. "
                            f"{_QUIET_IN_GAME}")
        self._return_keyboard_focus()

    def _toggle_game_hud(self, on: bool) -> None:
        """Show or hide the always-on-top Practice HUD during a pass."""
        if on and not self.game_target():
            self.game_check.blockSignals(True)
            self.game_check.setChecked(False)
            self.game_check.blockSignals(False)
            self._refresh_game_target()
            self._set_state("Pick the game window first: press Game, then turn on the HUD.")
            self._return_keyboard_focus()
            return
        prefs = getattr(self._win, "_prefs", None)
        if prefs is not None:
            prefs.set_flag("practice/game_hud", on)
        if not self._running:
            self._end_game_mode()
            self._return_keyboard_focus()
            return
        if on:
            self._start_game_mode()
            self._set_state(f"Practice HUD on. {_QUIET_IN_GAME}")
        else:
            self._end_game_mode()
        self._return_keyboard_focus()

    def _ensure_overlay(self) -> PracticeOverlay:
        if self._overlay is None:
            self._overlay = PracticeOverlay()
            self._overlay.restore(self._win._settings)
            self._overlay.geometry_changed.connect(
                lambda: self._overlay.save(self._win._settings))
        return self._overlay

    def _start_game_mode(self) -> None:
        """Show the overlay and start reading keys the game receives."""
        if not self._running:
            return
        if not self.game_target():
            self._end_game_mode()
            self._set_state("Pick the game window first: press Game, then start practice again.")
            return
        overlay = self._ensure_overlay()
        overlay.set_edit_mode(False)
        self.move_btn.setText("Move HUD")
        overlay.show()
        overlay.raise_()
        self._sync_overlay()
        self._global.reset()
        self._overlay_timer.start()
        self._game_active = True

    def _end_game_mode(self) -> None:
        self._overlay_timer.stop()
        self._game_active = False
        self._global.reset()
        if self._overlay is not None:
            self._overlay.set_edit_mode(False)
            self._overlay.hide()
        self.move_btn.setText("Move HUD")

    def _poll_global(self) -> None:
        """Feed keys pressed into another window to the same lesson."""
        target = self.game_target()
        if not (self._running and self.game_check.isChecked() and target):
            self._overlay_timer.stop()
            return
        if self._win.isActiveWindow():
            return                           # the page's own keyboard already got the key
        if not focus_guard.title_matches(target, self._foreground_title()):
            return                           # another app has the focus: do not score its keys
        for key in self._global.poll():
            self._on_key(key, from_game=True)

    def _sync_overlay(self) -> None:
        """Put the remaining keys and the score on the game overlay."""
        overlay = self._overlay
        if overlay is None or not overlay.isVisible() or not self._running:
            return
        step = self._session.current
        if step is None:
            return
        remaining = self._session.remaining_keys or step.keys
        stats = f"{self._session.accuracy_text}  \u00b7  streak {self._session.streak}"
        overlay.set_prompt(" + ".join(note_name(k) for k in remaining),
                           [key_name(k) for k in remaining], self._session.step_text, stats,
                           self._title or "Practice")

    def _flash_overlay(self, kind: str) -> None:
        if self._overlay is not None and self._overlay.isVisible():
            self._overlay.flash(kind)

    def _toggle_overlay_edit(self) -> None:
        if not self._running or not self.game_check.isChecked() or self._overlay is None:
            self._set_state("Turn on Practice over the game, start a pass, then move the overlay.")
            return
        on = not self._overlay.edit_mode
        self._overlay.set_edit_mode(on)
        self.move_btn.setText("Done" if on else "Move HUD")
        self._set_state("Drag the overlay where you want it, then press Done moving."
                        if on else "Overlay placed. Press the keys in the game.")

    def shutdown(self) -> None:
        """Stop the poller and close the parentless overlay when the window closes."""
        self._overlay_timer.stop()
        self._global.reset()
        if self._overlay is not None:
            self._overlay.close()
            self._overlay.deleteLater()
            self._overlay = None

    # ---- sheet and range ----------------------------------------------------

    def load_sheet(self, text: str, title: str = "") -> None:
        """Put a sheet in the editor (the analysis runs on the usual short delay)."""
        self._title = str(title or "")
        self._refresh_record()
        self.source_label.setText(f"Library: {self._title}" if self._title
                                  else "Pasted sheet. Press Start practice when you are ready.")
        self._loading = True
        self.sheet_edit.setPlainText(text)
        self._loading = False
        self.sheet_edit.moveCursor(QTextCursor.MoveOperation.Start)

    def choose_library_song(self) -> None:
        """Open the Library list and let the learner pick a song to practice."""
        names = self._win.practice_library_names()
        if not names:
            self._set_state("The Library is empty. Add songs on the Library page, or paste a sheet.")
            return
        dialog = LibraryPicker(names, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_name():
            self._win.practice_song(dialog.selected_name())

    def use_play_sheet(self) -> None:
        """Copy the Play page's active sheet here, unless it is only a template."""
        from ui import DEFAULT_TABS, is_placeholder
        text = self._win.editor.toPlainText()
        if is_placeholder(text) or text.strip() == DEFAULT_TABS[0].strip():
            self._set_state("The Play sheet is a template. Paste a sheet here, or load a song "
                            "first.")
            return
        self.load_sheet(text)
        self._set_state("Play sheet loaded. Press Start practice when you are ready.")

    def _on_sheet_changed(self) -> None:
        if self._running:
            self._end_game_mode()
        if not self._loading:                   # a person edited or cleared the loaded song
            self._title = ""
            self._refresh_record()
            self.source_label.setText(
                "Pasted sheet. Press Start practice when you are ready."
                if self.sheet_edit.toPlainText().strip()
                else "Paste a sheet, or load one from your Library.")
        if self._running:                       # the lesson no longer matches the text
            self._running = False
            self._session = PracticeSession("")
            self.keyboard.clear()
            self._set_buttons(False)            # unlock the sheet now, not after the 150 ms analysis
        self._sheet_timer.start()

    def _analyse_sheet(self) -> None:
        probe = PracticeSession(self.sheet_edit.toPlainText())
        old_total, old_to = self._sheet_total, self.to_spin.value()
        self._sheet_total = probe.sheet_total
        top = max(1, probe.sheet_total)
        for spin in (self.from_spin, self.to_spin):
            spin.setMaximum(top)
        if probe.sheet_total:
            self.from_spin.setValue(min(self.from_spin.value(), top))
            keep = old_to if (old_total and old_to < old_total) else top
            self.to_spin.setValue(max(self.from_spin.value(), keep))
        else:
            self.from_spin.setValue(1)
            self.to_spin.setValue(1)
        if self._running:                       # a late analysis must not end a started pass
            return
        self._session = probe
        self._refresh_idle()

    def is_running(self) -> bool:
        """True while a practice pass waits for the learner."""
        return self._running

    def _whole_song(self) -> None:
        self.from_spin.setValue(1)
        self.to_spin.setValue(max(1, self._sheet_total))
        if not self._running:
            self._set_state("The whole sheet is selected. Press Start practice.")

    # ---- the pass -----------------------------------------------------------

    def start(self) -> None:
        """Start a fresh pass over the range in the Range card."""
        self._sheet_timer.stop()
        text = self.sheet_edit.toPlainText()
        if not text.strip():
            self._set_state("Paste a sheet first; then Start practice.")
            return
        session = PracticeSession(text, self.from_spin.value(), self.to_spin.value())
        if not session.total:
            self._set_state("This sheet has no playable notes. Check the sheet, then try again.")
            return
        self._win.stop()                        # no run (and no count-in) may send a key now
        self._session = session
        self._running = True
        self._refresh_audio_hint()
        if getattr(self._win, "_audio", None) is not None:
            self._ensure_audio()                 # open the sink before the first key, not on it
        self._show_current()
        warning = self.audio_hint.text()
        self._set_state(f"Press the lit keys. {warning}" if warning
                        else "Press the lit keys. Wrong keys do not move on: try again, or Listen.")
        self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)
        if self.game_check.isChecked():
            if self.game_target():
                self._start_game_mode()
                self._set_state(f"Practice HUD follows the game. {_QUIET_IN_GAME}")
            else:
                game_note = "Practice is ready. Press Game to pick the game window for the HUD."
                self._set_state(f"{game_note} {warning}" if warning else game_note)
        self._warm_async()
        if self.auto_check.isChecked():
            QTimer.singleShot(120, self._listen_if_running)

    def stop(self) -> None:
        """End the pass, keep its score and let the sheet be edited again."""
        if not self._running:
            return
        self._running = False
        self._end_game_mode()
        self.keyboard.clear()
        self.key_chips.set_keys(())
        self.eyebrow.setText("STOPPED")
        self._set_buttons(False)
        self._set_state("Practice stopped. Press any key to play it, or Start practice again.")
        self._return_keyboard_focus()

    def restart(self) -> None:
        """Start the same range again (or simply start when nothing is running)."""
        if not self._running:
            self.start()
            return
        self._session.restart()
        self._show_current()
        self._set_state("Restarted. Press the lit keys.")
        self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)

    def skip(self) -> None:
        """Move past a step without counting it wrong."""
        if not self._running:
            return
        step = self._session.skip()
        if step is None:
            return
        if self._session.finished:
            self._finish()
            return
        self._show_current()
        self._set_state(f"Skipped {step.note_text}. Next step.")
        self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)

    def listen(self) -> None:
        """Play the current step through the synth."""
        step = self._session.current if self._running else None
        if step is None:
            self._set_state("Press Start practice first, then Listen plays the step.")
            return
        mixer = self._ensure_audio()
        if mixer is None:
            self._set_state(self.audio_hint.text()
                            or "No audio output; use the lit keys and the note names instead.")
            self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        for position, key in enumerate(step.keys):
            if is_piano_key(key):
                # The lead note is loud (H); the rest of a chord is soft (L).
                self._play_key(key, gain=0.9, hold=1.1,
                               velocity=1.0 if position == 0 else 0.7)
        self._set_state(f"Listen: {step.note_text}. Now play it yourself.")
        self.keyboard.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_key(self, key: str, *, from_game: bool = False) -> None:
        """Score a key; a key read from the game is not played again by the app.

        The game already plays every note you press there, so sounding it here
        too doubled each note. Keys pressed or clicked in this window still
        sound, and Listen still plays a step on purpose.
        """
        self.pressed_cap.press(key)
        self.keyboard.press(key)
        if not self._running:
            self._free_play(key)
            return
        result = self._session.press(key)
        if result.ignored:
            return
        if result.wrong:
            if not from_game:
                self._play_key(key, gain=0.7, hold=0.7, velocity=0.3)
            self.keyboard.flash_wrong(key)
            self._flash_overlay("danger")
            step = self._session.current
            if step is not None:
                self._set_state(f"Not {note_name(key)}. The lit keys are {step.note_text}: "
                                f"press {step.key_text}.")
            self._sync_overlay()
            return
        if result.repeated:
            if not from_game:
                self._play_key(key, gain=0.6, hold=0.6, velocity=0.3)
            self._set_state(f"{note_name(key)} is already down. Press the other lit keys.")
            return
        if not from_game:
            step = self._session.current
            lead = step is not None and bool(step.keys) and key == step.keys[0]
            # A chord's lead key is loud (H); its other keys are soft (L).
            self._play_key(key, velocity=1.0 if lead else 0.7)
        self._flash_overlay("ok")
        if result.completed:
            if self._session.finished:
                self._finish()
                return
            self._show_current()
            self._set_state("Correct! Next step.")
            if self.auto_check.isChecked():
                QTimer.singleShot(90, self._listen_if_running)
            return
        step = self._session.current
        if step is not None:
            self.keyboard.set_step(step.keys, self._session.done)
            self.key_chips.set_keys(step.keys, self._session.done)
            still = " + ".join(note_name(k) for k in self._session.remaining_keys)
            self._set_state(f"Good. {len(self._session.done_keys)} of {step.size} keys. "
                            f"Still need {still}.")
            self._refresh_stats()
            self._sync_overlay()

    def _listen_if_running(self) -> None:
        # The automatic aid is off in game mode: there the game is the only sound,
        # and the Listen button still plays a step when the learner asks for it.
        if self._running and not self._game_active:
            self.listen()

    def _free_play(self, key: str) -> None:
        """Sound any key while no pass runs, so the page also works as a piano."""
        self._play_key(key, gain=0.9, hold=1.4)
        name = note_name(key)
        self.eyebrow.setText("FREE PLAY")
        self.prompt_label.setText(name)
        self.meta_label.setText("Click a key or press a computer key.")
        if self.volume_slider.value() <= 0:
            self._set_state(f"{name}. Volume is 0: move the Volume slider up to hear it.")
        elif self._audio_error:
            self._set_state(f"{name}. {self._audio_error}")
        elif self._sheet_total:
            self._set_state(f"{name}. Press Start practice to follow the sheet, step by step.")
        else:
            self._set_state(f"{name}. Free play: every key sounds. Paste a sheet to start a lesson.")

    # ---- the piano's tone --------------------------------------------------

    _SOUND_TIP = ("Put a folder of key samples (for example A4vH.flac), a SoundFont file "
                  "(.sf2), an SFZ file (.sfz) or one piano recording in the sound folder, "
                  "then click Reload. Each key then plays the nearest recorded key; a "
                  "SoundFont or SFZ file uses its piano samples; one recording gives its "
                  "tone to the whole piano.")
    _FORMATS = "MP3, WAV, OGG, FLAC, M4A, AAC, OPUS, a SoundFont (SF2) or an SFZ file"

    def _sound_mixer(self):
        """The mixer the page speaks through, or ``None`` without audio."""
        audio = getattr(self._win, "_audio", None)
        return getattr(audio, "mixer", None) if audio is not None else None

    def _sound_samples(self) -> int:
        """How many keys already have a recorded sample."""
        mixer = self._sound_mixer()
        counter = getattr(mixer, "sample_count", None) if mixer is not None else None
        return int(counter()) if callable(counter) else 0

    def _sound_choice(self) -> str:
        """The saved choice: ``studio``, a key folder's name, or empty for the best set."""
        prefs = getattr(self._win, "_prefs", None)
        if prefs is None:
            return ""
        try:
            return str(prefs.text("sound/set", "") or "")
        except Exception:
            return ""

    def _save_sound_choice(self, name: str) -> None:
        """Remember the chosen sound for the next start."""
        prefs = getattr(self._win, "_prefs", None)
        if prefs is not None:
            prefs.set_text("sound/set", name)

    def _select_sound_choice(self, name: str) -> None:
        """Show the active sound in the picker without starting it again."""
        self._sound_combo_busy = True
        try:
            index = self.sound_combo.findData(name)
            if index >= 0:
                self.sound_combo.setCurrentIndex(index)
        finally:
            self._sound_combo_busy = False

    def _rebuild_sound_menu(self, sets=None) -> None:
        """List the old piano and every key folder (a soundfont) in the picker."""
        self._sound_sets = piano_sound.find_sample_sets() if sets is None else list(sets)
        self._sound_combo_busy = True
        try:
            self.sound_combo.clear()
            self.sound_combo.addItem("Retro", piano_sound.STUDIO)
            for found in self._sound_sets:
                self.sound_combo.addItem(found.name, found.name)
            index = self.sound_combo.findData(piano_sound.active_name())
            self.sound_combo.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self._sound_combo_busy = False
        self.sound_combo.setVisible(bool(self._sound_sets))
        self._refresh_sound()          # the label must match the saved sound at once

    def _on_sound_choice(self, index: int) -> None:
        """The user picked the old piano or another key folder."""
        if self._sound_combo_busy or index < 0:
            return
        name = self.sound_combo.itemData(index)
        if not isinstance(name, str):
            return
        self.choose_sound(name)

    def choose_sound(self, name: str) -> None:
        """Use a sound chosen on another page (the Preview card)."""
        if not isinstance(name, str) or not name.strip():
            return
        name = name.strip()
        if name == piano_sound.STUDIO:
            self._use_studio_sound()
            return
        found = next((s for s in self._sound_sets if s.name == name), None)
        if found is None:
            sets = piano_sound.find_sample_sets()
            self._rebuild_sound_menu(sets)
            found = next((s for s in sets if s.name == name), None)
        if found is not None:
            self._start_samples(found)

    def _on_sound_name_changed(self, name: str) -> None:
        """The Preview card picked a sound: show the same one here."""
        self._select_sound_choice(name)
        if self._sound_mixer() is not None:
            self._refresh_sound()

    def _show_tone(self, message: str = "") -> None:
        """Write the label from the tone this page applied (not from the file on disk)."""
        if self._sound_profile is not None:
            self.sound_label.setText(f'Matched to "{self._sound_profile.source}"')
        else:
            self.sound_label.setText("Retro")
        self.sound_hint.setText(message)
        self.sound_hint.setVisible(bool(message))

    def _sound_hint_text(self, text: str) -> None:
        self.sound_hint.setText(text)
        self.sound_hint.setVisible(bool(text))

    def _active_set(self):
        """The set the picker shows as active, or ``None``."""
        name = piano_sound.active_name()
        for found in self._sound_sets:
            if found.name == name:
                return found
        return None

    def _using_label(self, count: int) -> str:
        """The label for a working recorded-key bank (a SoundFont or SFZ keeps its name)."""
        active = self._active_set()
        if active is not None and active.soundfont:
            return f"Using {active.name} ({count} of {piano_sound.KEY_COUNT} keys)"
        return f"Using key samples ({count} of {piano_sound.KEY_COUNT} keys)"

    def _tell_window(self, method: str) -> None:
        """Call a window method when the page has one."""
        fn = getattr(self._win, method, None)
        if callable(fn):
            try:
                fn()
            except RuntimeError:                     # the window is closing
                pass

    def _bad_soundfont_text(self) -> str:
        """Name the newest broken SoundFont or SFZ file and say why it cannot be read."""
        checker = getattr(piano_sound, "invalid_soundfont", None)
        problem = checker() if callable(checker) else None
        if problem is None:
            return ""
        name, label, reason = problem
        return f'"{name}" could not be read as {label}. {reason}'

    def _refresh_sound(self, message: str = "") -> None:
        """Show the active tone and what the learner can do next."""
        path, _cached = piano_sound.current()
        count = self._sound_samples()
        loader = self._sound_loader or piano_sound.active_loader()
        if loader is not None and loader.running:
            self.sound_label.setText(f"Loading key samples: {loader.done} of {loader.total}")
            self._sound_hint_text(message or (
                "The app reads every key first, then switches to the new sound in one "
                "step."))
            return
        if count:
            active = self._active_set()
            self.sound_label.setText(self._using_label(count))
            if active is not None and active.soundfont:
                self._sound_hint_text(message or (
                    f"Each piano key plays the matching sample from your "
                    f"{active.soundfont_kind}. Use Retro to play the built-in sound instead."))
            else:
                self._sound_hint_text(message or (
                    "Each piano key plays the matching sample from your folder. Use Retro "
                    "to play the built-in sound instead."))
            return
        if self._sound_profile is not None:
            self.sound_label.setText(f'Matched to "{self._sound_profile.source}"')
            if path is not None and path.name != self._sound_profile.source:
                text = message or f'Found "{path.name}". Click Reload to match that file instead.'
            else:
                text = message or ("Retro uses that tone. Use Retro to go back "
                                   "to the built-in one.")
        elif path is not None:
            self.sound_label.setText("Retro")
            text = message or f'Found "{path.name}". Click Reload to match its tone.'
        else:
            self.sound_label.setText("Retro")
            others = piano_sound.other_files()
            problem = self._bad_soundfont_text()
            if others:
                text = message or (f'"{others[0].name}" is not an audio file. Use {self._FORMATS}.')
            elif problem:
                text = message or problem
            else:
                text = message or self._SOUND_TIP
        self._sound_hint_text(text)

    def _open_sound_folder(self) -> None:
        """Make the drop folder and show it in the file manager."""
        piano_sound.ensure_folder()
        if not paths.open_folder(piano_sound.folder()):
            self._refresh_sound(f"Could not open {piano_sound.folder()}. "
                                f"Put a piano file ({self._FORMATS}) in that folder.")
            return
        self._refresh_sound()

    def _attach_loader(self, loader) -> None:
        """Follow one sample loader (the app's, or one this page started)."""
        if loader is self._sound_loader:
            return
        self._sound_loader = loader
        loader.progress.connect(self._sample_progress)
        loader.ready.connect(self._sample_ready)
        loader.failed.connect(self._sample_failed)

    def _stop_preview_run(self) -> None:
        """Stop a Preview run before its keys are replaced (it must not play Retro)."""
        self._tell_window("cancel_pending_start")
        win = self._win
        engine = getattr(win, "_engine", None)
        if engine is None or getattr(engine, "state", STOPPED) == STOPPED:
            return
        stop = getattr(win, "stop", None)
        if callable(stop):
            stop()

    def _start_samples(self, sample_set) -> None:
        """Give every key the matching recorded key from the folder."""
        mixer = self._sound_mixer()
        if mixer is None:
            self._refresh_sound("No audio output. Check the Windows sound device.")
            return
        self._stop_preview_run()
        self._sound_token += 1                    # any tone read still running is stale now
        self._save_sound_choice(sample_set.name)
        piano_sound.set_active(sample_set.name)
        self._select_sound_choice(sample_set.name)
        self._mark_sounds_known()
        self._tell_window("begin_sound_wait")
        if self._sound_reader is not None:
            self._sound_reader.cancel()
            self._sound_reader = None
        if self._sound_loader is not None:
            self._sound_loader.cancel()
            self._sound_loader = None
        piano_sound.cancel_samples()
        cached = piano_sound.load_sample_cache(mixer, sample_set)
        if cached:
            self._sample_ready(cached)             # instant: the keys were converted before
            return
        loader = piano_sound.SampleLoader(mixer, self)
        self._attach_loader(loader)
        self._sound_loading("Loading key samples...")
        if not loader.start(sample_set):
            self.sound_reload_btn.setEnabled(True)
            self.sound_default_btn.setEnabled(True)
            self._tell_window("end_sound_wait")

    def _sound_loading(self, text: str) -> None:
        """Show a load in progress and lock the buttons that start another sound."""
        self.sound_label.setText(text)
        self.sound_hint.setText("The app reads every key first, then switches to the new sound "
                                "in one step. The first load can take a few seconds; later "
                                "starts are quick.")
        self.sound_hint.setVisible(True)
        self.sound_reload_btn.setEnabled(False)
        self.sound_default_btn.setEnabled(False)
        self._refresh_preview_status()

    def _sample_progress(self, done: int, total: int) -> None:
        """Show how many keys have their sample already."""
        self._sound_loading(f"Loading key samples: {done} of {total}")

    def _sample_ready(self, count: int) -> None:
        """Every key that could be read now plays its sample."""
        self.sound_reload_btn.setEnabled(True)
        self.sound_default_btn.setEnabled(True)
        self._sound_profile = None
        count = int(count)
        self.sound_label.setText(self._using_label(count))
        missing = piano_sound.KEY_COUNT - count
        if missing > 0:
            errors = getattr(self._sound_loader, "errors", None) or []
            first = f' First: "{errors[0]}".' if errors else ""
            self.sound_hint.setText(
                f"{missing} key{'s' if missing != 1 else ''} use Retro because "
                f"the files could not be read.{first} Retro is the built-in sound.")
        else:
            errors = getattr(self._sound_loader, "errors", None) or []
            active = self._active_set()
            if errors:
                self.sound_hint.setText(
                    f"61 keys use your samples. {len(errors)} soft key file"
                    f"{'s' if len(errors) != 1 else ''} could not be read; those keys use the "
                    f"loud recording for soft notes. First: \"{errors[0]}\".")
            elif active is not None and active.soundfont:
                self.sound_hint.setText(
                    f"Each piano key plays the matching sample from your "
                    f"{active.soundfont_kind}. Use Retro to play the built-in sound instead.")
            else:
                self.sound_hint.setText("Each piano key plays the matching sample from your "
                                        "folder. Use Retro to play the built-in sound instead.")
        self.sound_hint.setVisible(True)
        self._refresh_preview_status()
        self._tell_window("finish_sound_wait")

    def _sample_failed(self, message: str) -> None:
        """Keep the working tone and say why the key samples could not be used."""
        self.sound_reload_btn.setEnabled(True)
        self.sound_default_btn.setEnabled(True)
        self._tell_window("end_sound_wait")
        count = self._sound_samples()
        if count:
            self.sound_label.setText(self._using_label(count))
            self.sound_hint.setText(f"{message} The remaining keys did not change.")
        else:
            # A dead folder must not be retried at every start: go back to the built-in
            # piano and show the picker the truth. The next start is fast and safe.
            self._save_sound_choice(piano_sound.STUDIO)
            piano_sound.set_active(piano_sound.STUDIO)
            self._select_sound_choice(piano_sound.STUDIO)
            self._sound_profile = None
            self._show_tone(f"{message} Using Retro (the built-in piano) instead. Pick another "
                            f"key folder above, or fix the files and click Reload.")
            self._refresh_preview_status(message)

    def _refresh_preview_status(self, message: str = "") -> None:
        """Show the same load progress or error on the Play page's Preview card."""
        update = getattr(self._win, "update_preview_sound_status", None)
        if callable(update):
            update(message)

    _KNOWN_SOUNDS_KEY = "sound/known-sets"

    def _load_known_sounds(self) -> set[str] | None:
        """The sound names saved by the last session (``None`` before the first save)."""
        prefs = getattr(self._win, "_prefs", None)
        if prefs is None:
            return None
        try:
            names = json.loads(prefs.text(self._KNOWN_SOUNDS_KEY, "") or "null")
        except Exception:
            return None
        if not isinstance(names, list):
            return None
        return {name for name in names if isinstance(name, str)}

    def _remember_sound_sets(self) -> None:
        """Save the sound names now in the folder, so a Reload after a restart sees new ones."""
        prefs = getattr(self._win, "_prefs", None)
        if prefs is None:
            return
        try:
            prefs.set_text(self._KNOWN_SOUNDS_KEY,
                           json.dumps(sorted(s.name for s in self._sound_sets)))
        except Exception:
            pass

    def _mark_sounds_known(self) -> None:
        """The listed sounds are known now, so only a later new file looks fresh."""
        self._remember_sound_sets()
        self._known_sounds = {s.name for s in self._sound_sets}

    def _reload_piano_sound(self) -> None:
        """Rescan the sound folder, pick up a new sound, then reload the saved choice."""
        self._tell_window("cancel_pending_start")   # a waiting run must use the reloaded sound
        old_names = {s.name for s in self._sound_sets}
        known = getattr(self, "_known_sounds", None)
        sets = piano_sound.find_sample_sets()
        self._rebuild_sound_menu(sets)
        saved = self._sound_choice()
        if known is None:
            # First Reload after this update: a SoundFont or SFZ file that was
            # already waiting in the folder counts as new, so one Reload picks it up.
            fresh = [s for s in sets if s.name not in old_names
                     or (s.soundfont and s.name != saved)]
        else:
            fresh = [s for s in sets if s.name not in known]
        self._mark_sounds_known()
        if fresh:
            self._start_samples(fresh[0])     # a new folder, SoundFont or SFZ loads at once
            return
        # A broken file must be named even when another (working) folder exists,
        # or the picker would quietly keep the old sound and hide the reason.
        problem = self._bad_soundfont_text()
        if problem:
            self._refresh_sound(problem)
            return
        picked = piano_sound.pick_sample_set(sets, saved or None)
        if picked is not None:
            self._start_samples(picked)
            return
        if saved == piano_sound.STUDIO:
            self._refresh_sound("Retro is on. Pick a key folder above to use its "
                                "samples.")
            return
        path, _cached = piano_sound.current()
        if path is None:
            piano_sound.ensure_folder()
            others = piano_sound.other_files()
            if others:
                self._refresh_sound(f'"{others[0].name}" is not an audio file. Use {self._FORMATS}.')
            else:
                self._refresh_sound(f"No sound file yet. Put one in {piano_sound.folder()}, "
                                    "then click Reload.")
            return
        if self._sound_mixer() is None:
            self._refresh_sound("No audio output. Check the Windows sound device.")
            return
        if self._sound_reader is not None:
            self._sound_reader.cancel()
            self._sound_reader = None
        self._tell_window("begin_sound_wait")
        reader = piano_sound.SoundReader(self)
        self._sound_token += 1
        token = self._sound_token
        # A result from an older load (or one cancelled by Retro) is ignored.
        reader.ready.connect(lambda profile, t=token: self._sound_ready(profile, t))
        reader.failed.connect(lambda text, t=token: self._sound_failed(text, t))
        self._sound_reader = reader
        self.sound_label.setText(f'Listening to "{path.name}"...')
        self.sound_hint.setText("This can take a few seconds. The app finds the piano notes "
                                "in the file and copies their tone.")
        self.sound_hint.setVisible(True)
        self.sound_reload_btn.setEnabled(False)
        self.sound_default_btn.setEnabled(False)
        if not reader.start(path):
            self.sound_reload_btn.setEnabled(True)
            self.sound_default_btn.setEnabled(True)

    def _sound_ready(self, profile, token: int | None = None) -> None:
        """Use the tone that was just learnt and keep it for the next launch."""
        if token is not None and token != self._sound_token:
            return
        self._sound_reader = None
        self.sound_reload_btn.setEnabled(True)
        self.sound_default_btn.setEnabled(True)
        mixer = self._sound_mixer()
        if mixer is None:
            self._tell_window("end_sound_wait")
            self._refresh_sound("No audio output. Check the Windows sound device.")
            return
        # A new tone is rendered as keys are played; do not start a long warmup here.
        piano_sound.apply(mixer, profile, warm=False)
        piano_sound.save_cache(profile)
        self._sound_profile = profile
        self._show_tone("Retro now uses that tone. Retro goes back to the "
                        "built-in one.")
        self._tell_window("warm_retro_soon")
        self._tell_window("finish_sound_wait")

    def _sound_failed(self, message: str, token: int | None = None) -> None:
        """Keep the working tone and say why the file could not be used."""
        if token is not None and token != self._sound_token:
            return
        self._sound_reader = None
        self.sound_reload_btn.setEnabled(True)
        self.sound_default_btn.setEnabled(True)
        self._tell_window("end_sound_wait")
        self._show_tone(f"{message} The working piano tone did not change.")

    def _use_studio_sound(self) -> None:
        """Use the built-in piano and remember that choice for the next start."""
        self._stop_preview_run()
        self._tell_window("begin_sound_wait")
        self._save_sound_choice(piano_sound.STUDIO)
        piano_sound.set_active(piano_sound.STUDIO)
        self._select_sound_choice(piano_sound.STUDIO)
        self._mark_sounds_known()
        self._sound_token += 1                    # any load still running is stale now
        if self._sound_reader is not None:
            self._sound_reader.cancel()
            self._sound_reader = None
        if self._sound_loader is not None:
            self._sound_loader.cancel()
        piano_sound.cancel_samples()
        self._sound_loader = None
        mixer = self._sound_mixer()
        if mixer is not None:
            clear = getattr(mixer, "clear_samples", None)
            if callable(clear):
                clear()
            off = getattr(mixer, "all_off", None)
            if callable(off):
                off(30.0)
            # Changing the tone must not start a slow full-bank render here.
            piano_sound.apply(mixer, None, warm=False)
        piano_sound.clear_cache()
        self._sound_profile = None
        self.sound_reload_btn.setEnabled(True)
        self.sound_default_btn.setEnabled(True)
        self._show_tone("Retro (the built-in piano) is back for this session.")
        self._tell_window("warm_retro_soon")
        self._tell_window("finish_sound_wait")

    def _test_sound(self) -> None:
        """Play a chord now; an explicit test raises a 0 Volume."""
        if getattr(self._win, "_sound_waiting", False):
            self._set_state("Sound changed. Wait a moment, then press Test sound again.")
            self._return_keyboard_focus()
            return
        try:
            mixer = self._ensure_audio()
            if mixer is None:
                self._set_state(self.audio_hint.text() or "No audio output.")
                return
            raised = self.volume_slider.value() <= 0
            if raised:
                self.volume_slider.setValue(70)
            for key in ("c", "e", "g"):
                mixer.note_on(key, 0.6, 0.9)
            if raised:
                self._set_state("Test chord played. Volume was 0, so it is 70% now.")
            else:
                self._set_state("Test chord played. If you hear nothing, check Windows "
                                "volume, mute and the output device.")
        finally:
            self._return_keyboard_focus()

    def _play_key(self, key: str, *, gain: float = 0.85, hold: float = 0.85,
                  velocity: float = 1.0) -> None:
        """Sound a key through the synth; velocity picks the soft (L) or loud (H) key."""
        mixer = self._ensure_audio()
        if mixer is not None:
            try:
                mixer.note_on(key, hold, gain, velocity=velocity)
            except TypeError:                     # a test double from an older build
                mixer.note_on(key, hold, gain)

    def _set_audio_hint(self, text: str = "") -> None:
        """Remember an audio problem and show the most useful hint."""
        self._audio_error = text
        self._refresh_audio_hint()

    def _refresh_audio_hint(self) -> None:
        """Show why Practice is silent: no device, or a zero volume."""
        if self._audio_error:
            text = self._audio_error
        elif self.volume_slider.value() <= 0:
            text = "Volume is 0. Move the Volume slider up to hear the notes."
        else:
            text = ""
        self.audio_hint.setText(text)
        self.audio_hint.setVisible(bool(text))

    def _ensure_audio(self):
        """The running mixer, or ``None`` when this PC has no audio output."""
        audio = getattr(self._win, "_audio", None)
        if audio is None:
            self._set_audio_hint("No audio output. Check the Windows sound device.")
            return None
        if not audio.running and not audio.start():
            error = (getattr(audio, "error", "") or "").strip()
            self._set_audio_hint(f"No audio output. {error}" if error
                                 else "No audio output. Check the Windows sound device.")
            return None
        self._set_audio_hint("")
        set_volume = getattr(audio, "set_volume", None)
        if callable(set_volume):
            set_volume(self.volume_slider.value() / 100.0)
        return audio.mixer

    def _warm_async(self) -> None:
        """Render the sheet's notes in the background, so the first key sounds at once."""
        audio = getattr(self._win, "_audio", None)
        text = self.sheet_edit.toPlainText()
        if audio is None or not text:
            return
        mixer = audio.mixer
        gentle = getattr(mixer, "warm_keys_async", None)
        if callable(gentle):
            gentle(text)
            return
        threading.Thread(target=mixer.warm_keys, args=(text,), name="practice-warm",
                         daemon=True).start()

    # ---- display ------------------------------------------------------------

    def _show_current(self) -> None:
        session = self._session
        step = session.current
        self._refresh_stats()
        if step is None:
            return
        self.keyboard.set_show_names(self.names_check.isChecked())
        self.keyboard.set_step(step.keys, session.done)
        self.eyebrow.setText("NEXT NOTE")
        suffix = f"  \u00b7  chord of {step.size}" if step.size > 1 else ""
        self.meta_label.setText(f"{session.step_text}  \u00b7  {session.range_text()}{suffix}")
        if self.names_check.isChecked():
            self.prompt_label.setText(step.note_text)
        else:
            self.prompt_label.setText(f"{step.size} key" + ("s" if step.size > 1 else ""))
        self.key_chips.set_keys(step.keys, session.done)
        self._set_buttons(True)
        self._sync_overlay()

    def _finish(self) -> None:
        self._running = False
        self._end_game_mode()
        self.keyboard.clear()
        summary = self._session.summary()
        self.eyebrow.setText("DONE")
        self.meta_label.setText(summary)
        self.prompt_label.setText("Finished!")
        self.key_chips.set_keys(())
        saved = self._save_record()
        skipped = self._session.skipped_steps
        if saved and skipped and self._title.strip() and self._session.whole_sheet:
            word = "step" if skipped == 1 else "steps"
            self._set_state(f"Finished with {skipped} {word} skipped, so this pass did not set "
                            "a record. Play the whole song without skipping a step to set one.")
        elif saved:
            self._set_state("Every step is done. Press any key to play it, or try it once more.")
        self._refresh_stats()
        self._set_buttons(False)
        self._return_keyboard_focus()

    # ---- records -------------------------------------------------------------

    def _refresh_record(self) -> None:
        """Show the saved best for the loaded Library song."""
        label = getattr(self, "record_label", None)
        if label is None:
            return
        name = self._title.strip()
        record = self._records.get(name) if name else None
        if not name:
            label.setText("Load a song from the Library to keep its best score.")
        elif record is None:
            label.setText(f"No record yet for '{name}'. Finish a whole-song pass with no skipped "
                          "steps to set one.")
        else:
            label.setText(record.summary())
        button = getattr(self, "record_clear_btn", None)
        if button is not None:
            button.setVisible(bool(name and record is not None))
            button.setEnabled(bool(name and record is not None))

    def _save_record(self) -> bool:
        """Store this finished pass when a Library song is loaded.

        Only a clean whole-song pass with at least one real key press sets a
        record: a range is a lesson score for that range, an all-skip pass would
        say 100% without playing a note, and a skipped step means the hard part
        was not played. The skip count still shows in the pass summary. The file
        is written before the in-memory dictionary changes, so a failed write
        cannot lose or fake a record.
        """
        name = self._title.strip()
        if not name:
            return True                         # a pasted sheet has no stable name
        session = self._session
        if session.attempted == 0:
            return True
        if session.skipped_steps:
            return True                         # a best score needs every step played
        if not session.whole_sheet:
            return True
        trial = dict(self._records)
        practice_records.record_result(trial, name, session.accuracy, session.best_streak)
        try:
            practice_records.save(self._win._folder, trial)
        except OSError as exc:
            self._set_state(f"The practice record could not be saved: {exc}")
            self._refresh_record()
            return False
        self._records = trial
        self._refresh_record()
        return True

    def clear_record(self) -> None:
        """Forget the loaded song's best score."""
        name = self._title.strip()
        if not name:
            return
        trial = dict(self._records)
        if not practice_records.clear(trial, name):
            return
        try:
            practice_records.save(self._win._folder, trial)
        except OSError as exc:
            self._set_state(f"The practice record could not be saved: {exc}")
            return
        self._records = trial
        self._refresh_record()
        self._set_state(f"Record cleared for '{name}'. The sheet is unchanged.")

    def rename_record(self, old: str, new: str) -> None:
        """Carry a record to the new name when the Library renames its song."""
        old, new = old.strip(), new.strip()
        if not old or not new or old == new:
            return
        trial = dict(self._records)
        if not practice_records.rename(trial, old, new):
            return
        try:
            practice_records.save(self._win._folder, trial)
        except OSError as exc:
            self._set_state(f"The practice record could not be saved: {exc}")
            return
        self._records = trial
        if self._title.strip() == old:
            self._title = new
        self._refresh_record()

    def forget_record(self, name: str) -> None:
        """Remove a record when its Library song is deleted."""
        name = name.strip()
        if not name:
            return
        trial = dict(self._records)
        if not practice_records.clear(trial, name):
            return
        try:
            practice_records.save(self._win._folder, trial)
        except OSError:
            return                              # the song is gone; keep the app usable
        self._records = trial
        self._refresh_record()

    def _refresh_idle(self) -> None:
        self._running = False
        self._end_game_mode()
        self.keyboard.clear()
        self._set_buttons(False)
        total = self._sheet_total
        self.eyebrow.setText("READY")
        self.key_chips.set_keys(())
        if total:
            self.meta_label.setText(f"{total} practice steps ready.")
            self.prompt_label.setText("Ready when you are.")
            self._set_state("Press Start practice to follow the sheet, or play freely on "
                            "the piano.")
        else:
            self.meta_label.setText("No notes yet.")
            self.prompt_label.setText("Paste a sheet above.")
            self._set_state("Paste a sheet to learn a song; rests are skipped.")
        self._refresh_stats()

    def _set_buttons(self, running: bool) -> None:
        has_steps = bool(self._session.total)
        hint = getattr(self, "play_hint", None)
        if hint is not None:
            hint.setVisible(not running)      # the next note is the prompt during a pass
        self.start_btn.setEnabled(bool(self._sheet_total) or running)
        self.listen_btn.setEnabled(running)
        self.skip_btn.setEnabled(running)
        self.stop_btn.setEnabled(running)
        self.restart_btn.setEnabled(running or has_steps)
        self.use_play_btn.setEnabled(not running)
        self.clear_btn.setEnabled(not running)
        self.library_btn.setEnabled(not running)
        self.move_btn.setEnabled(running and self.game_check.isChecked())
        self.from_spin.setEnabled(not running and bool(self._sheet_total))
        self.to_spin.setEnabled(not running and bool(self._sheet_total))
        self.whole_btn.setEnabled(not running and bool(self._sheet_total))
        # During a pass the sheet is a lesson, not an editor: a stray click must
        # not take the keyboard focus, and a stray key must not rewrite the sheet.
        self.sheet_edit.setReadOnly(running)
        self.sheet_edit.setFocusPolicy(Qt.FocusPolicy.NoFocus if running
                                       else Qt.FocusPolicy.StrongFocus)
        if running:
            self.start_btn.setText("Start practice")
        elif self._session.total and self._session.finished:
            self.start_btn.setText("Practice again")
        else:
            self.start_btn.setText("Start practice")

    def _refresh_stats(self) -> None:
        session = self._session
        total = session.total
        idle = not self._running and not session.attempted and not session.completed_steps
        shown = 0 if idle else (total if session.finished else min(session.position + 1, total))
        self.step_stat.set_value(f"{shown} / {total}")
        self.accuracy_stat.set_value(session.accuracy_text)
        self.streak_stat.set_value(str(session.streak))
        self.best_stat.set_value(str(session.best_streak))
        if total:
            self.progress_label.setText(
                f"{session.completed_steps} of {total} steps done  \u00b7  "
                f"{session.wrong_keys} wrong keys  \u00b7  {session.skipped_steps} skipped")
        else:
            self.progress_label.setText("No key presses yet. Paste a sheet to begin.")

    def _redraw_names(self) -> None:
        self.keyboard.set_show_names(self.names_check.isChecked())
        if self._running and self._session.current is not None:
            self._show_current()

    def _set_state(self, text: str) -> None:
        self.state_label.setText(text)

    def focus_start(self) -> None:
        """Put the keyboard focus on the Start button (used when arriving from Play)."""
        self.start_btn.setFocus(Qt.FocusReason.ShortcutFocusReason)
