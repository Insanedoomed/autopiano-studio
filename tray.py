"""System tray icon: a small menu on the desktop, or nothing at all where there is no tray.

A headless (offscreen) run has no tray, so :func:`build` simply returns ``None`` there and
the window behaves exactly as before.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

import icons


def available() -> bool:
    """True when this desktop has a system tray (a headless run does not)."""
    try:
        return bool(QSystemTrayIcon.isSystemTrayAvailable())
    except Exception:                     # pragma: no cover - depends on the desktop
        return False


def build(parent, accent: str, entries: dict[str, Callable[[], None]],
          tooltip: str = "Auto Piano Studio") -> QSystemTrayIcon | None:
    """A tray icon whose menu has one entry per callback, or ``None`` without a tray."""
    if not available():
        return None
    try:
        tray = QSystemTrayIcon(parent)
        tray.setIcon(icons.icon("note", accent, 32))
        tray.setToolTip(tooltip)
        menu = QMenu(parent)
        for label, callback in entries.items():
            action = QAction(label, menu)
            action.triggered.connect(lambda _checked=False, fn=callback: fn())
            menu.addAction(action)
        tray.setContextMenu(menu)
        tray.show()
        return tray
    except Exception:                     # pragma: no cover - depends on the desktop
        return None
