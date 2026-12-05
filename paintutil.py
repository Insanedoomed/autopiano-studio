"""Small QPainter helpers shared by the custom widgets and the HUD."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen

from themes import Palette, mix


def qc(color: str | QColor, alpha: float = 1.0) -> QColor:
    """``#rrggbb`` (or a QColor) with ``alpha`` 0..1 applied."""
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def accent_brush(pal: Palette, rect: QRectF, lift: float = 0.0, horizontal: bool = True,
                 alpha: float = 1.0) -> QBrush:
    """Accent fill for ``rect``: a gradient (accent -> accent2) when the theme has one.

    ``lift`` blends towards white (hover) or, when negative, towards black (press).
    """
    def shade(c: str) -> QColor:
        if lift > 0:
            return qc(mix(c, "#ffffff", lift), alpha)
        if lift < 0:
            return qc(mix(c, "#000000", -lift), alpha)
        return qc(c, alpha)

    if not pal.gradient:
        return QBrush(shade(pal.accent))
    end = QPointF(rect.right(), rect.top()) if horizontal else QPointF(rect.left(), rect.bottom())
    grad = QLinearGradient(rect.topLeft(), end)
    grad.setColorAt(0.0, shade(pal.accent))
    grad.setColorAt(1.0, shade(pal.accent2))
    return QBrush(grad)


def draw_glow(p: QPainter, rect: QRectF, color: str | QColor, radius: float, strength: float,
              spread: float) -> None:
    """Soft halo around ``rect``: a few translucent outlines that fade outwards."""
    if strength <= 0.01 or spread < 1:
        return
    steps = 5
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i in range(steps, 0, -1):
        grow = i * spread / steps
        alpha = strength * 0.20 * (1 - (i - 1) / steps)
        p.setPen(QPen(qc(color, alpha), spread / steps * 1.4))
        p.drawRoundedRect(rect.adjusted(-grow, -grow, grow, grow), radius + grow, radius + grow)
    p.restore()


def draw_focus_ring(p: QPainter, rect: QRectF, radius: float, color: str | QColor,
                    width: float = 2.0) -> None:
    """Keyboard-focus outline hugging ``rect``."""
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(qc(color, 0.95), width))
    p.drawRoundedRect(rect.adjusted(width / 2, width / 2, -width / 2, -width / 2),
                      radius, radius)
    p.restore()


def lerp(a: float, b: float, t: float) -> float:
    """Linear interpolation."""
    return a + (b - a) * t
