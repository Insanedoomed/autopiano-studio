"""Live style state shared by every widget: theme, palette, metrics, fonts.

``manager`` is a process-wide singleton. Custom widgets read ``manager.palette``
and ``manager.metrics`` while they paint, and the stock widgets are styled by the
application stylesheet that :meth:`StyleManager.apply_stylesheet` installs. When
the theme or metrics change, the ``changed`` signal fires once, after the sheet is
applied; the animations flag alone needs no repaint.

Layout margins and fixed sizes are registered here too (``spaced`` / ``sized``)
so a UI-scale or density change can re-apply them without rebuilding any page.
"""

from __future__ import annotations

import weakref
from dataclasses import replace
from typing import Callable

from PySide6.QtCore import QEasingCurve, QObject, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QLayout, QWidget

from qss import build_qss
from themes import THEMES, Palette, Theme, derive_palette
from tokens import FONT_MONO, FONT_UI, Metrics

QWIDGETSIZE_MAX = 16777215


class StyleManager(QObject):
    """Holds the active :class:`Theme`, its :class:`Palette` and the :class:`Metrics`."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.theme: Theme = THEMES[0]
        self.palette: Palette = derive_palette(self.theme)
        self.metrics: Metrics = Metrics()
        self.animations: bool = True
        self._fonts: dict[tuple, QFont] = {}
        self._registry: list[tuple[weakref.ref, str, tuple]] = []
        self._sheet: str = ""

    # ---- configuration ----------------------------------------------------

    def configure(self, theme: Theme | None = None, *, scale: float | None = None,
                  density: float | None = None, radius: int | None = None,
                  animations: bool | None = None, apply: bool = True) -> None:
        """Change any of theme / scale / density / radius / animations and re-apply.

        The animations flag alone changes no colours or sizes, so it does not re-apply
        the sheet or make every widget re-lay out; that relayout can show as the white
        flash seen when the Animations switch was clicked.
        """
        theme_changed = theme is not None
        if theme_changed:
            self.theme = theme
            self.palette = derive_palette(theme)
            self.apply_palette()
        updates = {k: v for k, v in (("scale", scale), ("density", density), ("radius", radius))
                   if v is not None}
        if updates:
            self.metrics = replace(self.metrics, **updates)
            self._fonts.clear()
            self._reapply_registry()
        if animations is not None:
            self.animations = bool(animations)
        structural = theme_changed or bool(updates)
        if apply and structural:
            self.apply_stylesheet()
        if structural:
            self.changed.emit()

    def apply_palette(self) -> None:
        """Give the whole application the active theme's palette.

        The stylesheet paints the custom widgets, but Qt still fills a top-level
        window with ``QPalette::Window`` before the widgets paint.  That default
        colour is near white, so any full repaint (a page switch, or a fade
        landing at once) could show a white frame.  Keeping the palette in step
        with the theme makes every such fill the window colour instead.
        """
        app = QApplication.instance()
        if app is None:
            return
        p = self.palette
        colours = {
            QPalette.ColorRole.Window: p.bg,
            QPalette.ColorRole.WindowText: p.text,
            QPalette.ColorRole.Base: p.raised,
            QPalette.ColorRole.AlternateBase: p.surface,
            QPalette.ColorRole.Text: p.text,
            QPalette.ColorRole.Button: p.raised,
            QPalette.ColorRole.ButtonText: p.text,
            QPalette.ColorRole.BrightText: p.warn,
            QPalette.ColorRole.Highlight: p.accent,
            QPalette.ColorRole.HighlightedText: p.on_accent,
            QPalette.ColorRole.ToolTipBase: p.overlay,
            QPalette.ColorRole.ToolTipText: p.text,
            QPalette.ColorRole.PlaceholderText: p.dim,
            QPalette.ColorRole.Link: p.accent,
            QPalette.ColorRole.LinkVisited: p.accent2,
            QPalette.ColorRole.Mid: p.border,
            QPalette.ColorRole.Dark: p.border,
            QPalette.ColorRole.Light: p.raised,
            QPalette.ColorRole.Shadow: p.bg,
        }
        palette = QPalette()
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            for role, colour in colours.items():
                palette.setColor(group, role, QColor(colour))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                     QPalette.ColorRole.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.dim))
        for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base,
                     QPalette.ColorRole.Button):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.surface))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight,
                         QColor(p.surface))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.HighlightedText,
                         QColor(p.dim))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ToolTipBase,
                         QColor(p.overlay))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ToolTipText,
                         QColor(p.dim))
        accent_role = getattr(QPalette.ColorRole, "Accent", None)
        if accent_role is not None:
            palette.setColor(accent_role, QColor(p.accent))
        if app.palette() != palette:
            app.setPalette(palette)

    def apply_stylesheet(self) -> None:
        """Install the application stylesheet for the current palette and metrics.

        Re-applying an identical sheet is a no-op: Qt re-polishes every widget for
        each call, and building a window asks for the theme two or three times.
        """
        app = QApplication.instance()
        if app is None:
            return
        sheet = build_qss(self.palette, self.metrics)
        if sheet == self._sheet and app.styleSheet() == sheet:
            return
        self._sheet = sheet
        app.setStyleSheet(sheet)

    # ---- fonts --------------------------------------------------------------

    def font(self, role: str = "body", *, bold: bool = False, mono: bool = False,
             semibold: bool = False) -> QFont:
        """A cached font for a type-scale ``role`` at the current UI scale."""
        key = (role, bold, mono, semibold, self.metrics.scale)
        font = self._fonts.get(key)
        if font is None:
            font = QFont()
            font.setFamilies(list(FONT_MONO if mono else FONT_UI))
            font.setPixelSize(self.metrics.fs(role))
            if bold:
                font.setWeight(QFont.Weight.Bold)
            elif semibold:
                font.setWeight(QFont.Weight.DemiBold)
            self._fonts[key] = font
        return QFont(font)

    # ---- scale registry -----------------------------------------------------

    def spaced(self, layout: QLayout, margins: tuple[float, ...] | float = 0,
               spacing: float = 0) -> QLayout:
        """Set a layout's margins and spacing in *grid units* and keep them scaled."""
        if isinstance(margins, (int, float)):
            margins = (margins,) * 4
        self._register(layout, "layout", (tuple(margins), spacing))
        self._apply_layout(layout, tuple(margins), spacing)
        return layout

    def sized(self, widget: QWidget, *, w: float | None = None, h: float | None = None,
              min_w: float | None = None, min_h: float | None = None,
              max_w: float | None = None, max_h: float | None = None) -> QWidget:
        """Set fixed/min/max sizes given in px at 100 % scale and keep them scaled."""
        args = (w, h, min_w, min_h, max_w, max_h)
        self._register(widget, "size", args)
        self._apply_size(widget, args)
        return widget

    def _register(self, obj: QObject, kind: str, args: tuple) -> None:
        self._registry.append((weakref.ref(obj), kind, args))

    def _apply_layout(self, layout: QLayout, margins: tuple, spacing: float) -> None:
        m = self.metrics
        left, top, right, bottom = (m.sp(v) for v in margins)
        layout.setContentsMargins(left, top, right, bottom)
        layout.setSpacing(m.sp(spacing))

    def _apply_size(self, widget: QWidget, args: tuple) -> None:
        m = self.metrics
        w, h, min_w, min_h, max_w, max_h = args
        if w is not None:
            widget.setFixedWidth(m.px(w))
        if h is not None:
            widget.setFixedHeight(m.px(h))
        if min_w is not None:
            widget.setMinimumWidth(m.px(min_w))
        if min_h is not None:
            widget.setMinimumHeight(m.px(min_h))
        if max_w is not None:
            widget.setMaximumWidth(m.px(max_w))
        if max_h is not None:
            widget.setMaximumHeight(m.px(max_h))

    def _reapply_registry(self) -> None:
        alive: list[tuple[weakref.ref, str, tuple]] = []
        for ref, kind, args in self._registry:
            obj = ref()
            if obj is None:
                continue
            try:
                if kind == "layout":
                    self._apply_layout(obj, *args)
                else:
                    self._apply_size(obj, args)
            except RuntimeError:                 # the C++ object is gone
                continue
            alive.append((ref, kind, args))
        self._registry = alive


class Tween(QObject):
    """Animates one float towards a target and calls ``on_change`` on every frame.

    With animations switched off (``manager.animations``) the value jumps at once.
    """

    def __init__(self, parent: QObject, on_change: Callable[[], None], value: float = 0.0,
                 easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic) -> None:
        super().__init__(parent)
        self.value = value
        self._on_change = on_change
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(easing)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, v: object) -> None:
        self.value = float(v)  # type: ignore[arg-type]
        self._on_change()

    @property
    def running(self) -> bool:
        return self._anim.state() == QVariantAnimation.State.Running

    def to(self, target: float, ms: int | None = None) -> None:
        """Animate to ``target`` (instantly when animations are off)."""
        self._anim.stop()
        if not manager.animations or ms == 0:
            self.value = float(target)
            self._on_change()
            return
        self._anim.setDuration(manager.metrics.ms("fast") if ms is None else ms)
        self._anim.setStartValue(self.value)
        self._anim.setEndValue(float(target))
        self._anim.start()

    def set(self, value: float) -> None:
        """Jump to ``value`` without animating."""
        self._anim.stop()
        self.value = float(value)
        self._on_change()


manager = StyleManager()

__all__ = ["manager", "StyleManager", "Tween", "QWIDGETSIZE_MAX", "FONT_UI", "FONT_MONO"]
