"""Song files: legacy reader, new-format writer, atomic saves, backups, recovery.

File layout (CRLF text, one ``.txt`` per song in the app folder)::

    205                    <- line 1: delay in ms (always present, legacy readers use it)
    format: 2              <- new files only: "key: value" header lines
    category: General
    bpm: 292.68
    beat_div: 4
    mode: ms
    speed: 1.0
    transpose: 0           <- octaves, -3..3
    humanize: 15
    strum: 10
    spaces: 1              <- only when a site sheet's spaces separate notes
    source: https://...    <- optional: the SheetMusicGo song link
    length: 1:29           <- optional: the site's Match length
    note: intro is quiet  <- optional: your own note about the song
    ---MUSIC---
    <sheet>

A file is **legacy** when line 1 is a bare integer and line 2 is not a known
``key: value`` pair. Legacy files (``delay / category / None / ---MUSIC--- /
sheet``) are read exactly like the AHK did and are never rewritten unless the
user presses Save or Update.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import marks as mark_mod
import paths
from engine import bpm_to_ms, ms_to_bpm, musical_division, round_half_up

MARKER = "---MUSIC---"
SOURCE_KEY = "source"
LENGTH_KEY = "length"
NOTE_KEY = "note"
MAX_NOTE = 200
RECOVERY_NAME = "autorecovery_state.tmp"
BACKUP_DIR = "Backup_Archive"
FORMAT_VERSION = "2"

#: Not songs even though they are ``*.txt`` in the app folder.
EXCLUDED_NAMES = frozenset({"requirements.txt", "requirements-dev.txt", "readme.txt",
                            "license.txt", "changelog.txt"})

KNOWN_KEYS = ("format", "category", "bpm", "beat_div", "mode", "speed", "transpose",
              "humanize", "strum", "spaces")
_KV_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$")
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def app_dir() -> Path:
    """Folder that holds the songs: the data folder owned by :mod:`paths`.

    Frozen builds use ``%LOCALAPPDATA%\\AutoPianoStudio`` (or the .exe folder with
    ``portable.txt``); a source checkout keeps using the folder that holds ``main.py``.
    """
    return paths.data_dir()


@dataclass(slots=True)
class SongData:
    """A song as stored on disk. ``None`` means "not present in the file"."""

    sheet: str = ""
    delay_ms: int | None = None
    category: str = "General"
    bpm: float | None = None
    beat_div: int | None = None
    mode: str | None = None          # "ms" or "bpm"
    speed: float | None = None
    transpose: int | None = None     # octaves
    humanize: int | None = None
    strum: int | None = None
    space_is_separator: bool | None = None   # "spaces: 1": a site sheet copied with spaces
    legacy: bool = False
    name: str = ""
    extras: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def resolved_delay(self) -> int | None:
        """Delay to use after loading: BPM is the source of truth when mode is ``bpm``."""
        if self.mode == "bpm" and self.bpm and self.beat_div:
            return bpm_to_ms(self.bpm, self.beat_div)
        return self.delay_ms

    @property
    def exact_tempo(self) -> bool:
        """True when the saved BPM is the truth and steps are exact (BPM timing mode).

        Legacy and ``ms`` files are played with the AHK's ``key hold + delay`` model,
        which is how their delay was tuned.
        """
        return self.mode == "bpm"

    def display_tempo(self) -> tuple[float, int]:
        """The ``(BPM, division)`` pair to show and load this song at.

        In ``ms`` mode the step length is the truth, so the BPM is derived and a division
        that reads a step rate is repaired (Rush E's 95 ms step: 632 BPM at 1/4 notes reads
        as 158 at 1/16). In ``bpm`` mode the pair is the truth, but a pair that reads an
        impossible tempo (519 BPM at 1/4) is relabelled at the musical division; the step
        delay is kept, so the song plays exactly the same. Tempo changes move to the same
        division through :meth:`display_marks`, which keeps every mark's delay.
        """
        own = self.beat_div if self.beat_div in (4, 8, 16) else None
        div = own or 4
        if self.mode == "bpm" and self.bpm and self.bpm > 0 and own is not None:
            delay = bpm_to_ms(self.bpm, div)
            new = musical_division(delay, div)
            return (self.bpm, div) if new == div or not self._marks_fit(
                new) else (ms_to_bpm(delay, new), new)
        if self.delay_ms is None:
            return self.bpm or 0.0, div
        bpm = ms_to_bpm(self.delay_ms, div)
        new = musical_division(self.delay_ms, div, keep_if_musical=own is not None)
        if new == div or not self._marks_fit(new):
            return bpm, div
        return ms_to_bpm(self.delay_ms, new), new

    def _marks_fit(self, new_div: int) -> bool:
        """True when every tempo change can move to ``new_div`` without leaving the BPM range."""
        marks = mark_mod.from_extras(self.extras)
        if not marks or new_div == (self.beat_div or 4):
            return True
        factor = (self.beat_div or 4) / new_div
        return all(m.kind != mark_mod.TEMPO
                   or mark_mod.MIN_BPM <= m.bpm * factor <= mark_mod.MAX_BPM
                   for m in marks)

    def display_division(self) -> int:
        """Division to read this song's tempo at (see :meth:`display_tempo`)."""
        return self.display_tempo()[1]

    def display_marks(self) -> list[mark_mod.Mark]:
        """Marks at the displayed division, each tempo rescaled to keep its step delay."""
        own = self.beat_div if self.beat_div in (4, 8, 16) else 4
        return mark_mod.rescale(mark_mod.from_extras(self.extras), own,
                                self.display_division())

    def start_bpm(self) -> float:
        """The BPM the first step plays at: a tempo change at offset 0 beats the base pair."""
        bpm, _div = self.display_tempo()
        for m in self.display_marks():
            if m.kind == mark_mod.TEMPO and m.offset == 0:
                return m.bpm
        return bpm

    def tempo_note(self) -> str:
        """A short note when this file's tempo had to be re-read for display ("" if not)."""
        bpm, div = self.display_tempo()
        if not bpm or div == (self.beat_div or 4):
            return ""
        return f"tempo read as {bpm:.0f} BPM at 1/{div} notes"


# --------------------------------------------------------------------------
# Decoding / parsing
# --------------------------------------------------------------------------


def decode_bytes(data: bytes) -> str:
    """Decode a song file: BOM-aware, UTF-8 first, Windows-1252 fallback (AHK's ANSI)."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _to_float(text: str) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def _to_int(text: str) -> int | None:
    value = _to_float(text)
    return None if value is None else round_half_up(value)


def _kv(line: str) -> tuple[str, str] | None:
    m = _KV_RE.match(line)
    return (m.group(1).lower(), m.group(2)) if m else None


def parse_song_text(text: str) -> SongData:
    """Parse the text of a song file (legacy or new format)."""
    song = SongData()
    lines = [ln.strip("\r") for ln in text.lstrip("\ufeff").split("\n")]

    first = re.match(r"\s*(\d+(?:\.\d+)?)", lines[0]) if lines else None
    if first and float(first.group(1)) > 0:
        song.delay_ms = max(1, round_half_up(float(first.group(1))))
    else:
        song.warnings.append("Line 1 is not a valid delay; keeping the current delay.")

    marker = next((i for i in range(1, len(lines)) if lines[i].strip() == MARKER), None)
    if marker is None:
        song.warnings.append(f"No {MARKER} line found; the sheet is empty.")
        header = lines[1:3]
    else:
        header = lines[1:marker]
        body = [ln for ln in lines[marker + 1:] if ln.strip() != MARKER]
        song.sheet = "\n".join(body).strip("\n")

    pair = _kv(header[0]) if header else None
    if pair is not None and pair[0] in KNOWN_KEYS:
        _apply_header(song, header)
    else:
        song.legacy = True
        song.category = header[0].strip() if header else ""
    return song


def _apply_header(song: SongData, header: list[str]) -> None:
    """Read the ``key: value`` header of a new-format file (bad values are ignored)."""
    for line in header:
        pair = _kv(line)
        if pair is None:
            continue
        key, value = pair
        if key == "category":
            song.category = value
        elif key == "bpm":
            v = _to_float(value)
            song.bpm = v if v and v > 0 else None
        elif key == "beat_div":
            v = _to_int(value)
            song.beat_div = v if v in (4, 8, 16) else None
        elif key == "mode":
            song.mode = value.lower() if value.lower() in ("ms", "bpm") else None
        elif key == "speed":
            v = _to_float(value)
            song.speed = min(3.0, max(0.5, v)) if v is not None else None
        elif key == "transpose":
            v = _to_int(value)
            song.transpose = max(-3, min(3, v)) if v is not None else None
        elif key == "humanize":
            v = _to_int(value)
            song.humanize = max(0, v) if v is not None else None
        elif key == "strum":
            v = _to_int(value)
            song.strum = max(0, v) if v is not None else None
        elif key == "spaces":
            song.space_is_separator = value.strip().lower() in ("1", "true", "yes", "on")
        elif key not in KNOWN_KEYS:
            song.extras[key] = value
    resolved = song.resolved_delay()
    if song.mode == "bpm" and resolved and song.delay_ms and resolved != song.delay_ms:
        song.warnings.append(f"Line 1 ({song.delay_ms} ms) differs from bpm/beat_div "
                             f"({resolved} ms); using bpm/beat_div.")


def read_song(path: Path) -> SongData:
    """Load a song file (read-only; never rewrites the file)."""
    song = parse_song_text(decode_bytes(Path(path).read_bytes()))
    song.name = Path(path).stem
    return song


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------


def _fmt(value: float, decimals: int = 2) -> str:
    text = f"{value:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_song(song: SongData) -> str:
    """Render a song in the new format (``\\n`` newlines; callers convert to CRLF)."""
    div = song.beat_div if song.beat_div in (4, 8, 16) else 4
    mode = song.mode if song.mode in ("ms", "bpm") else "ms"
    if mode == "bpm" and song.bpm and song.bpm > 0:
        bpm = song.bpm
        delay = bpm_to_ms(bpm, div)                 # BPM + division are the source of truth
    else:
        mode = "ms"
        delay = max(1, int(song.delay_ms or 120))
        bpm = ms_to_bpm(delay, div)                 # informational only
    lines = [str(delay),
             f"format: {FORMAT_VERSION}",
             f"category: {song.category.strip() or 'General'}",
             f"bpm: {_fmt(bpm)}",
             f"beat_div: {div}",
             f"mode: {mode}"]
    if song.speed is not None:
        lines.append(f"speed: {song.speed:.1f}")
    if song.transpose is not None:
        lines.append(f"transpose: {int(song.transpose)}")
    if song.humanize is not None:
        lines.append(f"humanize: {int(song.humanize)}")
    if song.strum is not None:
        lines.append(f"strum: {int(song.strum)}")
    if song.space_is_separator:
        lines.append("spaces: 1")                  # spaces separate notes, not rests
    lines.extend(f"{k}: {v}" for k, v in song.extras.items())
    lines.append(MARKER)
    return "\n".join(lines) + "\n" + song.sheet


def to_crlf(text: str) -> str:
    """Normalise any newline style to CRLF (what the AHK wrote)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` as UTF-8 via a temp file in the same folder + ``os.replace``."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(5):                    # Windows: AV/indexers may hold the target
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_song(path: Path, song: SongData) -> None:
    """Save ``song`` atomically in the new format (CRLF)."""
    atomic_write_text(path, to_crlf(format_song(song)))


# --------------------------------------------------------------------------
# Library
# --------------------------------------------------------------------------


def sanitize_filename(name: str) -> str:
    """Make ``name`` safe as a Windows file stem; ``''`` if nothing usable remains."""
    stem = _INVALID_CHARS.sub("_", name).strip().rstrip(". ")
    if stem.upper() in _RESERVED:
        stem = f"_{stem}"
    return stem


def song_path(folder: Path, stem: str) -> Path:
    """Path of the song called ``stem`` (the ``.txt`` is added here)."""
    return Path(folder) / f"{stem}.txt"


def list_songs(folder: Path) -> list[str]:
    """Song names (file stems) of every ``*.txt`` in ``folder``, sorted like the AHK tree."""
    names = [p.stem for p in Path(folder).glob("*.txt")
             if p.is_file() and p.name.lower() not in EXCLUDED_NAMES and not p.name.startswith(".")]
    return sorted(names, key=str.casefold)


def delete_song(path: Path) -> None:
    """Delete a song file."""
    Path(path).unlink()


def backup_library(folder: Path) -> int:
    """Copy every song into ``Backup_Archive/`` (overwriting); returns the count."""
    folder = Path(folder)
    dest = folder / BACKUP_DIR
    dest.mkdir(exist_ok=True)
    count = 0
    for stem in list_songs(folder):
        shutil.copy2(song_path(folder, stem), dest / f"{stem}.txt")
        count += 1
    return count


# --------------------------------------------------------------------------
# Auto-recovery
# --------------------------------------------------------------------------


def write_recovery(folder: Path, sheet: str) -> None:
    """Autosave the current sheet (atomic)."""
    atomic_write_text(Path(folder) / RECOVERY_NAME, sheet)


def read_recovery(folder: Path) -> str | None:
    """Return the autosaved sheet, or ``None`` if there is none."""
    path = Path(folder) / RECOVERY_NAME
    try:
        return decode_bytes(path.read_bytes())
    except OSError:
        return None


def clear_recovery(folder: Path) -> None:
    """Remove the autosave file (clean exit)."""
    try:
        (Path(folder) / RECOVERY_NAME).unlink()
    except OSError:
        pass
