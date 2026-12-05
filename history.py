"""Song version history.

Before a song file is overwritten (Save New over an existing file, Update
Current) its *previous bytes* are copied into ``.history/<song name>/`` next to
the songs. The newest ``keep`` copies are retained. Legacy files are copied
byte for byte, so the original AHK file can always be recovered.

Nothing here ever touches a song file; the history folder is hidden (a leading
dot, plus the Windows *hidden* attribute where available).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import storage

HISTORY_DIR = ".history"
DEFAULT_KEEP = 10
MIN_KEEP, MAX_KEEP = 1, 100
_STAMP_FMT = "%Y%m%d-%H%M%S"
_STAMP_RE = re.compile(r"^(\d{8}-\d{6})(?:-(\d+))?\.txt$")


@dataclass(frozen=True, slots=True)
class Version:
    """One saved version of a song."""

    path: Path
    stamp: datetime
    size: int

    @property
    def label(self) -> str:
        return self.stamp.strftime("%Y-%m-%d %H:%M:%S")


def clamp_keep(value: object) -> int:
    """A usable 'versions to keep' number (junk becomes the default)."""
    try:
        return max(MIN_KEEP, min(MAX_KEEP, int(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_KEEP


def root(folder: Path) -> Path:
    """The ``.history`` folder of a library folder."""
    return Path(folder) / HISTORY_DIR


def song_dir(folder: Path, name: str) -> Path:
    """History folder of one song (``name`` is the song's file stem)."""
    return root(folder) / (storage.sanitize_filename(name) or "_")


def _hide(path: Path) -> None:
    """Set the Windows *hidden* attribute (no-op elsewhere; never raises)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)  # FILE_ATTRIBUTE_HIDDEN
    except Exception:
        pass


def list_versions(folder: Path, name: str) -> list[Version]:
    """Saved versions of ``name``, newest first."""
    directory = song_dir(folder, name)
    found: list[tuple[datetime, int, Version]] = []
    if directory.is_dir():
        for p in directory.iterdir():
            m = _STAMP_RE.match(p.name)
            if not m or not p.is_file():
                continue
            try:
                stamp = datetime.strptime(m.group(1), _STAMP_FMT)
                found.append((stamp, int(m.group(2) or 0), Version(p, stamp, p.stat().st_size)))
            except (ValueError, OSError):
                continue
    found.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [v for _s, _n, v in found]


def snapshot(folder: Path, song_file: Path, keep: int = DEFAULT_KEEP,
             now: datetime | None = None) -> Path | None:
    """Copy ``song_file`` into its history unless the newest copy is identical.

    Returns the new copy, or ``None`` when there was nothing to save (file
    missing or unchanged since the last snapshot). Old copies beyond ``keep``
    are deleted.
    """
    song_file = Path(song_file)
    if not song_file.is_file():
        return None
    data = song_file.read_bytes()
    name = song_file.stem
    existing = list_versions(folder, name)
    if existing:
        try:
            if existing[0].path.read_bytes() == data:
                return None
        except OSError:
            pass
    directory = song_dir(folder, name)
    first_time = not root(folder).exists()
    directory.mkdir(parents=True, exist_ok=True)
    if first_time:
        _hide(root(folder))
    stamp = (now or datetime.now()).strftime(_STAMP_FMT)
    target = directory / f"{stamp}.txt"
    n = 1
    while target.exists():
        n += 1
        target = directory / f"{stamp}-{n}.txt"
    target.write_bytes(data)
    prune(folder, name, keep)
    return target


def prune(folder: Path, name: str, keep: int) -> int:
    """Delete all but the newest ``keep`` versions; returns how many were removed."""
    removed = 0
    for version in list_versions(folder, name)[clamp_keep(keep):]:
        try:
            version.path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def read_version(version: Version) -> storage.SongData:
    """Parse a saved version exactly like a song file."""
    return storage.parse_song_text(storage.decode_bytes(version.path.read_bytes()))


def rename_history(folder: Path, old: str, new: str) -> None:
    """Move the history of a renamed song (merging is not attempted; best effort)."""
    src, dst = song_dir(folder, old), song_dir(folder, new)
    if src.is_dir() and not dst.exists():
        try:
            os.replace(src, dst)
        except OSError:
            pass


def delete_history(folder: Path, name: str) -> None:
    """Remove every saved version of ``name``."""
    shutil.rmtree(song_dir(folder, name), ignore_errors=True)
