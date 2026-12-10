"""A small always-on-top Practice HUD for a game window.

The overlay is click-through, never takes the focus and shows the next note and
the keys to press. ``PracticePage`` feeds it from ``PracticeSession``; it never
sends a key. Use windowed or borderless games: an exclusive-fullscreen window
hides every overlay.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from hud import apply_window_styles
from paintutil import qc
from style import manager
from tokens import FONT_MONO

WIDTH = 468
HEIGHT = 158


class PracticeOverlay(QWidget):
    """The Practice HUD: note name, key chips and the score of the pass."""

    geometry_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWindowTitle("PracticeHUD")
        self._note = "Ready"
        self._keys: tuple[str, ...] = ()
        self._step = ""
        self._stat = ""
        self._title = ""
        self._flash = ""
        self._edit = False
        self._drag: tuple[QPoint, QPoint] | None = None
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(420)
        self._flash_timer.timeout.connect(self._clear_flash)
        manager.changed.connect(self._on_style)
        self._on_style()
        self._default_position()

    # ---- content ------------------------------------------------------------

    def set_prompt(self, note: str, keys: tuple[str, ...] | list[str], step: str = "",
                   stat: str = "", title: str = "") -> None:
        """Show the next note, the keys to press and the pass's progress."""
        self._note = str(note or "Ready")
        self._keys = tuple(str(key) for key in keys if key)
        self._step = str(step or "")
        self._stat = str(stat or "")
        self._title = str(title or "")
        self.update()

    def flash(self, kind: str) -> None:
        """Flash the border green for a right key, red for a wrong one."""
        self._flash = "ok" if kind == "ok" else "danger"
        self._flash_timer.start()
        self.update()

    def _clear_flash(self) -> None:
        self._flash = ""
        self.update()

    def set_edit_mode(self, on: bool) -> None:
        """Let the learner drag the overlay; click-through is off while editing."""
        self._edit = bool(on)
        self.setCursor(Qt.CursorShape.SizeAllCursor if on else Qt.CursorShape.ArrowCursor)
        if self.isVisible():
            apply_window_styles(int(self.winId()), click_through=not on)
        self.update()

    @property
    def edit_mode(self) -> bool:
        return self._edit

    # ---- placement ----------------------------------------------------------

    def _on_style(self) -> None:
        self.setFixedSize(manager.metrics.px(WIDTH), manager.metrics.px(HEIGHT))
        self.update()

    def _default_position(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.move(40, 40)
            return
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + manager.metrics.px(32))

    def restore(self, settings: QSettings) -> None:
        """Put the overlay where it was last dragged, if that point is still on a screen."""
        try:
            point = QPoint(int(settings.value("practice/hud_x")), int(settings.value("practice/hud_y")))
        except (TypeError, ValueError):
            self._default_position()
            return
        if any(s.availableGeometry().contains(point) for s in QGuiApplication.screens()):
            self.move(point)
        else:
            self._default_position()

    def save(self, settings: QSettings) -> None:
        """Remember the overlay's position between launches."""
        settings.setValue("practice/hud_x", self.x())
        settings.setValue("practice/hud_y", self.y())

    # ---- window plumbing ----------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        apply_window_styles(int(self.winId()), click_through=not self._edit)
        if not self._edit:
            self.raise_()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._edit and event.button() == Qt.MouseButton.LeftButton:
            self._drag = (event.globalPosition().toPoint(), self.pos())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._edit and self._drag is not None:
            start, origin = self._drag
            self.move(origin + event.globalPosition().toPoint() - start)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.geometry_changed.emit()

    # ---- painting -----------------------------------------------------------

    def _font(self, size: int, bold: bool = False) -> QFont:
        font = QFont()
        font.setFamilies(list(FONT_MONO))
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(max(7, manager.metrics.px(size)))
        font.setBold(bold)
        return font

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        body = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        border = {"ok": pal.ok, "danger": pal.danger}.get(self._flash, pal.border)
        p.setBrush(qc(pal.surface))
        p.setPen(QPen(qc(border), m.px(2.5) if self._flash else 1))
        p.drawRoundedRect(body, m.r("control"), m.r("control"))
        p.setBrush(qc(pal.accent))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(m.px(4), m.px(16), m.px(3), self.height() - m.px(32)), 2, 2)

        left = m.px(18)
        right = self.width() - m.px(18)
        p.setFont(self._font(10, True))
        p.setPen(qc(pal.accent))
        p.drawText(QRectF(left, m.px(10), m.px(90), m.px(18)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "PRACTICE")
        title = self._title or "Keyboard"
        step_w = QFontMetrics(self._font(10)).horizontalAdvance(self._step) + m.px(14)
        title_w = max(m.px(40), right - (left + m.px(82)) - step_w - m.px(8))
        title = QFontMetrics(self._font(10)).elidedText(title, Qt.TextElideMode.ElideRight,
                                                        title_w)
        p.setFont(self._font(10))
        p.setPen(qc(pal.dim))
        p.drawText(QRectF(left + m.px(82), m.px(10), title_w, m.px(18)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        if self._step:
            p.setPen(qc(pal.text))
            p.drawText(QRectF(left, m.px(10), right - left, m.px(18)),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._step)

        note_font = self._font(28 if len(self._note) <= 15 else 21, True)
        note = QFontMetrics(note_font).elidedText(self._note, Qt.TextElideMode.ElideRight,
                                                  right - left)
        p.setFont(note_font)
        p.setPen(qc(pal.text))
        p.drawText(QRectF(left, m.px(34), right - left, m.px(38)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, note)

        if self._stat:
            p.setFont(self._font(10))
            p.setPen(qc(pal.dim))
            p.drawText(QRectF(left, m.px(76), right - left, m.px(18)),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._stat)

        x = left
        chip_y = self.height() - m.px(48)
        chip_font = self._font(13, True)
        fm = QFontMetrics(chip_font)
        p.setFont(chip_font)
        for index, key in enumerate(self._keys):
            label = QFontMetrics(self._font(13, True)).elidedText(key, Qt.TextElideMode.ElideRight,
                                                                  m.px(92))
            chip_w = fm.horizontalAdvance(label) + m.px(18)
            if x + chip_w > right - m.px(4):
                more = len(self._keys) - index
                p.setBrush(qc(pal.raised))
                p.setPen(QPen(qc(pal.border), 1))
                p.drawRoundedRect(QRectF(x, chip_y, m.px(50), m.px(30)), m.px(6), m.px(6))
                p.setPen(qc(pal.dim))
                p.drawText(QRectF(x, chip_y, m.px(50), m.px(30)),
                           Qt.AlignmentFlag.AlignCenter, f"+{more}")
                break
            p.setBrush(qc(pal.accent_soft))
            p.setPen(QPen(qc(pal.accent), 1))
            p.drawRoundedRect(QRectF(x, chip_y, chip_w, m.px(30)), m.px(6), m.px(6))
            p.setPen(qc(pal.text))
            p.drawText(QRectF(x, chip_y, chip_w, m.px(30)), Qt.AlignmentFlag.AlignCenter, label)
            x += chip_w + m.px(7)

        if self._flash:
            tint = QColor(pal.ok if self._flash == "ok" else pal.danger)
            tint.setAlpha(26)
            p.setBrush(tint)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(body, m.r("control"), m.r("control"))
        if self._edit:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qc(pal.accent), 1.5, Qt.PenStyle.DashLine))
            p.drawRoundedRect(body.adjusted(4, 4, -4, -4), m.r("control"), m.r("control"))
            p.setFont(self._font(9, True))
            p.setPen(qc(pal.accent))
            p.drawText(body.adjusted(0, 0, -m.px(14), -m.px(8)),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, "DRAG")
        p.end()
