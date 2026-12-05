"""Theme editor: change colours with a live preview, then save, export or import JSON.

The dialog never touches the app itself. It emits ``previewed(Theme)`` on every
valid change (the main window applies it live, including the HUD), ``saved`` when
the user accepts and ``cancelled`` so the window can put the old theme back.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QColorDialog, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QScrollArea, QSizePolicy, QVBoxLayout, QWidget, QFrame)

from containers import Card
from paintutil import qc
from style import manager
from themes import (NOTE_STYLES, HudSkin, Theme, clean_name, contrast_ratio, export_json, import_json,
                    normalize_hex)
from widgets import AccentSlider, Button, Chip, Segmented, SettingRow, field

NOTE_LABELS = ("Block", "Pill", "Bar", "Glow", "Outline")
MIN_TEXT_CONTRAST = 4.5


class ColorField(QWidget):
    """Swatch + hex box. An empty value means \"derive it\" when ``optional`` is set."""

    changed = Signal(str)

    def __init__(self, value: str, optional: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._optional = optional
        lay = QHBoxLayout(self)
        manager.spaced(lay, 0, 1)
        self.swatch = _Swatch(self)
        self.swatch.clicked.connect(self._pick)
        self.edit = QLineEdit()
        self.edit.setMaxLength(7)
        self.edit.setPlaceholderText("auto" if optional else "#rrggbb")
        self.edit.textEdited.connect(self._typed)
        lay.addWidget(self.swatch)
        lay.addWidget(self.edit, 1)
        self.set_value(value, emit=False)

    def value(self) -> str:
        """The normalised ``#rrggbb`` (``''`` when optional and empty)."""
        text = self.edit.text().strip()
        if not text and self._optional:
            return ""
        return normalize_hex(text) or ""

    def set_value(self, value: str, emit: bool = True) -> None:
        self.edit.setText(value)
        self._refresh()
        if emit:
            self.changed.emit(self.value())

    def _typed(self, _text: str) -> None:
        self._refresh()
        if self.value() or (self._optional and not self.edit.text().strip()):
            self.changed.emit(self.value())

    def _refresh(self) -> None:
        ok = bool(self.value()) or (self._optional and not self.edit.text().strip())
        pal = manager.palette
        self.edit.setStyleSheet("" if ok else f"color: {pal.danger}; border-color: {pal.danger};")
        self.swatch.set_color(self.value())

    def _pick(self) -> None:
        start = QColor(self.value() or "#808080")
        chosen = QColorDialog.getColor(start, self, "Pick a colour")
        if chosen.isValid():
            self.set_value(chosen.name())


class _Swatch(QWidget):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        s = manager.metrics.h("md")
        return QSize(s, s)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(qc(pal.border_hi), 1))
        p.setBrush(qc(self._color) if self._color else qc(pal.raised))
        p.drawRoundedRect(r, m.r("control"), m.r("control"))
        if not self._color:
            p.drawLine(r.bottomLeft(), r.topRight())
        p.end()


class ThemeEditor(QDialog):
    """Edit one theme. ``theme`` is the starting point (a copy is edited, never a built-in)."""

    previewed = Signal(object)
    saved = Signal(object)
    cancelled = Signal()

    def __init__(self, theme: Theme, parent: QWidget | None = None, start_folder: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Theme editor")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self._start = theme
        self._folder = start_folder
        self._loading = True
        manager.sized(self, min_w=460, min_h=560)

        outer = QVBoxLayout(self)
        manager.spaced(outer, 2, 2)
        self.name_edit = QLineEdit(theme.name)
        self.name_edit.setMaxLength(40)
        outer.addWidget(field("Theme name", self.name_edit))

        body = QWidget()
        col = QVBoxLayout(body)
        manager.spaced(col, (0, 0, 1, 0), 2)

        colors = Card("Colours", icon="palette")
        self.fields: dict[str, ColorField] = {}
        for key, label in (("bg_main", "Window background"), ("bg_input", "Panels and inputs"),
                           ("text_primary", "Titles and headings"), ("text_secondary", "Body text"),
                           ("accent", "Accent")):
            f = ColorField(getattr(theme, key))
            f.changed.connect(self._changed)
            self.fields[key] = f
            colors.add(field(label, f))
        self.fields["accent2"] = ColorField(theme.accent2, optional=True)
        self.fields["accent2"].changed.connect(self._changed)
        colors.add(field("Second accent (gradient)", self.fields["accent2"],
                         "Leave empty for a flat accent."))
        self.contrast_chip = Chip("", "ok")
        colors.add(self.contrast_chip)
        col.addWidget(colors)

        look = Card("Look", icon="eye")
        self.glow = AccentSlider()
        self.glow.setRange(0, 100)
        self.glow.setValue(round(theme.glow * 100))
        self.glow.valueChanged.connect(lambda _v: self._changed())
        look.add(field("Glow", self.glow))
        self.light_row = SettingRow("Light theme", "For light backgrounds (surfaces are derived differently).")
        self.light_row.toggle.setChecked(theme.light)
        self.light_row.toggle.toggled.connect(lambda _c: self._changed())
        self.hc_row = SettingRow("High contrast", "Stronger borders.")
        self.hc_row.toggle.setChecked(theme.hc)
        self.hc_row.toggle.toggled.connect(lambda _c: self._changed())
        look.add(self.light_row)
        look.add(self.hc_row)
        col.addWidget(look)

        hud = Card("HUD skin", icon="hud")
        sk = theme.hud
        for key, label in (("key_white", "White keys"), ("key_black", "Black keys"),
                           ("key_label", "Key letters"), ("key_hot", "Pressed key")):
            f = ColorField(getattr(sk, key), optional=True)
            f.changed.connect(self._changed)
            self.fields[key] = f
            hud.add(field(label, f))
        self.note_seg = Segmented(NOTE_LABELS)
        self.note_seg.setCurrentIndex(NOTE_STYLES.index(sk.note_style) if sk.note_style in NOTE_STYLES else 0)
        self.note_seg.currentIndexChanged.connect(lambda _i: self._changed())
        hud.add(field("Note style", self.note_seg))
        self.panel_alpha = AccentSlider()
        self.panel_alpha.setRange(40, 100)
        self.panel_alpha.setValue(round(sk.panel_alpha * 100))
        self.panel_alpha.valueChanged.connect(lambda _v: self._changed())
        hud.add(field("Panel opacity", self.panel_alpha))
        col.addWidget(hud)
        col.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        self.import_btn = Button("Import JSON", "import")
        self.export_btn = Button("Export JSON", "export")
        self.cancel_btn = Button("Cancel", "close", variant="ghost")
        self.save_btn = Button("Save theme", "check", variant="primary")
        self.import_btn.clicked.connect(self._import)
        self.export_btn.clicked.connect(self._export)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._save)
        for b in (self.import_btn, self.export_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.save_btn)
        outer.addLayout(row)
        self._loading = False
        self._update_contrast(self.current_theme())

    # ---- model ------------------------------------------------------------------

    def current_theme(self) -> Theme:
        """The theme described by the fields (invalid colours keep the starting value)."""
        def pick(key: str, fallback: str) -> str:
            return self.fields[key].value() or fallback

        s = self._start
        skin = HudSkin(
            key_white=self.fields["key_white"].value(), key_black=self.fields["key_black"].value(),
            key_label=self.fields["key_label"].value(), key_hot=self.fields["key_hot"].value(),
            note_style=NOTE_STYLES[self.note_seg.currentIndex()],
            panel_alpha=self.panel_alpha.value() / 100)
        return Theme(
            name=clean_name(self.name_edit.text()) or s.name,
            bg_main=pick("bg_main", s.bg_main), bg_input=pick("bg_input", s.bg_input),
            text_primary=pick("text_primary", s.text_primary),
            text_secondary=pick("text_secondary", s.text_secondary), accent=pick("accent", s.accent),
            accent2=self.fields["accent2"].value(), glow=self.glow.value() / 100,
            light=self.light_row.toggle.isChecked(), hc=self.hc_row.toggle.isChecked(),
            hud=skin, builtin=False)

    def load_theme(self, theme: Theme) -> None:
        """Fill every field from ``theme`` (used by Import JSON)."""
        self._loading = True
        self.name_edit.setText(theme.name)
        for key in ("bg_main", "bg_input", "text_primary", "text_secondary", "accent", "accent2"):
            self.fields[key].set_value(getattr(theme, key), emit=False)
        for key in ("key_white", "key_black", "key_label", "key_hot"):
            self.fields[key].set_value(getattr(theme.hud, key), emit=False)
        self.glow.setValue(round(theme.glow * 100))
        self.light_row.toggle.setChecked(theme.light)
        self.hc_row.toggle.setChecked(theme.hc)
        self.note_seg.set_current_silent(NOTE_STYLES.index(theme.hud.note_style))
        self.panel_alpha.setValue(round(theme.hud.panel_alpha * 100))
        self._start = theme
        self._loading = False
        self._changed()

    def _changed(self, *_args) -> None:
        if self._loading:
            return
        theme = self.current_theme()
        self._update_contrast(theme)
        self.previewed.emit(theme)

    def _update_contrast(self, theme: Theme) -> None:
        ratio = contrast_ratio(theme.text_secondary, theme.bg_input)
        ok = ratio >= MIN_TEXT_CONTRAST and contrast_ratio(theme.text_primary, theme.bg_main) >= MIN_TEXT_CONTRAST
        self.contrast_chip.set_state(
            f"Text contrast {ratio:.1f}:1" + ("" if ok else " - hard to read"), "ok" if ok else "warn")

    # ---- actions ------------------------------------------------------------------

    def _save(self) -> None:
        theme = self.current_theme()
        if not clean_name(self.name_edit.text()):
            QMessageBox.warning(self, "Theme editor", "Give the theme a name first.")
            return
        self.saved.emit(theme)
        self.accept()

    def reject(self) -> None:  # noqa: N802
        self.cancelled.emit()
        super().reject()

    def _export(self) -> None:
        theme = self.current_theme()
        start = str((self._folder or Path.home()) / f"{theme.name}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Export theme", start, "Theme files (*.json)")
        if not path:
            return
        try:
            Path(path).write_text(export_json(theme), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Export theme", f"Could not write the file:\n{exc}")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import theme", str(self._folder or Path.home()),
                                              "Theme files (*.json)")
        if not path:
            return
        try:
            self.load_theme(import_json(Path(path).read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import theme", str(exc))
