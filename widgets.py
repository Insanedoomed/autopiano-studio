"""Custom controls with one consistent set of states.

Every control here paints itself from ``style.manager`` (palette + metrics), so
it follows the theme, the corner rounding and the UI scale live. All of them
share the same state language:

* **hover**   - eased colour change (``Tween``, 120 ms)
* **pressed** - darker fill
* **focus**   - a ring, only for keyboard focus (Tab / arrow keys)
* **disabled**- 45 % opacity

The API deliberately matches the Qt widget each one replaces (``Toggle`` is a
``QCheckBox``, ``AccentSlider`` a ``QSlider`` ...), so the window code that reads
``isChecked()`` or ``value()`` did not have to change.
"""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QFontMetrics, QKeyEvent, QLinearGradient, QMouseEvent, QPainter, QPen,
                           QWheelEvent)
from PySide6.QtWidgets import (QAbstractButton, QAbstractScrollArea, QApplication, QCheckBox, QComboBox,
                               QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
                               QSpinBox, QStyle, QVBoxLayout, QWidget)

from icons import draw_icon
from paintutil import accent_brush, draw_focus_ring, draw_glow, lerp, qc
from style import Tween, manager
from themes import mix

_KEYBOARD_REASONS = (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                     Qt.FocusReason.ShortcutFocusReason)


def _wheel_to_scroll_area(widget: QWidget, event: QWheelEvent) -> bool:
    """Send a wheel gesture over a value control to the page that contains it.

    Ignoring the event is not enough: Qt only walks up to the parent scroll area
    for wheel events in some paths, so the page would sit still under the cursor.
    """
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            viewport = parent.viewport()
            pos = viewport.mapFrom(widget, event.position().toPoint())
            forwarded = QWheelEvent(QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
                                    event.pixelDelta(), event.angleDelta(), event.buttons(),
                                    event.modifiers(), event.phase(), event.inverted())
            QApplication.sendEvent(viewport, forwarded)
            event.accept()
            return True
        parent = parent.parentWidget()
    return False


class _StyledMixin:
    """Re-layout and repaint when the theme, scale or rounding changes."""

    def _bind_style(self) -> None:
        manager.changed.connect(self._on_style)  # type: ignore[attr-defined]

    def _on_style(self) -> None:
        self.updateGeometry()  # type: ignore[attr-defined]
        self.update()  # type: ignore[attr-defined]


# --------------------------------------------------------------------------
# Button
# --------------------------------------------------------------------------


class Button(QPushButton, _StyledMixin):
    """Push button with variants ``primary`` / ``secondary`` / ``ghost`` / ``danger``.

    Optional leading icon (a name from ``icons.py``) and an optional key-cap hint
    such as ``F4`` on the right. ``setCheckable(True)`` gives a toggle button.
    """

    def __init__(self, text: str = "", icon: str = "", *, variant: str = "secondary",
                 hint: str = "", size: str = "md", round_: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._icon, self._variant, self._hint, self._size = icon, variant, hint, size
        self._round = round_
        self._kbd_focus = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._hover = Tween(self, self.update)
        self._press = Tween(self, self.update)
        self.pressed.connect(lambda: self._press.to(1.0, 60))
        self.released.connect(lambda: self._press.to(0.0, 140))
        self._bind_style()

    # ---- configuration ------------------------------------------------------

    def set_variant(self, variant: str) -> None:
        self._variant = variant
        self.update()

    def set_icon_name(self, name: str) -> None:
        self._icon = name
        self.updateGeometry()
        self.update()

    def set_hint(self, hint: str) -> None:
        self._hint = hint
        self.updateGeometry()
        self.update()

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self.updateGeometry()

    # ---- geometry -----------------------------------------------------------

    def _pad(self) -> int:
        return manager.metrics.sp(1.5)

    def _hint_width(self) -> int:
        if not self._hint:
            return 0
        fm = QFontMetrics(manager.font("caption", mono=True))
        return fm.horizontalAdvance(self._hint) + manager.metrics.sp(1.5)

    def sizeHint(self) -> QSize:  # noqa: N802
        m = manager.metrics
        h = m.h(self._size)
        if not self.text() and not self._hint:
            return QSize(h, h)
        fm = QFontMetrics(manager.font("small", semibold=True))
        w = 2 * self._pad()
        gap = m.sp(1)
        if self._icon:
            w += m.icon("md")
        if self.text():
            w += (gap if self._icon else 0) + fm.horizontalAdvance(self.text())
        if self._hint:
            w += gap + self._hint_width()
        return QSize(w, h)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    # ---- events -------------------------------------------------------------

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = event.reason() in _KEYBOARD_REASONS
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = False
        super().focusOutEvent(event)
        self.update()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        self.update()

    # ---- painting -----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        hov, prs = self._hover.value, self._press.value
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)
        full = QRectF(self.rect())
        body = full.adjusted(1.5, 1.5, -1.5, -1.5)
        radius = body.height() / 2 if self._round else min(m.r("control"), body.height() / 2)
        v, checked = self._variant, self.isChecked()
        lift = 0.14 * hov - 0.2 * prs

        if v == "primary":
            if pal.glow > 0:
                draw_glow(p, body, pal.accent, radius, pal.glow * (0.5 + 0.5 * hov), 3 * m.scale)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent_brush(pal, body, lift))
            p.drawRoundedRect(body, radius, radius)
            fg = qc(pal.on_accent)
        elif v == "danger":
            p.setBrush(qc(pal.danger, 0.16 * hov + 0.12 * prs))
            p.setPen(QPen(qc(mix(pal.border, pal.danger, 0.55 + 0.45 * hov)), 1))
            p.drawRoundedRect(body, radius, radius)
            fg = qc(pal.danger)
        elif v == "ghost":
            p.setPen(Qt.PenStyle.NoPen)
            fill = qc(pal.text, 0.07 * hov + 0.07 * prs + (0.10 if checked else 0.0))
            p.setBrush(fill)
            p.drawRoundedRect(body, radius, radius)
            fg = qc(mix(pal.text2, pal.text, max(hov, 1.0 if checked else 0.0)))
        else:  # secondary
            base = pal.accent_soft if checked else mix(pal.raised, pal.text, 0.05 * hov + 0.05 * prs)
            edge = mix(pal.border, pal.accent, 1.0 if checked else 0.65 * hov)
            p.setBrush(qc(base))
            p.setPen(QPen(qc(edge), 1))
            p.drawRoundedRect(body, radius, radius)
            fg = qc(pal.text)
        if self._kbd_focus:
            draw_focus_ring(p, full, radius + 1, pal.focus)

        # content: [icon] [text] [hint], centred
        icon_px = m.icon("md")
        gap = m.sp(1)
        font = manager.font("small", semibold=True)
        fm = QFontMetrics(font)
        text = self.text()
        text_w = fm.horizontalAdvance(text) if text else 0
        hint_w = self._hint_width()
        total = (icon_px if self._icon else 0) + (text_w + (gap if self._icon else 0) if text else 0)
        total += (gap + hint_w) if (self._hint and (text or self._icon)) else hint_w
        x = body.center().x() - total / 2 + (prs * 0.0)
        cy = body.center().y() + prs * 0.6
        if self._icon:
            draw_icon(p, self._icon, QRectF(x, cy - icon_px / 2, icon_px, icon_px), fg)
            x += icon_px + (gap if text else 0)
        if text:
            p.setFont(font)
            p.setPen(fg)
            p.drawText(QRectF(x, body.top(), text_w + 2, body.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += text_w
        if self._hint:
            x += gap if (text or self._icon) else 0
            chip = QRectF(x, cy - m.px(9), hint_w, m.px(18))
            p.setBrush(qc(fg, 0.14))
            p.setPen(QPen(qc(fg, 0.35), 1))
            p.drawRoundedRect(chip, m.r("chip"), m.r("chip"))
            p.setFont(manager.font("caption", mono=True))
            p.setPen(qc(fg, 0.95))
            p.drawText(chip, Qt.AlignmentFlag.AlignCenter, self._hint)
        p.end()


# --------------------------------------------------------------------------
# Toggle switch (a QCheckBox, so isChecked/setChecked/toggled keep working)
# --------------------------------------------------------------------------


class Toggle(QCheckBox, _StyledMixin):
    """Switch with an animated knob. ``text`` (optional) is drawn to its right."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._kbd_focus = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._pos = Tween(self, self.update, 0.0)
        self._hover = Tween(self, self.update)
        self.toggled.connect(lambda on: self._pos.to(1.0 if on else 0.0, 160))
        self._bind_style()

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if not self.isVisible():
            self.snap()

    def snap(self) -> None:
        """Jump the knob to the current state, stopping any running knob animation."""
        self._pos.set(1.0 if self.isChecked() else 0.0)

    def hitButton(self, pos) -> bool:  # noqa: N802
        """The whole widget (switch and label) is clickable, not just Qt's tiny indicator area."""
        return self.rect().contains(pos)

    def _track(self) -> tuple[int, int]:
        m = manager.metrics
        return m.px(36), m.px(20)

    def sizeHint(self) -> QSize:  # noqa: N802
        m = manager.metrics
        tw, th = self._track()
        w, h = tw + m.px(4), max(th, m.h("sm")) + m.px(2)
        if self.text():
            fm = QFontMetrics(manager.font("body"))
            w += m.sp(1.5) + fm.horizontalAdvance(self.text())
        return QSize(w, h)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = event.reason() in _KEYBOARD_REASONS
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = False
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        t, hov = self._pos.value, self._hover.value
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)
        tw, th = self._track()
        track = QRectF(m.px(2), (self.height() - th) / 2, tw, th)
        r = th / 2
        off_fill = mix(pal.border, pal.border_hi, 0.35 + 0.4 * hov)
        # track: off colour fades into the accent (gradient) as t -> 1
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(off_fill))
        p.drawRoundedRect(track, r, r)
        if t > 0.01:
            if pal.glow > 0:
                draw_glow(p, track, pal.accent, r, pal.glow * t, 3 * m.scale)
            p.setOpacity(p.opacity() * t)
            p.setBrush(accent_brush(pal, track, 0.1 * hov))
            p.drawRoundedRect(track, r, r)
            p.setOpacity(1.0 if self.isEnabled() else 0.45)
        d = th - m.px(6)
        x = lerp(track.left() + m.px(3), track.right() - m.px(3) - d, t)
        knob = QRectF(x, track.top() + (th - d) / 2, d, d)
        p.setBrush(qc(pal.on_accent if t > 0.5 else pal.text2))
        p.drawEllipse(knob)
        if self._kbd_focus:
            draw_focus_ring(p, track.adjusted(-2, -2, 2, 2), r + 2, pal.focus)
        if self.text():
            p.setFont(manager.font("body"))
            p.setPen(qc(pal.text2))
            p.drawText(QRectF(track.right() + m.sp(1.5), 0, self.width(), self.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        p.end()


# --------------------------------------------------------------------------
# Segmented control
# --------------------------------------------------------------------------


class Segmented(QWidget, _StyledMixin):
    """Pill-shaped choice control with a sliding thumb (replaces mode buttons / combos).

    ``items`` are labels or ``(label, icon_name)`` pairs. Drop-in API:
    ``currentIndex`` / ``setCurrentIndex`` / ``currentIndexChanged``.
    """

    currentIndexChanged = Signal(int)

    def __init__(self, items: Sequence[str | tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[tuple[str, str]] = [
            (it, "") if isinstance(it, str) else (it[0], it[1]) for it in items]
        self._index = 0
        self._hover_index = -1
        self._kbd_focus = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._thumb = Tween(self, self.update, 0.0, QEasingCurve.Type.OutCubic)
        self._bind_style()

    def count(self) -> int:
        return len(self._items)

    def currentIndex(self) -> int:  # noqa: N802
        return self._index

    def currentText(self) -> str:  # noqa: N802
        return self._items[self._index][0]

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        index = max(0, min(len(self._items) - 1, int(index)))
        if index == self._index:
            return
        self._index = index
        self._thumb.to(float(index), 200)
        self.currentIndexChanged.emit(index)

    def set_current_silent(self, index: int) -> None:
        """Change the selection without emitting ``currentIndexChanged``."""
        self.blockSignals(True)
        self.setCurrentIndex(index)
        self.blockSignals(False)

    def _seg_width(self) -> int:
        m = manager.metrics
        fm = QFontMetrics(manager.font("small", semibold=True))
        widest = max((fm.horizontalAdvance(t) for t, _ in self._items), default=0)
        icon = m.icon("md") + m.sp(1) if any(i for _, i in self._items) else 0
        return widest + icon + 2 * m.sp(1.5)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._seg_width() * len(self._items) + 6, manager.metrics.h("md"))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def _index_at(self, x: float) -> int:
        seg = (self.width() - 6) / max(1, len(self._items))
        return max(0, min(len(self._items) - 1, int((x - 3) // seg)))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._index_at(event.position().x())
        if idx != self._hover_index:
            self._hover_index = idx
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_index = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.setCurrentIndex(self._index_at(event.position().x()))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.setCurrentIndex(self._index - 1)
        elif event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.setCurrentIndex(self._index + 1)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = event.reason() in _KEYBOARD_REASONS
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = False
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)
        full = QRectF(self.rect())
        track = full.adjusted(1, 1, -1, -1)
        radius = min(m.r("control") + 2, track.height() / 2)
        p.setBrush(qc(pal.raised))
        p.setPen(QPen(qc(pal.border), 1))
        p.drawRoundedRect(track, radius, radius)
        n = max(1, len(self._items))
        inner = track.adjusted(2, 2, -2, -2)
        seg = inner.width() / n
        thumb = QRectF(inner.x() + self._thumb.value * seg, inner.y(), seg, inner.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent_brush(pal, thumb))
        p.drawRoundedRect(thumb, max(0, radius - 2), max(0, radius - 2))
        font = manager.font("small", semibold=True)
        p.setFont(font)
        icon_px = m.icon("md")
        fm = QFontMetrics(font)
        for i, (label, icon_name) in enumerate(self._items):
            cell = QRectF(inner.x() + i * seg, inner.y(), seg, inner.height())
            near = max(0.0, 1.0 - abs(self._thumb.value - i))          # 1 under the thumb
            hover = 0.5 if (i == self._hover_index and i != self._index) else 0.0
            fg = qc(mix(mix(pal.text2, pal.text, hover), pal.on_accent, near))
            tw = fm.horizontalAdvance(label)
            total = tw + ((icon_px + m.sp(1)) if icon_name else 0)
            x = cell.center().x() - total / 2
            if icon_name:
                draw_icon(p, icon_name, QRectF(x, cell.center().y() - icon_px / 2, icon_px, icon_px), fg)
                x += icon_px + m.sp(1)
            p.setPen(fg)
            p.drawText(QRectF(x, cell.top(), tw + 2, cell.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        if self._kbd_focus:
            draw_focus_ring(p, full, radius + 1, pal.focus)
        p.end()


# --------------------------------------------------------------------------
# Slider
# --------------------------------------------------------------------------


class AccentSlider(QSlider, _StyledMixin):
    """Horizontal slider: click anywhere to jump, accent-filled groove, round handle."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal,
                 parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._kbd_focus = False
        self._dragging = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = Tween(self, self.update)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(160), manager.metrics.h("sm"))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(60), manager.metrics.h("sm"))

    def _handle_d(self) -> float:
        return manager.metrics.px(16) + manager.metrics.px(2) * self._hover.value

    def _span(self) -> tuple[float, float]:
        d = manager.metrics.px(18)
        return d / 2, self.width() - d / 2

    def _value_at(self, x: float) -> int:
        lo, hi = self._span()
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                              int(round(x - lo)), max(1, int(hi - lo)))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if not self._dragging:
            self._hover.to(0.0)
        super().leaveEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        """Let the page scroll: an accidental wheel over a slider must not change it."""
        if not _wheel_to_scroll_area(self, event):
            event.ignore()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.setSliderDown(True)
            self.setValue(self._value_at(event.position().x()))
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self.setValue(self._value_at(event.position().x()))
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self._dragging = False
            self.setSliderDown(False)
            if not self.underMouse():
                self._hover.to(0.0)
            event.accept()

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = event.reason() in _KEYBOARD_REASONS
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = False
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)
        lo, hi = self._span()
        span = self.maximum() - self.minimum()
        frac = 0.0 if span <= 0 else (self.value() - self.minimum()) / span
        cx = lerp(lo, hi, frac)
        cy = self.height() / 2
        gh = m.px(4)
        groove = QRectF(lo, cy - gh / 2, hi - lo, gh)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(pal.border_hi, 0.55))
        p.drawRoundedRect(groove, gh / 2, gh / 2)
        fill = QRectF(lo, cy - gh / 2, max(0.0, cx - lo), gh)
        p.setBrush(accent_brush(pal, QRectF(lo, 0, hi - lo, gh)))
        p.drawRoundedRect(fill, gh / 2, gh / 2)
        d = self._handle_d()
        handle = QRectF(cx - d / 2, cy - d / 2, d, d)
        if pal.glow > 0 or self._kbd_focus or self._dragging:
            draw_glow(p, handle, pal.accent, d / 2, max(pal.glow, 0.5) * (0.4 + 0.6 * self._hover.value),
                      4 * m.scale)
        p.setBrush(qc(pal.text))
        p.drawEllipse(handle)
        p.setBrush(accent_brush(pal, handle.adjusted(d * 0.3, d * 0.3, -d * 0.3, -d * 0.3)))
        p.drawEllipse(handle.center(), d * 0.17, d * 0.17)
        if self._kbd_focus:
            draw_focus_ring(p, handle.adjusted(-3, -3, 3, 3), d / 2 + 3, pal.focus, 1.5)
        p.end()


# --------------------------------------------------------------------------
# Spin boxes and combo with painted chevrons
# --------------------------------------------------------------------------


def _paint_spin_chevrons(w: QWidget) -> None:
    pal, m = manager.palette, manager.metrics
    p = QPainter(w)
    col = qc(pal.text2 if w.isEnabled() else pal.dim)
    zone = m.sp(2.5)
    s = m.px(8)
    x = w.width() - zone / 2 - s / 2 - m.px(2)
    third = w.height() / 4
    draw_icon(p, "chevron_up", QRectF(x, third - s / 2 + m.px(1), s, s), col, 2.4)
    draw_icon(p, "chevron_down", QRectF(x, third * 3 - s / 2 - m.px(1), s, s), col, 2.4)
    p.end()


class Spin(QSpinBox):
    """``QSpinBox`` whose arrows are drawn with the shared chevron icon."""

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not _wheel_to_scroll_area(self, event):
            event.ignore()           # scroll the page, do not edit a value by accident

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        _paint_spin_chevrons(self)


class DSpin(QDoubleSpinBox):
    """``QDoubleSpinBox`` with drawn chevrons."""

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not _wheel_to_scroll_area(self, event):
            event.ignore()           # scroll the page, do not edit a value by accident

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        _paint_spin_chevrons(self)


class Combo(QComboBox):
    """``QComboBox`` with a drawn chevron."""

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not _wheel_to_scroll_area(self, event):
            event.ignore()           # scroll the page instead of changing the selection

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        s = m.px(10)
        zone = m.sp(3)
        col = qc(pal.text2 if self.isEnabled() else pal.dim)
        draw_icon(p, "chevron_down", QRectF(self.width() - zone / 2 - s / 2 - m.px(2),
                                            (self.height() - s) / 2, s, s), col, 2.2)
        p.end()


# --------------------------------------------------------------------------
# Key caps, chips, stats, rows
# --------------------------------------------------------------------------


class KeyCap(QWidget, _StyledMixin):
    """A small keyboard key (``F4``) used for hotkey hints."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._bind_style()

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = text
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:  # noqa: N802
        m = manager.metrics
        fm = QFontMetrics(manager.font("caption", mono=True, semibold=True))
        return QSize(max(m.px(24), fm.horizontalAdvance(self._text) + m.sp(2)), m.px(24))

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = min(m.r("chip") + 1, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(pal.border_hi, 0.9))
        p.drawRoundedRect(r, rad, rad)                       # the key's lower edge
        top = QRectF(r.x(), r.y(), r.width(), r.height() - m.px(2))
        p.setBrush(qc(mix(pal.raised, pal.text, 0.07)))
        p.setPen(QPen(qc(pal.border), 1))
        p.drawRoundedRect(top, rad, rad)
        p.setFont(manager.font("caption", mono=True, semibold=True))
        p.setPen(qc(pal.text))
        p.drawText(top, Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


class Chip(QWidget, _StyledMixin):
    """Rounded status label. ``kind``: ``neutral`` / ``accent`` / ``ok`` / ``warn``."""

    def __init__(self, text: str = "", kind: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text, self._kind = text, kind
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._bind_style()

    def set_state(self, text: str, kind: str) -> None:
        self._text, self._kind = text, kind
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        m = manager.metrics
        fm = QFontMetrics(manager.font("caption", semibold=True))
        return QSize(fm.horizontalAdvance(self._text) + m.sp(1.5) + m.px(6) + m.sp(2) + m.px(2),
                     m.px(24))

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        col = {"accent": pal.accent, "ok": pal.ok, "warn": pal.warn}.get(self._kind, pal.text2)
        p.setBrush(qc(col, 0.16))
        p.setPen(QPen(qc(col, 0.55), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        dot = m.px(6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(col))
        p.drawEllipse(QPointF(r.left() + m.sp(1.5), r.center().y()), dot / 2, dot / 2)
        p.setFont(manager.font("caption", semibold=True))
        p.setPen(qc(col))
        p.drawText(r.adjusted(m.sp(1.5) + dot + m.px(6), 0, -m.sp(1), 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)
        p.end()


class Stat(QWidget):
    """A caption over a value (notes, chords, duration)."""

    def __init__(self, label: str, value: str = "0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        manager.spaced(lay, 0, 0.5)
        self._label = QLabel(label)
        self._label.setObjectName("statlabel")
        self._value = QLabel(value)
        self._value.setObjectName("statvalue")
        lay.addWidget(self._label)
        lay.addWidget(self._value)

    def set_value(self, text: str) -> None:
        self._value.setText(text)

    def value_text(self) -> str:
        return self._value.text()


class SettingRow(QWidget):
    """Title + hint on the left, optional extra control and an optional toggle on the right.

    Clicking the text flips the toggle, like a native settings list.
    """

    def __init__(self, title: str, hint: str = "", *, toggle: bool = True,
                 trailing: QWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        manager.spaced(lay, (0, 0.5, 0, 0.5), 2)
        texts = QVBoxLayout()
        manager.spaced(texts, 0, 0.5)
        self.title = QLabel(title)
        self.title.setObjectName("rowtitle")
        self.title.setWordWrap(True)
        self.title.setMinimumWidth(0)
        texts.addWidget(self.title)
        self.hint = QLabel(hint)
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.hint.setMinimumWidth(0)
        self.hint.setVisible(bool(hint))
        texts.addWidget(self.hint)
        lay.addLayout(texts, 1)
        self.trailing = trailing
        if trailing is not None:
            lay.addWidget(trailing, 0, Qt.AlignmentFlag.AlignVCenter)
        self.toggle: Toggle | None = Toggle() if toggle else None
        if self.toggle is not None:
            lay.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignVCenter)
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (self.toggle is not None and self.toggle.isEnabled()
                and event.button() == Qt.MouseButton.LeftButton):
            self.toggle.toggle()
        super().mouseReleaseEvent(event)


def field(label: str, control: QWidget, hint: str = "") -> QWidget:
    """A caption above ``control`` (the form layout used in narrow columns)."""
    box = QWidget()
    lay = QVBoxLayout(box)
    manager.spaced(lay, 0, 0.5)
    cap = QLabel(label)
    cap.setObjectName("hint")
    lay.addWidget(cap)
    lay.addWidget(control)
    if hint:
        h = QLabel(hint)
        h.setObjectName("hint")
        h.setWordWrap(True)
        lay.addWidget(h)
    return box


class AccentStripe(QWidget, _StyledMixin):
    """The V1.4 signature: a hairline of the theme's accent across the top.

    It makes a theme switch visible at a glance even when the rest of the window
    is covered by cards, and it costs three pixels of height.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._bind_style()
        self._on_style()

    def _on_style(self) -> None:
        self.setFixedHeight(max(2, manager.metrics.px(3)))
        super()._on_style()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal = manager.palette
        p = QPainter(self)
        grad = QLinearGradient(0, 0, max(1, self.width()), 0)
        grad.setColorAt(0.0, qc(pal.accent))
        grad.setColorAt(1.0, qc(pal.accent2 if pal.gradient else pal.accent))
        p.fillRect(self.rect(), grad)
        p.end()


class ThemeChip(QWidget, _StyledMixin):
    """The current theme as a clickable strip of its own colours.

    Always in the header, so every skin is one click away from every page.
    """

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = None
        self._hover = Tween(self, self.update)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._kbd_focus = False
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._bind_style()
        self._on_style()

    def _on_style(self) -> None:
        self.setFixedHeight(manager.metrics.px(30))
        super()._on_style()

    def set_theme(self, theme) -> None:
        self._theme = theme
        name = getattr(theme, "name", "Theme")
        suffix = "" if getattr(theme, "builtin", True) else " (custom)"
        self.setToolTip(f"Theme: {name}{suffix} - click to browse every theme")
        self.setAccessibleName(f"Theme: {name}{suffix}")
        self.updateGeometry()
        self.update()

    def _name_width(self) -> int:
        name = getattr(self._theme, "name", "Theme")
        return min(QFontMetrics(manager.font("caption", semibold=True)).horizontalAdvance(name),
                   manager.metrics.px(120))

    def sizeHint(self) -> QSize:  # noqa: N802
        m = manager.metrics
        dots = 4 * m.px(7) + 3 * m.px(3)
        return QSize(m.sp(1) + dots + m.sp(1) + self._name_width() + m.sp(1) + m.px(12), m.px(30))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = event.reason() in _KEYBOARD_REASONS
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._kbd_focus = False
        super().focusOutEvent(event)
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(qc(mix(pal.border, pal.accent, 0.55 * self._hover.value)), 1))
        p.setBrush(qc(mix(pal.raised, pal.accent, 0.10 * self._hover.value)))
        radius = m.r("chip")
        p.drawRoundedRect(r, radius, radius)
        d, gap = m.px(7), m.px(3)
        x = r.left() + m.sp(1)
        for colour in (pal.accent, pal.accent2, pal.text, pal.surface):
            p.setPen(QPen(qc(pal.border_hi), 1) if colour == pal.surface else Qt.PenStyle.NoPen)
            p.setBrush(qc(colour))
            p.drawEllipse(QRectF(x, r.center().y() - d / 2, d, d))
            x += d + gap
        x += m.sp(0.5)
        text_w = r.right() - m.px(12) - x
        font = manager.font("caption", semibold=True)
        p.setFont(font)
        p.setPen(qc(pal.text2 if self._hover.value < 0.5 else pal.text))
        name = getattr(self._theme, "name", "Theme")
        p.drawText(QRectF(x, r.top(), max(0.0, text_w), r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideRight, int(max(0.0, text_w))))
        s = m.px(12)
        draw_icon(p, "chevron_down", QRectF(r.right() - s - m.px(3), r.center().y() - s / 2, s, s),
                  qc(pal.text2), 1.8)
        if self._kbd_focus:
            draw_focus_ring(p, r, radius, pal.focus, 1.5)
        p.end()


class IconLabel(QWidget, _StyledMixin):
    """A painted icon (``role``: ``text`` / ``text2`` / ``accent`` / ``dim``)."""

    def __init__(self, name: str, size: str = "md", role: str = "text2",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name, self._size, self._role = name, size, role
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        s = manager.metrics.icon(self._size)
        return QSize(s, s)

    def paintEvent(self, event) -> None:  # noqa: N802
        pal = manager.palette
        p = QPainter(self)
        draw_icon(p, self._name, QRectF(self.rect()), qc(getattr(pal, self._role)))
        p.end()
