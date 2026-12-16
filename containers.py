"""Layout-level widgets: cards, sidebar, tabs, animated page stack, timeline ruler,
theme tiles, a slide-in drawer and the theme crossfade.

Like ``widgets.py`` everything paints from ``style.manager``.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize,
                            Qt, QVariantAnimation, Signal)
from PySide6.QtGui import QBrush, QFontMetrics, QLinearGradient, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGraphicsOpacityEffect, QLabel, QLayout,
                               QLayoutItem, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

import version
from icons import draw_brand, draw_icon
from paintutil import accent_brush, draw_focus_ring, draw_glow, lerp, qc
from style import QWIDGETSIZE_MAX, Tween, manager
from themes import Theme, mix
from widgets import _KEYBOARD_REASONS, _StyledMixin

# --------------------------------------------------------------------------
# Card
# --------------------------------------------------------------------------


class _CardHeader(QWidget, _StyledMixin):
    """Painted card title row: icon, title and (when collapsible) an animated chevron."""

    clicked = Signal()

    def __init__(self, title: str, icon: str, collapsible: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title, self._icon, self._collapsible = title, icon, collapsible
        self._open = Tween(self, self.update, 1.0)
        self._hover = Tween(self, self.update)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if collapsible:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(80), manager.metrics.h("sm") + manager.metrics.sp(0.5))

    def set_open(self, is_open: bool) -> None:
        self._open.to(1.0 if is_open else 0.0, manager.metrics.ms("base"))

    def enterEvent(self, event) -> None:  # noqa: N802
        if self._collapsible:
            self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._collapsible and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x = 0.0
        if self._icon:
            s = m.icon("md")
            box = QRectF(0, (self.height() - s - m.px(6)) / 2, s + m.px(6), s + m.px(6))
            p.setPen(Qt.PenStyle.NoPen)           # a soft accent chip behind the icon
            p.setBrush(qc(pal.accent_soft))
            p.drawRoundedRect(box, max(4.0, m.r("chip") * 0.6), max(4.0, m.r("chip") * 0.6))
            draw_icon(p, self._icon, box.adjusted(m.px(3), m.px(3), -m.px(3), -m.px(3)),
                      qc(pal.accent))
            x = box.width() + m.sp(1)
        p.setFont(manager.font("title", semibold=True))
        p.setPen(qc(mix(pal.text, pal.accent, 0.25 * self._hover.value)))
        p.drawText(QRectF(x, 0, self.width() - x - m.sp(3), self.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._title)
        if self._collapsible:
            s = m.px(14)
            c = QPointF(self.width() - s / 2 - m.px(2), self.height() / 2)
            p.translate(c)
            p.rotate(-90 * (1.0 - self._open.value))
            draw_icon(p, "chevron_down", QRectF(-s / 2, -s / 2, s, s), qc(pal.text2), 2.2)
        p.end()


class Card(QFrame, _StyledMixin):
    """A rounded surface with an optional title, icon and collapsible body.

    Add content to ``card.body`` (a ``QVBoxLayout``). ``key`` identifies the card
    when its collapsed state is remembered between launches.
    """

    collapsedChanged = Signal(bool)

    def __init__(self, title: str = "", *, icon: str = "", collapsible: bool = False,
                 key: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self._collapsed = False
        self._anim: QVariantAnimation | None = None
        self.setObjectName("card")
        outer = QVBoxLayout(self)
        manager.spaced(outer, (2, 1.5, 2, 2), 1)
        self.header: _CardHeader | None = None
        if title:
            self.header = _CardHeader(title, icon, collapsible)
            self.header.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
            outer.addWidget(self.header)
        self._host = QWidget()
        self._host.setObjectName("cardbody")
        self.body = QVBoxLayout(self._host)
        manager.spaced(self.body, 0, 1.5)
        outer.addWidget(self._host, 1)
        self._bind_style()

    def add(self, widget: QWidget | QLayout, stretch: int = 0) -> None:
        """Append a widget or layout to the card body."""
        if isinstance(widget, QLayout):
            self.body.addLayout(widget, stretch)
        else:
            self.body.addWidget(widget, stretch)

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        """Collapse or expand the body (animated when visible)."""
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        if self.header is not None:
            self.header.set_open(not collapsed)
        host = self._host
        if self._anim is not None:
            self._anim.stop()
        if not (animate and manager.animations and self.isVisible()):
            host.setVisible(not collapsed)
            host.setMaximumHeight(QWIDGETSIZE_MAX)
            self.collapsedChanged.emit(collapsed)
            return
        end = 0 if collapsed else max(1, host.sizeHint().height())
        host.setVisible(True)
        anim = QVariantAnimation(self)
        anim.setDuration(manager.metrics.ms("base"))
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(host.height() if collapsed else 0)
        anim.setEndValue(end)
        anim.valueChanged.connect(lambda v: host.setMaximumHeight(int(v)))
        anim.finished.connect(lambda: self._anim_done(collapsed))
        self._anim = anim
        anim.start()
        self.collapsedChanged.emit(collapsed)

    def _anim_done(self, collapsed: bool) -> None:
        self._host.setMaximumHeight(QWIDGETSIZE_MAX)
        self._host.setVisible(not collapsed)

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = m.r("card")
        # A very soft top-to-bottom wash and a hairline highlight lift the card
        # off the page without adding a border-heavy "boxed" look.
        fill = QLinearGradient(r.topLeft(), r.bottomLeft())
        lift = 0.05 if not pal.light else 0.35
        fill.setColorAt(0.0, qc(mix(pal.surface, "#ffffff", lift)))
        fill.setColorAt(1.0, qc(pal.surface))
        p.setBrush(QBrush(fill))
        p.setPen(QPen(qc(pal.border), 1))
        p.drawRoundedRect(r, rad, rad)
        if rad > 2:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc("#ffffff", 0.04 if not pal.light else 0.55))
            p.drawRoundedRect(QRectF(r.left() + rad, r.top() + 1, r.width() - 2 * rad, 1), 0.5, 0.5)
        if self.header is not None and not self._collapsed:
            y = self.header.geometry().bottom() + m.sp(0.5)
            p.setPen(QPen(qc(pal.border, 0.85), 1))
            p.drawLine(QPointF(m.sp(2), y), QPointF(self.width() - m.sp(2), y))
        p.end()


# --------------------------------------------------------------------------
# Sidebar
# --------------------------------------------------------------------------


class NavButton(QAbstractButton, _StyledMixin):
    """One sidebar entry: icon + label. Painted over the sidebar's sliding pill."""

    def __init__(self, text: str, icon: str, sidebar: "Sidebar", *, checkable: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sidebar = sidebar
        self._icon = icon
        self._kbd_focus = False
        self.setText(text)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = Tween(self, self.update)
        self.is_page = False
        self.page_active = False
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(120), manager.metrics.h("lg"))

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
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        body = QRectF(self.rect())
        radius = m.r("control") + 2
        hov = self._hover.value
        active = self.page_active or (self.isCheckable() and self.isChecked())
        if hov > 0.01 and not self.page_active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(pal.text, 0.06 * hov))
            p.drawRoundedRect(body, radius, radius)
        fg = qc(pal.accent if active else mix(pal.text2, pal.text, hov))
        s = m.icon("lg")
        # the icon stays centred on the collapsed rail, so it never jumps while expanding
        cx = self._sidebar.rail_width() / 2 - m.sp(1)
        draw_icon(p, self._icon, QRectF(cx - s / 2, (self.height() - s) / 2, s, s), fg)
        reveal = self._sidebar.reveal
        if reveal > 0.02:
            p.setFont(manager.font("body", semibold=active))
            p.setPen(qc(pal.text if active else mix(pal.text2, pal.text, hov), reveal))
            x = cx + s / 2 + m.sp(1.5)
            p.drawText(QRectF(x, 0, self.width() - x - m.sp(1), self.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                                     int(self.width() - x - m.sp(1))))
            if self.isCheckable() and not self.is_page and self.isChecked():
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(pal.accent, reveal))
                p.drawEllipse(QPointF(self.width() - m.sp(1.5), self.height() / 2), m.px(3), m.px(3))
        if self._kbd_focus:
            draw_focus_ring(p, body, radius, pal.focus)
        p.end()


class _Brand(QWidget, _StyledMixin):
    """Logo tile and app name at the top of the sidebar."""

    def __init__(self, sidebar: "Sidebar", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sidebar = sidebar
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(120), manager.metrics.h("xl") + manager.metrics.sp(0.5))

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        s = m.px(32)
        cx = self._sidebar.rail_width() / 2 - m.sp(1)
        tile = QRectF(cx - s / 2, (self.height() - s) / 2, s, s)
        draw_brand(p, tile, pal.accent, pal.accent2, pal.on_accent)
        reveal = self._sidebar.reveal
        if reveal > 0.02:
            x = tile.right() + m.sp(1.5)
            p.setFont(manager.font("body", semibold=True))
            p.setPen(qc(pal.text, reveal))
            p.drawText(QRectF(x, 0, self.width() - x, self.height() / 2 + m.px(4)),
                       Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, "Auto Piano")
            p.setFont(manager.font("caption"))
            p.setPen(qc(pal.dim, reveal))
            p.drawText(QRectF(x, self.height() / 2 + m.px(4), self.width() - x, self.height() / 2),
                       Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       f"Studio {version.__version__}")
        p.end()


class Sidebar(QWidget, _StyledMixin):
    """Navigation rail that expands to icons + labels, with a sliding selection pill."""

    currentChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.reveal = 1.0
        self._expanded = True
        self._pages: list[NavButton] = []
        self._current = -1
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)  # fills its own rail
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._lay = QVBoxLayout(self)
        manager.spaced(self._lay, (1, 1, 1, 1.5), 0.5)
        self._lay.addWidget(_Brand(self))
        self._lay.addSpacing(manager.metrics.sp(1))
        self._footer_start = self._lay.count()
        self._lay.addStretch(1)
        self._reveal = Tween(self, self._on_reveal, 1.0)
        self._pill_y = Tween(self, self.update, 0.0)
        self._pill_h = Tween(self, self.update, 0.0)
        self._bind_style()
        self._apply_width()

    # ---- geometry -------------------------------------------------------------

    def rail_width(self) -> int:
        return manager.metrics.px(64)

    def full_width(self) -> int:
        return manager.metrics.px(216)

    def _apply_width(self) -> None:
        self.setFixedWidth(round(lerp(self.rail_width(), self.full_width(), self.reveal)))

    def _on_reveal(self) -> None:
        self.reveal = self._reveal.value
        self._apply_width()
        for b in self.findChildren(NavButton):
            b.setToolTip(b.text() if self.reveal < 0.5 else "")
        self.update()

    def _on_style(self) -> None:
        self._apply_width()
        self.update()
        super()._on_style()

    # ---- items ----------------------------------------------------------------

    def add_page(self, text: str, icon: str) -> int:
        """Add a navigation page entry; returns its index."""
        btn = NavButton(text, icon, self)
        btn.is_page = True
        idx = len(self._pages)
        btn.clicked.connect(lambda _c=False, i=idx: self.set_current(i))
        self._pages.append(btn)
        self._lay.insertWidget(self._footer_start + idx, btn)
        if self._current < 0:
            self._current = 0
            btn.page_active = True
        return idx

    def add_action(self, text: str, icon: str, *, checkable: bool = False) -> NavButton:
        """Add a footer action (e.g. HUD toggle, Mini player) under the pages."""
        btn = NavButton(text, icon, self, checkable=checkable)
        self._lay.addWidget(btn)
        return btn

    def current(self) -> int:
        return self._current

    def set_current(self, index: int, animate: bool = True) -> None:
        """Select a page entry (emits ``currentChanged`` when it changes)."""
        if not 0 <= index < len(self._pages):
            return
        changed = index != self._current
        for i, b in enumerate(self._pages):
            b.page_active = i == index
            b.update()
        self._current = index
        if changed:
            self.currentChanged.emit(index)     # show the page before the pill starts moving
        self._move_pill(animate and changed)

    def _move_pill(self, animate: bool) -> None:
        if not 0 <= self._current < len(self._pages):
            return
        b = self._pages[self._current]
        if animate:
            self._pill_y.to(float(b.y()), manager.metrics.ms("base"))
            self._pill_h.to(float(b.height()), manager.metrics.ms("base"))
        else:
            self._pill_y.set(float(b.y()))
            self._pill_h.set(float(b.height()))

    def set_expanded(self, expanded: bool, animate: bool = True) -> None:
        """Show labels (``True``) or collapse to the icon rail."""
        self._expanded = expanded
        self._reveal.to(1.0 if expanded else 0.0, manager.metrics.ms("slow") if animate else 0)

    @property
    def expanded(self) -> bool:
        return self._expanded

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._pill_y.running:
            self._move_pill(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._move_pill(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # A faint accent tint at the top makes the rail feel lit from the brand
        # mark instead of being one flat rectangle.
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, qc(mix(pal.sidebar, pal.accent, 0.045)))
        grad.setColorAt(0.40, qc(pal.sidebar))
        p.fillRect(self.rect(), QBrush(grad))
        p.setPen(QPen(qc(pal.border), 1))
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
        if self._pages:
            pad = m.sp(1)
            pill = QRectF(pad, self._pill_y.value, self.width() - 2 * pad - 1, self._pill_h.value)
            r = m.r("control") + 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(pal.accent_soft))
            p.drawRoundedRect(pill, r, r)
            bar = QRectF(pill.left(), pill.top() + pill.height() * 0.25, m.px(3), pill.height() * 0.5)
            p.setBrush(accent_brush(pal, QRectF(bar.left(), bar.top(), bar.width(), bar.height()),
                                    horizontal=False))
            p.drawRoundedRect(bar, 1.5, 1.5)
        p.end()


# --------------------------------------------------------------------------
# Tabs and animated page stack
# --------------------------------------------------------------------------


class PageStack(QStackedWidget):
    """``QStackedWidget`` that crossfades from the old page to the new one.

    The old page is grabbed once and shown over the new page as a fading
    snapshot. The new page is fully live from the first frame, so its own
    painting never runs through an opacity effect (that made the switch stutter
    on a busy page).
    """

    def __init__(self, parent: QWidget | None = None, *, opaque: bool = False) -> None:
        super().__init__(parent)
        self._opaque = bool(opaque)
        if self._opaque:
            # The main page area fills itself. Without this its pages are
            # transparent, so every page switch dirtied the whole window - the
            # full repaint that showed as a white flash when animations were off.
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._fx_anim: QPropertyAnimation | None = None
        self._fx_overlay: QLabel | None = None

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._opaque:
            p = QPainter(self)
            p.fillRect(event.rect(), qc(manager.palette.bg))
            p.end()
        super().paintEvent(event)

    def _finish_fade(self) -> None:
        """Stop a running crossfade and remove its snapshot now."""
        if self._fx_anim is not None:
            self._fx_anim.stop()
            self._fx_anim = None
        overlay = self._fx_overlay
        self._fx_overlay = None
        if overlay is not None:
            try:
                overlay.hide()
                overlay.deleteLater()
            except RuntimeError:
                pass

    def _end_fade(self, anim: QPropertyAnimation, overlay: QLabel) -> None:
        """Forget a finished snapshot (a newer fade may have replaced it)."""
        if self._fx_anim is anim:
            self._fx_anim = None
        if self._fx_overlay is overlay:
            self._fx_overlay = None
        try:
            overlay.deleteLater()
        except RuntimeError:
            pass

    def finish_transition(self) -> None:
        """Land the current page at full opacity (the Animations switch just went off)."""
        self._finish_fade()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._finish_fade()               # a snapshot at the old size would be clipped

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if index == self.currentIndex() or not manager.animations or not self.isVisible():
            self._finish_fade()
            super().setCurrentIndex(index)
            return
        page = self.widget(index)
        if page is None:
            return
        if self._fx_overlay is not None:
            # A fade is still running. Capture the page area as it looks right
            # now (the old picture already mixed with the page behind it), so
            # the next fade starts from what the eye sees, not from a jump to
            # the page in between.
            snapshot = self.grab()
        else:
            old = self.currentWidget()
            if old is None or old is page:
                super().setCurrentIndex(index)
                return
            snapshot = old.grab()
        self._finish_fade()
        super().setCurrentIndex(index)
        if snapshot.isNull():
            return
        overlay = QLabel(self)
        overlay.setPixmap(snapshot)
        overlay.setGeometry(self.rect())
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        overlay.setScaledContents(False)
        overlay.show()
        overlay.raise_()
        fx = QGraphicsOpacityEffect(overlay)
        fx.setOpacity(1.0)
        overlay.setGraphicsEffect(fx)
        anim = QPropertyAnimation(fx, b"opacity", overlay)
        anim.setDuration(manager.metrics.ms("base"))
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        anim.finished.connect(lambda: self._end_fade(anim, overlay))
        self._fx_anim, self._fx_overlay = anim, overlay
        anim.start()

    def setCurrentWidget(self, widget: QWidget) -> None:  # noqa: N802
        self.setCurrentIndex(self.indexOf(widget))


class _TabBar(QWidget, _StyledMixin):
    """Text tabs with a sliding underline."""

    currentChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: list[str] = []
        self._index = 0
        self._hover = -1
        self._kbd_focus = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._ux = Tween(self, self.update, 0.0)
        self._uw = Tween(self, self.update, 0.0)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(200), manager.metrics.h("md") + manager.metrics.sp(0.5))

    def add(self, label: str) -> int:
        self._labels.append(label)
        self.update()
        return len(self._labels) - 1

    def _spans(self) -> list[tuple[float, float]]:
        m = manager.metrics
        fm = QFontMetrics(manager.font("body", semibold=True))
        pad = m.sp(2)
        spans, x = [], 0.0
        for label in self._labels:
            w = fm.horizontalAdvance(label) + 2 * pad
            spans.append((x, w))
            x += w + m.sp(0.5)
        return spans

    def set_index(self, index: int, animate: bool = True) -> None:
        if not 0 <= index < len(self._labels):
            return
        changed = index != self._index
        self._index = index
        x, w = self._spans()[index]
        if animate and changed:
            self._ux.to(x, 220)
            self._uw.to(w, 220)
        else:
            self._ux.set(x)
            self._uw.set(w)
        self.update()
        if changed:
            self.currentChanged.emit(index)

    def _index_at(self, x: float) -> int:
        for i, (sx, sw) in enumerate(self._spans()):
            if sx <= x <= sx + sw:
                return i
        return -1

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._index_at(event.position().x())
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._index_at(event.position().x())
        if event.button() == Qt.MouseButton.LeftButton and idx >= 0:
            self.set_index(idx)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Left:
            self.set_index(self._index - 1)
        elif event.key() == Qt.Key.Key_Right:
            self.set_index(self._index + 1)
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
        base_y = self.height() - 1
        p.setPen(QPen(qc(pal.border), 1))
        p.drawLine(0, base_y, self.width(), base_y)
        font_sel, font = manager.font("body", semibold=True), manager.font("body")
        for i, (x, w) in enumerate(self._spans()):
            sel = i == self._index
            p.setFont(font_sel if sel else font)
            col = pal.text if sel else mix(pal.text2, pal.text, 0.5 if i == self._hover else 0.0)
            p.setPen(qc(col))
            p.drawText(QRectF(x, 0, w, self.height() - m.px(2)), Qt.AlignmentFlag.AlignCenter,
                       self._labels[i])
        bar_h = m.px(3)
        bar = QRectF(self._ux.value, self.height() - bar_h - 1, self._uw.value, bar_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent_brush(pal, bar))
        p.drawRoundedRect(bar, bar_h / 2, bar_h / 2)
        if self._kbd_focus:
            draw_focus_ring(p, QRectF(self.rect()), m.r("control"), pal.focus, 1.5)
        p.end()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._labels and not self._ux.running:
            x, w = self._spans()[self._index]
            self._ux.set(x)
            self._uw.set(w)


class TabHost(QWidget):
    """Tab bar + fading page stack. API mirrors ``QTabWidget`` (what the window uses)."""

    currentChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        manager.spaced(lay, 0, 1)
        self._bar = _TabBar()
        self._stack = PageStack()
        lay.addWidget(self._bar)
        lay.addWidget(self._stack, 1)
        self._bar.currentChanged.connect(self._on_bar)

    def addTab(self, widget: QWidget, label: str) -> int:  # noqa: N802
        self._stack.addWidget(widget)
        return self._bar.add(label)

    def _on_bar(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        self.currentChanged.emit(index)

    def currentIndex(self) -> int:  # noqa: N802
        return self._stack.currentIndex()

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        self._bar.set_index(index)

    def count(self) -> int:
        return self._stack.count()

    def widget(self, index: int) -> QWidget:
        return self._stack.widget(index)


# --------------------------------------------------------------------------
# Timeline ruler (progress + loop range)
# --------------------------------------------------------------------------


def ruler_position(fraction: float, start_pct: float, end_pct: float) -> float:
    """Where the playhead sits on the whole-song ruler (0..1).

    ``fraction`` is progress through the *played range*, which is the loop range
    when Loop Start/End are set; the ruler shows the whole song.
    """
    lo = max(0.0, min(100.0, start_pct)) / 100.0
    hi = max(0.0, min(100.0, end_pct)) / 100.0
    if hi < lo:
        lo = hi
    return lo + max(0.0, min(1.0, fraction)) * (hi - lo)


class Ruler(QWidget, _StyledMixin):
    """Progress track with 10 % ticks and the loop range shaded (display only)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fraction = 0.0
        self._active = False
        self._loop = (0.0, 100.0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(240), manager.metrics.px(28))

    def set_progress(self, fraction: float, active: bool) -> None:
        if fraction != self._fraction or active != self._active:
            self._fraction, self._active = fraction, active
            self.update()

    def set_loop(self, start_pct: float, end_pct: float) -> None:
        if (start_pct, end_pct) != self._loop:
            self._loop = (start_pct, end_pct)
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad = m.px(8)
        x0, x1 = pad, self.width() - pad
        cy = self.height() / 2
        th = m.px(6)
        track = QRectF(x0, cy - th / 2, x1 - x0, th)
        # 10 % ticks
        p.setPen(QPen(qc(pal.border_hi, 0.6), 1))
        for i in range(11):
            x = lerp(x0, x1, i / 10)
            tick = m.px(6) if i % 5 == 0 else m.px(3)
            p.drawLine(QPointF(x, cy + th / 2 + m.px(2)), QPointF(x, cy + th / 2 + m.px(2) + tick))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(pal.border, 0.9))
        p.drawRoundedRect(track, th / 2, th / 2)
        lo, hi = self._loop
        has_loop = (lo > 0.0 or hi < 100.0) and hi > lo
        if has_loop:
            a, b = lerp(x0, x1, lo / 100), lerp(x0, x1, hi / 100)
            region = QRectF(a, cy - m.px(10), b - a, m.px(20))
            p.setBrush(qc(pal.accent, 0.13))
            p.drawRoundedRect(region, m.px(4), m.px(4))
            p.setBrush(qc(pal.accent, 0.9))
            for x in (a, b):
                p.drawRoundedRect(QRectF(x - m.px(1.5), cy - m.px(10), m.px(3), m.px(20)), 1.5, 1.5)
        if self._active:
            pos = ruler_position(self._fraction, lo, hi)
            start = lo / 100 if has_loop else 0.0
            fill = QRectF(lerp(x0, x1, start), track.y(), lerp(x0, x1, pos) - lerp(x0, x1, start), th)
            p.setBrush(accent_brush(pal, QRectF(x0, 0, x1 - x0, th)))
            p.drawRoundedRect(fill, th / 2, th / 2)
            hx = lerp(x0, x1, pos)
            d = m.px(14)
            head = QRectF(hx - d / 2, cy - d / 2, d, d)
            draw_glow(p, head, pal.accent, d / 2, max(pal.glow, 0.35), 4 * m.scale)
            p.setBrush(qc(pal.text))
            p.drawEllipse(head)
        p.end()


# --------------------------------------------------------------------------
# Theme tiles
# --------------------------------------------------------------------------


class ThemeTile(QAbstractButton, _StyledMixin):
    """A small preview of one theme; click to apply it."""

    def __init__(self, theme: Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme = theme
        self._kbd_focus = False
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(theme.name + (" (custom)" if not theme.builtin else ""))
        self._hover = Tween(self, self.update)
        self._bind_style()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(148), manager.metrics.px(88))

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
        from themes import derive_palette
        pal, m = manager.palette, manager.metrics
        t = self.theme
        tp = derive_palette(t)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        rad = m.r("card")
        sel, hov = self.isChecked(), self._hover.value
        p.setBrush(qc(t.bg_main))
        edge = pal.accent if sel else mix(tp.border, pal.accent, 0.6 * hov)
        p.setPen(QPen(qc(edge), 2 if sel else 1))
        p.drawRoundedRect(r, rad, rad)
        pad = m.sp(1)
        inner = r.adjusted(pad, pad, -pad, -pad)
        name_h = m.px(18)
        mock = QRectF(inner.x(), inner.y(), inner.width(), inner.height() - name_h - m.px(2))
        p.setBrush(qc(tp.surface))
        p.setPen(QPen(qc(tp.border), 1))
        p.drawRoundedRect(mock, max(2, rad - 3), max(2, rad - 3))
        # a tiny "UI": two text lines, an input, an accent pill
        lx, ly, lw = mock.x() + m.px(8), mock.y() + m.px(8), mock.width() * 0.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(t.text_primary))
        p.drawRoundedRect(QRectF(lx, ly, lw * 0.8, m.px(4)), 2, 2)
        p.setBrush(qc(t.text_secondary, 0.85))
        p.drawRoundedRect(QRectF(lx, ly + m.px(9), lw, m.px(3)), 1.5, 1.5)
        p.setBrush(qc(t.bg_input))
        p.setPen(QPen(qc(tp.border), 1))
        p.drawRoundedRect(QRectF(lx, mock.bottom() - m.px(15), lw, m.px(8)), 2, 2)
        btn = QRectF(mock.right() - m.px(38), mock.bottom() - m.px(17), m.px(30), m.px(11))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent_brush(tp, btn))
        p.drawRoundedRect(btn, btn.height() / 2, btn.height() / 2)
        dot = QRectF(mock.right() - m.px(20), mock.y() + m.px(7), m.px(12), m.px(8))
        p.setBrush(accent_brush(tp, dot))
        p.drawRoundedRect(dot, dot.height() / 2, dot.height() / 2)
        # name in the theme's own colours
        p.setFont(manager.font("small", semibold=True))
        p.setPen(qc(t.text_primary))
        name_rect = QRectF(inner.x() + m.px(2), inner.bottom() - name_h,
                           inner.width() - m.px(4) - (m.px(20) if (sel or not t.builtin) else 0), name_h)
        p.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QFontMetrics(manager.font("small", semibold=True)).elidedText(
                       t.name, Qt.TextElideMode.ElideRight, int(name_rect.width())))
        if sel:
            d = m.px(16)
            badge = QRectF(inner.right() - d, inner.bottom() - d - m.px(1), d, d)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(pal.accent))
            p.drawEllipse(badge)
            draw_icon(p, "check", badge.adjusted(3, 3, -3, -3), qc(pal.on_accent), 3.0)
        elif not t.builtin:
            p.setBrush(qc(t.accent))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(inner.right() - m.px(6), inner.bottom() - m.px(9)), m.px(3), m.px(3))
        if self._kbd_focus:
            draw_focus_ring(p, QRectF(self.rect()), rad + 1, pal.focus)
        p.end()


class FlowLayout(QLayout):
    """Left-to-right layout that wraps onto a new line instead of clipping.

    Rows of buttons used to demand their full preferred width even when the
    window was narrower, which produced a horizontal scrollbar (or a clipped
    right edge at large font/UI scales). This layout gives the row a minimum
    width of its widest item, so it stays usable at every supported size.
    """

    def __init__(self, parent: QWidget | None = None, spacing: int = -1) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def spacing(self) -> int:
        """Gap between items (a sane 6 px when no spacing was set)."""
        return self._spacing if self._spacing >= 0 else 6

    def setSpacing(self, spacing: int) -> None:  # noqa: N802
        """Keep ``manager.spaced``/UI-scale changes in the layout's own gap."""
        self._spacing = spacing
        self.invalidate()

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.sizeHint())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        left, top = rect.x() + m.left(), rect.y() + m.top()
        width = max(0, rect.width() - m.left() - m.right())
        x, y, line_h = left, top, 0
        for item in self._items:
            hint = item.sizeHint()
            if x > left and x + hint.width() > left + width:
                x = left
                y += line_h + self.spacing()
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self.spacing()
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


class TileLayout(QLayout):
    """Uniform tiles that stretch to fill each row (height depends on the width)."""

    def __init__(self, parent: QWidget | None = None, min_tile: int = 148, gap: int = 8) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._min_tile = min_tile
        self._gap = gap

    def set_metrics(self, min_tile: int, gap: int) -> None:
        self._min_tile, self._gap = min_tile, gap
        self.invalidate()

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def _columns(self, width: int) -> int:
        return max(1, (width + self._gap) // (self._min_tile + self._gap))

    def _tile_h(self) -> int:
        return self._items[0].sizeHint().height() if self._items else 0

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        if not self._items:
            return 0
        cols = self._columns(width)
        rows = -(-len(self._items) // cols)
        return rows * self._tile_h() + (rows - 1) * self._gap

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        if not self._items:
            return
        cols = self._columns(rect.width())
        tile_w = (rect.width() - (cols - 1) * self._gap) // cols
        tile_h = self._tile_h()
        for i, item in enumerate(self._items):
            row, col = divmod(i, cols)
            item.setGeometry(QRect(rect.x() + col * (tile_w + self._gap),
                                   rect.y() + row * (tile_h + self._gap), tile_w, tile_h))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._min_tile, self.heightForWidth(self._min_tile))

    def minimumSize(self) -> QSize:  # noqa: N802
        return QSize(self._min_tile, self._tile_h())


class ThemeGrid(QWidget, _StyledMixin):
    """Grid of :class:`ThemeTile`; emits ``themeClicked(name)``."""

    themeClicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = TileLayout(self)
        self._tiles: list[ThemeTile] = []
        self._current = ""
        self._bind_style()
        self._on_style()

    def set_themes(self, themes: list[Theme], current: str) -> None:
        for tile in self._tiles:
            self._layout.removeWidget(tile)
            tile.deleteLater()
        self._tiles = []
        for theme in themes:
            tile = ThemeTile(theme)
            tile.clicked.connect(lambda _c=False, n=theme.name: self.themeClicked.emit(n))
            self._layout.addWidget(tile)
            self._tiles.append(tile)
        self.set_current(current)
        self.updateGeometry()

    def set_current(self, name: str) -> None:
        self._current = name
        for tile in self._tiles:
            tile.setChecked(tile.theme.name.casefold() == name.casefold())

    def _on_style(self) -> None:
        m = manager.metrics
        self._layout.set_metrics(m.px(148), m.sp(1))
        super()._on_style()

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._layout.heightForWidth(width)


# --------------------------------------------------------------------------
# Slide-in drawer and theme crossfade
# --------------------------------------------------------------------------


class Drawer(QWidget, _StyledMixin):
    """Side panel that slides open and closed (width animation, content never squeezed)."""

    openChanged = Signal(bool)

    def __init__(self, content: QWidget, width_px: int = 340, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._content = content
        content.setParent(self)
        self._width_px = width_px
        self._open = True
        self._t = Tween(self, self._apply, 1.0)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._bind_style()
        self._apply()

    def full_width(self) -> int:
        return manager.metrics.px(self._width_px)

    def _apply(self) -> None:
        self.setFixedWidth(round(self.full_width() * self._t.value))
        self.setVisible(self._t.value > 0.001 or self._open)
        self._layout_content()

    def _layout_content(self) -> None:
        # Use the drawer's real width, not just the target width: during the
        # slide animation (or if a narrow window gives it less room) laying
        # content out at full_width clips its right edge.
        width = max(0, min(self.width(), self.full_width()))
        self._content.setGeometry(0, 0, width, self.height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_content()

    def _on_style(self) -> None:
        self._apply()

    def is_open(self) -> bool:
        return self._open

    def set_open(self, is_open: bool, animate: bool = True) -> None:
        """Slide the drawer open or closed."""
        if is_open == self._open and not self._t.running:
            return
        self._open = is_open
        if is_open:
            self.setVisible(True)
        self._t.to(1.0 if is_open else 0.0, manager.metrics.ms("slow") if animate else 0)
        self.openChanged.emit(is_open)
        if not is_open and not (animate and manager.animations):
            self.setVisible(False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(round(self.full_width() * self._t.value), self._content.sizeHint().height())


def finish_crossfade(target: QWidget) -> None:
    """Remove a theme crossfade overlay at once (the Animations switch just went off)."""
    old = getattr(target, "_fade_overlay", None)
    if old is None:
        return
    try:
        old.hide()                 # not one more frame of the old skin
        old.deleteLater()
    except RuntimeError:
        pass
    target._fade_overlay = None  # type: ignore[attr-defined]


def crossfade(target: QWidget, apply: Callable[[], None], ms: int | None = None) -> None:
    """Run ``apply`` (a theme change) and fade from the old look to the new one."""
    finish_crossfade(target)
    if not manager.animations or not target.isVisible():
        apply()
        return
    snapshot = target.grab()
    apply()
    overlay = QLabel(target)
    overlay.setPixmap(snapshot)
    overlay.setGeometry(target.rect())
    overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    overlay.show()
    overlay.raise_()
    fx = QGraphicsOpacityEffect(overlay)
    overlay.setGraphicsEffect(fx)
    anim = QPropertyAnimation(fx, b"opacity", overlay)
    anim.setDuration(ms if ms is not None else manager.metrics.ms("theme"))
    anim.setStartValue(1.0)
    anim.setEndValue(0.0)
    anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
    anim.finished.connect(overlay.deleteLater)
    target._fade_overlay = overlay  # type: ignore[attr-defined]
    anim.start()
