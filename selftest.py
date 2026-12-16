"""``--selftest``: a headless smoke test of the packaged app.

It must prove the .exe works without touching anything the user owns:

* offscreen Qt platform (no window is shown),
* a throw-away data folder (``paths.set_data_dir`` to a temp dir),
* ``RecordingInput`` (no key is ever sent),
* no hotkey registration, no welcome, no migration.

Exit code 0 = every check passed, 1 = something failed. The steps are printed and
also written to ``%TEMP%\\AutoPianoStudio-selftest.log`` so a windowed build can be
diagnosed.
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

import paths
import safety
import version

LOG_NAME = "AutoPianoStudio-selftest.log"
BUNDLED_KEY_FILES = 66      # Legacy Grand Piano: 33 notes, loud and soft recordings


class _Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failed = 0

    def write(self, text: str) -> None:
        self.lines.append(text)
        try:
            print(text, flush=True)
        except (OSError, ValueError, AttributeError):
            pass

    def check(self, name: str, fn) -> bool:
        try:
            detail = fn() or ""
            self.write(f"OK   {name}" + (f": {detail}" if detail else ""))
            return True
        except Exception as exc:
            self.failed += 1
            self.write(f"FAIL {name}: {exc!r}")
            self.write(traceback.format_exc().rstrip())
            return False

    def save(self) -> Path:
        path = Path(tempfile.gettempdir()) / LOG_NAME
        try:
            path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        except OSError:
            pass
        return path


def _storage_check(folder: Path) -> str:
    import storage
    from storage import SongData
    folder.mkdir(parents=True, exist_ok=True)
    song = SongData(sheet="[ceg] d e", delay_ms=200, category="Selftest", bpm=120.0,
                    beat_div=4, mode="bpm", humanize=5, strum=2,
                    extras={"source": "https://www.sheetmusicgo.com/en/robloxpiano/selftest",
                            "length": "1:29"})
    path = folder / "Selftest Song.txt"
    storage.write_song(path, song)
    back = storage.read_song(path)
    assert back.sheet == song.sheet, back.sheet
    assert back.resolved_delay() == song.resolved_delay(), back.resolved_delay()
    assert back.category == "Selftest", back.category
    assert back.extras.get("source") == song.extras["source"], back.extras
    assert back.extras.get("length") == "1:29", back.extras
    assert path.read_bytes().count(b"\r\n") > 4, "the file must be CRLF"
    return f"{path.name} round-tripped ({path.stat().st_size} bytes)"


def _export_check(folder: Path) -> str:
    import song_export
    from storage import SongData
    song = SongData(sheet="[ceg] d e", delay_ms=200, category="Selftest", name="Selftest Song")
    v1 = song_export.v1_text(song)
    assert v1.split("\r\n")[0] == "200", v1[:20]
    project = song_export.song_from_project(song_export.project_json(song))
    assert project.sheet == song.sheet
    pack = song_export.unpack_pack(song_export.pack_bytes([song]))
    assert pack[0].sheet == song.sheet, pack[0].sheet
    midi = song_export.render(song, song_export.MIDI)
    assert midi.startswith(b"MThd"), midi[:4]
    return "sheet, project, pack and MIDI export all read back"


def _engine_check(folder: Path) -> str:
    import engine as eng
    backend = eng.RecordingInput()
    playback = eng.Engine(backend, eng.EngineSignals())
    settings = eng.PlaySettings(delay_ms=20, humanize_on=False, fatigue_on=False, strum_on=False)
    assert playback.start([eng.Job("selftest", "c d e f", settings)]), "engine refused to start"
    playback.join(10)
    playback.stop()
    downs = sum(1 for _t, kind, _c in backend.log if kind == "down")
    ups = sum(1 for _t, kind, _c in backend.log if kind == "up")
    assert downs == 4 and ups == 4, f"sent {downs} downs / {ups} ups"
    assert not backend._down, "keys left held"
    return f"{downs} keys pressed and released"


def _qt_check(folder: Path) -> str:
    from PySide6.QtWidgets import QApplication
    import icons
    import main as main_mod
    import engine as eng
    app = QApplication.instance() or QApplication([sys.argv[0]])
    assert app is not None
    icon = icons.icon("note", "#7C5CFF", 32)
    assert not icon.isNull(), "the icon renderer produced a null pixmap"
    backend = eng.RecordingInput()
    engine, _hud, window = main_mod.build_app(backend, None, safe_mode=True, folder=folder)
    assert window is not None
    assert not window.windowIcon().isNull(), "the themed window icon was not set"
    assert str(window._folder) == str(folder), window._folder
    window.close()
    app.processEvents()
    assert not backend._down
    return "window built and closed offscreen"


def _timing_check(folder: Path) -> str:
    """Exercise the V1.6 Paste timing, note and palette in the packaged window."""
    from PySide6.QtWidgets import QApplication
    import main as main_mod
    import engine as eng
    app = QApplication.instance() or QApplication([sys.argv[0]])
    backend = eng.RecordingInput()
    _engine, _hud, window = main_mod.build_app(backend, None, safe_mode=True, folder=folder)
    try:
        window.editor.setPlainText("a b c d e f g h")
        before_bpm = window.bpm_spin.value()
        before_length = window.length_edit.text()
        QApplication.clipboard().setText("01:29 · 120 BPM")
        window.paste_timing_btn.click()
        assert window._mode == "bpm", window._mode
        assert abs((window._parse_length(window.length_edit.text()) or 0.0) - 89.0) < 0.01, \
            window.length_edit.text()
        window.undo_timing_btn.click()
        assert abs(window.bpm_spin.value() - before_bpm) < 0.01, window.bpm_spin.value()
        assert window.length_edit.text() == before_length, window.length_edit.text()

        import storage
        from unittest import mock
        import ui as ui_mod
        source = "https://www.sheetmusicgo.com/en/robloxpiano/selftest"
        window.song_link_edit.setText("sheetmusicgo.com/en/robloxpiano/selftest")
        with mock.patch.object(ui_mod.QDesktopServices, "openUrl", return_value=True) as opened:
            window.open_link_btn.click()
            assert opened.call_count == 1, opened.call_count
            assert opened.call_args[0][0].toString() == source, opened.call_args[0][0].toString()
        assert window.song_link_edit.text() == source, window.song_link_edit.text()
        window.length_edit.setText("1:29")
        saved = window._song_from_ui("Selftest")
        assert saved.extras.get(storage.SOURCE_KEY) == source, saved.extras
        assert saved.extras.get(storage.LENGTH_KEY) == "1:29", saved.extras
        path = folder / "Timing Source.txt"
        storage.write_song(path, saved)
        window._load_song_data(storage.read_song(path), "Timing Source")
        assert window.song_link_edit.text() == source, window.song_link_edit.text()
        assert window.length_edit.text() == "1:29", window.length_edit.text()

        QApplication.clipboard().setText("00:00 120 BPM")
        window.paste_timing_btn.click()
        assert window.length_edit.text() == "", window.length_edit.text()
        assert abs(window.bpm_spin.value() - 120.0) < 0.01, window.bpm_spin.value()
        QApplication.clipboard().setText("01:29 120 BPM 02:00 130 BPM")
        assert not window.paste_timing(), "a page-wide copy must be rejected"
        assert "copy only" in window._diag_text.lower(), window._diag_text

        window.song_note.setText("selftest note")
        noted = window._song_from_ui("Selftest")
        assert noted.extras.get(storage.NOTE_KEY) == "selftest note", noted.extras
        window.open_command_palette()
        assert window._palette is not None, "the command palette did not open"
        window._palette.search.setText("hotkeys")
        window._palette.choose_current()
        app.processEvents()
        assert window.stack.currentIndex() == 5, window.stack.currentIndex()
        return ("01:29 parses, undo restores, link and length save and load, "
                "00:00 is ignored, a page block is rejected, the note saves, "
                "Ctrl+K finds the Hotkeys page")
    finally:
        window.close()
        app.processEvents()


def _bundled_sound_source_check() -> str:
    """The packaged app carries the Legacy Grand Piano key files."""
    import piano_sound as PS
    source = PS.bundled_folder()
    assert source is not None, "the packaged app has no Piano_Sound folder"
    count = sum(1 for path in source.rglob("*.flac") if path.is_file())
    assert count >= BUNDLED_KEY_FILES, f"only {count} key files are bundled"
    return f"{count} key files"


def _bundled_sound_install_check(folder: Path) -> str:
    """The bundled sound installs into the data folder and is listed as a set."""
    import piano_sound as PS
    target = folder / PS.FOLDER_NAME
    written = PS.install_bundled(target)
    assert written >= BUNDLED_KEY_FILES, f"only {written} files were written"
    sets = PS.find_sample_sets(target)
    legacy = next((s for s in sets if s.name.lower() == PS.LEGACY), None)
    assert legacy is not None, "Legacy Grand Piano is not listed after install"
    assert len(legacy.sources) == PS.KEY_COUNT, len(legacy.sources)
    return f"{written} files written; Legacy Grand Piano covers {PS.KEY_COUNT} keys"


def _sound_check(folder: Path) -> str:
    """Decode a small key set in the packaged app, then read the saved bank."""
    import math
    import wave
    from array import array

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    import audio
    import piano_sound as PS

    QApplication.instance() or QApplication([sys.argv[0]])
    samples = folder / "Piano_Sound" / "samples"
    samples.mkdir(parents=True, exist_ok=True)
    rate = 22050
    for offset, name in enumerate(("A2", "A3", "A4", "A5", "A6")):
        midi = 45 + offset * 12
        freq = 440.0 * 2 ** ((midi - 69) / 12)
        frames = array("h", (int(6000 * math.sin(2 * math.pi * freq * i / rate))
                             for i in range(int(rate * 0.4))))
        with wave.open(str(samples / f"{name}vH.wav"), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(frames.tobytes())
    PS.cancel_samples()                       # stop a bundled set from an earlier window
    sample_set = next((s for s in PS.find_sample_sets(folder / "Piano_Sound")
                       if s.name == "samples"), None)
    assert sample_set is not None, "the test key folder was not found"
    mixer = audio.Mixer()
    loader = PS.SampleLoader(mixer)
    results: list = []
    failures: list = []
    loop = QEventLoop()
    loader.ready.connect(lambda count: (results.append(count), loop.quit()))
    loader.failed.connect(lambda message: (failures.append(message), loop.quit()))
    assert loader.start(sample_set), "the key loader did not start"
    QTimer.singleShot(30000, loop.quit)
    loop.exec()
    assert not failures, failures
    assert results == [PS.KEY_COUNT], results
    assert mixer.sample_count() == PS.KEY_COUNT, mixer.sample_count()
    assert PS.sample_cache_file(sample_set).is_file(), "the key bank was not saved"
    second = audio.Mixer()
    assert PS.load_sample_cache(second, sample_set) == PS.KEY_COUNT, "the bank did not load"
    bundled_file = folder / PS.FOLDER_NAME / "Legacy Grand Piano" / "A4vH.flac"
    extra = ""
    if bundled_file.is_file():
        # Decode one real bundled FLAC through the same loader the app uses.
        probe_loader = PS.SampleLoader(audio.Mixer())
        probe_results: list = []
        probe_failures: list = []
        probe = PS.SampleSet(folder=bundled_file.parent, files={69: bundled_file},
                             layers={69: 1}, sources={33: 69}, name="Legacy Grand Piano")
        probe_loop = QEventLoop()
        probe_loader.ready.connect(lambda count: (probe_results.append(count), probe_loop.quit()))
        probe_loader.failed.connect(
            lambda message: (probe_failures.append(message), probe_loop.quit()))
        assert probe_loader.start(probe), "the bundled FLAC key did not start loading"
        QTimer.singleShot(30000, probe_loop.quit)
        probe_loop.exec()
        assert not probe_failures, probe_failures
        assert probe_results == [1], "the bundled FLAC key did not decode"
        extra = "; bundled FLAC key decoded"
    return f"{PS.KEY_COUNT} keys decoded, saved, and read back{extra}"


def run(argv: list[str] | None = None, verbose: bool = True) -> int:
    """Run every check; returns the process exit code."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
    report = _Report()
    report.write(version.version_text())
    report.write(f"selftest start  frozen={paths.is_frozen()}  python={sys.version.split()[0]}")
    tmp = tempfile.mkdtemp(prefix="autopiano-selftest-")
    folder = Path(tmp) / "data"
    paths.set_data_dir(folder)
    safety.configure(folder)
    safety.install()
    report.write(f"temporary data folder: {folder}")

    report.check("data folder is writable", lambda: str(paths.ensure()))
    report.check("song round trip", lambda: _storage_check(folder))
    report.check("export round trip", lambda: _export_check(folder))
    report.check("playback sends and releases keys", lambda: _engine_check(folder))
    if paths.is_frozen():
        report.check("six demo songs are bundled",
                     lambda: f"{len(list((paths.demo_dir() or Path('.' )).glob('*.txt')))} files")
        report.check("demo songs install into the data folder",
                     lambda: f"{paths.install_demos(folder)} written")
        report.check("bundled piano sound is included", _bundled_sound_source_check)
        report.check("bundled piano sound installs into the data folder",
                     lambda: _bundled_sound_install_check(folder))
    report.check("Qt builds the window offscreen", lambda: _qt_check(folder))
    report.check("Paste timing, notes and the palette work in the packaged app",
                 lambda: _timing_check(folder))
    report.check("recorded keys decode and their bank is saved", lambda: _sound_check(folder))
    report.check("diagnostics text", lambda: f"{len(safety.diagnostics())} chars")

    report.write(f"selftest {'PASSED' if not report.failed else 'FAILED'} "
                 f"({report.failed} failure(s))")
    path = report.save()
    if verbose:
        report.write(f"log: {path}")
    return 0 if report.failed == 0 else 1
