"""Library model (pure Python, no Qt): the song index, favorites and recents,
near-duplicate variant detection, setlists, and the filter / sort / group helpers
the Library page uses.

Song files are only ever *read* here. Favorites, recents and setlists live in
their own files (``autopiano_library.json`` and ``Setlists/``), so legacy songs
are never touched.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping

import feel
import marks as mark_mod
import storage
from engine import PlaySettings, estimate_duration_s, format_clock, parse_sheet, sheet_stats

STATE_FILE = "autopiano_library.json"
SETLIST_DIR = "Setlists"
RECENT_MAX = 25
MIN_CONTENT_SHINGLES = 24            # shorter songs are too small to compare by their notes
DEFAULT_DELAY_MS = 120
FILTERS = ("all", "favorites", "recent", "variants")
FILTER_LABELS = {"all": "All", "favorites": "Favorites", "recent": "Recent", "variants": "Variants"}


# --------------------------------------------------------------------------
# Index
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SongInfo:
    """What the Library shows about one song (read from the file, never written)."""

    name: str
    filename: str
    category: str
    delay_ms: int
    bpm: float
    beat_div: int
    notes: int
    chords: int
    duration_s: float
    legacy: bool
    mtime: float
    size: int


def shingle_set(sheet: str, size: int = 4, space_is_separator: bool = False) -> frozenset[int]:
    """Fingerprint of the notes of a sheet (rests ignored), for near-duplicate detection."""
    events = parse_sheet(sheet, space_is_separator=space_is_separator).events
    seq = ["".join(sorted(ev.keys)) for ev in events if ev.keys]
    if len(seq) < size:
        return frozenset({hash(tuple(seq))}) if seq else frozenset()
    return frozenset(hash(tuple(seq[i:i + size])) for i in range(len(seq) - size + 1))


def read_info(path: Path) -> tuple[SongInfo, frozenset[int]]:
    """Read one song file into a :class:`SongInfo` plus its shingle set."""
    song = storage.read_song(path)
    delay = max(1, int(song.resolved_delay() or song.delay_ms or DEFAULT_DELAY_MS))
    beat_div = song.display_division()          # a wrong division reads a step rate, not a tempo
    bpm = song.start_bpm()                      # a tempo change at the start is the real start
    spaces = bool(song.space_is_separator)
    parsed = parse_sheet(song.sheet, space_is_separator=spaces)
    stats = sheet_stats(parsed.events)
    st = PlaySettings(delay_ms=delay, tempo_exact=song.exact_tempo, humanize_on=False,
                      strum_on=False, fatigue_on=False, space_is_separator=spaces,
                      swing=feel.swing_percent(song.extras.get("swing", 0)) / 100.0,
                      tempo_changes=mark_mod.tempo_changes_for(song.display_marks(),
                                                              beat_div)).normalized()
    stat = path.stat()
    info = SongInfo(path.stem, path.name, (song.category or "General").strip() or "General", delay,
                    float(bpm), beat_div, stats.notes, stats.chords, estimate_duration_s(parsed, st),
                    song.legacy, stat.st_mtime, stat.st_size)
    return info, shingle_set(song.sheet, space_is_separator=spaces)


class LibraryIndex:
    """All songs in the folder; ``refresh()`` only re-reads files that changed."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self._infos: dict[str, SongInfo] = {}
        self._sig: dict[str, tuple[int, int]] = {}
        self._shingles: dict[str, frozenset[int]] = {}
        self._variants: dict[str, tuple[str, ...]] | None = None
        self.problems: list[str] = []

    def refresh(self) -> list[str]:
        """Rescan the folder; returns the names that were added, changed or removed."""
        names = storage.list_songs(self.folder)
        changed: list[str] = []
        self.problems = []
        for name in names:
            path = storage.song_path(self.folder, name)
            try:
                st = path.stat()
                sig = (st.st_mtime_ns, st.st_size)
                if self._sig.get(name) == sig:
                    continue
                info, shingles = read_info(path)
            except (OSError, ValueError) as exc:
                self.problems.append(f"{name}: {exc}")
                continue
            self._infos[name], self._shingles[name], self._sig[name] = info, shingles, sig
            changed.append(name)
        for gone in set(self._infos) - set(names):
            for table in (self._infos, self._shingles, self._sig):
                table.pop(gone, None)
            changed.append(gone)
        if changed:
            self._variants = None
        return changed

    def names(self) -> list[str]:
        return sorted(self._infos, key=str.casefold)

    def all(self) -> list[SongInfo]:
        return [self._infos[n] for n in self.names()]

    def get(self, name: str) -> SongInfo | None:
        return self._infos.get(name)

    def variants(self) -> dict[str, tuple[str, ...]]:
        """``name -> the other names it is a variant of`` (only songs that have any)."""
        if self._variants is None:
            self._variants = {}
            for group in variant_groups(self._infos, self._shingles):
                for name in group:
                    self._variants[name] = tuple(g for g in group if g != name)
        return self._variants


# --------------------------------------------------------------------------
# Near-duplicate variants ("Faded" vs "Faded-InsaneDoomed")
# --------------------------------------------------------------------------


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name.casefold()).strip()


def is_name_variant(a: str, b: str) -> bool:
    """True when one name is the other plus a ``-suffix``, ``_suffix``, ``(n)`` or `` copy``."""
    x, y = _norm(a), _norm(b)
    if not x or not y or x == y:
        return x == y and a != b
    short, long = (x, y) if len(x) <= len(y) else (y, x)
    if not long.startswith(short):
        return False
    rest = long[len(short):]
    return rest[0] in "-_(" or rest.lstrip().startswith(("-", "(", "copy"))


def jaccard(a: frozenset[int], b: frozenset[int]) -> float:
    """Overlap of two shingle sets (0..1)."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def variant_groups(names: Iterable[str], shingles: Mapping[str, frozenset[int]],
                   threshold: float = 0.55, min_anchors: int = 3) -> list[list[str]]:
    """Groups (size >= 2) of songs that look like variants of each other.

    Two songs are variants when their names say so (:func:`is_name_variant`) or
    their notes overlap by at least ``threshold`` (Jaccard of 4-note shingles).
    """
    names = list(names)
    parent = {n: n for n in names}

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    ordered = sorted(names, key=_norm)                  # prefix relatives are neighbours
    for i, a in enumerate(ordered):
        na, j = _norm(a), i + 1
        while j < len(ordered) and _norm(ordered[j]).startswith(na):
            if is_name_variant(a, ordered[j]):
                union(a, ordered[j])
            j += 1

    anchors: dict[int, list[str]] = {}
    for n in names:                                     # sampled shingles find candidate pairs fast
        for h in shingles.get(n, ()):
            if h % 5 == 0:
                anchors.setdefault(h, []).append(n)
    shared: dict[tuple[str, str], int] = {}
    for owners in anchors.values():
        if 1 < len(owners) <= 40:
            for i, a in enumerate(owners):
                for b in owners[i + 1:]:
                    key = (a, b) if a < b else (b, a)
                    shared[key] = shared.get(key, 0) + 1
    for (a, b), count in shared.items():
        if count >= min_anchors and find(a) != find(b):
            if min(len(shingles[a]), len(shingles[b])) >= MIN_CONTENT_SHINGLES \
                    and jaccard(shingles[a], shingles[b]) >= threshold:
                union(a, b)

    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    return [sorted(g, key=lambda s: (len(s), s.casefold())) for g in groups.values() if len(g) > 1]


# --------------------------------------------------------------------------
# Favorites and recents
# --------------------------------------------------------------------------


class LibraryState:
    """Favorites and recently played songs, kept in ``autopiano_library.json``."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.favorites: list[str] = []
        self.recents: list[tuple[str, float]] = []      # newest first

    @classmethod
    def load(cls, folder: Path) -> "LibraryState":
        """Load the state file; a missing or corrupt file gives an empty state."""
        state = cls(Path(folder) / STATE_FILE)
        try:
            data = json.loads(state.path.read_text(encoding="utf-8-sig"))
            favs = data.get("favorites", [])
            state.favorites = [f for f in favs if isinstance(f, str)] if isinstance(favs, list) else []
            for item in data.get("recents", []) if isinstance(data.get("recents"), list) else []:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    try:
                        state.recents.append((item["name"], float(item.get("t", 0))))
                    except (TypeError, ValueError):
                        state.recents.append((item["name"], 0.0))
            state.recents = state.recents[:RECENT_MAX]
        except (OSError, ValueError, AttributeError):
            pass
        return state

    def save(self) -> None:
        """Write the state atomically (best effort: a failure never stops the app).

        Nothing is written for an empty state, so merely starting the app leaves no file behind.
        """
        if not self.favorites and not self.recents and not self.path.exists():
            return
        payload = {"format": "autopiano-library", "version": 1, "favorites": self.favorites,
                   "recents": [{"name": n, "t": round(t, 1)} for n, t in self.recents]}
        try:
            fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def is_favorite(self, name: str) -> bool:
        return name.casefold() in {f.casefold() for f in self.favorites}

    def set_favorite(self, name: str, on: bool) -> None:
        self.favorites = [f for f in self.favorites if f.casefold() != name.casefold()]
        if on:
            self.favorites.append(name)

    def toggle_favorite(self, name: str) -> bool:
        on = not self.is_favorite(name)
        self.set_favorite(name, on)
        return on

    def touch_recent(self, name: str, now: float | None = None) -> None:
        self.recents = [(n, t) for n, t in self.recents if n.casefold() != name.casefold()]
        self.recents.insert(0, (name, time.time() if now is None else now))
        del self.recents[RECENT_MAX:]

    def last_played(self, name: str) -> float | None:
        for n, t in self.recents:
            if n.casefold() == name.casefold():
                return t
        return None

    def rename(self, old: str, new: str) -> None:
        self.favorites = [new if f.casefold() == old.casefold() else f for f in self.favorites]
        self.recents = [(new if n.casefold() == old.casefold() else n, t) for n, t in self.recents]

    def remove(self, name: str) -> None:
        self.favorites = [f for f in self.favorites if f.casefold() != name.casefold()]
        self.recents = [(n, t) for n, t in self.recents if n.casefold() != name.casefold()]


# --------------------------------------------------------------------------
# Setlists
# --------------------------------------------------------------------------


def _setlist_path(folder: Path, name: str) -> Path:
    return Path(folder) / SETLIST_DIR / f"{storage.sanitize_filename(name) or 'setlist'}.json"


def list_setlists(folder: Path) -> list[str]:
    """Names of the saved setlists."""
    directory = Path(folder) / SETLIST_DIR
    if not directory.is_dir():
        return []
    return sorted((p.stem for p in directory.glob("*.json") if p.is_file()), key=str.casefold)


def save_setlist(folder: Path, name: str, songs: Iterable[str]) -> Path:
    """Save ``songs`` (names, order kept) as a named setlist."""
    path = _setlist_path(folder, name)
    path.parent.mkdir(exist_ok=True)
    payload = {"format": "autopiano-setlist", "version": 1, "name": name, "songs": list(songs)}
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    return path


def load_setlist(folder: Path, name: str) -> list[str]:
    """Song names of a setlist (``ValueError`` if the file is unusable)."""
    path = _setlist_path(folder, name)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ValueError(f"Could not read the setlist: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"The setlist file is not valid JSON ({exc.msg}).") from exc
    songs = data.get("songs") if isinstance(data, dict) else None
    if not isinstance(songs, list):
        raise ValueError("The setlist file has no 'songs' list.")
    return [s for s in songs if isinstance(s, str) and s.strip()]


def delete_setlist(folder: Path, name: str) -> bool:
    try:
        _setlist_path(folder, name).unlink()
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# Filter, sort, group, format
# --------------------------------------------------------------------------

#: Column keys of the song table, in display order.
COLUMNS = ("fav", "name", "category", "delay", "bpm", "notes", "time", "variants", "played")


def filter_infos(infos: Iterable[SongInfo], query: str, mode: str, state: LibraryState,
                 variants: Mapping[str, tuple[str, ...]]) -> list[SongInfo]:
    """Songs matching every word of ``query`` (in name or category) and the ``mode`` filter."""
    words = query.casefold().split()
    out: list[SongInfo] = []
    for info in infos:
        hay = f"{info.name} {info.category}".casefold()
        if any(w not in hay for w in words):
            continue
        if mode == "favorites" and not state.is_favorite(info.name):
            continue
        if mode == "recent" and state.last_played(info.name) is None:
            continue
        if mode == "variants" and info.name not in variants:
            continue
        out.append(info)
    return out


def sort_value(info: SongInfo, column: str, state: LibraryState,
               variants: Mapping[str, tuple[str, ...]]) -> object:
    """Comparable sort key of ``info`` for a table column."""
    if column == "fav":
        return 0 if state.is_favorite(info.name) else 1
    if column == "category":
        return (info.category.casefold(), info.name.casefold())
    if column == "delay":
        return info.delay_ms
    if column == "bpm":
        return info.bpm
    if column == "notes":
        return info.notes
    if column == "time":
        return info.duration_s
    if column == "variants":
        return len(variants.get(info.name, ()))
    if column == "played":
        return state.last_played(info.name) or 0.0
    return info.name.casefold()


def sort_infos(infos: Iterable[SongInfo], column: str, descending: bool, state: LibraryState,
               variants: Mapping[str, tuple[str, ...]]) -> list[SongInfo]:
    """Sort by a column (name as tie-break so the order is stable)."""
    ordered = sorted(infos, key=lambda i: i.name.casefold())
    ordered.sort(key=lambda i: sort_value(i, column, state, variants), reverse=descending)
    return ordered


def group_by_category(infos: Iterable[SongInfo]) -> list[tuple[str, list[SongInfo]]]:
    """``[(category, songs)]`` with categories alphabetical; song order is kept."""
    groups: dict[str, list[SongInfo]] = {}
    for info in infos:
        groups.setdefault(info.category, []).append(info)
    return sorted(groups.items(), key=lambda kv: kv[0].casefold())


def fmt_duration(seconds: float) -> str:
    """``3:44`` style duration."""
    return format_clock(seconds)


def relative_time(ts: float | None, now: float | None = None) -> str:
    """Short 'played' text: ``today``, ``yesterday``, ``3 d ago``, or the date.

    A hand-edited library file can hold ``0``, a naive/wrong clock value or a
    pre-1970 timestamp, and ``datetime.fromtimestamp`` raises ``OSError``/``ValueError``
    for those on Windows; the Library must show a blank cell instead of crashing.
    """
    try:
        ts = float(ts)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if not ts or ts != ts or ts in (float("inf"), float("-inf")):
        return ""
    try:
        now = float(time.time() if now is None else now)
    except (TypeError, ValueError):
        now = time.time()
    delta = now - ts
    if delta != delta or delta in (float("inf"), float("-inf")):
        return ""
    if delta < 0:
        delta = 0.0                      # a clock that jumped back: "just now", never an error
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{int(delta // 3600)} h ago"
    if delta < 7 * 86400:
        return f"{int(delta // 86400)} d ago"
    try:
        return datetime.fromtimestamp(ts).strftime("%b %d")
    except (OSError, OverflowError, ValueError):
        return ""
