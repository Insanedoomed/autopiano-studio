"""Library page widgets: the song table, the visible queue and the version-history dialog.

They only show data and report what the user asked for (signals); the main window
does the work (loading, renaming, deleting, playing). Songs are never written here.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QStyledItemDelegate,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import history as H
import library as L
from icons import draw_icon
from paintutil import qc
from style import manager
from widgets import Button, Combo, Segmented, Toggle

ROLE_SORT = Qt.ItemDataRole.UserRole + 1
ROLE_NAME = Qt.ItemDataRole.UserRole + 2
ROLE_FAV = Qt.ItemDataRole.UserRole + 3
HEADERS = ("", "Song", "Category", "Delay", "BPM", "Notes", "Time", "Var.", "Played")
NUMERIC = {"delay", "bpm", "notes", "time", "variants"}


class SongItem(QTreeWidgetItem):
    """A song row; sorts by the per-column value stored in ``ROLE_SORT``."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:  # noqa: N802
        tree = self.treeWidget()
        col = tree.sortColumn() if tree is not None else 1
        a, b = self.data(col, ROLE_SORT), other.data(col, ROLE_SORT)
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class GroupItem(QTreeWidgetItem):
    """A category header row; categories always stay alphabetical."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:  # noqa: N802
        tree = self.treeWidget()
        desc = tree is not None and tree.header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        a, b = self.data(1, ROLE_SORT), other.data(1, ROLE_SORT)
        return a > b if desc else a < b


class StarDelegate(QStyledItemDelegate):
    """Draws the favorite star in column 0."""

    def paint(self, painter, option, index: QModelIndex) -> None:  # noqa: N802
        pal = manager.palette
        if index.data(ROLE_FAV) is None:               # category header rows: normal text painting
            super().paint(painter, option, index)
            return
        if option.state & option.state.State_Selected:
            painter.fillRect(option.rect, qc(pal.accent_soft))
        fav = bool(index.data(ROLE_FAV))
        s = manager.metrics.icon("sm")
        r = QRectF(option.rect.center().x() - s / 2, option.rect.center().y() - s / 2, s, s)
        selected = bool(option.state & option.state.State_Selected)
        painter.save()
        painter.setClipRect(option.rect)
        draw_icon(painter, "star_fill" if fav else "star", r, qc(pal.warn if fav else (pal.text if selected else pal.dim)))
        painter.restore()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(manager.metrics.px(36), manager.metrics.h("sm") + manager.metrics.sp(1))


class LibraryPanel(QWidget):
    """Search box, filter, grouped song table with columns, and the selection actions."""

    action = Signal(str, list)              # "load" | "practice" | "queue" | "favorite" | "category" |
                                            # "rename" | "history" | "delete" | "export_pack" | "export_sheets"
    categoryAction = Signal(str, str)       # ("rename", category): from a category header row
    selectionChanged = Signal(list)
    importRequested = Signal()              # Add songs: copy chosen files into the library
    viewChanged = Signal()                  # group / sort / filter changed (so the window can remember it)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._index: L.LibraryIndex | None = None
        self._state: L.LibraryState | None = None
        self._building = False
        lay = QVBoxLayout(self)
        manager.spaced(lay, 0, 1.5)

        top = QHBoxLayout()
        manager.spaced(top, 0, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search songs or categories")
        self.search.setClearButtonEnabled(True)
        self.filter_seg = Segmented([L.FILTER_LABELS[f] for f in L.FILTERS])
        top.addWidget(self.search, 1)
        top.addWidget(self.filter_seg)
        lay.addLayout(top)

        mid = QHBoxLayout()
        manager.spaced(mid, 0, 1.5)
        self.group_toggle = Toggle("Group by category")
        self.group_toggle.setChecked(True)
        self.count_label = QLabel("")
        self.count_label.setObjectName("hint")
        self.add_btn = Button("Add songs\u2026", "import")
        self.add_btn.setToolTip("Copy one or many .txt sheets, .json projects or .zip packs into your library")
        self.add_btn.clicked.connect(self.importRequested.emit)
        mid.addWidget(self.group_toggle)
        mid.addStretch(1)
        mid.addWidget(self.count_label)
        mid.addWidget(self.add_btn)
        lay.addLayout(mid)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(HEADERS))
        self.tree.setHeaderLabels(list(HEADERS))
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(manager.metrics.px(12))
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setAllColumnsShowFocus(True)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.setItemDelegateForColumn(0, StarDelegate(self.tree))
        head = self.tree.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in range(2, len(HEADERS)):
            head.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
        head.setSortIndicatorShown(True)
        for col, key in enumerate(L.COLUMNS):
            if key in NUMERIC:
                self.tree.headerItem().setTextAlignment(col, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._apply_column_widths()
        manager.changed.connect(self._apply_column_widths)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        lay.addWidget(self.tree, 1)

        actions = QHBoxLayout()
        manager.spaced(actions, 0, 1)
        self.load_btn = Button("Load", "import", variant="primary")
        self.load_btn.setToolTip("Load the selected song into the editor")
        self.practice_btn = Button("", "practice", variant="ghost")
        self.practice_btn.setToolTip("Practice the selected song on the Practice page")
        self.practice_btn.setAccessibleName("Practice")
        self.practice_btn.clicked.connect(lambda: self._emit("practice", True))
        self.queue_btn = Button("Queue", "plus")
        self.queue_btn.setToolTip("Add the selected songs to the queue")
        self.category_btn = Button("Category", "tag")
        self.category_btn.setToolTip("Move the selected songs into a category (existing or new)")
        self.fav_btn = Button("", "star", variant="ghost")
        self.fav_btn.setToolTip("Favorite / unfavorite the selected songs")
        self.rename_btn = Button("", "edit", variant="ghost")
        self.rename_btn.setToolTip("Rename the selected song")
        self.history_btn = Button("", "history", variant="ghost")
        self.history_btn.setToolTip("Version history of the selected song")
        self.delete_btn = Button("", "trash", variant="danger")
        self.delete_btn.setToolTip("Delete the selected songs")
        for w in (self.load_btn, self.practice_btn, self.queue_btn, self.category_btn):
            actions.addWidget(w)
        actions.addStretch(1)
        self.selected_label = QLabel("")
        self.selected_label.setObjectName("hint")
        actions.addWidget(self.selected_label)
        for w in (self.fav_btn, self.rename_btn, self.history_btn, self.delete_btn):
            actions.addWidget(w)
        lay.addLayout(actions)

        self.search.textChanged.connect(lambda _t: self.rebuild())
        self.filter_seg.currentIndexChanged.connect(lambda _i: (self.rebuild(), self.viewChanged.emit()))
        self.group_toggle.toggled.connect(lambda _c: (self.rebuild(), self.viewChanged.emit()))
        self.tree.header().sortIndicatorChanged.connect(lambda *_a: self.viewChanged.emit())
        self.tree.itemSelectionChanged.connect(self._on_selection)
        self.tree.itemClicked.connect(self._on_clicked)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.load_btn.clicked.connect(lambda: self._emit("load", first_only=True))
        self.queue_btn.clicked.connect(lambda: self._emit("queue"))
        self.category_btn.clicked.connect(lambda: self._emit("category"))
        self.fav_btn.clicked.connect(lambda: self._emit("favorite"))
        self.rename_btn.clicked.connect(lambda: self._emit("rename", first_only=True))
        self.history_btn.clicked.connect(lambda: self._emit("history", first_only=True))
        self.delete_btn.clicked.connect(lambda: self._emit("delete"))
        self._on_selection()

    def _apply_column_widths(self) -> None:
        """Fixed widths for the number columns, so the song name gets all the remaining room."""
        widths = {0: 48, 2: 100, 3: 60, 4: 56, 5: 60, 6: 56, 7: 48, 8: 84}
        for col, w in widths.items():
            self.tree.setColumnWidth(col, manager.metrics.px(w))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.selected_label.setVisible(self.width() >= manager.metrics.px(680))   # make room for the buttons
        self.category_btn.setText("Category" if self.width() >= manager.metrics.px(520) else "")
        # The default 800 px window leaves this row 228 px, where the full label
        # is clipped; icon + tooltip is readable, half a word is not.
        self.add_btn.setText("Add songs\u2026" if self.width() >= manager.metrics.px(520) else "")

    # ---- data ----------------------------------------------------------------------

    def set_model(self, index: L.LibraryIndex, state: L.LibraryState) -> None:
        self._index, self._state = index, state

    def filter_mode(self) -> str:
        return L.FILTERS[self.filter_seg.currentIndex()]

    def show_all(self) -> None:
        """Clear the search and return to All, so songs added just now are visible."""
        if self.search.text():
            self.search.clear()
        if self.filter_seg.currentIndex() != 0:
            self.filter_seg.setCurrentIndex(0)

    def sort_state(self) -> tuple[str, bool]:
        head = self.tree.header()
        col = head.sortIndicatorSection()
        return L.COLUMNS[col], head.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder

    def set_sort(self, key: str, descending: bool) -> None:
        col = L.COLUMNS.index(key) if key in L.COLUMNS else 1
        self.tree.sortByColumn(col, Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder)

    def rebuild(self, select: str | list[str] | None = None) -> None:
        """Repopulate the table from the index (keeping the selection when possible)."""
        if self._index is None or self._state is None:
            return
        keep = [select] if isinstance(select, str) else (list(select) if select else self.selected_names())
        self._building = True
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        variants = self._index.variants()
        infos = L.filter_infos(self._index.all(), self.search.text(), self.filter_mode(), self._state, variants)
        grouped = self.group_toggle.isChecked()
        self.tree.setColumnHidden(2, grouped)                  # the group header already says the category
        self.tree.setColumnHidden(8, self.filter_mode() != "recent")   # "Played" matters for Recent
        wanted = {k.casefold() for k in keep}
        selected_items: list[QTreeWidgetItem] = []
        if grouped:
            for category, songs in L.group_by_category(infos):
                group = GroupItem([f"{category}  ({len(songs)})"])
                group.setData(1, ROLE_SORT, category.casefold())
                group.setData(0, ROLE_NAME, category)
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                group.setForeground(0, qc(manager.palette.accent))
                self.tree.addTopLevelItem(group)
                group.setFirstColumnSpanned(True)
                for info in songs:
                    item = self._make_item(info, variants)
                    group.addChild(item)
                    if info.name.casefold() in wanted:
                        selected_items.append(item)
                group.setExpanded(True)
        else:
            for info in infos:
                item = self._make_item(info, variants)
                self.tree.addTopLevelItem(item)
                if info.name.casefold() in wanted:
                    selected_items.append(item)
        self.tree.setSortingEnabled(True)
        self._building = False
        for item in selected_items:
            item.setSelected(True)
        if selected_items:
            self.tree.scrollToItem(selected_items[0])
        total = len(self._index.names())
        total_text = f"{total} song" if total == 1 else f"{total} songs"
        self.count_label.setText(f"{len(infos)} of {total_text}" if len(infos) != total else total_text)
        self._on_selection()

    def _make_item(self, info: L.SongInfo, variants: dict[str, tuple[str, ...]]) -> SongItem:
        state = self._state
        assert state is not None
        fav = state.is_favorite(info.name)
        others = variants.get(info.name, ())
        played = state.last_played(info.name)
        texts = ["", info.name, info.category, str(info.delay_ms), f"{info.bpm:.0f}", str(info.notes),
                 L.fmt_duration(info.duration_s), f"\u00d7{len(others) + 1}" if others else "",
                 L.relative_time(played)]
        item = SongItem(texts)
        for col, key in enumerate(L.COLUMNS):
            item.setData(col, ROLE_SORT, L.sort_value(info, key, state, variants))
            if key in NUMERIC:
                item.setTextAlignment(col, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        item.setData(0, ROLE_FAV, fav)
        item.setData(1, ROLE_NAME, info.name)
        item.setToolTip(1, f"{info.filename}  \u00b7  {'legacy' if info.legacy else 'new'} format"
                           + (f"\nVariants: {', '.join(others)}" if others else ""))
        if others:
            item.setToolTip(7, "Variants: " + ", ".join(others))
        return item

    # ---- selection and actions ----------------------------------------------------------

    def _songs(self) -> list[SongItem]:
        return [i for i in self.tree.selectedItems() if isinstance(i, SongItem)]

    def selected_names(self) -> list[str]:
        """Selected song names in the order they appear in the table."""
        picked = {i.data(1, ROLE_NAME) for i in self._songs()}
        out: list[str] = []

        def walk(parent: QTreeWidgetItem) -> None:
            for k in range(parent.childCount()):
                child = parent.child(k)
                if isinstance(child, SongItem) and child.data(1, ROLE_NAME) in picked:
                    out.append(child.data(1, ROLE_NAME))
                walk(child)

        walk(self.tree.invisibleRootItem())
        return out

    def select_name(self, name: str) -> bool:
        """Select (only) the song called ``name``; ``False`` when it is not shown."""
        found: SongItem | None = None

        def walk(parent: QTreeWidgetItem) -> None:
            nonlocal found
            for k in range(parent.childCount()):
                child = parent.child(k)
                if isinstance(child, SongItem) and child.data(1, ROLE_NAME) == name:
                    found = child
                walk(child)

        walk(self.tree.invisibleRootItem())
        if found is None:
            return False
        self.tree.clearSelection()
        found.setSelected(True)
        self.tree.setCurrentItem(found)
        return True

    def _on_selection(self) -> None:
        if self._building:
            return
        names = self.selected_names()
        n = len(names)
        self.selected_label.setText(f"{n} selected" if n else "")
        one = n == 1
        for btn in (self.load_btn, self.practice_btn, self.rename_btn, self.history_btn):
            btn.setEnabled(one)
        for btn in (self.queue_btn, self.category_btn, self.fav_btn, self.delete_btn):
            btn.setEnabled(n > 0)
        if self._state is not None and n:
            all_fav = all(self._state.is_favorite(x) for x in names)
            self.fav_btn.set_icon_name("star_fill" if all_fav else "star")
        self.selectionChanged.emit(names)

    def _emit(self, action: str, first_only: bool = False) -> None:
        names = self.selected_names()
        if names:
            self.action.emit(action, names[:1] if first_only else names)

    def _on_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 0 and isinstance(item, SongItem):
            self.action.emit("favorite", [item.data(1, ROLE_NAME)])

    def _menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if isinstance(item, GroupItem):                          # a category header row
            category = item.data(0, ROLE_NAME)
            menu = QMenu(self)
            menu.addAction("Rename category\u2026", lambda: self.categoryAction.emit("rename", category))
            menu.addAction("Select all songs in this category", lambda: self._select_children(item))
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            menu.deleteLater()
            return
        if isinstance(item, SongItem) and not item.isSelected():
            self.tree.clearSelection()
            item.setSelected(True)
        names = self.selected_names()
        if not names:
            return
        menu = QMenu(self)
        multi = len(names) > 1
        menu.addAction("Load", lambda: self.action.emit("load", names[:1])).setEnabled(not multi)
        menu.addAction("Practice", lambda: self.action.emit("practice", names[:1])).setEnabled(not multi)
        menu.addAction("Add to queue", lambda: self.action.emit("queue", names))
        menu.addAction("Favorite / unfavorite", lambda: self.action.emit("favorite", names))
        menu.addAction("Set category\u2026", lambda: self.action.emit("category", names))
        menu.addSeparator()
        export = menu.addMenu("Export " + (f"{len(names)} songs" if multi else "song") + "\u2026")
        export.addAction("Song pack (.zip)\u2026", lambda: self.action.emit("export_pack", names))
        export.addAction("Sheet files (.txt)\u2026", lambda: self.action.emit("export_sheets", names))
        menu.addSeparator()
        menu.addAction("Rename\u2026", lambda: self.action.emit("rename", names[:1])).setEnabled(not multi)
        menu.addAction("Version history\u2026", lambda: self.action.emit("history", names[:1])).setEnabled(not multi)
        menu.addSeparator()
        menu.addAction("Delete\u2026", lambda: self.action.emit("delete", names))
        menu.exec(self.tree.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _select_children(self, group: QTreeWidgetItem) -> None:
        self.tree.clearSelection()
        for k in range(group.childCount()):
            group.child(k).setSelected(True)


class QueueList(QListWidget):
    """The queue: drag rows to reorder; songs can be dropped in from the library table."""

    changed = Signal()

    def __init__(self, library_tree: QTreeWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._library_tree = library_tree
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)

    def dropEvent(self, event) -> None:  # noqa: N802
        source = event.source()
        if source is self._library_tree and source is not None:
            row = self.indexAt(event.position().toPoint()).row()
            row = self.count() if row < 0 else row
            names = [i.data(1, ROLE_NAME) for i in source.selectedItems() if isinstance(i, SongItem)]
            for k, name in enumerate(names):
                self.insertItem(row + k, self._new_item(name))
            event.acceptProposedAction()
            self.changed.emit()
            return
        super().dropEvent(event)
        self.changed.emit()

    @staticmethod
    def _new_item(name: str) -> QListWidgetItem:
        item = QListWidgetItem(name)
        item.setData(ROLE_NAME, name)
        return item

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        event.acceptProposedAction()


class QueuePanel(QWidget):
    """Visible queue with reorder, remove, shuffle, and named setlists."""

    changed = Signal()
    playRequested = Signal()
    setlistSave = Signal()
    setlistLoad = Signal(str)
    setlistDelete = Signal(str)

    def __init__(self, library_tree: QTreeWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._duration: Callable[[str], float | None] = lambda _n: None
        self._playing = -1
        lay = QVBoxLayout(self)
        manager.spaced(lay, 0, 1.5)
        self.list = QueueList(library_tree)
        lay.addWidget(self.list, 1)
        self.summary = QLabel("Queue is empty")
        self.summary.setObjectName("hint")
        lay.addWidget(self.summary)
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        self.play_btn = Button("Play queue", "play", variant="primary")
        self.shuffle_btn = Button("", "shuffle", variant="ghost")
        self.shuffle_btn.setToolTip("Shuffle the queue")
        self.remove_btn = Button("", "minus", variant="ghost")
        self.remove_btn.setToolTip("Remove the selected songs from the queue")
        self.clear_btn = Button("", "close", variant="ghost")
        self.clear_btn.setToolTip("Clear the queue")
        row.addWidget(self.play_btn, 1)
        for b in (self.shuffle_btn, self.remove_btn, self.clear_btn):
            row.addWidget(b)
        lay.addLayout(row)
        sl = QHBoxLayout()
        manager.spaced(sl, 0, 1)
        self.setlist_combo = Combo()
        self.setlist_combo.setMinimumContentsLength(8)
        self.setlist_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.load_btn = Button("Load", variant="secondary")
        self.save_btn = Button("Save as\u2026", "save")
        self.delete_btn = Button("", "trash", variant="danger")
        self.delete_btn.setToolTip("Delete the chosen setlist")
        sl.addWidget(self.setlist_combo, 1)
        sl.addWidget(self.load_btn)
        sl.addWidget(self.delete_btn)
        lay.addLayout(sl)
        lay.addWidget(self.save_btn)

        self.list.changed.connect(self._renumber)
        self.list.model().rowsMoved.connect(lambda *_a: self._renumber())
        self.play_btn.clicked.connect(self.playRequested)
        self.shuffle_btn.clicked.connect(self.shuffle)
        self.remove_btn.clicked.connect(self.remove_selected)
        self.clear_btn.clicked.connect(self.clear)
        self.save_btn.clicked.connect(self.setlistSave)
        self.load_btn.clicked.connect(lambda: self._chosen() and self.setlistLoad.emit(self._chosen()))
        self.delete_btn.clicked.connect(lambda: self._chosen() and self.setlistDelete.emit(self._chosen()))
        self.set_setlists([])

    def set_duration_lookup(self, fn: Callable[[str], float | None]) -> None:
        self._duration = fn
        self._renumber(emit=False)

    def _chosen(self) -> str:
        return self.setlist_combo.currentText() if self.setlist_combo.currentData() is not None else ""

    def set_setlists(self, names: list[str], select: str = "") -> None:
        self.setlist_combo.blockSignals(True)
        self.setlist_combo.clear()
        if names:
            for n in names:
                self.setlist_combo.addItem(n, n)
            if select in names:
                self.setlist_combo.setCurrentIndex(names.index(select))
        else:
            self.setlist_combo.addItem("No saved setlists", None)
        self.setlist_combo.blockSignals(False)
        self.load_btn.setEnabled(bool(names))
        self.delete_btn.setEnabled(bool(names))

    # ---- content -----------------------------------------------------------------------

    def names(self) -> list[str]:
        return [self.list.item(i).data(ROLE_NAME) for i in range(self.list.count())]

    def set_names(self, names: list[str]) -> None:
        self.list.clear()
        for n in names:
            self.list.addItem(QueueList._new_item(n))
        self._renumber()

    def add(self, names: list[str]) -> None:
        for n in names:
            self.list.addItem(QueueList._new_item(n))
        self._renumber()

    def clear(self) -> None:
        self.list.clear()
        self._playing = -1
        self._renumber()

    def remove_selected(self) -> None:
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self._renumber()

    def remove_name(self, name: str) -> None:
        for i in reversed(range(self.list.count())):
            if self.list.item(i).data(ROLE_NAME) == name:
                self.list.takeItem(i)
        self._renumber()

    def rename_name(self, old: str, new: str) -> None:
        for i in range(self.list.count()):
            if self.list.item(i).data(ROLE_NAME) == old:
                self.list.item(i).setData(ROLE_NAME, new)
        self._renumber()

    def shuffle(self, rng: random.Random | None = None) -> None:
        names = self.names()
        (rng or random).shuffle(names)
        self.set_names(names)

    def set_playing(self, index: int) -> None:
        """Mark the queue entry that is playing (``-1`` for none)."""
        self._playing = index
        self._style_rows()

    def _renumber(self, emit: bool = True) -> None:
        total, known = 0.0, True
        for i in range(self.list.count()):
            item = self.list.item(i)
            name = item.data(ROLE_NAME)
            dur = self._duration(name)
            if dur is None:
                known = False
            else:
                total += dur
            item.setText(f"{i + 1}.  {name}" + (f"   {L.fmt_duration(dur)}" if dur is not None else ""))
        n = self.list.count()
        self.summary.setText("Queue is empty. Add songs from the table, or drag them here." if n == 0 else
                             f"{n} song{'s' if n != 1 else ''}" + (f"  \u00b7  about {L.fmt_duration(total)}" if known else ""))
        self.play_btn.setEnabled(n > 0)
        for b in (self.shuffle_btn, self.clear_btn):
            b.setEnabled(n > 0)
        self._style_rows()
        if emit:
            self.changed.emit()

    def _style_rows(self) -> None:
        pal = manager.palette
        for i in range(self.list.count()):
            item = self.list.item(i)
            font = QFont(item.font())
            font.setBold(i == self._playing)
            item.setFont(font)
            item.setForeground(QColor(pal.accent if i == self._playing else pal.text2))


class CategoryDialog(QDialog):
    """Pick an existing category from a list, or type a new one."""

    def __init__(self, parent: QWidget | None, title: str, label: str, choices: list[str], start: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        manager.sized(self, min_w=440)
        lay = QVBoxLayout(self)
        manager.spaced(lay, 2, 1.5)
        text = QLabel(label)
        text.setWordWrap(True)
        lay.addWidget(text)
        self.combo = Combo()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo.addItems(choices)
        self.combo.setEditText(start)
        lay.addWidget(self.combo)
        hint = QLabel("Pick a category from the list, or type a new name to create one.")
        hint.setObjectName("hint")
        lay.addWidget(hint)
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        row.addStretch(1)
        self.cancel_btn = Button("Cancel", variant="ghost")
        self.ok_btn = Button("OK", "check", variant="primary")
        row.addWidget(self.cancel_btn)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(self.accept)
        line = self.combo.lineEdit()
        if line is not None:
            line.returnPressed.connect(self.accept)
            line.selectAll()
        self.combo.setFocus()

    def text(self) -> str:
        return self.combo.currentText()


def ask_category(parent: QWidget | None, title: str, label: str, choices: list[str],
                 start: str) -> tuple[str, bool]:
    """Show :class:`CategoryDialog`; returns ``(text, accepted)``."""
    dlg = CategoryDialog(parent, title, label, choices, start)
    ok = dlg.exec() == QDialog.DialogCode.Accepted
    return dlg.text(), ok


class HistoryDialog(QDialog):
    """Browse the saved versions of one song and restore one into the editor."""

    restored = Signal(object)               # storage.SongData

    def __init__(self, folder: Path, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Version history - {name}")
        manager.sized(self, min_w=720, min_h=440)
        self._versions = H.list_versions(folder, name)
        self._cache: dict[int, object] = {}
        lay = QVBoxLayout(self)
        manager.spaced(lay, 2, 1.5)
        intro = QLabel("Each time you Save or Update, the previous file is kept here (newest first).\n"
                       "Restore loads a version into the editor; press Update current to keep it.")
        intro.setObjectName("hint")
        lay.addWidget(intro)
        body = QHBoxLayout()
        manager.spaced(body, 0, 1.5)
        self.list = QListWidget()
        self.list.setMaximumWidth(manager.metrics.px(260))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        body.addWidget(self.list)
        body.addWidget(self.preview, 1)
        lay.addLayout(body, 1)
        self.meta = QLabel("")
        self.meta.setObjectName("hint")
        lay.addWidget(self.meta)
        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        row.addStretch(1)
        self.close_btn = Button("Close", variant="ghost")
        self.restore_btn = Button("Restore this version", "history", variant="primary")
        row.addWidget(self.close_btn)
        row.addWidget(self.restore_btn)
        lay.addLayout(row)
        for v in self._versions:
            self.list.addItem(f"{v.label}   \u00b7   {v.size:,} B")
        self.list.currentRowChanged.connect(self._show)
        self.close_btn.clicked.connect(self.reject)
        self.restore_btn.clicked.connect(self._restore)
        if self._versions:
            self.list.setCurrentRow(0)
        else:
            self.preview.setPlainText("No earlier versions yet.")
            self.restore_btn.setEnabled(False)

    def _song(self, row: int):
        if row not in self._cache:
            self._cache[row] = H.read_version(self._versions[row])
        return self._cache[row]

    def _show(self, row: int) -> None:
        if not 0 <= row < len(self._versions):
            return
        try:
            song = self._song(row)
        except OSError as exc:
            self.preview.setPlainText(f"Could not read this version: {exc}")
            self.restore_btn.setEnabled(False)
            return
        self.preview.setPlainText(song.sheet)
        self.meta.setText(f"Delay {song.resolved_delay() or song.delay_ms or '-'} ms  \u00b7  "
                          f"category {song.category or 'General'}  \u00b7  {'legacy' if song.legacy else 'new'} format")
        self.restore_btn.setEnabled(True)

    def _restore(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._versions):
            self.restored.emit(self._song(row))
            self.accept()
