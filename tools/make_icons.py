"""Regenerate ``assets/AutoPianoStudio.ico`` (and a PNG) with the app's icon.

Run after changing the brand drawing::

    py -3.13 tools/make_icons.py

The .ico is a real multi-size Windows icon (16-256 px, PNG-compressed entries),
which is what PyInstaller embeds in the .exe, the installer and Explorer shows.
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF          # noqa: E402
from PySide6.QtGui import (QColor, QGuiApplication, QImage, QLinearGradient,  # noqa: E402
                           QPainter, QPainterPath, QPen, QRadialGradient)

SIZES = (16, 24, 32, 48, 64, 128, 256)

#: The icon's palette: a violet-to-cyan tile around an ivory keyboard.
VIOLET = "#7657FF"
BLUE = "#4E7BFF"
CYAN = "#1CC8F0"
INK = "#0B1020"
IVORY_TOP = "#FFFDF8"
IVORY_BOTTOM = "#DCD6EE"
BLACK_TOP = "#25213D"
BLACK_BOTTOM = "#080A14"


def draw_app_icon(p: QPainter, size: int) -> None:
    """Draw the app mark: a glossy violet tile with a five-key piano keyboard."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    s = float(size)
    tile = QRectF(0, 0, s, s)
    tile_path = QPainterPath()
    tile_path.addRoundedRect(tile, s * 0.23, s * 0.23)

    # The coloured tile and a soft top-left highlight.
    gradient = QLinearGradient(0, 0, s, s)
    gradient.setColorAt(0.0, QColor(VIOLET))
    gradient.setColorAt(0.52, QColor(BLUE))
    gradient.setColorAt(1.0, QColor(CYAN))
    p.setPen(QPen(QColor(0, 0, 0, 0)))
    p.setBrush(gradient)
    p.drawPath(tile_path)
    highlight = QRadialGradient(QPointF(s * 0.22, s * 0.15), s * 0.78)
    highlight.setColorAt(0.0, QColor(255, 255, 255, 70))
    highlight.setColorAt(0.55, QColor(255, 255, 255, 10))
    highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(highlight)
    p.drawPath(tile_path)

    # The keyboard plate, with a soft shadow underneath. At 16/24 px the plate
    # would swallow the keys, so the small icon draws the bright keys directly
    # on the tile instead of a dark rectangle.
    panel = QRectF(s * 0.185, s * 0.275, s * 0.63, s * 0.46)
    panel_radius = s * 0.055
    if size > 24:
        p.setPen(QPen(QColor(255, 255, 255, 34), max(1.0, s * 0.006)))
        p.setBrush(QColor(8, 11, 25, 70))
        p.drawRoundedRect(panel.adjusted(-s * 0.012, s * 0.012, s * 0.012, s * 0.018),
                          panel_radius + s * 0.01, panel_radius + s * 0.01)
        p.setPen(QPen(QColor(255, 255, 255, 50), max(1.0, s * 0.005)))
        p.setBrush(QColor(INK))
        p.drawRoundedRect(panel, panel_radius, panel_radius)

    # Five ivory keys on normal sizes; three wider keys keep the 16/24 px
    # taskbar icon readable instead of turning into dark stripes.
    nkeys = 3 if size <= 24 else 5
    gap = max(1.0, s * 0.010)
    key_w = (panel.width() - gap * (nkeys + 1)) / nkeys
    key_y = panel.y() + gap
    key_h = panel.height() - gap * 2
    key_radius = key_w * 0.13
    for i in range(nkeys):
        key = QRectF(panel.x() + gap + i * (key_w + gap), key_y, key_w, key_h)
        sheen = QLinearGradient(key.topLeft(), key.bottomLeft())
        sheen.setColorAt(0.0, QColor(IVORY_TOP))
        sheen.setColorAt(0.55, QColor("#F1EDF8"))
        sheen.setColorAt(1.0, QColor(IVORY_BOTTOM))
        p.setPen(QPen(QColor(22, 18, 48, 90), max(1.0, s * 0.0035)))
        p.setBrush(sheen)
        p.drawRoundedRect(key, key_radius, key_radius)
        # A thin bright top edge catches the light.
        p.setPen(QPen(QColor(255, 255, 255, 170), max(1.0, s * 0.003)))
        p.drawLine(QPointF(key.x() + key_w * 0.18, key.y() + gap * 0.7),
                   QPointF(key.right() - key_w * 0.18, key.y() + gap * 0.7))

    # Black keys at the real boundaries: C-D-E for three keys, C-D-E-F-G for five.
    black_w = key_w * 0.62
    black_h = key_h * 0.56
    for i in ((1, 2) if nkeys == 3 else (1, 2, 4)):
        centre = panel.x() + gap + i * (key_w + gap) - gap * 0.5
        key = QRectF(centre - black_w * 0.5, key_y, black_w, black_h)
        sheen = QLinearGradient(key.topLeft(), key.bottomLeft())
        sheen.setColorAt(0.0, QColor(BLACK_TOP))
        sheen.setColorAt(0.55, QColor("#141126"))
        sheen.setColorAt(1.0, QColor(BLACK_BOTTOM))
        p.setPen(QPen(QColor(0, 0, 0, 150), max(1.0, s * 0.004)))
        p.setBrush(sheen)
        p.drawRoundedRect(key, black_w * 0.16, black_w * 0.16)
        p.setPen(QPen(QColor(255, 255, 255, 65), max(1.0, s * 0.0025)))
        p.drawLine(QPointF(key.x() + black_w * 0.18, key.y() + s * 0.006),
                   QPointF(key.right() - black_w * 0.18, key.y() + s * 0.006))

    # A hairline rim around the whole tile.
    p.setPen(QPen(QColor(255, 255, 255, 42), max(1.0, s * 0.006)))
    p.setBrush(QColor(0, 0, 0, 0))
    p.drawRoundedRect(tile.adjusted(s * 0.005, s * 0.005, -s * 0.005, -s * 0.005),
                      s * 0.225, s * 0.225)


def png_bytes(size: int) -> bytes:
    """The icon rendered at ``size`` px as PNG bytes."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    draw_app_icon(painter, size)
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def write_ico(path: Path, entries: list[tuple[int, bytes]]) -> None:
    """A minimal multi-image .ico with PNG payloads (supported since Windows Vista)."""
    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory = b""
    blobs = b""
    for size, payload in entries:
        dimension = 0 if size >= 256 else size
        directory += struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32,
                                 len(payload), offset)
        offset += len(payload)
        blobs += payload
    path.write_bytes(header + directory + blobs)


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    entries = [(size, png_bytes(size)) for size in SIZES]
    write_ico(assets / "AutoPianoStudio.ico", entries)
    (assets / "AutoPianoStudio.png").write_bytes(png_bytes(256))
    print(f"wrote {assets / 'AutoPianoStudio.ico'} ({len(SIZES)} sizes)")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
