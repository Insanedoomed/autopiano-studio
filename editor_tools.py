"""The sheet editor and its tools.

* :class:`SheetHighlighter` colours characters by what the parser does with them
  (see :func:`sheet_tools.classify_sheet`), in the colours of the active theme.
* :class:`SheetEditor` is the V1 editor (undoable replace, playing highlight) plus
  find / replace, transpose, step formatting and "play from here" requests. It
  never plays anything itself: it only emits ``playRequested`` and the window
  asks the engine.
* :class:`FindBar` is the find / replace strip shown above the editor.
"""

from __future__ import annotations

import math
from bisect import bisect_right

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import (QColor, QKeyEvent, QSyntaxHighlighter, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFormat)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QTextEdit, QVBoxLayout, QWidget

import sheet_tools as ST
from engine import transpose_text
from style import manager
from themes import Palette, mix
from widgets import Button

#: Legend text for each kind, in display order (label, kind, in_chord).
LEGEND = (("note", ST.NOTE, False), ("sharp", ST.SHARP, False), ("[chord]", ST.BRACKET, False),
          ("rest", ST.REST, False), ("- key", ST.DASH, False), ("unplayable", ST.BAD, False))


def kind_formats(p: Palette) -> dict[tuple[str, bool], QTextCharFormat]:
    """Character formats for every ``(kind, in_chord)`` in the colours of palette ``p``."""
    chord_bg = QColor(mix(p.raised, p.accent, 0.13))
    rest_bg = QColor(mix(p.raised, p.text, 0.10))
    colors = {
        ST.NOTE: p.text2, ST.SHARP: p.accent, ST.BRACKET: p.accent2 if p.gradient else mix(p.accent, p.text, 0.35),
        ST.REST: p.dim, ST.DASH: p.warn, ST.DASH_REST: p.dim, ST.AUX: p.warn, ST.BAD: p.danger,
        ST.STRAY: p.danger, ST.SEPARATOR: p.dim}
    out: dict[tuple[str, bool], QTextCharFormat] = {}
    for kind, color in colors.items():
        for in_chord in (False, True):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(p.text if (kind == ST.NOTE and in_chord) else color))
            if in_chord or kind == ST.BRACKET:
                fmt.setBackground(chord_bg)
            if kind in (ST.REST, ST.DASH_REST):
                fmt.setBackground(rest_bg)
            if kind in (ST.BAD, ST.STRAY):
                fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                fmt.setUnderlineColor(QColor(p.danger))
            out[(kind, in_chord)] = fmt
    return out


class SheetHighlighter(QSyntaxHighlighter):
    """Syntax colouring driven by the engine's own tokenizer (so it can never disagree with playback)."""

    def __init__(self, document: QTextDocument) -> None:
        super().__init__(document)
        self._spans: list[ST.Span] = []
        self._starts: list[int] = []
        self._rev = -1
        self._dash_rest = False
        self._space_sep = False
        self._formats = kind_formats(manager.palette)

    def restyle(self) -> None:
        """Pick up the current theme colours."""
        self._formats = kind_formats(manager.palette)
        self.rehighlight()

    def set_dash_is_rest(self, on: bool) -> None:
        if on != self._dash_rest:
            self._dash_rest = on
            self._rev = -1
            self.rehighlight()

    def set_space_is_separator(self, on: bool) -> None:
        if on != self._space_sep:
            self._space_sep = on
            self._rev = -1
            self.rehighlight()

    def _ensure(self) -> None:
        rev = self.document().revision()
        if rev != self._rev:
            self._spans = ST.classify_sheet(self.document().toPlainText(), self._dash_rest,
                                            self._space_sep)
            self._starts = [s.start for s in self._spans]
            self._rev = rev

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        self._ensure()
        begin = self.currentBlock().position()
        end = begin + len(text)
        i = max(0, bisect_right(self._starts, begin) - 1)
        for span in self._spans[i:]:
            if span.start >= end:
                break
            if span.end <= begin:
                continue
            lo, hi = max(span.start, begin), min(span.end, end)
            fmt = self._formats.get((span.kind, span.in_chord))
            if fmt is not None:
                self.setFormat(lo - begin, hi - lo, fmt)


def follow_scroll_target(value: int, top: float, bottom: float, view: int,
                         maximum: int, margin: int, page: int = 0) -> int | None:
    """Where to move a scrollbar so the active line stays inside the viewport.

    ``value``/``maximum`` are the vertical scrollbar's; ``top``/``bottom`` the
    active line's rect in viewport coordinates; ``view`` the viewport height and
    ``margin`` the air kept above and below the line. Returns ``None`` when the
    line is already comfortable, so a still line never moves the sheet.

    ``QPlainTextEdit``'s vertical scrollbar counts **text lines**, not pixels
    (its ``pageStep`` is the number of lines that fit), while ``cursorRect`` is
    in pixels. ``page`` bridges the two. Ignoring that made the old code add a
    pixel delta to a line counter: the sheet shot to the bottom, the next step
    saw the line above the viewport and shot back to the top - the rapid
    back-and-forth this replaces.

    The move is the smallest one that helps - a line just below the bottom
    scrolls by one line, not by a page - and it is clamped to the real range.
    """
    if view <= 0 or maximum <= 0:
        return None
    if bottom < -view:
        return None                    # stale layout (a hidden tab, mid relayout): do not chase it
    margin = max(0, min(margin, view // 3))
    if bottom > view - margin:
        delta = bottom - (view - margin)
    elif top < margin:
        delta = top - margin
    else:
        return None
    per_line = view / page if 0 < page < view else 1.0
    step = max(1, int(math.ceil(abs(delta) / max(1.0, per_line))))
    target = value + step * (1 if delta > 0 else -1)
    target = max(0, min(maximum, target))
    return target if target != value else None


class SheetEditor(QPlainTextEdit):
    """Monospace sheet editor (font from the stylesheet)."""

    playRequested = Signal(str)             # "cursor" | "selection" | "loop"
    pasted = Signal(bool)                   # text was pasted (True: it replaced the whole sheet)

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setTabChangesFocus(False)
        self._bulk = False                        # a whole-sheet replacement in progress
        self._space_is_separator = False
        self.highlighter = SheetHighlighter(self.document())
        self.setPlainText(text)
        self._initial_text = text                     # the sample a fresh tab starts with
        self._accent = QColor("#d08770")
        self._ink = QColor("#101216")
        self._sel_play: list[QTextEdit.ExtraSelection] = []
        self._sel_find: list[QTextEdit.ExtraSelection] = []
        self._find_term = ""
        self._find_case = False
        self._rehl_rev = -1
        self._rehl_timer = QTimer(self)
        self._rehl_timer.setSingleShot(True)
        self._rehl_timer.setInterval(150)
        self._rehl_timer.timeout.connect(self._rehighlight)
        self.document().contentsChanged.connect(self._rehl_timer.start)
        self.highlighter.rehighlight()                # colour the initial text right away

    def insertFromMimeData(self, source) -> None:      # noqa: N802 - Qt's own name
        """Paste, then tell the window whether this paste replaced the whole sheet."""
        text, cursor = self.toPlainText(), self.textCursor()
        pristine = text.strip() == self._initial_text.strip()
        whole = (not text.strip() or pristine or (cursor.hasSelection()
                                                 and len(cursor.selectedText()) >= len(text) - 2))
        if pristine:
            cursor.select(QTextCursor.SelectionType.Document)
            self.setTextCursor(cursor)                 # a paste replaces the sample, not follows it
        super().insertFromMimeData(source)
        if source.hasText():
            self.pasted.emit(whole)

    # ---- colours / highlighting ----------------------------------------------

    def set_colors(self, accent: str, ink: str) -> None:
        self._accent, self._ink = QColor(accent), QColor(ink)
        self.highlighter.restyle()
        self.set_find_term(self._find_term, self._find_case)

    def set_dash_is_rest(self, on: bool) -> None:
        self.highlighter.set_dash_is_rest(on)

    @property
    def space_is_separator(self) -> bool:
        """The reading this tab's sheet is highlighted with."""
        return self._space_is_separator

    def set_space_is_separator(self, on: bool) -> None:
        self._space_is_separator = bool(on)
        self.highlighter.set_space_is_separator(on)

    def _rehighlight(self) -> None:
        rev = self.document().revision()
        if rev != self._rehl_rev:                     # chords can span lines, so recolour everything
            self.highlighter.rehighlight()
            self._rehl_rev = self.document().revision()

    def _apply_selections(self) -> None:
        self.setExtraSelections(self._sel_find + self._sel_play)

    # ---- editing ----------------------------------------------------------------

    def is_bulk_replacing(self) -> bool:
        """True while a whole-sheet replacement runs (the window remaps marks afterwards)."""
        return self._bulk

    def setPlainText(self, text: str) -> None:  # noqa: N802 - Qt's own name
        """Set the whole sheet without treating it as typing in the mark-offset tracker."""
        self._bulk = True
        try:
            super().setPlainText(text)
        finally:
            self._bulk = False

    def replace_text(self, text: str) -> None:
        """Replace everything as one undoable edit (so Ctrl+Z brings it back)."""
        if text == self.toPlainText():
            return
        cur = self.textCursor()
        self._bulk = True
        try:
            cur.beginEditBlock()
            cur.select(QTextCursor.SelectionType.Document)
            cur.insertText(text)
            cur.endEditBlock()
        finally:
            self._bulk = False
        cur.setPosition(0)
        self.setTextCursor(cur)

    def selection_range(self) -> tuple[int, int]:
        """``(start, end)`` of the selection (equal when nothing is selected)."""
        cur = self.textCursor()
        return cur.selectionStart(), cur.selectionEnd()

    def selected_text(self) -> str:
        a, b = self.selection_range()
        return self.toPlainText()[a:b]

    def set_cursor(self, pos: int) -> None:
        """Put the text cursor at ``pos`` (a source offset, clamped to the text)."""
        cur = self.textCursor()
        cur.setPosition(min(len(self.toPlainText()), max(0, pos)))
        self.setTextCursor(cur)
        self.ensureCursorVisible()

    def transpose(self, semitones: int) -> tuple[int, int]:
        """Transpose the selection (or the whole sheet when nothing is selected).

        Returns ``(notes_in_range, notes_wrapped)``; wrapped notes moved by whole
        octaves to stay on the 61-key layout (same rule the engine uses).
        """
        a, b = self.selection_range()
        whole = a == b
        text = self.toPlainText()
        part = text if whole else text[a:b]
        wrapped = ST.count_wrapped(part, semitones)
        new = transpose_text(part, semitones)
        if new == part:
            return 0, 0
        if whole:
            self.replace_text(new)
        else:
            cur = self.textCursor()
            self._bulk = True
            try:
                cur.beginEditBlock()
                cur.insertText(new)
                cur.endEditBlock()
            finally:
                self._bulk = False
            cur.setPosition(a)
            cur.setPosition(a + len(new), QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(cur)
        changed = sum(1 for x, y in zip(part, new) if x != y)
        return changed, wrapped

    def format_steps(self, per_line: int) -> None:
        """Reflow the sheet to ``per_line`` steps per line (line breaks only; one undo step)."""
        self.replace_text(ST.format_steps(self.toPlainText(), per_line))

    # ---- find / replace ------------------------------------------------------------

    def set_find_term(self, term: str, case_sensitive: bool = False) -> int:
        """Highlight every match of ``term``; returns the match count."""
        self._find_term, self._find_case = term, case_sensitive
        matches = ST.find_all(self.toPlainText(), term, case_sensitive)
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 80))
        self._sel_find = []
        for a, b in matches[:2000]:
            sel = QTextEdit.ExtraSelection()
            cur = QTextCursor(self.document())
            cur.setPosition(a)
            cur.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor, sel.format = cur, fmt
            self._sel_find.append(sel)
        self._apply_selections()
        return len(matches)

    def find_step(self, forward: bool = True) -> bool:
        """Select the next (or previous) match, wrapping around; ``False`` when there is none."""
        matches = ST.find_all(self.toPlainText(), self._find_term, self._find_case)
        if not matches:
            return False
        a, b = self.selection_range()
        if forward:
            pick = next((m for m in matches if m[0] >= b and (b > a or m[0] >= a)), matches[0])
        else:
            pick = next((m for m in reversed(matches) if m[1] <= a), matches[-1])
        cur = self.textCursor()
        cur.setPosition(pick[0])
        cur.setPosition(pick[1], QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cur)
        self.ensureCursorVisible()
        return True

    def replace_current(self, replacement: str) -> bool:
        """Replace the selected match (if the selection is one) and jump to the next."""
        a, b = self.selection_range()
        selected = self.toPlainText()[a:b]
        if not self._find_term or not selected:
            return self.find_step(True)
        same = selected == self._find_term if self._find_case else selected.casefold() == self._find_term.casefold()
        if not same:
            return self.find_step(True)
        cur = self.textCursor()
        self._bulk = True
        try:
            cur.insertText(replacement)
        finally:
            self._bulk = False
        self.set_find_term(self._find_term, self._find_case)
        return self.find_step(True)

    def replace_all_matches(self, replacement: str) -> int:
        """Replace every match as one undoable edit; returns how many."""
        new, count = ST.replace_all(self.toPlainText(), self._find_term, replacement, self._find_case)
        if count:
            self.replace_text(new)
            self.set_find_term(self._find_term, self._find_case)
        return count

    # ---- playing highlight ---------------------------------------------------------

    def highlight(self, start: int, end: int) -> None:
        """Highlight ``[start, end)`` (editor positions) and keep it in view."""
        limit = max(0, self.document().characterCount() - 1)
        start, end = min(start, limit), min(max(end, start), limit)
        cur = QTextCursor(self.document())
        cur.setPosition(start)
        line = QTextEdit.ExtraSelection()
        line.cursor = cur
        line_fmt = QTextCharFormat()
        line_fmt.setBackground(QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 38))
        line_fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
        line.format = line_fmt
        mark_cur = QTextCursor(self.document())
        mark_cur.setPosition(start)
        mark_cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        mark = QTextEdit.ExtraSelection()
        mark.cursor = mark_cur
        fmt = QTextCharFormat()
        fmt.setBackground(self._accent)
        fmt.setForeground(self._ink)
        mark.format = fmt
        self._sel_play = [line, mark]
        self._apply_selections()
        self.follow_line(cur, mark_cur)

    def follow_line(self, first: QTextCursor, last: QTextCursor) -> None:
        """Scroll just enough to keep the active line inside the viewport.

        Nothing moves while the line is comfortably visible; a line at the edge
        scrolls by one line. A hidden editor (another tab is showing) never
        scrolls: its geometry is stale and chasing it made the sheet jump.
        """
        if not self.isVisible():
            return
        a = self.cursorRect(first)
        b = self.cursorRect(last)
        bar = self.verticalScrollBar()
        target = follow_scroll_target(bar.value(), min(a.top(), b.top()), max(a.bottom(), b.bottom()),
                                      self.viewport().height(), bar.maximum(),
                                      max(2, a.height() // 2), bar.pageStep())
        if target is not None:
            bar.setValue(target)

    def clear_highlight(self) -> None:
        self._sel_play = []
        self._apply_selections()

    # The context menu is built by the window (``ui.MainWindow._editor_menu``), which sets
    # ``CustomContextMenu`` on every editor; it knows the song-level Save/Export actions.


class FindBar(QWidget):
    """Find / replace strip. It only reports what the user asked for; the window does the work."""

    changed = Signal(str, bool)
    findNext = Signal()
    findPrev = Signal()
    replaceOne = Signal(str)
    replaceAll = Signal(str)
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        manager.spaced(outer, 0, 1)
        top = QHBoxLayout()
        manager.spaced(top, 0, 1)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Find")
        self.find_edit.setClearButtonEnabled(True)
        self.case_btn = Button("Aa", variant="ghost")
        self.case_btn.setCheckable(True)
        self.case_btn.setToolTip("Match case")
        self.prev_btn = Button("", "chevron_up", variant="ghost")
        self.prev_btn.setToolTip("Previous match (Shift+Enter)")
        self.next_btn = Button("", "chevron_down", variant="ghost")
        self.next_btn.setToolTip("Next match (Enter)")
        self.count = QLabel("")
        self.count.setObjectName("hint")
        self.close_btn = Button("", "close", variant="ghost")
        self.close_btn.setToolTip("Close (Esc)")
        top.addWidget(self.find_edit, 1)
        for w in (self.case_btn, self.prev_btn, self.next_btn, self.count, self.close_btn):
            top.addWidget(w)
        outer.addLayout(top)
        bottom = QHBoxLayout()
        manager.spaced(bottom, 0, 1)
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Replace with")
        self.replace_btn = Button("Replace")
        self.replace_all_btn = Button("Replace all")
        bottom.addWidget(self.replace_edit, 1)
        bottom.addWidget(self.replace_btn)
        bottom.addWidget(self.replace_all_btn)
        outer.addLayout(bottom)

        self.find_edit.textChanged.connect(self._emit_changed)
        self.case_btn.toggled.connect(self._emit_changed)
        self.next_btn.clicked.connect(self.findNext)
        self.prev_btn.clicked.connect(self.findPrev)
        self.find_edit.returnPressed.connect(self.findNext)
        self.replace_btn.clicked.connect(lambda: self.replaceOne.emit(self.replace_edit.text()))
        self.replace_all_btn.clicked.connect(lambda: self.replaceAll.emit(self.replace_edit.text()))
        self.close_btn.clicked.connect(self.close_bar)
        self.setVisible(False)

    def _emit_changed(self, *_args) -> None:
        self.changed.emit(self.find_edit.text(), self.case_btn.isChecked())

    def set_count(self, n: int) -> None:
        term = bool(self.find_edit.text())
        self.count.setText("" if not term else ("no matches" if n == 0 else f"{n} match" + ("" if n == 1 else "es")))

    def open_bar(self, preset: str = "") -> None:
        """Show the bar (pre-filled with ``preset`` when given) and focus the find box."""
        self.setVisible(True)
        if preset and "\n" not in preset:
            self.find_edit.setText(preset)
        self.find_edit.setFocus()
        self.find_edit.selectAll()
        self._emit_changed()

    def close_bar(self) -> None:
        self.setVisible(False)
        self.changed.emit("", self.case_btn.isChecked())
        self.closed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close_bar()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.findPrev.emit()
        else:
            super().keyPressEvent(event)


class SyntaxLegend(QLabel):
    """One line explaining the editor colours (rendered in the live theme colours)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("hint")
        self.setTextFormat(Qt.TextFormat.RichText)
        manager.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        fm = kind_formats(manager.palette)
        parts = []
        for label, kind, in_chord in LEGEND:
            color = fm[(kind, in_chord)].foreground().color().name()
            parts.append(f'<span style="color:{color}">{label}</span>')
        self.setText("  \u00b7  ".join(parts))
        self.setToolTip("Every character is one timed step: a space is a rest, "
                        "'-' presses the - key, and unplayable characters are silent steps.")
