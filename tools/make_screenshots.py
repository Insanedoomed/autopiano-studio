"""Render quick offscreen previews of the Play and Library pages.

``py -3.13 tools/make_screenshots.py [outdir]`` writes ``screenshot.png`` (Play
page) and ``screenshot-library.png`` to ``outdir``, or to a temporary folder.
These are for layout checks only: offscreen text can miss the real font, so the
README screenshots in ``docs/`` are captured from a real window and this script
never writes there. Nothing is typed into any window: the engine uses
``RecordingInput`` and the data folder is a throw-away copy of the demos.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QSettings                      # noqa: E402
from PySide6.QtWidgets import QApplication                # noqa: E402

import engine as eng                                      # noqa: E402
import paths                                              # noqa: E402
import ui as U                                            # noqa: E402
from hud import HudOverlay                                # noqa: E402


def main() -> int:
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    tmp = Path(tempfile.mkdtemp(prefix="autopiano-shots-"))
    paths.set_data_dir(tmp)
    for song in (ROOT / "tests" / "songs").glob("*.txt"):
        shutil.copy2(song, tmp / song.name)
    settings = QSettings(str(tmp / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("appearance/animations", False)

    patch = mock.patch.object(U.MainWindow, "_screen_avail", lambda self: (2560, 1440))
    patch.start()
    win = U.MainWindow(eng.Engine(eng.RecordingInput(), eng.EngineSignals()), HudOverlay(),
                       tmp, settings, None)
    win.resize(1440, 900)
    win.show()
    app.processEvents()
    win._load_name("Demo Waltz")          # song names are file stems
    # A public-domain melody makes the editor look like real use (Ode to Joy, 1824).
    win.editor.replace_text(
        "[ee] [ff] [gg] [ff] [ee] [dd] [cc] [dd] [ee] [ee] [dd] [dd]\n"
        "[ee] [ff] [gg] [ff] [ee] [dd] [cc] [dd] [ee] [dd] [cc] [cc]\n"
        "[dd] [ee] [ff] [dd] [ee] [ff] [gg] [ff] [ee] [dd] [cc] [dd] [ee] [dd] [cc] [cc]\n"
        "[ee] [ff] [gg] [ff] [ee] [dd] [cc] [dd] [ee] [dd] [cc] [cc]")
    win.song_name.setText("Ode to Joy")
    win.current_song.setText("Ode to Joy")
    win._set_diag("Loaded Ode to Joy (new format)")
    win._recalc_stats()
    app.processEvents()

    if len(sys.argv) > 1:
        out = Path(sys.argv[1])
    else:
        out = Path(tempfile.mkdtemp(prefix="autopiano-shots-out-"))
    out.mkdir(parents=True, exist_ok=True)
    win.show_page(0)
    app.processEvents()
    win.grab().save(str(out / "screenshot.png"))
    win.show_page(1)
    app.processEvents()
    win.grab().save(str(out / "screenshot-library.png"))
    win.show_page(0)
    win.close()
    patch.stop()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"wrote {out / 'screenshot.png'} and {out / 'screenshot-library.png'}")
    print("offscreen preview only; the docs/ images come from a real window")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
