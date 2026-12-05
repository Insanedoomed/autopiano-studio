"""MIDI import dialog: pick a ``.mid`` file, choose how to quantize it, preview, then Insert.

The parser and the conversion live in :mod:`midi_import`; this module only adds the window,
the one-line summary and the preview box. Nothing is written until Insert is pressed.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QVBoxLayout)

import midi_import as M
from style import manager
from widgets import Button, Combo, Toggle, field

PREVIEW_LINES = 14


def summary(result: M.ImportResult) -> str:
    """One line about the conversion (shown above the preview)."""
    parts = [f"{result.notes} notes", f"{result.chords} chords", f"{result.steps} steps",
             f"{result.bpm:g} BPM", f"Division {result.beat_div}"]
    if result.marks:
        parts.append(f"{len(result.marks)} tempo change(s)")
    if result.shifted_octaves:
        parts.append(f"moved {result.shifted_octaves:+d} octave(s)")
    if result.folded:
        parts.append(f"{result.folded} note(s) folded into range")
    if result.dropped:
        parts.append(f"{result.dropped} dropped")
    return ", ".join(parts)


def preview_text(result: M.ImportResult) -> str:
    """The first lines of the converted sheet, for the preview box."""
    lines = result.sheet.splitlines()
    text = "\n".join(lines[:PREVIEW_LINES])
    return text + ("\n..." if len(lines) > PREVIEW_LINES else "")


class MidiDialog(QDialog):
    """The whole import flow in one small modal window."""

    def __init__(self, parent=None, folder: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import MIDI")
        self.setMinimumSize(680, 460)
        self._folder = str(folder or "")
        self._midi: M.MidiFile | None = None
        self._result: M.ImportResult | None = None

        outer = QVBoxLayout(self)
        manager.spaced(outer, (0, 0, 1, 1), 1)

        row = QHBoxLayout()
        manager.spaced(row, 0, 1)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Choose a .mid file")
        self.browse_btn = Button("Browse", "import")
        self.browse_btn.clicked.connect(self._browse)
        row.addWidget(self.path_edit, 1)
        row.addWidget(self.browse_btn)
        outer.addLayout(row)

        self.track_combo = Combo()
        self.track_combo.currentIndexChanged.connect(lambda _i: self._update())
        outer.addWidget(field("Tracks", self.track_combo, "Every note track, or a single one."))

        self.grid_combo = Combo()
        self.grid_combo.addItems(["1 step per beat (1/4)", "2 steps per beat (1/8)",
                                  "4 steps per beat (1/16)"])
        self.grid_combo.setCurrentIndex(1)
        self.grid_combo.currentIndexChanged.connect(lambda _i: self._update())
        outer.addWidget(field("Grid", self.grid_combo, "How finely the notes are quantized."))

        self.octave_combo = Combo()
        self.octave_combo.addItems(["Fit octaves (fold stragglers)",
                                    "Fit octaves (drop stragglers)", "No octave shift"])
        self.octave_combo.currentIndexChanged.connect(lambda _i: self._update())
        outer.addWidget(field("Octaves", self.octave_combo,
                               "How notes outside the 61 keys are fitted."))

        toggles = QHBoxLayout()
        manager.spaced(toggles, 0, 1)
        self.drums = Toggle("Skip drums")
        self.drums.setChecked(True)
        self.tempo = Toggle("Keep tempo changes")
        self.tempo.setChecked(True)
        self.speed = Toggle("Match the speed")
        self.speed.setChecked(True)
        for toggle in (self.drums, self.tempo, self.speed):
            toggle.toggled.connect(lambda _c: self._update())
            toggles.addWidget(toggle)
        outer.addLayout(toggles)

        self.summary_label = QLabel("Choose a .mid file to see its notes.")
        self.summary_label.setObjectName("hint")
        self.summary_label.setWordWrap(True)
        outer.addWidget(self.summary_label)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        outer.addWidget(self.preview, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Insert")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self.buttons.accepted.connect(self._insert)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)

    # ---- the flow -------------------------------------------------------------

    def _browse(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Open MIDI", self._folder,
                                                    "MIDI files (*.mid *.midi);;All files (*)")
        if path:
            self.path_edit.setText(path)
            self.load_path(Path(path))

    def load_path(self, path: Path) -> None:
        """Parse ``path`` and fill the options (also used by the tests with a temp file)."""
        self.path_edit.setText(str(path))
        try:
            self._midi = M.parse_midi(path.read_bytes())
        except (OSError, M.MidiError) as exc:
            self._midi, self._result = None, None
            self.summary_label.setText(str(exc))
            self.preview.setPlainText("")
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
            return
        self._folder = str(path.parent)
        self.track_combo.blockSignals(True)
        self.track_combo.clear()
        self.track_combo.addItem("All note tracks")
        for i in M.usable_tracks(self._midi, skip_drums=False):
            name = next((t.name for t in self._midi.tracks if t.index == i), "")
            self.track_combo.addItem(f"Track {i + 1}: {name}" if name else f"Track {i + 1}")
        self.track_combo.setCurrentIndex(0)
        self.track_combo.blockSignals(False)
        suggested = M.suggest_steps_per_beat(self._midi, M.usable_tracks(self._midi))
        self.grid_combo.blockSignals(True)
        self.grid_combo.setCurrentIndex({1: 0, 2: 1, 4: 2}.get(suggested, 1))
        self.grid_combo.blockSignals(False)
        self._update()

    def options(self) -> M.ImportOptions:
        """The current dialog choices as an :class:`midi_import.ImportOptions`."""
        steps_per_beat = (1, 2, 4)[max(0, min(2, self.grid_combo.currentIndex()))]
        octave = (M.OCTAVE_AUTO, M.OCTAVE_DROP, M.OCTAVE_NONE)[
            max(0, min(2, self.octave_combo.currentIndex()))]
        tracks: tuple[int, ...] = ()
        if self._midi is not None and self.track_combo.currentIndex() > 0:
            usable = M.usable_tracks(self._midi, skip_drums=False)
            index = self.track_combo.currentIndex() - 1
            if 0 <= index < len(usable):
                tracks = (usable[index],)
        return M.ImportOptions(tracks=tracks, steps_per_beat=steps_per_beat, octave=octave,
                               skip_drums=self.drums.isChecked(),
                               tempo_changes=self.tempo.isChecked(),
                               match_speed=self.speed.isChecked())

    def _update(self) -> None:
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self._midi is None:
            ok.setEnabled(False)
            return
        try:
            self._result = M.convert(self._midi, self.options(), Path(self.path_edit.text()).stem)
        except M.MidiError as exc:
            self._result = None
            self.summary_label.setText(str(exc))
            self.preview.setPlainText("")
            ok.setEnabled(False)
            return
        ok.setEnabled(True)
        text = summary(self._result)
        if self._result.warnings:
            text += f"  -  {self._result.warnings[0]}"
        self.summary_label.setText(text)
        self.preview.setPlainText(preview_text(self._result))

    def _insert(self) -> None:
        if self._result is not None:
            self.accept()

    def result_data(self) -> M.ImportResult | None:
        """The conversion to insert (``None`` when nothing could be converted)."""
        return self._result
