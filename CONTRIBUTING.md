# Contributing

Thanks for helping. The app is Windows-only at runtime but almost all of it is ordinary Qt and pure
Python, so the test suite runs headless anywhere.

## Set up

```bat
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
set QT_QPA_PLATFORM=offscreen
python -m unittest discover -v
```

Python 3.12 and 3.13 are both supported (CI runs both). The tests never send a key: they use
`engine.RecordingInput`, and the Qt tests run with `QT_QPA_PLATFORM=offscreen`.

## Rules the code base keeps

* **Songs are read-only until saved.** A legacy file (`delay / category / None / ---MUSIC--- / sheet`)
  loads exactly as V1 did and is never rewritten unless the user saves. `tests/songs` proves the
  byte-identical round trip.
* **One owner per concern.** `paths.py` decides where files live, `safety.py` releases keys and writes
  the crash log, `song_export.py` writes exports. Do not add a second place that does the same thing.
* **No key may be left held.** Every new exit path must go through `safety.release_all`.
* **No writing at import.** A `QPixmap`/`QIcon` created while a module imports aborts in the windowed
  build; the import test in `test_v3.py` catches it.
* **No telemetry, no network at startup.** The only network action is the manual *Check for updates*
  button, which opens the Releases page.

## Tests first

Add a test for the behaviour you change. The fixtures are the six tiny songs in `tests/songs`
(4 legacy, 2 format 2, categories `Demo`/`Test`). Do not add real transcriptions to the repository.

```bat
python -m unittest test_v3 -v            # V3: paths, export, safety, hotkeys, profiles
python -m unittest test_autopiano -v     # parser, tempo math, scheduler
```

Set `AUTOPIANO_SONG_DIR` to your own song folder to include the optional real-library tests.

## Pull requests

* One topic per PR; keep the commit message about why, not only what.
* Say what you ran (the exact test command) and what you could not test (a real game, a clean PC).
* New user-visible strings should read like the rest: plain sentences, no jargon, say what happened
  and what to do next.

## Releasing

See [docs/RELEASE.md](docs/RELEASE.md). Tags are `vX.Y.Z`; the workflow builds and smoke-tests the
.exe and attaches it to a **draft** release, which a maintainer reviews and publishes.
