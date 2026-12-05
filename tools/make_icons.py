"""Regenerate ``assets/AutoPianoStudio.ico`` (and a PNG) from the app's own mark.

Run once after changing the brand drawing::

    py -3.13 tools/make_icons.py

The .ico is a real multi-size Windows icon (16-256 px, PNG-compressed entries),
which is what PyInstaller embeds in the .exe and what Explorer shows.
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QIODevice, QRectF          # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402

import icons                                                   # noqa: E402

SIZES = (16, 24, 32, 48, 64, 128, 256)
ACCENT = "#7C5CFF"
ACCENT_2 = "#22D3EE"
INK = "#0B0B12"


def png_bytes(size: int) -> bytes:
    """The brand mark rendered at ``size`` px as PNG bytes."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    icons.draw_brand(painter, QRectF(0, 0, size, size), ACCENT, ACCENT_2, INK)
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
