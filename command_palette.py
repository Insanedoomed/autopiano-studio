"""Ctrl+K command palette: jump to a page, run an action, or load a song.

The palette is a plain dialog with one search box and one list.  Every entry is a
:class:`Command`; the window builds them (so the palette knows nothing about the
main window) and runs the one the user picks.  Matching and ranking are pure
functions, so they are easy to test without Qt.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QVBoxLayout)

from style import manager


@dataclass(frozen=True)
class Command:
    """One palette row.  ``kind`` is ``page`` / ``action`` / ``song``."""

    kind: str
    label: str
    hint: str = ""
    value: str = ""


def build_commands(songs: list[str], actions: list[tuple[str, str, str]],
                   page_names: tuple[str, ...] | list[str]) -> list[Command]:
    """Every command the palette can show, in a stable order.

    ``actions`` is ``(id, label, hint)``; a page's ``value`` is its sidebar index.
    Songs come last, so an empty search shows the things you do most first.
    """
    commands = [Command("action", label, hint, action_id)
                for action_id, label, hint in actions]
    for index, name in enumerate(page_names):
        commands.append(Command("page", f"Go to {name}", f"Open the {name} page", str(index)))
    for name in songs:
        commands.append(Command("song", name, "Load this song into the editor", name))
    return commands


def match_score(label: str, hint: str, query: str) -> int | None:
    """A lower score is a better match; ``None`` means the row does not match.

    Every word of the query must appear somewhere in the label or hint.  A label
    that starts with the query wins, then a word in it, then any text in it, and
    finally a match that is only in the hint.
    """
    wanted = " ".join(query.casefold().split())
    if not wanted:
        return 0
    label_low = label.casefold()
    haystack = f"{label_low} {hint.casefold()}"
    if any(word not in haystack for word in wanted.split()):
        return None
    if label_low.startswith(wanted):
        return 0
    if any(word.startswith(wanted) for word in label_low.split()):
        return 1
    if wanted in label_low:
        return 2
    return 3


def filter_commands(commands: list[Command], query: str, limit: int = 80) -> list[Command]:
    """The matching commands, best first (ties keep their original order)."""
    ranked: list[tuple[int, int, Command]] = []
    for order, command in enumerate(commands):
        score = match_score(command.label, command.hint, query)
        if score is not None:
            ranked.append((score, order, command))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [command for _score, _order, command in ranked[:max(1, int(limit))]]


class CommandPalette(QDialog):
    """Search pages, actions and songs; Enter runs the highlighted row."""

    chosen = Signal(object)               # Command

    def __init__(self, commands: list[Command], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Command palette")
        self.setMinimumSize(520, 420)
        self.resize(560, 460)
        self._commands = list(commands)
        self._shown: list[Command] = []
        lay = QVBoxLayout(self)
        manager.spaced(lay, 0, 1.5)
        self.search = QLineEdit()
        self.search.setObjectName("paletteSearch")
        self.search.setPlaceholderText("Type a page, an action or a song name")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Command palette search")
        self.search.textChanged.connect(self._refresh)
        self.search.installEventFilter(self)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setObjectName("paletteList")
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName("Command palette results")
        self.list.itemActivated.connect(lambda _item: self._choose())
        self.list.currentItemChanged.connect(lambda *_: self._show_hint())
        lay.addWidget(self.list, 1)
        self.detail = QLabel("")
        self.detail.setObjectName("hint")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        footer = QLabel("Enter runs the highlighted row  \u00b7  Esc closes  \u00b7  Type to filter")
        footer.setObjectName("hint")
        footer.setWordWrap(True)
        lay.addWidget(footer)
        self._refresh("")

    # ---- results ------------------------------------------------------------

    def _refresh(self, text: str = "") -> None:
        """Refill the list for ``text`` and select the best row."""
        self._shown = filter_commands(self._commands, text)
        self.list.clear()
        for command in self._shown:
            item = QListWidgetItem(command.label)
            item.setToolTip(command.hint)
            item.setSizeHint(QSize(0, manager.metrics.px(30)))
            self.list.addItem(item)
        if self._shown:
            self.list.setCurrentRow(0)
        self._show_hint()

    def _show_hint(self) -> None:
        command = self.current_command()
        if command is None:
            self.detail.setText("No matches. Try another word." if self.search.text().strip()
                                else "No commands are available.")
            return
        self.detail.setText(f"{command.kind.title()}  \u00b7  {command.hint}")

    def current_command(self) -> Command | None:
        row = self.list.currentRow()
        return self._shown[row] if 0 <= row < len(self._shown) else None

    def choose_current(self) -> Command | None:
        """Run (emit) the highlighted row; used by Enter and the tests."""
        command = self.current_command()
        if command is None:
            return None
        self.chosen.emit(command)
        self.accept()
        return command

    def _choose(self) -> None:
        self.choose_current()

    # ---- keys ---------------------------------------------------------------

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's own name
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                step = 1 if key == Qt.Key.Key_Down else -1
                row = self.list.currentRow()
                if self.list.count():
                    self.list.setCurrentRow(max(0, min(self.list.count() - 1, row + step)))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.choose_current()
                return True
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's own name
        super().showEvent(event)
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)
