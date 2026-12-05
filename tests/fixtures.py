"""Shared test fixtures: exactly six tiny original songs, committed with the repo.

The public checkout must be green with no user songs, so every test reads these
instead of the app/data folder. They are also the songs the .exe ships as demos
(``tests/songs`` is bundled as ``demos``).

Four are legacy (V1) files and two are format 2, with categories outside the
shipped ``Rock`` / ``Pop`` ones so category tests can add their own.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

SONGS_DIR = Path(__file__).resolve().parent / "songs"

#: The committed fixture songs, exactly six (a test asserts this).
COUNT = 6
CATEGORIES = ("Demo", "Test")
LEGACY_NAMES = ("Demo Twinkle", "Demo Ode", "Demo Arpeggio", "Demo Scale")
FORMAT2_NAMES = ("Demo Waltz", "Demo Chord Study")

#: Opt-in real library (never read automatically: it is personal data).
REAL_LIBRARY_ENV = "AUTOPIANO_SONG_DIR"


def song_files() -> list[Path]:
    """The six fixture files, in name order (the same order ``storage.list_songs`` uses)."""
    return sorted((p for p in SONGS_DIR.glob("*.txt") if p.name.lower() not in
                   {"requirements.txt", "requirements-dev.txt"}),
                  key=lambda p: p.stem.casefold())


def names() -> list[str]:
    """File stems of the fixtures, in ``storage.list_songs`` order."""
    return [p.stem for p in song_files()]


def real_library() -> Path | None:
    """The folder in ``AUTOPIANO_SONG_DIR`` when it is set and exists."""
    raw = os.environ.get(REAL_LIBRARY_ENV, "").strip()
    if not raw:
        return None
    folder = Path(raw).expanduser()
    return folder if folder.is_dir() else None


def has_real_library() -> bool:
    """True when the opt-in real library is available."""
    return real_library() is not None


def real_library_only(obj):
    """Skip a class/test unless ``AUTOPIANO_SONG_DIR`` points at a real library."""
    return unittest.skipUnless(has_real_library(),
                               f"set {REAL_LIBRARY_ENV} to your own song folder for this test")(obj)


def real_song_files() -> list[Path]:
    """The fixture songs, or the real library's when ``AUTOPIANO_SONG_DIR`` is set."""
    folder = real_library()
    if folder is None:
        return song_files()
    return sorted((p for p in folder.glob("*.txt")
                   if p.is_file() and p.name.lower() not in
                   {"requirements.txt", "requirements-dev.txt", "readme.txt",
                    "license.txt", "changelog.txt"}),
                  key=lambda p: p.stem.casefold())
