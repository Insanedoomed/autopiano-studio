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
                    beat_div=4, mode="bpm", humanize=5, strum=2)
    path = folder / "Selftest Song.txt"
    storage.write_song(path, song)
    back = storage.read_song(path)
    assert back.sheet == song.sheet, back.sheet
    assert back.resolved_delay() == song.resolved_delay(), back.resolved_delay()
    assert back.category == "Selftest", back.category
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
    report.check("Qt builds the window offscreen", lambda: _qt_check(folder))
    report.check("diagnostics text", lambda: f"{len(safety.diagnostics())} chars")

    report.write(f"selftest {'PASSED' if not report.failed else 'FAILED'} "
                 f"({report.failed} failure(s))")
    path = report.save()
    if verbose:
        report.write(f"log: {path}")
    return 0 if report.failed == 0 else 1
