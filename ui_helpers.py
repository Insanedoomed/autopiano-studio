"""Small layout builders shared by ``pages`` and ``phase3_ui`` (one copy, not two).

Spacing and margins come from ``style.manager``, so they follow the UI scale.
"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from style import manager


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    """A label with an optional object name (for the stylesheet) and optional word wrap."""
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    if wrap:
        lab.setWordWrap(True)
    return lab


def hbox(gap: float = 1) -> QHBoxLayout:
    """A horizontal layout whose spacing and margins follow the UI scale."""
    box = QHBoxLayout()
    manager.spaced(box, 0, gap)
    return box


def wrap(layout) -> QWidget:
    """A parentless widget around ``layout`` (for the cards that take a single widget)."""
    host = QWidget()
    host.setLayout(layout)
    return host
