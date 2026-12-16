"""One icon set, drawn in code (no image files, no SVG files).

Every icon is a small function that draws on a 24 x 24 unit grid with round caps
and joins. ``draw_icon`` scales that grid into any rectangle and colour, so the
same icon is crisp at every UI scale and in every theme.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)

Drawer = Callable[[QPainter, QColor], None]


def _pts(*coords: float) -> list[QPointF]:
    return [QPointF(coords[i], coords[i + 1]) for i in range(0, len(coords), 2)]


def _fill(p: QPainter, c: QColor) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(c)


def _stroke(p: QPainter, c: QColor, width: float | None = None) -> None:
    pen = p.pen()
    pen.setColor(c)
    if width is not None:
        pen.setWidthF(width)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)


def _line(p: QPainter, x1: float, y1: float, x2: float, y2: float) -> None:
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _poly(p: QPainter, *coords: float) -> None:
    p.drawPolyline(_pts(*coords))


def _rrect(p: QPainter, x: float, y: float, w: float, h: float, r: float) -> None:
    p.drawRoundedRect(QRectF(x, y, w, h), r, r)


# ---- transport ---------------------------------------------------------------


def _play(p: QPainter, c: QColor) -> None:
    _fill(p, c)
    path = QPainterPath()
    path.moveTo(8, 5.2)
    path.lineTo(18.6, 12)
    path.lineTo(8, 18.8)
    path.closeSubpath()
    p.drawPath(path)
    _stroke(p, c, 1.6)
    p.drawPath(path)


def _pause(p: QPainter, c: QColor) -> None:
    _fill(p, c)
    _rrect(p, 6.2, 5, 4, 14, 1.2)
    _rrect(p, 13.8, 5, 4, 14, 1.2)


def _stop(p: QPainter, c: QColor) -> None:
    _fill(p, c)
    _rrect(p, 6, 6, 12, 12, 2)


def _repeat(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 4, 11, 4, 8, 19, 8)
    _poly(p, 16, 5, 19, 8, 16, 11)
    _poly(p, 20, 13, 20, 16, 5, 16)
    _poly(p, 8, 13, 5, 16, 8, 19)


def _power(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    p.drawArc(QRectF(5, 5.5, 14, 14), 120 * 16, -300 * 16)
    _line(p, 12, 3.5, 12, 11.5)


# ---- navigation ---------------------------------------------------------------


def _note(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 12.5, 17, 12.5, 4.5)
    path = QPainterPath()
    path.moveTo(12.5, 4.5)
    path.cubicTo(14, 7.5, 18.5, 7.5, 18.5, 11.5)
    p.drawPath(path)
    _fill(p, c)
    p.drawEllipse(QRectF(6.5, 15, 7, 5.2))


def _library(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 4, 5, 4.2, 14, 1)
    _rrect(p, 10, 5, 4.2, 14, 1)
    p.save()
    p.translate(17.2, 12)
    p.rotate(-14)
    _rrect(p, -2, -7, 4.2, 14, 1)
    p.restore()


def _sliders(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    for y, x in ((7, 9), (12, 15), (17, 8)):
        _line(p, 4, y, 20, y)
    _fill(p, c)
    for y, x in ((7, 9), (12, 15), (17, 8)):
        p.drawEllipse(QPointF(x, y), 2.4, 2.4)


def _palette(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    path = QPainterPath()
    path.moveTo(12, 3.5)
    path.cubicTo(5.5, 3.5, 3.5, 8.5, 3.5, 12)
    path.cubicTo(3.5, 17, 7.5, 20.5, 12, 20.5)
    path.cubicTo(13.8, 20.5, 14.4, 19.2, 13.6, 17.8)
    path.cubicTo(12.8, 16.4, 13.6, 15, 15.2, 15)
    path.lineTo(17.5, 15)
    path.cubicTo(19.5, 15, 20.5, 13.6, 20.5, 12)
    path.cubicTo(20.5, 7, 17, 3.5, 12, 3.5)
    p.drawPath(path)
    _fill(p, c)
    for x, y in ((7.8, 11.6), (10.2, 7.6), (14.6, 7.6)):
        p.drawEllipse(QPointF(x, y), 1.2, 1.2)


def _keyboard(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 3, 6, 18, 12, 2.4)
    _fill(p, c)
    for x in (7, 10.3, 13.7, 17):
        p.drawEllipse(QPointF(x, 10.2), 0.9, 0.9)
    _stroke(p, c)
    _line(p, 8, 14.4, 16, 14.4)


def _brand_keys(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 3.5, 4.5, 17, 15, 2.6)
    for x in (9.2, 14.8):
        _line(p, x, 12, x, 19.5)
    _fill(p, c)
    for x in (8, 16):
        _rrect(p, x - 1.6, 4.5, 3.2, 8, 0.8)


# ---- actions -----------------------------------------------------------------


def _save(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    path = QPainterPath()
    path.moveTo(5, 6.5)
    path.cubicTo(5, 5.6, 5.6, 5, 6.5, 5)
    path.lineTo(16.5, 5)
    path.lineTo(19, 7.5)
    path.lineTo(19, 17.5)
    path.cubicTo(19, 18.4, 18.4, 19, 17.5, 19)
    path.lineTo(6.5, 19)
    path.cubicTo(5.6, 19, 5, 18.4, 5, 17.5)
    path.closeSubpath()
    p.drawPath(path)
    _poly(p, 8.5, 5, 8.5, 9, 14.5, 9, 14.5, 5)
    _poly(p, 8.5, 19, 8.5, 14, 15.5, 14, 15.5, 19)


def _refresh(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    p.drawArc(QRectF(4.5, 4.5, 15, 15), 90 * 16, 270 * 16)
    _poly(p, 16.4, 14.6, 19.5, 11.6, 22.4, 14.6)


def _trash(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 4.5, 7, 19.5, 7)
    _poly(p, 9, 7, 9, 4.5, 15, 4.5, 15, 7)
    _poly(p, 6.8, 7, 7.6, 19.2, 16.4, 19.2, 17.2, 7)
    _line(p, 10.2, 10.5, 10.2, 16)
    _line(p, 13.8, 10.5, 13.8, 16)


def _plus(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 12, 5.5, 12, 18.5)
    _line(p, 5.5, 12, 18.5, 12)


def _minus(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 5.5, 12, 18.5, 12)


def _check(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 5, 12.5, 10, 17.5, 19, 7)


def _close(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 6.5, 6.5, 17.5, 17.5)
    _line(p, 17.5, 6.5, 6.5, 17.5)


def _chev_down(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 6, 9.5, 12, 15.5, 18, 9.5)


def _chev_up(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 6, 14.5, 12, 8.5, 18, 14.5)


def _chev_right(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 9.5, 6, 15.5, 12, 9.5, 18)


def _wand(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 4.5, 19.5, 14, 10)
    _line(p, 17, 3.8, 17, 8.2)
    _line(p, 14.8, 6, 19.2, 6)
    _line(p, 19.6, 11.4, 19.6, 13.8)
    _line(p, 18.4, 12.6, 20.8, 12.6)


def _expand(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 14, 4.5, 19.5, 4.5, 19.5, 10)
    _poly(p, 10, 19.5, 4.5, 19.5, 4.5, 14)
    _line(p, 19.5, 4.5, 13.5, 10.5)
    _line(p, 4.5, 19.5, 10.5, 13.5)


def _import(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 12, 4.5, 12, 14.5)
    _poly(p, 7.8, 10.6, 12, 14.8, 16.2, 10.6)
    _poly(p, 5, 15.5, 5, 19.2, 19, 19.2, 19, 15.5)


def _export(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 12, 15, 12, 5)
    _poly(p, 7.8, 9, 12, 4.8, 16.2, 9)
    _poly(p, 5, 15.5, 5, 19.2, 19, 19.2, 19, 15.5)


def _copy(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 8.5, 8.5, 11, 11, 2)
    _poly(p, 15.5, 8.5, 15.5, 6, 6.5, 6, 6.5, 15, 8.5, 15)


def _edit(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 5, 19, 5.8, 15.4, 15.6, 5.6, 18.4, 8.4, 8.6, 18.2, 5, 19)
    _line(p, 13.6, 7.6, 16.4, 10.4)


def _archive(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 4, 4.5, 16, 4.6, 1.2)
    _poly(p, 5.4, 9.1, 5.4, 18.2, 18.6, 18.2, 18.6, 9.1)
    _line(p, 10, 13, 14, 13)


def _queue(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 4, 7, 15, 7)
    _line(p, 4, 12, 12, 12)
    _line(p, 4, 17, 10, 17)
    _line(p, 17.5, 13.5, 17.5, 19.5)
    _line(p, 14.5, 16.5, 20.5, 16.5)


def _pin(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 9, 4.5, 15, 4.5, 14.2, 10, 17, 13.5, 7, 13.5, 9.8, 10, 9, 4.5)
    _line(p, 12, 13.5, 12, 20)


def _eye(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    path = QPainterPath()
    path.moveTo(3, 12)
    path.cubicTo(6, 6.5, 18, 6.5, 21, 12)
    path.cubicTo(18, 17.5, 6, 17.5, 3, 12)
    p.drawPath(path)
    p.drawEllipse(QPointF(12, 12), 2.8, 2.8)


def _move(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _line(p, 12, 4, 12, 20)
    _line(p, 4, 12, 20, 12)
    _poly(p, 9.4, 6.6, 12, 4, 14.6, 6.6)
    _poly(p, 9.4, 17.4, 12, 20, 14.6, 17.4)
    _poly(p, 6.6, 9.4, 4, 12, 6.6, 14.6)
    _poly(p, 17.4, 9.4, 20, 12, 17.4, 14.6)


# ---- layout modes --------------------------------------------------------------


def _layout_full(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 3, 5, 18, 14, 2.2)
    _line(p, 9, 5, 9, 19)
    _line(p, 12.5, 9.5, 17.5, 9.5)
    _line(p, 12.5, 13, 17.5, 13)


def _layout_compact(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 5, 5, 14, 14, 2.2)
    _line(p, 9.5, 5, 9.5, 19)


def _layout_mini(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 3, 5, 18, 14, 2.2)
    _fill(p, c)
    _rrect(p, 11.5, 11.5, 7, 5, 1.2)


def _hud(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _rrect(p, 3, 4.5, 18, 11.5, 2.2)
    _line(p, 8.5, 19.5, 15.5, 19.5)
    _line(p, 12, 16, 12, 19.5)
    _fill(p, c)
    for x in (7.5, 10.5, 13.5, 16.5):
        _rrect(p, x - 0.9, 10.6, 1.8, 3.4, 0.5)


def _tune(p: QPainter, c: QColor) -> None:
    _sliders(p, c)


def _star_points() -> list[QPointF]:
    import math
    pts = []
    for i in range(10):
        r = 8.6 if i % 2 == 0 else 3.6
        a = -math.pi / 2 + i * math.pi / 5
        pts.append(QPointF(12 + r * math.cos(a), 12.6 + r * math.sin(a)))
    return pts


def _star(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    p.drawPolygon(_star_points())


def _star_fill(p: QPainter, c: QColor) -> None:
    _fill(p, c)
    p.drawPolygon(_star_points())
    _stroke(p, c, 1.4)
    p.drawPolygon(_star_points())


def _history(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    p.drawArc(QRectF(4, 4.5, 16, 16), 100 * 16, 260 * 16)
    _poly(p, 3.2, 3.8, 4.6, 8.4, 9, 7.2)
    _poly(p, 12, 8.4, 12, 12.4, 15, 14.2)


def _search(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    p.drawEllipse(QPointF(10.5, 10.5), 6, 6)
    _line(p, 15, 15, 20, 20)


def _globe(p: QPainter, c: QColor) -> None:
    """A simple globe for a link that opens a website."""
    _stroke(p, c)
    p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
    p.drawEllipse(QPointF(12, 12), 4, 8.5)
    _line(p, 3.5, 12, 20.5, 12)


def _shuffle(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 4, 7, 8, 7, 16, 17, 20, 17)
    _poly(p, 4, 17, 8, 17, 11, 13.6)
    _poly(p, 13, 10.4, 16, 7, 20, 7)
    _poly(p, 17.6, 4.6, 20, 7, 17.6, 9.4)
    _poly(p, 17.6, 14.6, 20, 17, 17.6, 19.4)


def _tag(p: QPainter, c: QColor) -> None:
    _stroke(p, c)
    _poly(p, 4, 4.5, 11.6, 4.5, 20, 12.9, 13, 19.9, 4, 10.9, 4, 4.5)
    _fill(p, c)
    p.drawEllipse(QPointF(8.2, 8.7), 1.5, 1.5)


def _practice(p: QPainter, c: QColor) -> None:
    """A target: practice aims at one small step at a time."""
    _stroke(p, c)
    p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
    p.drawEllipse(QPointF(12, 12), 4.6, 4.6)
    _fill(p, c)
    p.drawEllipse(QPointF(12, 12), 1.4, 1.4)


_ICONS: dict[str, Drawer] = {
    "play": _play, "pause": _pause, "stop": _stop, "repeat": _repeat, "power": _power,
    "note": _note, "library": _library, "sliders": _sliders, "palette": _palette,
    "keyboard": _keyboard, "brand": _brand_keys, "save": _save, "refresh": _refresh,
    "trash": _trash, "plus": _plus, "minus": _minus, "check": _check, "close": _close,
    "chevron_down": _chev_down, "chevron_up": _chev_up, "chevron_right": _chev_right,
    "wand": _wand, "expand": _expand, "import": _import, "export": _export, "copy": _copy,
    "edit": _edit, "archive": _archive, "queue": _queue, "pin": _pin, "eye": _eye, "move": _move,
    "layout_full": _layout_full, "layout_compact": _layout_compact, "layout_mini": _layout_mini,
    "hud": _hud, "tune": _tune, "star": _star, "star_fill": _star_fill, "history": _history,
    "search": _search, "globe": _globe, "shuffle": _shuffle, "tag": _tag, "practice": _practice,
}

ICON_NAMES: tuple[str, ...] = tuple(_ICONS)


def draw_icon(p: QPainter, name: str, rect: QRectF, color: QColor | str,
              stroke: float = 1.75) -> None:
    """Draw icon ``name`` into ``rect`` with ``color`` (unknown names draw nothing)."""
    drawer = _ICONS.get(name)
    if drawer is None:
        return
    col = QColor(color)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.translate(rect.topLeft())
    p.scale(rect.width() / 24.0, rect.height() / 24.0)
    pen = QPen(col, stroke)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    drawer(p, col)
    p.restore()


def icon_pixmap(name: str, color: QColor | str, size: int, dpr: float = 1.0) -> QPixmap:
    """A transparent pixmap with the icon (``size`` in logical px)."""
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw_icon(p, name, QRectF(0, 0, size, size), color)
    p.end()
    return pm


def icon(name: str, color: QColor | str, size: int = 24) -> QIcon:
    """A ``QIcon`` (for menus, the tray ...)."""
    return QIcon(icon_pixmap(name, color, size, 2.0))


def brand_icon(c1: QColor | str, c2: QColor | str, ink: QColor | str) -> QIcon:
    """The app mark in theme colours, at every Windows title-bar and taskbar size."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        draw_brand(p, QRectF(0, 0, size, size), c1, c2, ink)
        p.end()
        icon.addPixmap(pm)
    return icon


def draw_brand(p: QPainter, rect: QRectF, c1: QColor | str, c2: QColor | str, ink: QColor | str) -> None:
    """The app mark: a rounded tile with an accent gradient and a few piano keys."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0, QColor(c1))
    grad.setColorAt(1, QColor(c2))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    r = rect.width() * 0.26
    p.drawRoundedRect(rect, r, r)
    inner = rect.adjusted(rect.width() * 0.2, rect.height() * 0.22, -rect.width() * 0.2,
                          -rect.height() * 0.2)
    kw = inner.width() / 3
    ink_c = QColor(ink)
    p.setBrush(ink_c)
    for i in range(3):
        key = QRectF(inner.x() + i * kw + kw * 0.08, inner.y(), kw * 0.84, inner.height())
        p.drawRoundedRect(key, kw * 0.18, kw * 0.18)
    bg = QColor(c1)
    for i in (1, 2):
        blk = QRectF(inner.x() + i * kw - kw * 0.2, inner.y(), kw * 0.4, inner.height() * 0.58)
        p.setBrush(bg)
        p.drawRoundedRect(blk, kw * 0.1, kw * 0.1)
    p.restore()
