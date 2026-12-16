"""Use the piano in a recording as the studio's piano tone.

The studio makes every key from sine partials.  A recording has its own balance
of partials, so this module listens to a file, finds its clearest piano notes and
gives the synth that balance.  The result keeps the studio's envelopes and tuning
but borrows the colour of the recording.

* :func:`folder` is the folder the user drops the file in (``Piano_Sound`` in the
  data folder); :func:`ensure_folder` installs the bundled sound fonts and writes
  a short READ ME.
* :class:`SoundReader` decodes a file with ``QAudioDecoder`` and analyses it on a
  worker thread, then emits :class:`Profile`.  It never blocks the window.
* :func:`apply_cached` runs at startup and applies a saved profile at once, so a
  matched tone is there on the next launch without reading the file again.

No file ever leaves the PC, and nothing here needs a new package.
"""

from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
from array import array
from dataclasses import dataclass, field
from pathlib import Path

import paths
from audio import resample_pcm

try:                                             # QtMultimedia ships with PySide6, but never rely on it
    from PySide6.QtCore import QObject, QTimer, QUrl, Signal
    from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat
    _HAVE_QT = True
except Exception:                                # pragma: no cover - depends on the installation
    _HAVE_QT = False
    QObject = object                             # type: ignore[assignment,misc]


class _NoSignal:
    """Tiny stand-in for a Qt signal when QtMultimedia is not available."""

    def __init__(self) -> None:
        self._slots: list = []

    def connect(self, slot) -> None:
        self._slots.append(slot)

    def disconnect(self) -> None:
        self._slots.clear()

    def emit(self, *args) -> None:
        for slot in list(self._slots):
            slot(*args)


_READY = Signal(object) if _HAVE_QT else _NoSignal()   # type: ignore[assignment]
_FAILED = Signal(str) if _HAVE_QT else _NoSignal()     # type: ignore[assignment]


class _SoundEvents(QObject if _HAVE_QT else object):     # type: ignore[misc]
    """One signal every sound picker listens to (the choice changed)."""

    if _HAVE_QT:
        changed = Signal(str)


_SOUND_EVENTS = _SoundEvents() if _HAVE_QT else None
_NO_EVENTS = _NoSignal()
_PROGRESS_KEYS = Signal(int, int) if _HAVE_QT else _NoSignal()   # type: ignore[assignment]
_READY_KEYS = Signal(int) if _HAVE_QT else _NoSignal()           # type: ignore[assignment]
_FAILED_KEYS = Signal(str) if _HAVE_QT else _NoSignal()          # type: ignore[assignment]

#: Folder inside the data folder.  The user drops one piano recording here.
FOLDER_NAME = "Piano_Sound"
README_NAME = "READ ME - put a piano sound here.txt"
CACHE_NAME = "piano_sound.json"
SUFFIXES = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus")
SF2_SUFFIX = ".sf2"
SFZ_SUFFIX = ".sfz"
CACHE_VERSION = 1
SOUND_SETTLE_MS = 1500                            # pause after a sound switch before Test or Play

RATE = 22050                                     # the synth's own sample rate
MAX_SECONDS = 60.0                               # enough tone; still quick, and past a long intro
PARTIALS = 20                                    # the synth renders at most 20 partials
SAMPLE_PEAK = 14000                              # same headroom as the synth's notes
SAMPLE_PEAK_SOFT = 9800                          # the soft (L) keys are quieter, like a light touch
MAX_SAMPLE_SECONDS = 6.0                         # one key sample is cut here
MAX_SOURCE_SECONDS = 10.0                        # never decode more than this per file
MIN_SAMPLE_NOTES = 4                             # fewer than this is one recording, not a set
KEY_LOWEST_MIDI = 36                             # C2, the synth's lowest key
KEY_COUNT = 61                                   # C2..C7
LOWEST_HZ = 65.4064                              # C2

_WINDOW = 4096                                   # pitch window (~186 ms)
_MEASURE = 2048                                  # harmonic window (~93 ms)
_OFFSET = 1024                                   # measure just after the attack
_BLOCK = 2048                                    # energy block for window choice
_CANDIDATES = 12
_NOTES = 6
_SCORE_PARTIALS = 8
_MIN_SCORE = 0.55
_MIN_RMS = 0.05                                  # of the loudest block
_LOWEST = 55.0
_HIGHEST = 1500.0

_README = """AUTO PIANO STUDIO - PIANO SOUND

The app includes the "Legacy Grand Piano" sound font. It copies it here on
start and restores any missing file. It never overwrites your files. Pick
a sound in the Piano sound list in Practice or on the Preview card. Retro
is the built-in piano.

You can add your own sound in one of three ways.

1. KEY SAMPLES (best): put a folder of recorded keys here. Name each file
   by its note, for example A4vH.flac, C#3.wav or B3vL.flac. The app gives
   every piano key the nearest recorded key, so it plays the real samples.
   H means loud, L means soft. A loud note uses H; a softer note uses L, so
   the piano has dynamics. Each folder here is its own soundfont. The
   Piano sound list shows every set and Retro (the built-in piano). The
   first start converts a set once and saves it in a .key-cache folder next
   to the keys, so later starts are quick.

2. SOUNDFONT (SF2) OR SFZ: put a .sf2 file here, for example
   "YDP Grand Piano.sf2", or an .sfz file with its samples, for example
   "Salamander.sfz". Keep the samples where the .sfz file points to them;
   if you rename or move the sample folder next to the .sfz file, the app
   still looks for the samples there. The app reads the piano zones and uses
   their samples for every key. Click Reload after you add the file: a new
   sound is picked and loaded for you. The first load converts the keys
   once; later starts read the saved bank.

3. ONE RECORDING: put a single piano file here. The app reads the piano
   tone in that file and gives that tone to its own piano. A solo piano
   gives the best match; a full song works, but the match is rougher.

Then open the app and click Reload on the Preview card or in Learning aids
(Practice > Learning aids > Piano sound). Use Folder on either card to open
this folder. Retro is the built-in sound; the app remembers your choice.

Files: MP3, WAV, OGG, FLAC, M4A, AAC, OPUS, a SoundFont (SF2) or an SFZ file.

Nothing is uploaded. Your files stay on this PC.
"""


# --------------------------------------------------------------------------
# The folder
# --------------------------------------------------------------------------


def folder() -> Path:
    """The folder the user drops a sound file in."""
    return paths.data_dir() / FOLDER_NAME


def bundled_folder() -> Path | None:
    """The sound folder inside the packaged app (``_MEIPASS/Piano_Sound``), or ``None``."""
    bundled = paths.bundle_dir()
    if bundled is None:
        return None
    source = Path(bundled) / FOLDER_NAME
    return source if source.is_dir() else None


def install_bundled(target: Path | None = None) -> int:
    """Copy the bundled sound fonts into ``target``, never overwriting user files.

    Returns how many files were written.  Hidden files (such as a ``.key-cache``)
    and the READ ME are left out: :func:`ensure_folder` writes the current READ ME.
    """
    source = bundled_folder()
    if source is None:
        return 0
    target = Path(target) if target is not None else folder()
    try:
        if source.resolve() == target.resolve():
            return 0
    except OSError:
        pass
    written = 0
    try:
        items = sorted(source.rglob("*"))
    except OSError:
        return 0
    for item in items:
        try:
            if not item.is_file():
                continue
            rel = item.relative_to(source)
        except (OSError, ValueError):
            continue
        if item.name == README_NAME or any(part.startswith(".") for part in rel.parts):
            continue
        dest = target / rel
        if dest.exists():
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)
            written += 1
        except OSError:
            continue
    return written


def ensure_folder() -> Path:
    """Create the folder, install bundled sound fonts and write the READ ME."""
    target = folder()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return target
    install_bundled(target)
    try:
        readme = target / README_NAME
        if not readme.exists():
            readme.write_text(_README, encoding="utf-8")
    except OSError:
        pass
    return target


def find_files() -> list[Path]:
    """Every supported sound file in the folder, newest first."""
    try:
        items = [p for p in folder().iterdir()
                 if p.is_file() and p.suffix.lower() in SUFFIXES]
    except OSError:
        return []
    return sorted(items, key=lambda p: _mtime(p), reverse=True)


def newest() -> Path | None:
    """The file the app uses, or ``None`` when the folder has no sound file."""
    files = find_files()
    return files[0] if files else None


def _sample_candidates(base: Path | None = None) -> list[Path]:
    """Audio files in the folder and one level below it (a sample set lives there)."""
    base = base if base is not None else folder()
    found: list[Path] = []
    try:
        found += [p for p in base.iterdir() if p.is_file()]
        found += [p for p in base.glob("*/*") if p.is_file()]
    except OSError:
        return []
    return [p for p in found if p.suffix.lower() in SUFFIXES]


def note_midi(stem: str) -> int | None:
    """MIDI number from a sample name such as ``A4vH``, ``C#3`` or ``Db2``."""
    match = re.match(r"^\s*([A-Ga-g])([#bB]?)(-?\d+)", stem)
    if not match:
        return None
    semitone = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[match.group(1).upper()]
    accidental = match.group(2)
    if accidental == "#":
        semitone += 1
    elif accidental in ("b", "B"):
        semitone -= 1
    return (int(match.group(3)) + 1) * 12 + semitone


def midi_hz(midi: int) -> float:
    """Frequency of a MIDI note (A4 = 69 = 440 Hz)."""
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


def key_hz(index: int) -> float:
    """Frequency of the synth's key ``index`` (0 = C2)."""
    return LOWEST_HZ * 2.0 ** (index / 12.0)


def _layer(path: Path) -> int:
    """1 for a loud (``vH``) sample, 0 for a soft (``vL``) one; loud by default."""
    name = path.stem.strip().lower()
    if name.endswith("vl") or name.endswith("_l") or name.endswith("low"):
        return 0
    return 1


STUDIO = "studio"                                # the built-in piano's name in the saved choice


@dataclass(frozen=True)
class SampleSet:
    """Recorded keys from one folder, and the file each app key will use."""

    folder: Path
    files: dict[int, Path]                    # MIDI -> loud (H) file
    layers: dict[int, int]                    # MIDI -> 1 loud / 0 soft
    sources: dict[int, int]                   # app key index -> loud (H) MIDI
    name: str = "My keys"                     # shown in the picker and saved as the choice
    soft_files: dict[int, Path] = field(default_factory=dict)   # MIDI -> soft (L) file
    soft_sources: dict[int, int] = field(default_factory=dict)  # app key -> soft (L) MIDI
    sf2: Path | None = None                   # a SoundFont 2 file instead of key files
    sf2_preset: int = 0                       # the preset used inside the SoundFont
    sf2_names: dict[int, str] = field(default_factory=dict)        # app key -> loud sample name
    sf2_soft_names: dict[int, str] = field(default_factory=dict)   # app key -> soft sample name
    sfz: Path | None = None                   # an SFZ instrument file instead of key files
    sfz_names: dict[int, str] = field(default_factory=dict)        # app key -> loud sample name
    sfz_soft_names: dict[int, str] = field(default_factory=dict)   # app key -> soft sample name

    @property
    def soundfont_path(self) -> Path | None:
        """The SoundFont or SFZ file, or ``None`` for a folder of key files."""
        if self.sf2 is not None:
            return self.sf2
        return self.sfz

    @property
    def soundfont(self) -> bool:
        """True for a SoundFont (.sf2) or SFZ file instead of key files."""
        return self.soundfont_path is not None

    @property
    def soundfont_kind(self) -> str:
        """The name shown to the user for this kind of sampled sound."""
        if self.sfz is not None:
            return "SFZ file"
        return "SoundFont" if self.sf2 is not None else ""

    def _sample_names(self, soft: bool = False) -> dict[int, str]:
        """The planned sample names for a SoundFont or SFZ set (empty for keys)."""
        if self.sf2 is not None:
            return self.sf2_soft_names if soft else self.sf2_names
        if self.sfz is not None:
            return self.sfz_soft_names if soft else self.sfz_names
        return {}

    @property
    def note_count(self) -> int:
        """Recorded notes in this set, whichever layers they have."""
        if self.soundfont:
            return len(set(self._sample_names()) | set(self._sample_names(True)))
        return len(set(self.files) | set(self.soft_files))

    def sample_label(self, index: int, soft: bool = False) -> str:
        """The file or SoundFont sample a key plays (shown by the Test button)."""
        if self.soundfont:
            names = self._sample_names(soft)
            fallback = self.soundfont_path
            return names.get(index, fallback.name if fallback is not None else "")
        table = self.soft_files if soft else self.files
        sources = self.soft_sources if soft else self.sources
        path = table.get(sources.get(index))
        return path.name if path is not None else ""


def _set_name(parent: Path, base: Path) -> str:
    """``samples`` for a subfolder, ``My keys`` for files right in ``Piano_Sound``."""
    if parent.resolve() == base.resolve():
        return "My keys"
    return parent.name or "My keys"


def _set_from_files(base: Path, parent: Path, paths: list[Path]) -> "SampleSet | None":
    loud: dict[int, Path] = {}
    soft: dict[int, Path] = {}
    for path in paths:
        midi = note_midi(path.stem)
        if midi is None or not 12 <= midi <= 120:
            continue
        (loud if _layer(path) else soft).setdefault(midi, path)
    notes = set(loud) | set(soft)
    if len(notes) < MIN_SAMPLE_NOTES:
        return None

    def nearest(table: dict[int, Path]) -> dict[int, int]:
        """Every app key gets the nearest note that has this layer."""
        if not table:
            return {}
        return {index: min(table, key=lambda m: (abs(m - (KEY_LOWEST_MIDI + index)), -m))
                for index in range(KEY_COUNT)}

    sources = nearest(loud)
    soft_sources = nearest(soft)
    if not sources:                            # a soft-only set still plays
        sources = dict(soft_sources)
    if not soft_sources:                       # a loud-only set uses H for soft notes
        soft_sources = dict(sources)
    return SampleSet(folder=parent,
                     files=loud,
                     layers={m: 1 if m in loud else 0 for m in notes},
                     sources=sources,
                     name=_set_name(parent, base),
                     soft_files=soft,
                     soft_sources=soft_sources)


def find_sample_sets(base: Path | None = None) -> list["SampleSet"]:
    """One set per folder (a soundfont each), best first; empty for a single recording."""
    base = Path(base) if base is not None else folder()
    sfz_samples = _sfz_sample_paths(base)
    groups: dict[Path, list[Path]] = {}
    for path in _sample_candidates(base):
        if _file_key(path) in sfz_samples:       # an SFZ pack's samples belong to it
            continue
        groups.setdefault(path.parent, []).append(path)
    sets = []
    for parent, paths in groups.items():
        found = _set_from_files(base, parent, paths)
        if found is not None:
            sets.append(found)
    sets.sort(key=lambda s: (-s.note_count, s.name.lower()))
    taken = {s.name.lower() for s in sets}
    sets.extend(_sf2_sets(base, taken))
    sets.extend(_sfz_sets(base, taken))
    sets.sort(key=lambda s: (-s.note_count, s.name.lower()))
    return sets


#: The user's main soundfont. It is used when no other choice was saved.
LEGACY = "legacy grand piano"


def _default_set(sets: list["SampleSet"]) -> "SampleSet | None":
    """The main keyboard: Legacy Grand Piano when present, else the fullest set."""
    for found in sets:
        if found.name.lower() == LEGACY:
            return found
    return sets[0] if sets else None


def find_sample_set(base: Path | None = None) -> "SampleSet | None":
    """The best recorded key set, or ``None`` when the folder has only a recording."""
    return _default_set(find_sample_sets(base))


MAIN_SET_FLAG = "sound/legacy-default-done"


def ensure_main_set(settings) -> str | None:
    """One-time: make Legacy Grand Piano the saved sound, even over an old Retro pick.

    Installs the bundled sound fonts first, so a fresh install finds the main set.
    After this first start the flag is set, so a later Retro choice in the picker
    is respected.
    """
    ensure_folder()
    try:
        done = bool(settings.value(MAIN_SET_FLAG, False, type=bool))
    except TypeError:
        done = str(settings.value(MAIN_SET_FLAG, "") or "").strip().lower() in (
            "1", "true", "yes", "on")
    if done:
        return None
    legacy = next((s for s in find_sample_sets() if s.name.lower() == LEGACY), None)
    if legacy is None:
        return None
    settings.setValue("sound/set", legacy.name)
    settings.setValue(MAIN_SET_FLAG, True)
    return legacy.name


def pick_sample_set(sets: list["SampleSet"], choice: str | None) -> "SampleSet | None":
    """The chosen set by name; ``None`` means the built-in piano.

    No choice means the main set (Legacy Grand Piano), so a fresh folder starts
    working at once.  A chosen folder that was renamed or deleted falls back to it.
    """
    if choice == STUDIO:
        return None
    if isinstance(choice, str) and choice.strip():
        wanted = choice.strip().lower()
        for found in sets:
            if found.name.lower() == wanted:
                return found
    return _default_set(sets)


def _layer_matches(match) -> dict[int, object]:
    """Every app key that ``match(midi)`` has an answer for."""
    found: dict[int, object] = {}
    for index in range(KEY_COUNT):
        item = match(KEY_LOWEST_MIDI + index)
        if item is not None:
            found[index] = item
    return found


def _fill_plan(loud: dict[int, object], soft: dict[int, object],
               error: type[Exception], message: str) -> dict[tuple[int, int], object]:
    """Every app key and layer (1 loud, 0 soft) -> its match or region.

    A key with no match uses the nearest matched key, shifted to the right
    pitch, the same rule the folder sets use.  ``error(message)`` is raised
    when no key is covered.
    """
    if not loud:
        loud = dict(soft)
    if not soft:
        soft = dict(loud)
    if not loud and not soft:
        raise error(message)
    plan: dict[tuple[int, int], object] = {}
    for layer, table in ((1, loud), (0, soft)):
        for index in range(KEY_COUNT):
            item = table.get(index)
            if item is None:
                nearest = min(table, key=lambda i: (abs(i - index), i))
                item = table[nearest]
            plan[(layer, index)] = item
    return plan


def _cached_info(cache: dict, limit: int, path: Path, read,
                 error: type[Exception], current=None):
    """Read one file into a small cache; a changed file gets a fresh read."""
    try:
        stat = path.stat()
    except OSError as exc:
        raise error("The file could not be found.") from exc
    key = (str(path.resolve()), int(stat.st_size), int(stat.st_mtime_ns))
    info = cache.get(key)
    if info is not None and (current is None or current(info)):
        return info
    info = read(path)
    if key not in cache and len(cache) >= limit:
        cache.pop(next(iter(cache)))
    cache[key] = info
    return info


# --------------------------------------------------------------------------
# SoundFont 2 (.sf2) files
# --------------------------------------------------------------------------

SF2_LOUD_VELOCITY = 112                            # picks the loudest sample layer
SF2_SOFT_VELOCITY = 40                             # picks the soft sample layer
_SF2_CACHE: dict[tuple[str, int, int], "Sf2File"] = {}
_SF2_CACHE_MAX = 8


class Sf2Error(Exception):
    """A file that is not a readable SoundFont 2 file."""


@dataclass(frozen=True)
class Sf2Sample:
    """One sample header in a SoundFont (``start`` and ``end`` count frames)."""

    name: str
    start: int
    end: int
    rate: int
    pitch: int
    correction: int

    @property
    def frames(self) -> int:
        return max(0, self.end - self.start)


@dataclass(frozen=True)
class Sf2Match:
    """The SoundFont zone chosen for one key: its sample and its own pitch."""

    sample: int
    sample_name: str
    root: float                                    # the sample's own pitch in MIDI notes


@dataclass(frozen=True)
class _Sf2Zone:
    """One zone: a preset zone points at an instrument, an instrument zone at a sample."""

    target: int = -1
    key_low: int = 0
    key_high: int = 127
    vel_low: int = 0
    vel_high: int = 127
    root: int | None = None
    coarse: int = 0
    fine: int = 0


_GEN_INSTRUMENT = 41
_GEN_KEY_RANGE = 43
_GEN_VEL_RANGE = 44
_GEN_COARSE_TUNE = 51
_GEN_FINE_TUNE = 52
_GEN_SAMPLE_ID = 53
_GEN_ROOT_KEY = 58


def _sf2_rows(chunk: bytes, size: int) -> list[bytes]:
    """Every complete fixed-size record (a trailing partial record is ignored)."""
    return [chunk[i * size:(i + 1) * size] for i in range(len(chunk) // size)]


def _sf2_bags(start: int, end: int, bag_chunk: bytes) -> range:
    """Bag indexes in ``[start, end)``, never including the terminal bag."""
    last = max(0, len(bag_chunk) // 4 - 1)
    return range(min(start, last), min(end, last))


def _sf2_range(gens: dict, op: int) -> tuple[int, int]:
    low, high = gens.get(op, (0, 127))
    return max(0, low), min(127, high)


def _sf2_zone_gens(gen_chunk: bytes, bag_chunk: bytes, index: int) -> dict:
    """One bag's generators: ranges as (low, high), tuning as signed, IDs unsigned."""
    if index < 0 or (index + 1) * 4 + 2 > len(bag_chunk):
        return {}
    g0 = struct.unpack_from("<H", bag_chunk, index * 4)[0]
    g1 = struct.unpack_from("<H", bag_chunk, (index + 1) * 4)[0]
    count = len(gen_chunk) // 4
    out: dict = {}
    for i in range(min(g0, count), min(g1, count)):
        op, amount = struct.unpack_from("<HH", gen_chunk, i * 4)
        if op in (_GEN_KEY_RANGE, _GEN_VEL_RANGE):
            out[op] = (amount & 0xFF, amount >> 8)
        elif op in (_GEN_INSTRUMENT, _GEN_SAMPLE_ID):
            out[op] = amount
        elif op in (_GEN_COARSE_TUNE, _GEN_FINE_TUNE, _GEN_ROOT_KEY):
            out[op] = amount - 65536 if amount >= 32768 else amount
    return out


def _sf2_zone(gens: dict, target_op: int, limit: int) -> _Sf2Zone | None:
    """One zone from its generators, or ``None`` when its target does not exist."""
    target = gens.get(target_op, -1)
    if not 0 <= target < limit:
        return None
    key_low, key_high = _sf2_range(gens, _GEN_KEY_RANGE)
    vel_low, vel_high = _sf2_range(gens, _GEN_VEL_RANGE)
    root = gens.get(_GEN_ROOT_KEY)
    return _Sf2Zone(target=target, key_low=key_low, key_high=key_high,
                    vel_low=vel_low, vel_high=vel_high,
                    root=root if isinstance(root, int) and root >= 0 else None,
                    coarse=int(gens.get(_GEN_COARSE_TUNE, 0)),
                    fine=int(gens.get(_GEN_FINE_TUNE, 0)))


def _sf2_bag_index(row: bytes, offset: int) -> int:
    return struct.unpack_from("<H", row, offset)[0]


def _sf2_instruments(rows: list[bytes], ibag: bytes, igen: bytes,
                     sample_count: int) -> list[tuple[_Sf2Zone, ...]]:
    """Parse the instrument headers: each instrument is a tuple of sample zones."""
    bags = [_sf2_bag_index(row, 20) for row in rows]
    instruments: list[tuple[_Sf2Zone, ...]] = []
    for i in range(max(0, len(bags) - 1)):
        zones: list[_Sf2Zone] = []
        for bag in _sf2_bags(bags[i], bags[i + 1], ibag):
            zone = _sf2_zone(_sf2_zone_gens(igen, ibag, bag), _GEN_SAMPLE_ID, sample_count)
            if zone is not None:
                zones.append(zone)
        instruments.append(tuple(zones))
    return instruments


def _sf2_presets(rows: list[bytes], pbag: bytes, pgen: bytes,
                 instrument_count: int) -> list[tuple[str, int, int, tuple[_Sf2Zone, ...]]]:
    """Parse the preset headers: name, program, bank and the instrument zones."""
    presets: list[tuple[str, int, int, tuple[_Sf2Zone, ...]]] = []
    for i in range(max(0, len(rows) - 1)):
        row = rows[i]
        name = row[:20].split(b"\0", 1)[0].decode("latin-1", "replace").strip()
        program, bank = struct.unpack_from("<HH", row, 20)
        start_bag = _sf2_bag_index(row, 24)
        end_bag = _sf2_bag_index(rows[i + 1], 24)
        zones: list[_Sf2Zone] = []
        for bag in _sf2_bags(start_bag, end_bag, pbag):
            zone = _sf2_zone(_sf2_zone_gens(pgen, pbag, bag), _GEN_INSTRUMENT, instrument_count)
            if zone is not None:
                zones.append(zone)
        presets.append((name or f"Preset {i + 1}", int(program), int(bank), tuple(zones)))
    return presets


class Sf2File:
    """Read the headers and chosen keys of one SoundFont 2 file.

    Only what a piano needs is read: preset and instrument zones, sample
    headers and the raw 16-bit sample data.  Filters, modulators and effects
    are not applied; the studio's own damper and limiter shape the note.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.presets: list[tuple[str, int, int, tuple[_Sf2Zone, ...]]] = []
        self.instruments: list[tuple[_Sf2Zone, ...]] = []
        self.samples: list[Sf2Sample] = []
        self._smpl_offset = 0
        self._plans: dict[int, dict[tuple[int, int], tuple[Sf2Match, float]]] = {}
        self._load()

    # -- reading the file --------------------------------------------------

    def _load(self) -> None:
        try:
            size = self.path.stat().st_size
            handle = open(self.path, "rb")
        except OSError as exc:
            raise Sf2Error("The file could not be opened.") from exc
        with handle:
            head = handle.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
                raise Sf2Error("This is not a SoundFont 2 file.")
            riff_size = struct.unpack_from("<I", head, 4)[0]
            end = min(size, 8 + riff_size)
            pos = 12
            pdta: dict[bytes, bytes] = {}
            smpl = (0, 0)
            while pos + 8 <= end:
                handle.seek(pos)
                chunk = handle.read(8)
                if len(chunk) < 8:
                    break
                cid, csize = struct.unpack("<4sI", chunk)
                data_pos = pos + 8
                data_end = data_pos + csize
                if data_end > size:
                    raise Sf2Error("The SoundFont file is incomplete.")
                if cid == b"LIST" and csize >= 4:
                    handle.seek(data_pos)
                    kind = handle.read(4)
                    inner = data_pos + 4
                    while inner + 8 <= data_end:
                        handle.seek(inner)
                        head2 = handle.read(8)
                        if len(head2) < 8:
                            break
                        sid, ssize = struct.unpack("<4sI", head2)
                        body = inner + 8
                        if body + ssize > data_end:
                            break
                        if kind == b"sdta" and sid == b"smpl":
                            smpl = (body, ssize)
                        elif kind == b"pdta" and sid in (b"phdr", b"pbag", b"pgen", b"inst",
                                                         b"ibag", b"igen", b"shdr"):
                            handle.seek(body)
                            pdta[sid] = handle.read(ssize)
                        inner = body + ssize + (ssize & 1)
                pos = data_end + (csize & 1)
        if not pdta:
            raise Sf2Error("This SoundFont has no instrument data.")
        needed = (b"phdr", b"pbag", b"pgen", b"inst", b"ibag", b"igen", b"shdr")
        if any(key not in pdta for key in needed) or smpl[1] < 2:
            raise Sf2Error("The SoundFont file is incomplete.")
        self._smpl_offset = smpl[0]
        self._parse(pdta, smpl[1])

    def _parse(self, pdta: dict[bytes, bytes], smpl_size: int) -> None:
        samples: list[Sf2Sample] = []
        for row in _sf2_rows(pdta[b"shdr"], 46)[:-1]:     # the last header ends the list
            name = row[:20].split(b"\0", 1)[0].decode("latin-1", "replace").strip()
            start, stop, _sl, _el, rate = struct.unpack_from("<IIIII", row, 20)
            pitch, correction = struct.unpack_from("<Bb", row, 40)
            if not 0 <= pitch < 128:
                pitch = 60
            start = max(0, min(int(start), smpl_size // 2))
            stop = max(start, min(int(stop), smpl_size // 2))
            samples.append(Sf2Sample(name or f"sample {len(samples) + 1}", start, stop,
                                     int(rate) or 44100, int(pitch), int(correction)))
        if not samples:
            raise Sf2Error("This SoundFont has no samples.")
        self.samples = samples
        self.instruments = _sf2_instruments(_sf2_rows(pdta[b"inst"], 22),
                                            pdta[b"ibag"], pdta[b"igen"], len(samples))
        if not self.instruments:
            raise Sf2Error("This SoundFont has no instruments.")
        self.presets = _sf2_presets(_sf2_rows(pdta[b"phdr"], 38),
                                    pdta[b"pbag"], pdta[b"pgen"], len(self.instruments))
        if not self.presets:
            raise Sf2Error("This SoundFont has no presets.")

    # -- choosing the piano and its keys -------------------------------------

    def pick_preset(self) -> int:
        """The piano preset: bank 0 program 0, else a named piano, else the first."""
        for index, (_name, program, bank, _zones) in enumerate(self.presets):
            if bank == 0 and program == 0:
                return index
        for index, (name, _program, _bank, _zones) in enumerate(self.presets):
            if "piano" in name.lower() or "grand" in name.lower():
                return index
        return 0

    def _match_zone(self, preset_index: int, key: int, velocity: int,
                    use_velocity: bool) -> Sf2Match | None:
        _name, _program, _bank, p_zones = self.presets[preset_index]
        best: Sf2Match | None = None
        best_span: int | None = None
        for pz in p_zones:
            if not pz.key_low <= key <= pz.key_high:
                continue
            if use_velocity and not pz.vel_low <= velocity <= pz.vel_high:
                continue
            for iz in self.instruments[pz.target]:
                if not iz.key_low <= key <= iz.key_high:
                    continue
                if use_velocity and not iz.vel_low <= velocity <= iz.vel_high:
                    continue
                span = iz.key_high - iz.key_low
                if best_span is not None and span >= best_span:
                    continue
                sample = self.samples[iz.target]
                root_key = iz.root if iz.root is not None else sample.pitch
                root = (root_key + pz.coarse + iz.coarse
                        + (sample.correction + pz.fine + iz.fine) / 100.0)
                best = Sf2Match(iz.target, sample.name, float(root))
                best_span = span
        return best

    def match(self, key: int, velocity: int, preset_index: int) -> Sf2Match | None:
        """The zone for one key and velocity; ignores velocity ranges when none match."""
        return (self._match_zone(preset_index, key, velocity, True)
                or self._match_zone(preset_index, key, velocity, False))

    def _layer(self, preset_index: int, velocity: int) -> dict[int, Sf2Match]:
        return _layer_matches(lambda key: self.match(key, velocity, preset_index))

    def plan(self, preset_index: int) -> dict[tuple[int, int], tuple[Sf2Match, float]]:
        """Every app key and layer (1 loud, 0 soft) -> (zone, its pitch at that key).

        A key the preset does not cover uses the nearest covered key's sample,
        shifted to the right pitch, the same rule the folder sets use.
        """
        cached = self._plans.get(preset_index)
        if cached is not None:
            return cached
        if not 0 <= preset_index < len(self.presets):
            preset_index = self.pick_preset()
        loud = self._layer(preset_index, SF2_LOUD_VELOCITY)
        soft = self._layer(preset_index, SF2_SOFT_VELOCITY)
        filled = _fill_plan(loud, soft, Sf2Error,
                            "The SoundFont has no piano notes in the C2-C7 range.")
        plan = {key: (match, match.root) for key, match in filled.items()}
        self._plans[preset_index] = plan
        return plan

    def read_pcm(self, sample_id: int) -> tuple[array, int]:
        """The raw mono 16-bit PCM of one sample and its sample rate."""
        if not 0 <= sample_id < len(self.samples):
            return array("h"), 44100
        sample = self.samples[sample_id]
        frames = sample.frames
        if frames <= 0:
            return array("h"), sample.rate
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self._smpl_offset + sample.start * 2)
                raw = handle.read(frames * 2)
        except OSError as exc:
            raise Sf2Error("The SoundFont file could not be read.") from exc
        pcm = array("h")
        pcm.frombytes(raw[:len(raw) // 2 * 2])
        if sys.byteorder != "little":
            pcm.byteswap()
        return pcm, sample.rate


def sf2_info(path: Path) -> Sf2File:
    """Read one SoundFont's headers once; a changed file gets a fresh read."""
    return _cached_info(_SF2_CACHE, _SF2_CACHE_MAX, Path(path), Sf2File, Sf2Error)


def _soundfont_candidates(suffix: str, base: Path | None = None,
                          depth: int = 1, hidden_files: bool = False) -> list[Path]:
    """SoundFont files with ``suffix`` in the folder and below, newest first."""
    base = Path(base) if base is not None else folder()
    found: list[Path] = []
    seen: set[str] = set()

    def scan(directory: Path, level: int) -> None:
        try:
            resolved = str(directory.resolve())
        except OSError:
            resolved = str(directory)
        if resolved in seen:
            return
        seen.add(resolved)
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for entry in entries:
            if hidden_files and entry.name.startswith("."):
                continue
            if entry.is_file() and entry.suffix.lower() == suffix:
                found.append(entry)
            elif (level < depth and entry.is_dir()
                  and not entry.name.startswith(".")):
                scan(entry, level + 1)

    scan(base, 0)
    return sorted(found, key=_mtime, reverse=True)


def _sf2_candidates(base: Path | None = None) -> list[Path]:
    """SoundFont 2 files in the folder and one level below it, newest first."""
    return _soundfont_candidates(SF2_SUFFIX, base)


def _unique_set_name(name: str, taken: set[str], suffix: str = "SF2") -> str:
    """A picker name that no other sound uses yet."""
    if name.lower() not in taken:
        return name
    candidate = f"{name} ({suffix})"
    number = 2
    while candidate.lower() in taken:
        candidate = f"{name} ({suffix} {number})"
        number += 1
    return candidate


def _sf2_sets(base: Path, taken: set[str]) -> list[SampleSet]:
    """One SampleSet per readable SoundFont in the folder."""
    sets: list[SampleSet] = []
    for path in _sf2_candidates(base):
        try:
            info = sf2_info(path)
            preset = info.pick_preset()
            plan = info.plan(preset)
        except Sf2Error:
            continue
        name = path.stem.strip() or info.presets[preset][0].strip() or "SoundFont"
        name = _unique_set_name(name, taken)
        taken.add(name.lower())
        loud_names = {index: plan[(1, index)][0].sample_name for index in range(KEY_COUNT)}
        soft_names = {index: plan[(0, index)][0].sample_name for index in range(KEY_COUNT)}
        sets.append(SampleSet(folder=path.parent, files={}, layers={}, sources={}, name=name,
                              soft_files={}, soft_sources={}, sf2=path, sf2_preset=preset,
                              sf2_names=loud_names, sf2_soft_names=soft_names))
    return sets


def invalid_sf2(base: Path | None = None) -> tuple[str, str] | None:
    """The newest ``.sf2`` file that is not a usable SoundFont: ``(name, reason)``."""
    for path in _sf2_candidates(base):
        try:
            info = sf2_info(path)
            info.plan(info.pick_preset())
        except Sf2Error as exc:
            return path.name, str(exc)
    return None


# --------------------------------------------------------------------------
# SFZ (.sfz) files
# --------------------------------------------------------------------------

_SFZ_CACHE: dict[tuple[str, int, int], "SfzFile"] = {}
_SFZ_CACHE_MAX = 8
_SFZ_MAX_INCLUDE_DEPTH = 8
SFZ_PLAN_VERSION = 4                              # bump when pitch planning or path rules change
_SFZ_OPCODE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)")
_SFZ_HEADER = re.compile(r"^\s*<([A-Za-z0-9_]+)>\s*")
_SFZ_INCLUDE = re.compile(
    r"^\s*#include\s+(?:\"([^\"]+)\"|'([^']+)'|<([^>]+)>)", re.IGNORECASE)
_SFZ_DEFINE = re.compile(
    r"^#define\s+\$?([A-Za-z_][A-Za-z0-9_]*)\s+(.*)$", re.IGNORECASE)
_SFZ_UNDEF = re.compile(r"^#undef\s+\$?([A-Za-z_][A-Za-z0-9_]*)\s*$", re.IGNORECASE)
_SFZ_MACRO = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class SfzError(Exception):
    """A file that is not a readable SFZ instrument."""


@dataclass(frozen=True)
class SfzRegion:
    """One SFZ region: a sample file, its key and velocity range, and its own pitch."""

    sample: Path
    sample_name: str
    key_low: int
    key_high: int
    vel_low: int
    vel_high: int
    root: float


def _sfz_pitch(value: str | None, default: int) -> int:
    """A MIDI note number (0-127) from a number (``60``) or a name (``C4``)."""
    if not value:
        return default
    text = value.strip()
    try:
        number = float(text)
        if not math.isfinite(number):
            return max(0, min(127, default))
        result = int(round(number))
    except (ValueError, OverflowError):
        midi = note_midi(text)
        result = default if midi is None else midi
    return max(0, min(127, result))


def _sfz_number(value: str | None, default: float = 0.0) -> float:
    if not value:
        return default
    try:
        number = float(value.strip())
    except (ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _expand_sfz_macros(line: str, macros: dict[str, str]) -> str:
    """Replace known SFZ ``$NAME`` / ``${NAME}`` macros, including nested ones."""
    if "$" not in line or not macros:
        return line

    def replace(match: re.Match) -> str:
        name = match.group(1) or match.group(2)
        return macros.get(name, match.group(0))

    for _ in range(8):
        expanded = _SFZ_MACRO.sub(replace, line)
        if expanded == line:
            break
        line = expanded
    return line


def _strip_line_comment(line: str) -> str:
    """Remove ``//`` and what follows, but keep ``//`` inside quoted values.

    A quote opens only at a token boundary, so an apostrophe inside an
    unquoted file name (``Bob's.wav``) does not hide a real comment.
    """
    quote = ""
    for index, char in enumerate(line):
        if quote:
            if char == quote:
                quote = ""
        elif (char in "\"'"
              and (index == 0 or line[index - 1] in " \t=")):
            quote = char
        elif char == "/" and line[index:index + 2] == "//":
            return line[:index]
    return line


def _read_text_file(path: Path) -> str:
    """Read an SFZ text file as UTF-8 or UTF-16, else Windows-1252."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _wav_root_midi(path: Path) -> int | None:
    """The MIDI root key in a WAV file's ``smpl`` chunk, or ``None``."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                return None
            for _ in range(64):                   # chunks are skipped, not read
                header = handle.read(8)
                if len(header) < 8:
                    return None
                cid, size = struct.unpack("<4sI", header)
                if cid == b"smpl":
                    data = handle.read(min(size, 36))
                    if len(data) >= 16:
                        root = struct.unpack_from("<I", data, 12)[0]
                        return int(root) if 0 <= root <= 127 else None
                    return None
                handle.seek(size + (size & 1), os.SEEK_CUR)
    except (OSError, struct.error):
        return None
    return None


def _sfz_region(ops: dict[str, str]) -> SfzRegion | None:
    """Build one region from its merged opcodes, or ``None`` when it has no sample."""
    raw = ops.get("sample", "").strip()
    if not raw or raw.startswith("*"):            # *sine, *noise and other built-in generators
        return None
    if ops.get("trigger", "attack").strip().lower() not in ("", "attack"):
        return None                               # release and other triggers are not key notes
    sample = Path(raw)
    key = ops.get("key")
    key_low = _sfz_pitch(ops.get("lokey", key), 0)
    key_high = _sfz_pitch(ops.get("hikey", key), 127)
    vel_low = _sfz_pitch(ops.get("lovel"), 0)
    vel_high = _sfz_pitch(ops.get("hivel"), 127)
    center_raw = ops.get("pitch_keycenter")
    if center_raw is not None and center_raw.strip().lower() == "sample":
        detected = _wav_root_midi(sample)
        center = detected if detected is not None else _sfz_pitch(key, 60)
    elif center_raw is None:
        center = _sfz_pitch(key, 60)              # key= also sets the pitch centre
    else:
        center = _sfz_pitch(center_raw, 60)
    # transpose and tune raise the played pitch, so lower the pitch stored in
    # the bank (the loader shifts from that pitch to the target key).
    root = (center
            - _sfz_number(ops.get("transpose"), 0.0)
            - _sfz_number(ops.get("tune"), 0.0) / 100.0)
    return SfzRegion(sample=sample, sample_name=sample.name, key_low=key_low,
                     key_high=key_high, vel_low=vel_low, vel_high=vel_high,
                     root=float(root))


def _sample_file_index(root: Path, max_depth: int = 4) -> dict[str, list[Path]]:
    """Audio files under the sound folder by lower-case file name.

    Used only when an SFZ points at a sample folder that was renamed or moved
    next to the SFZ file (a very common way to install a sample pack).
    """
    found: dict[str, list[Path]] = {}
    seen: set[str] = set()
    stack = [(root, 0)]
    while stack:
        directory, depth = stack.pop()
        try:
            key = str(directory.resolve())
        except OSError:
            key = str(directory)
        if key in seen:
            continue
        seen.add(key)
        try:
            entries = list(directory.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_file():
                    if entry.suffix.lower() in SUFFIXES:
                        found.setdefault(entry.name.casefold(), []).append(entry)
                elif (entry.is_dir() and depth < max_depth
                      and entry.name.casefold() != "__pycache__"):
                    stack.append((entry, depth + 1))
            except OSError:
                continue
    return found


class SfzFile:
    """Read the regions of one SFZ file (plain text) and plan its keys.

    Only what a piano needs is read: sample paths, key and velocity ranges,
    pitch_keycenter, transpose and tune.  Includes, groups and global opcodes
    are followed; filters, envelopes, loops and effects are not applied.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.regions: list[SfzRegion] = []
        self.dependencies: list[tuple[Path, int, int]] = []
        self.referenced_samples: set[Path] = set()
        self.sample_stamps: dict[Path, tuple[int, int]] = {}
        self.wildcard_includes: list[tuple[Path, tuple[Path, ...]]] = []
        self.fallback_standard_paths: set[Path] = set()
        self._plan: dict[tuple[int, int], SfzRegion] | None = None
        self._load()

    def is_current(self) -> bool:
        """True when every SFZ file, sample and wildcard include is unchanged."""
        for path, size, stamp in self.dependencies:
            try:
                stat = path.stat()
            except OSError:
                return False
            if int(stat.st_size) != size or int(stat.st_mtime_ns) != stamp:
                return False
        for path, (size, stamp) in self.sample_stamps.items():
            try:
                stat = path.stat()
            except OSError:
                return False
            if int(stat.st_size) != size or int(stat.st_mtime_ns) != stamp:
                return False
        # Check again if a proper sample folder appears next to a renamed one.
        if any(path.is_file() for path in self.fallback_standard_paths):
            return False
        for pattern, expected in self.wildcard_includes:
            matches = tuple(sorted(Path(found) for found in
                                   glob.glob(str(pattern), recursive=True)
                                   if Path(found).is_file()))
            if matches != expected:
                return False
        return True

    def _lines(self, path: Path, root_dir: Path, stack: set[str], depth: int,
               macros: dict[str, str] | None = None) -> list[tuple[str, Path]]:
        """Every useful line and its folder; include paths use the main folder first."""
        if macros is None:
            macros = {}
        if depth > _SFZ_MAX_INCLUDE_DEPTH:
            raise SfzError("The SFZ includes are nested too deeply.")
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key in stack:
            raise SfzError("The SFZ file includes itself.")
        try:
            text = _read_text_file(path)
            stat = path.stat()
        except OSError as exc:
            if depth:
                raise SfzError(f"The included SFZ file '{path.name}' could not be opened.") from exc
            raise SfzError("The file could not be opened.") from exc
        self.dependencies.append((path, int(stat.st_size), int(stat.st_mtime_ns)))
        stack.add(key)
        lines: list[tuple[str, Path]] = []
        try:
            for raw in text.splitlines():
                line = _strip_line_comment(raw).strip()
                if not line:
                    continue
                if line.startswith("#"):
                    define = _SFZ_DEFINE.match(line)
                    if define:
                        value = define.group(2).strip()
                        if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                            value = value[1:-1]
                        macros[define.group(1)] = value
                        continue
                    undef = _SFZ_UNDEF.match(line)
                    if undef:
                        macros.pop(undef.group(1), None)
                        continue
                    line = _expand_sfz_macros(line, macros)
                    include = _SFZ_INCLUDE.match(line)
                    if not include:
                        continue
                    pattern = next(group for group in include.groups() if group)
                    target = Path(pattern.replace("\\", "/"))
                    is_wildcard = any(char in pattern for char in "*?[")
                    matches: list[Path] = []
                    if target.is_absolute():
                        targets = [target]
                    else:
                        # Standard SFZ resolves includes from the main file's
                        # folder; some packs nest them from the including file.
                        targets = [root_dir / target]
                        if path.parent != root_dir:
                            targets.append(path.parent / target)
                        target = targets[0]
                    for candidate in targets:
                        found = (sorted(Path(match) for match in
                                        glob.glob(str(candidate), recursive=True)
                                        if Path(match).is_file())
                                 if is_wildcard else
                                 ([candidate] if candidate.is_file() else []))
                        if found:
                            target = candidate
                            matches = found
                            break
                    if is_wildcard:
                        # A wildcard that matches nothing can be an optional
                        # part of the pack; keep it so a later file is noticed.
                        self.wildcard_includes.append((target, tuple(matches)))
                    elif not matches:
                        raise SfzError(f"Included SFZ file '{pattern}' was not found.")
                    for match in matches:
                        lines.extend(self._lines(match, root_dir, stack, depth + 1,
                                                 macros))
                    continue
                lines.append((_expand_sfz_macros(line, macros), path.parent))
        finally:
            stack.discard(key)
        return lines

    def _load(self) -> None:
        root_dir = self.path.parent
        fallback_raw: dict[Path, str] = {}

        control_ops: dict[str, str] = {}
        global_ops: dict[str, str] = {}
        group_ops: dict[str, str] = {}
        region_ops: dict[str, str] = {}
        referenced: set[Path] = set()
        active = ""
        regions: list[SfzRegion] = []

        def finish() -> None:
            nonlocal region_ops
            if active == "region":
                region = _sfz_region(global_ops | group_ops | region_ops)
                if region is not None:
                    regions.append(region)
            region_ops = {}

        macros: dict[str, str] = {}
        for line, line_dir in self._lines(self.path, root_dir, set(), 0, macros):
            header = _SFZ_HEADER.match(line)
            if header:
                name = header.group(1).lower()
                finish()
                line = line[header.end():]
                if name in ("global", "master"):
                    active = "global"
                elif name == "group":
                    group_ops = {}
                    active = "group"
                elif name == "region":
                    active = "region"
                elif name == "control":
                    active = "control"
                else:
                    active = "other"
            for match in _SFZ_OPCODE.finditer(line):
                op = match.group(1).lower()
                value = match.group(2)
                if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                    value = value[1:-1]
                if op == "sample" and value and not value.startswith("*"):
                    clean = value.replace("\\", "/")
                    sample = Path(clean)
                    if not sample.is_absolute():
                        default = (control_ops.get("default_path")
                                   or global_ops.get("default_path") or "")
                        default = default.strip().replace("\\", "/")
                        root_base = (root_dir / default) if default else root_dir
                        candidates = [root_base / sample]
                        if line_dir != root_dir:
                            # Fall back to the folder of the included SFZ file.
                            candidates.append(line_dir / sample)
                            if default:
                                candidates.append((line_dir / default) / sample)
                        sample = next((path for path in candidates if path.is_file()), None)
                        if sample is None:
                            sample = Path(os.path.normpath(str(candidates[0])))
                            fallback_raw[sample] = clean
                    value = os.path.normpath(str(sample))
                    referenced.add(Path(value))
                if active == "control":
                    control_ops[op] = value
                elif active == "global":
                    global_ops[op] = value
                elif active == "group":
                    group_ops[op] = value
                elif active == "region":
                    region_ops[op] = value
        finish()
        if not regions:
            raise SfzError("This SFZ file has no sample regions.")
        if fallback_raw:
            self._use_alternate_samples(root_dir, regions, fallback_raw, referenced)
        self.referenced_samples = referenced
        playable = [region for region in regions
                    if region.key_high >= KEY_LOWEST_MIDI
                    and region.key_low <= KEY_LOWEST_MIDI + KEY_COUNT - 1]
        if not playable:
            raise SfzError("This SFZ file has no piano notes in the C2-C7 range.")
        # A missing sample that a key would use is an error the user must see.
        # A missing region completely covered by a working one can be skipped.
        self.regions = playable
        loud = self._layer(SF2_LOUD_VELOCITY)
        soft = self._layer(SF2_SOFT_VELOCITY)
        try:
            planned = _fill_plan(loud, soft, SfzError,
                                 "This SFZ file has no piano notes in the C2-C7 range.")
        except SfzError:
            planned = {}
        missing = next((region.sample_name for region in planned.values()
                        if not region.sample.is_file()), "")
        if missing:
            raise SfzError(f"Sample file '{missing}' was not found.")
        usable = [region for region in playable if region.sample.is_file()]
        sample_stamps: dict[Path, tuple[int, int]] = {}
        for region in usable:
            if region.sample in sample_stamps:
                continue
            try:
                stat = region.sample.stat()
            except OSError:
                raise SfzError(f"Sample file '{region.sample_name}' was not found.") from None
            sample_stamps[region.sample] = (int(stat.st_size), int(stat.st_mtime_ns))
        self.sample_stamps = sample_stamps
        self.regions = usable

    def _use_alternate_samples(self, root_dir: Path, regions: list[SfzRegion],
                               fallback_raw: dict[Path, str],
                               referenced: set[Path]) -> None:
        """Use one renamed sample folder when the SFZ's paths are missing.

        A folder is only used when it holds most of the missing sample names,
        so an unrelated piano folder is never borrowed by mistake.
        """
        missing = [region for region in regions
                   if region.sample in fallback_raw and not region.sample.is_file()]
        if not missing:
            return
        index = _sample_file_index(root_dir)
        names = {region.sample.name.casefold() for region in missing}
        counts: dict[Path, set[str]] = {}
        for name in names:
            for found in index.get(name, ()):
                counts.setdefault(found.parent, set()).add(name)
        if not counts:
            return

        stem = "".join(ch for ch in self.path.stem.casefold() if ch.isalnum())

        def score(item: tuple[Path, set[str]]) -> tuple[int, int, int, str]:
            directory, found_names = item
            folder = "".join(ch for ch in directory.name.casefold() if ch.isalnum())
            similar = int(bool(folder and stem and (folder in stem or stem in folder)))
            return (len(found_names), similar, -len(directory.parts),
                    str(directory).casefold())

        alt, found_names = max(counts.items(), key=score)
        needed = max(2, (len(names) + 1) // 2)
        if len(found_names) < needed:
            return
        replaced: set[Path] = set()
        for i, region in enumerate(regions):
            raw = fallback_raw.get(region.sample)
            if raw is None or region.sample.is_file():
                continue
            raw_path = Path(raw.replace("\\", "/"))
            tries = [alt / raw_path, alt / region.sample.name]
            if len(raw_path.parts) > 1:
                tries.append(alt / Path(*raw_path.parts[1:]))
            try:
                relative = region.sample.relative_to(root_dir)
            except ValueError:
                pass
            else:
                tries.insert(1, alt / relative)
            found = next((path for path in tries if path.is_file()), None)
            if found is None:
                continue
            regions[i] = SfzRegion(sample=found, sample_name=found.name,
                                   key_low=region.key_low, key_high=region.key_high,
                                   vel_low=region.vel_low, vel_high=region.vel_high,
                                   root=region.root)
            replaced.add(region.sample)
            referenced.add(found)
        if replaced:
            referenced.difference_update(replaced)
            self.fallback_standard_paths = replaced

    def _match(self, key: int, velocity: int, use_velocity: bool) -> SfzRegion | None:
        best: SfzRegion | None = None
        best_span: int | None = None
        for region in self.regions:
            if not region.key_low <= key <= region.key_high:
                continue
            if use_velocity and not region.vel_low <= velocity <= region.vel_high:
                continue
            span = region.key_high - region.key_low
            if best_span is not None and span >= best_span:
                continue
            best = region
            best_span = span
        return best

    def _layer(self, velocity: int) -> dict[int, SfzRegion]:
        return _layer_matches(lambda key: self._match(key, velocity, True)
                              or self._match(key, velocity, False))

    def plan(self) -> dict[tuple[int, int], SfzRegion]:
        """Every app key and layer (1 loud, 0 soft) -> the region it plays.

        A key no region covers uses the nearest covered key's sample, shifted
        to the right pitch, the same rule the folder sets use.
        """
        if self._plan is not None:
            return self._plan
        loud = self._layer(SF2_LOUD_VELOCITY)
        soft = self._layer(SF2_SOFT_VELOCITY)
        self._plan = _fill_plan(loud, soft, SfzError,
                                "This SFZ file has no piano notes in the C2-C7 range.")
        return self._plan


def sfz_info(path: Path) -> SfzFile:
    """Read one SFZ file once; a changed file, include or sample gets a fresh read."""
    return _cached_info(_SFZ_CACHE, _SFZ_CACHE_MAX, Path(path), SfzFile, SfzError,
                        lambda info: info.is_current())


def _sfz_candidates(base: Path | None = None) -> list[Path]:
    """SFZ files in the folder and up to four levels below it, newest first."""
    return _soundfont_candidates(SFZ_SUFFIX, base, depth=4, hidden_files=True)


def _file_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _sfz_sample_paths(base: Path) -> set[str]:
    """Every sample file the SFZ files in ``base`` point to."""
    paths: set[str] = set()
    for sfz in _sfz_candidates(base):
        try:
            paths.update(_file_key(path) for path in sfz_info(sfz).referenced_samples)
        except SfzError:
            continue
    return paths


def _sfz_sets(base: Path, taken: set[str]) -> list[SampleSet]:
    """One SampleSet per readable SFZ file in the folder."""
    sets: list[SampleSet] = []
    for path in _sfz_candidates(base):
        try:
            info = sfz_info(path)
            plan = info.plan()
        except SfzError:
            continue
        name = path.stem.strip() or "SFZ"
        name = _unique_set_name(name, taken, "SFZ")
        taken.add(name.lower())
        loud_names = {index: plan[(1, index)].sample_name for index in range(KEY_COUNT)}
        soft_names = {index: plan[(0, index)].sample_name for index in range(KEY_COUNT)}
        sets.append(SampleSet(folder=path.parent, files={}, layers={}, sources={}, name=name,
                              soft_files={}, soft_sources={}, sfz=path,
                              sfz_names=loud_names, sfz_soft_names=soft_names))
    return sets


def invalid_sfz(base: Path | None = None) -> tuple[str, str] | None:
    """The newest ``.sfz`` file that is not a usable SFZ file: ``(name, reason)``."""
    for path in _sfz_candidates(base):
        try:
            info = sfz_info(path)
            info.plan()
        except SfzError as exc:
            return path.name, str(exc)
    return None


def invalid_soundfont(base: Path | None = None) -> tuple[str, str, str] | None:
    """The newest unusable SoundFont or SFZ file: ``(name, kind label, reason)``."""
    base = Path(base) if base is not None else folder()
    broken: list[tuple[float, int, str, str, str]] = []
    for path in _sf2_candidates(base):
        try:
            info = sf2_info(path)
            info.plan(info.pick_preset())
        except Sf2Error as exc:
            broken.append((_mtime(path), 0, path.name, "a SoundFont", str(exc)))
            break
    for path in _sfz_candidates(base):
        try:
            info = sfz_info(path)
            info.plan()
        except SfzError as exc:
            broken.append((_mtime(path), 1, path.name, "an SFZ file", str(exc)))
            break
    if not broken:
        return None
    _stamp, _kind, name, label, reason = max(broken, key=lambda item: (item[0], item[1]))
    return name, label, reason


CACHE_DIR_NAME = ".key-cache"
CACHE_MAGIC = b"APKC"
BANK_VERSION = 4                                 # the key bank file (not the tone profile)
CACHE_KEEP = 2                                   # one bank per soundfont, newest two
MIN_FULL_RATE = 44100                            # below this a bank has no treble to give


def cache_dir(sample_set: SampleSet) -> Path:
    """Where the converted keys live (inside the sound folder, easy to delete)."""
    return sample_set.folder / CACHE_DIR_NAME


def _file_stamp(path: Path) -> tuple[int, int]:
    """File size and modification time, or zeros when the file cannot be read."""
    try:
        stat = path.stat()
    except OSError:
        return 0, 0
    return int(stat.st_size), int(stat.st_mtime_ns)


def _path_label(path: Path, root: Path) -> str:
    """A stable label for a path inside ``root``, else a relative path."""
    try:
        return str(path.relative_to(root))
    except (ValueError, OSError):
        try:
            return os.path.relpath(str(path), str(root))
        except (ValueError, OSError):
            return path.name


def _sample_signature(sample_set: SampleSet) -> str:
    """A fingerprint of the chosen files, so an edit or a new name is not stale."""
    digest = hashlib.sha256()
    if sample_set.sf2 is not None:
        digest.update(f"v{BANK_VERSION}|sf2|{SAMPLE_PEAK}|{SAMPLE_PEAK_SOFT}|"
                      f"{KEY_LOWEST_MIDI}|{KEY_COUNT}|{sample_set.name}|"
                      f"{sample_set.sf2_preset}".encode("utf-8", "replace"))
        size, stamp = _file_stamp(sample_set.sf2)
        digest.update(f"|{sample_set.sf2.name}:{size}:{stamp}".encode("utf-8", "replace"))
        return digest.hexdigest()
    if sample_set.sfz is not None:
        digest.update(f"v{BANK_VERSION}|sfz|plan{SFZ_PLAN_VERSION}|"
                      f"{SAMPLE_PEAK}|{SAMPLE_PEAK_SOFT}|"
                      f"{KEY_LOWEST_MIDI}|{KEY_COUNT}|{sample_set.name}".encode("utf-8", "replace"))
        try:
            info = sfz_info(sample_set.sfz)
        except SfzError:
            info = None
        if info is None:
            size, stamp = _file_stamp(sample_set.sfz)
            digest.update(f"|file:{sample_set.sfz.name}:{size}:{stamp}".encode("utf-8", "replace"))
            return digest.hexdigest()
        root_dir = sample_set.sfz.parent
        for dep_path, dep_size, dep_stamp in info.dependencies:
            label = _path_label(dep_path, root_dir)
            digest.update(f"|sfz:{label}:{dep_size}:{dep_stamp}".encode("utf-8", "replace"))
        for path in sorted({region.sample for region in info.regions}, key=str):
            psize, pstamp = _file_stamp(path)
            label = _path_label(path, root_dir)
            digest.update(f"|sample:{label}:{psize}:{pstamp}".encode("utf-8", "replace"))
        return digest.hexdigest()
    digest.update(f"v{BANK_VERSION}|{SAMPLE_PEAK}|{SAMPLE_PEAK_SOFT}|"
                  f"{KEY_LOWEST_MIDI}|{KEY_COUNT}|"
                  f"{sample_set.name}".encode("utf-8", "replace"))
    for midi in sorted(set(sample_set.files) | set(sample_set.soft_files)):
        for layer, table in ((1, sample_set.files), (0, sample_set.soft_files)):
            path = table.get(midi)
            if path is None:
                continue
            size, stamp = _file_stamp(path)
            digest.update(f"|{layer}:{midi}:{path.name}:{size}:{stamp}"
                          .encode("utf-8", "replace"))
    for index in range(KEY_COUNT):
        digest.update(f"|{index}>{sample_set.sources.get(index, -1)}"
                      f":{sample_set.soft_sources.get(index, -1)}".encode())
    return digest.hexdigest()


def sample_cache_file(sample_set: SampleSet) -> Path:
    """The bank file for one set (the fingerprint is in its name)."""
    return cache_dir(sample_set) / f"{_sample_signature(sample_set)[:16]}.bin"


def _prune_cache(directory: Path) -> None:
    """Keep the newest few banks; an old soundfont cache is not needed forever."""
    try:
        banks = sorted((p for p in directory.glob("*.bin") if p.is_file()),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for path in banks[CACHE_KEEP:]:
        try:
            path.unlink()
        except OSError:
            pass


def save_sample_cache(mixer, sample_set: SampleSet) -> bool:
    """Save the 61 converted keys (loud and soft), so the next start is instant."""
    banks = getattr(mixer, "sample_banks", None)
    bank: dict[int, array] = {}
    soft: dict[int, array] = {}
    if callable(banks):
        try:
            bank, soft = banks()
        except Exception:
            return False
    else:                                         # an older mixer: loud keys only
        getter = getattr(mixer, "sample_bank", None)
        if not callable(getter):
            return False
        try:
            bank = getter()
        except Exception:
            return False
    if len(bank) != KEY_COUNT or any(not bank.get(index) for index in range(KEY_COUNT)):
        return False
    rate = int(getattr(mixer, "rate", RATE) or RATE)
    lengths = [len(bank[index]) for index in range(KEY_COUNT)]
    soft_lengths = [len(soft.get(index, ())) for index in range(KEY_COUNT)]
    meta = {"signature": _sample_signature(sample_set), "name": sample_set.name,
            "rate": rate, "lengths": lengths, "soft_lengths": soft_lengths}
    blob = json.dumps(meta, separators=(",", ":")).encode("utf-8")
    header = CACHE_MAGIC + struct.pack("<III", BANK_VERSION, rate, len(blob))
    payload = b"".join(bank[index].tobytes() for index in range(KEY_COUNT))
    payload += b"".join(soft[index].tobytes() for index in range(KEY_COUNT)
                        if soft_lengths[index])
    try:
        directory = cache_dir(sample_set)
        directory.mkdir(parents=True, exist_ok=True)
        path = sample_cache_file(sample_set)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(header + blob + payload)
        os.replace(temporary, path)
    except OSError:
        return False
    _prune_cache(directory)
    return True


def _save_quietly(mixer, sample_set: SampleSet) -> None:
    try:
        save_sample_cache(mixer, sample_set)
    except Exception:                             # a full disk must never stop the sound
        pass


def load_sample_cache(mixer, sample_set: SampleSet) -> int:
    """Put the saved keys into ``mixer`` at once; 0 when there is no usable cache."""
    setter = getattr(mixer, "set_sample", None)
    if not callable(setter):
        return 0
    try:
        raw = sample_cache_file(sample_set).read_bytes()
    except OSError:
        return 0
    try:
        if raw[:4] != CACHE_MAGIC or len(raw) < 16:
            raise ValueError("not a key bank")
        version, rate = struct.unpack("<II", raw[4:12])
        if version != BANK_VERSION:
            raise ValueError("old version")
        target = int(getattr(mixer, "rate", rate) or rate)
        if rate < MIN_FULL_RATE and target > rate:
            # A 22.05 kHz bank has nothing above 11 kHz.  Upsampling it into a
            # 48 kHz mixer would sound muffled again, so let the caller rebuild
            # the bank from the key files at the mixer's rate.
            return 0
        size = struct.unpack("<I", raw[12:16])[0]
        meta = json.loads(raw[16:16 + size].decode("utf-8"))
        if meta.get("signature") != _sample_signature(sample_set):
            raise ValueError("different files")
        lengths = meta.get("lengths")
        if not isinstance(lengths, list) or len(lengths) != KEY_COUNT:
            raise ValueError("wrong key count")
        soft_lengths = meta.get("soft_lengths") or [0] * KEY_COUNT
        if not isinstance(soft_lengths, list) or len(soft_lengths) != KEY_COUNT:
            raise ValueError("wrong soft key count")
        offset = 16 + size
        bank: dict[int, array] = {}
        for index, count in enumerate(lengths):
            count = int(count)
            if count <= 0:
                raise ValueError("empty key")
            block = raw[offset:offset + 2 * count]
            offset += 2 * count
            if len(block) != 2 * count:
                raise ValueError("short bank")
            buf = array("h")
            buf.frombytes(block)
            if len(buf) != count:
                raise ValueError("short key")
            bank[index] = buf
        soft: dict[int, array] = {}
        for index, count in enumerate(soft_lengths):
            count = int(count)
            if count <= 0:
                continue
            block = raw[offset:offset + 2 * count]
            offset += 2 * count
            if len(block) != 2 * count:
                raise ValueError("short soft bank")
            buf = array("h")
            buf.frombytes(block)
            if len(buf) != count:
                raise ValueError("short soft key")
            soft[index] = buf
    except (ValueError, TypeError, json.JSONDecodeError, struct.error):
        try:
            sample_cache_file(sample_set).unlink()
        except OSError:
            pass
        return 0
    replace = getattr(mixer, "replace_samples", None)
    if callable(replace):
        # Swap the whole bank in one step: no key may hear two sounds at once.
        if rate != target:
            bank = {index: resample_pcm(bank[index], rate, target) for index in range(KEY_COUNT)}
            soft = {index: resample_pcm(buf, rate, target) for index, buf in soft.items()}
        try:
            replace(bank, soft, name=sample_set.name)
        except TypeError:                         # an older mixer has no name argument
            replace(bank, soft)
        return KEY_COUNT
    clear = getattr(mixer, "clear_samples", None)
    if callable(clear):
        clear()
    for index in range(KEY_COUNT):
        buf = bank[index]
        if rate != target:
            buf = resample_pcm(buf, rate, target)
        setter(index, buf)
    if soft:
        for index in sorted(soft):
            buf = soft[index]
            if rate != target:
                buf = resample_pcm(buf, rate, target)
            try:
                setter(index, buf, 0)
            except TypeError:                     # an older mixer has no layers
                pass
    return KEY_COUNT


def other_files() -> list[Path]:
    """Files in the folder that are not audio the app can read (newest first)."""
    try:
        items = [p for p in folder().iterdir()
                 if p.is_file() and p.name != README_NAME and not p.name.startswith(".")
                 and p.suffix.lower() not in SUFFIXES + (SF2_SUFFIX, SFZ_SUFFIX)]
    except OSError:
        return []
    return sorted(items, key=_mtime, reverse=True)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


# --------------------------------------------------------------------------
# The profile
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Profile:
    """The harmonic balance learnt from one file (partial 1 = the fundamental)."""

    partials: tuple[float, ...]
    source: str
    size: int
    mtime_ns: int
    confidence: float
    seconds: float = 0.0

    def matches(self, path: Path) -> bool:
        """True when the file is still the one this profile was made from."""
        try:
            stat = path.stat()
        except OSError:
            return False
        return (path.name == self.source and stat.st_size == self.size
                and stat.st_mtime_ns == self.mtime_ns)

    def to_dict(self) -> dict:
        return {"version": CACHE_VERSION, "source": self.source, "size": self.size,
                "mtime_ns": self.mtime_ns, "confidence": round(self.confidence, 4),
                "seconds": round(self.seconds, 2),
                "partials": [round(p, 5) for p in self.partials]}

    @classmethod
    def from_dict(cls, data: dict) -> "Profile | None":
        try:
            if int(data.get("version", 0)) != CACHE_VERSION:
                return None
            raw = [float(value) for value in data["partials"]]
            if not raw:
                return None
            partials = tuple(min(1.0, max(0.0, value)) for value in raw[:PARTIALS])
            partials += (0.0,) * (PARTIALS - len(partials))
            return cls(partials=partials, source=str(data["source"]),
                       size=int(data["size"]), mtime_ns=int(data["mtime_ns"]),
                       confidence=float(data.get("confidence", 0.0)),
                       seconds=float(data.get("seconds", 0.0)))
        except (KeyError, TypeError, ValueError):
            return None


def cache_file() -> Path:
    """Where the last learnt profile is kept."""
    return paths.data_dir() / CACHE_NAME


def save_cache(profile: Profile) -> None:
    """Write the profile next to the library (best effort, atomic)."""
    target = cache_file()
    tmp_name = ""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".piano-sound-", suffix=".tmp",
                                        dir=str(target.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(profile.to_dict(), handle)
        os.replace(tmp_name, target)
    except OSError:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def load_cache() -> Profile | None:
    """The saved profile, or ``None`` when there is none or it is damaged."""
    try:
        data = json.loads(cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return Profile.from_dict(data) if isinstance(data, dict) else None


def clear_cache() -> None:
    """Forget the saved profile (the studio tone comes back)."""
    try:
        cache_file().unlink()
    except OSError:
        pass


def current() -> tuple[Path | None, Profile | None]:
    """The newest file and the saved profile when it still belongs to that file."""
    path = newest()
    if path is None:
        return None, None
    profile = load_cache()
    if profile is not None and not profile.matches(path):
        profile = None
    return path, profile


def _set_partials(mixer, partials, warm: bool = True) -> None:
    """Set the mixer's tone, keeping older mixers without a ``warm`` argument working."""
    setter = getattr(mixer, "set_partials", None)
    if not callable(setter):
        return
    if warm:
        setter(partials)
        return
    try:
        setter(partials, warm=False)
    except TypeError:
        setter(partials)


def apply(mixer, profile: "Profile | None", warm: bool = True) -> None:
    """Give ``mixer`` the profile's balance, or the studio tone when ``None``.

    ``warm=False`` changes the tone without starting a background render of
    every key; a switch back to Retro uses it so the window stays responsive.
    """
    partials = profile.partials if profile is not None else None
    _set_partials(mixer, partials, warm)


# --------------------------------------------------------------------------
# Recorded key samples
# --------------------------------------------------------------------------


def _as_pcm16(samples, rate: int, target: int = RATE) -> array:
    """One mono block as 16-bit at ``target`` (the decoder usually sends that)."""
    if samples.typecode == "h":
        return resample_pcm(samples, rate, target) if rate != target \
            else array("h", samples)
    if rate != target:
        samples = _resample(samples, rate, target)
    peak = max(max(samples), -min(samples)) if samples else 0
    if peak <= 0:
        return array("h")
    scale = 32767.0 * 0.95 / peak
    return array("h", (int(value * scale) for value in samples))


def _trim_silence(samples: array, rate: int = RATE) -> array:
    """Cut the quiet lead-in and the tail, so the key sounds the moment it is pressed."""
    if not samples:
        return samples
    peak = max(max(samples), -min(samples))
    if peak <= 1:
        return array("h")
    gate = peak * 0.004
    first = 0
    last = len(samples) - 1
    while first < last and abs(samples[first]) < gate:
        first += 1
    while last > first and abs(samples[last]) < gate:
        last -= 1
    start = max(0, first - int(rate * 0.005))
    end = min(len(samples), last + int(rate * 0.06))
    return samples[start:end]


def _pitch_shift_midi(samples: array, root_midi: float, index: int, rate: int = RATE,
                      peak: int = SAMPLE_PEAK, source_rate: int | None = None) -> array | None:
    """Resample a sample that sounds at ``root_midi`` to app key ``index`` at ``rate``.

    ``source_rate`` is the sample's own rate (a SoundFont sample keeps 44.1 kHz);
    ``rate`` is the mixer's rate that the returned buffer must play at.
    """
    source_rate = rate if source_rate is None else int(source_rate)
    target = KEY_LOWEST_MIDI + index
    pitch_ratio = 2.0 ** ((target - root_midi) / 12.0)   # above 1 means a higher note
    out_rate = int(round(rate / max(0.01, pitch_ratio)))
    out_rate = max(1000, min(192000, out_rate))
    limit = int(rate * MAX_SAMPLE_SECONDS)
    need = int(limit * source_rate / max(1, out_rate)) + 2
    if len(samples) > need:
        samples = samples[:need]
    shifted = resample_pcm(samples, source_rate, out_rate)
    if len(shifted) > limit:
        del shifted[limit:]
    level = max(max(shifted), -min(shifted)) if shifted else 0
    if level <= 0:
        return None
    scale = peak / level
    return array("h", (int(value * scale) for value in shifted))


@dataclass
class _LoadJob:
    """One folder file, SoundFont sample or SFZ sample to read and its keys."""

    layer: int
    targets: list[tuple[int, float]]      # (app key index, the sample's own MIDI pitch)
    label: str                            # the file or sample name shown on an error
    path: Path | None = None              # folder or SFZ file; None for a SoundFont sample
    sample_id: int = -1                   # SoundFont sample index


def _plan_jobs(plan: dict[tuple[int, int], object], extract) -> list[_LoadJob]:
    """Group one planned bank into one job per sample, loud keys first."""
    groups: dict[tuple[int, object], list[tuple[int, float]]] = {}
    labels: dict[tuple[int, object], str] = {}
    for (layer, index), item in plan.items():
        sample, label, root = extract(item)
        group = (layer, sample)
        groups.setdefault(group, []).append((index, root))
        labels.setdefault(group, label)

    def order(group: tuple[int, object]) -> tuple[int, object]:
        layer, sample = group
        return (-layer, sample if isinstance(sample, int) else str(sample))

    return [
        _LoadJob(layer=layer, targets=sorted(groups[(layer, sample)]),
                 label=labels[(layer, sample)],
                 path=None if isinstance(sample, int) else sample,
                 sample_id=sample if isinstance(sample, int) else -1)
        for layer, sample in sorted(groups, key=order)
    ]


class SampleLoader(QObject):
    """Play a folder of recorded keys instead of the synth notes.

    Files are read one at a time in the window's event loop, so the window stays
    live while a set loads.  Each app key uses the nearest recorded note and is
    pitch-shifted to that key; every key then plays a real piano sample.
    """

    progress = _PROGRESS_KEYS
    ready = _READY_KEYS
    failed = _FAILED_KEYS

    def __init__(self, mixer, parent=None) -> None:
        if _HAVE_QT:
            super().__init__(parent)
        self.mixer = mixer
        self._set: SampleSet | None = None
        self._jobs: list[_LoadJob] = []
        self._position = 0
        self._done = 0
        self._total = 0
        self._loaded = 0
        self._counted: set[int] = set()          # keys already in the progress count
        self._loud_counted: set[int] = set()     # keys that have their loud (H) sample
        self._running = False
        self._decoder = None
        self._chunks: list[array] = []
        self._frames = 0
        self._timer = None
        self._deadline = 0.0
        self.errors: list[str] = []          # files that could not be read (shown to the user)
        self._stage_loud: dict[int, array] = {}   # new loud keys, swapped in when all are read
        self._stage_soft: dict[int, array] = {}
        self._sf2: "Sf2File | None" = None

    @property
    def running(self) -> bool:
        return self._running

    @property
    def done(self) -> int:
        return self._done

    @property
    def total(self) -> int:
        return self._total

    def _mixer_rate(self) -> int:
        """The rate the audio device runs at, so a recorded key keeps its pitch."""
        try:
            return int(getattr(self.mixer, "rate", RATE)) or RATE
        except (TypeError, ValueError):
            return RATE

    def start(self, sample_set: SampleSet) -> bool:
        self.cancel()
        if not _HAVE_QT:
            self._fail("This build cannot read sound files.")
            return False
        if self.mixer is None:
            self._fail("No audio output. Check the Windows sound device.")
            return False
        self._set = sample_set
        self._position = 0
        self._done = 0
        self._loaded = 0
        self._counted = set()
        self._loud_counted = set()
        self._total = 0
        self._running = True
        self.errors = []
        self._deadline = time.monotonic() + 120.0      # never leave Reload disabled for long
        self._stage_loud = {}
        self._stage_soft = {}
        self._sf2 = None
        self._jobs = []
        if sample_set.soundfont:
            return self._start_soundfont(sample_set)
        groups: dict[tuple[int, int], list[int]] = {}
        for index, midi in sorted(sample_set.sources.items()):
            if midi in sample_set.files:
                groups.setdefault((midi, 1), []).append(index)
        for index, midi in sorted(sample_set.soft_sources.items()):
            if midi in sample_set.soft_files:
                groups.setdefault((midi, 0), []).append(index)
        # Loud (H) keys first, so the whole keyboard plays soon; soft (L) layers follow.
        tables = {1: sample_set.files, 0: sample_set.soft_files}
        self._jobs = [
            _LoadJob(layer=layer,
                     targets=[(index, float(midi)) for index in keys],
                     label=tables[layer][midi].name, path=tables[layer][midi])
            for (midi, layer), keys in sorted(groups.items(),
                                              key=lambda item: (-item[0][1], item[0][0]))
        ]
        self._total = len(self._jobs)             # files, the honest progress count
        self.progress.emit(0, self._total)
        self._next()
        return True

    def _start_soundfont(self, sample_set: SampleSet) -> bool:
        """Queue the planned keys of a SoundFont or SFZ file, one job per sample."""
        is_sf2 = sample_set.sf2 is not None
        source = sample_set.sf2 if is_sf2 else sample_set.sfz
        try:
            if is_sf2:
                info = sf2_info(source)
                plan = info.plan(sample_set.sf2_preset)
                jobs = _plan_jobs(plan, lambda item: (
                    item[0].sample, item[0].sample_name, item[1]))
            else:
                info = sfz_info(source)
                plan = info.plan()
                jobs = _plan_jobs(plan, lambda item: (
                    item.sample, item.sample_name, item.root))
        except (Sf2Error, SfzError) as exc:
            self._running = False
            article = "a" if is_sf2 else "an"
            self._fail(f"'{source.name}' could not be used as {article} "
                       f"{sample_set.soundfont_kind}. {exc}")
            return False
        self._sf2 = info if is_sf2 else None
        self._jobs = jobs
        self._total = len(jobs)
        self.progress.emit(0, self._total)
        if is_sf2:
            QTimer.singleShot(0, self._next)       # the window stays live between samples
        else:
            self._next()
        return True

    def cancel(self) -> None:
        """Stop reading; the bank already in the mixer stays as it is."""
        self._running = False
        self._stop_timer()
        self._close_decoder()
        self._stage_loud = {}
        self._stage_soft = {}
        self._sf2 = None
        self._jobs = []
        self._position = 0

    def _close_decoder(self) -> None:
        decoder, self._decoder = self._decoder, None
        if decoder is not None:
            try:
                decoder.stop()
                decoder.deleteLater()
            except Exception:
                pass
        self._chunks = []

    def _next(self) -> None:
        if not self._running:
            return
        if time.monotonic() > self._deadline:
            if self._loaded:
                self._commit_staged()
            else:
                self._give_up("The key samples took too long to read.")
            return
        if self._position >= len(self._jobs):
            self._commit_staged()
            return
        job = self._jobs[self._position]
        if job.path is None:
            try:
                try:
                    self._load_sf2_job(job)
                except Exception:
                    self._note_error(job)
                self._advance()
            except Exception:
                if self._loaded:
                    self._commit_staged()
                else:
                    self._give_up("The SoundFont could not be read.")
            return
        self._start_decoder(job.path)

    def _start_decoder(self, path: Path) -> None:
        """Start decoding one folder file; its callback finishes the job."""
        self._chunks = []
        self._frames = 0
        try:
            decoder = QAudioDecoder(self)
            fmt = QAudioFormat()
            fmt.setChannelCount(1)
            fmt.setSampleRate(self._mixer_rate())
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            decoder.setAudioFormat(fmt)
            decoder.setSource(QUrl.fromLocalFile(str(path)))
            decoder.bufferReady.connect(self._on_buffer)
            decoder.finished.connect(self._on_finished)
            for name in ("errorOccurred", "error"):
                signal = getattr(decoder, name, None)
                if signal is not None:
                    signal.connect(self._on_error)
                    break
            decoder.start()
        except Exception:
            self._skip()
            return
        self._decoder = decoder
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(self._on_timeout)
        timer.start(8000)
        self._timer = timer

    def _load_sf2_job(self, job: _LoadJob) -> None:
        """Read one SoundFont sample and stage the keys that use it."""
        if self._sf2 is None:
            raise Sf2Error("The SoundFont is not open.")
        samples, source_rate = self._sf2.read_pcm(job.sample_id)
        self._stage_samples(job, samples, source_rate, self._mixer_rate(), sf2=True)

    def _stage_samples(self, job: _LoadJob, samples: array, source_rate: int,
                       rate: int, sf2: bool = False) -> None:
        """Trim one decoded sample, shift it to each key, and stage the keys."""
        trimmed = _trim_silence(samples, source_rate) if samples else array("h")
        shortest = max(1, source_rate // 20) if sf2 else rate // 20
        if len(trimmed) < shortest:                # shorter than 50 ms: not a note
            self._note_error(job)
            return
        level = SAMPLE_PEAK if job.layer else SAMPLE_PEAK_SOFT
        for index, root_midi in job.targets:
            shifted = _pitch_shift_midi(trimmed, root_midi, index, rate, level,
                                        source_rate=source_rate)
            if shifted is not None:
                self._stage_key(job, index, shifted)
            elif not sf2:
                self._note_error(job)

    def _on_buffer(self) -> None:
        if not self._running or self._decoder is None:
            return
        try:
            buffer = self._decoder.read()
            if not buffer.isValid():
                return
            mono, rate = _buffer_mono(buffer)
        except Exception:
            self._skip()
            return
        if not mono:
            return
        self._chunks.append(_as_pcm16(mono, rate, self._mixer_rate()))
        self._frames += len(mono)
        if self._frames >= int(rate * MAX_SOURCE_SECONDS):
            self._finish()

    def _on_finished(self) -> None:
        if self._decoder is not None:
            self._finish()

    def _on_error(self, *_args) -> None:
        if self._decoder is not None:
            self._skip()

    def _on_timeout(self) -> None:
        if self._decoder is not None:
            self._skip()

    def _finish(self) -> None:
        if not self._running or self._decoder is None:
            return
        self._stop_timer()
        chunks, self._chunks = self._chunks, []
        self._close_decoder()
        samples = array("h")
        for chunk in chunks:
            samples.extend(chunk)
        job = self._jobs[self._position]
        rate = self._mixer_rate()
        self._stage_samples(job, samples, rate, rate)
        self._advance()

    def _stage_key(self, job: _LoadJob, index: int, buf: array) -> None:
        """Keep one converted key in the new bank, and count it once."""
        if job.layer == 1:
            self._stage_loud[index] = buf
            self._loud_counted.add(index)
        else:
            self._stage_soft[index] = buf
            if job.path is not None and (
                    self._set is None
                    or (not self._set.soundfont and not self._set.files)):
                # A folder with no H files at all still fills the loud bank, so
                # every key plays and the bank can be saved.
                self._stage_loud[index] = buf
                self._loud_counted.add(index)
        if index not in self._counted:
            self._counted.add(index)
            self._loaded += 1

    def _commit_staged(self) -> None:
        """Swap the finished bank in one step, save it, then say it is ready."""
        self._running = False
        self._stop_timer()
        loud, soft = self._stage_loud, self._stage_soft
        if not loud and soft:
            loud = dict(soft)
            self._loud_counted = set(soft)
        if not self._loaded:
            self._give_up("None of the key samples could be read.")
            return
        self._replace_bank(loud, soft, self._set.name if self._set is not None else "")
        if len(self._loud_counted) == KEY_COUNT and self._set is not None:
            # Save before saying ready: a quick close must not lose the bank.
            # A failed soft file must not block it; the loud keys are complete.
            _save_quietly(self.mixer, self._set)
        try:
            self.ready.emit(self._loaded)
        except RuntimeError:                       # pragma: no cover - window closed
            pass

    def _give_up(self, message: str) -> None:
        """Nothing could be loaded: drop the old bank so Retro plays, and report it."""
        self._replace_bank({}, {}, "")
        self._fail(message)

    def _replace_bank(self, loud: dict[int, array], soft: dict[int, array],
                      name: str = "") -> None:
        """Hand the complete new bank to the mixer in one step (never a mix)."""
        mixer = self.mixer
        replace = getattr(mixer, "replace_samples", None)
        if callable(replace):
            try:
                replace(loud, soft, name=name)
            except TypeError:                     # an older mixer has no name argument
                replace(loud, soft)
            return
        clear = getattr(mixer, "clear_samples", None)
        if callable(clear):
            clear()
        setter = getattr(mixer, "set_sample", None)
        if not callable(setter):
            return
        for index in sorted(loud):
            try:
                setter(index, loud[index], 1)
            except TypeError:
                setter(index, loud[index])
        for index in sorted(soft):
            try:
                setter(index, soft[index], 0)
            except TypeError:                     # an older mixer has no layers
                pass

    def _note_error(self, job: _LoadJob) -> None:
        """Remember which sample failed, so the page can say why some keys did not change."""
        if job.label not in self.errors:
            self.errors.append(job.label)

    def _skip(self) -> None:
        if not self._running:
            return
        self._stop_timer()
        self._close_decoder()
        if self._position < len(self._jobs):
            self._note_error(self._jobs[self._position])
        self._advance()

    def _advance(self) -> None:
        """Count this sample as done and read the next one on a fresh turn."""
        self._done = min(self._total, self._position + 1)
        self.progress.emit(self._done, self._total)
        self._position += 1
        QTimer.singleShot(0, self._next)

    def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass

    def _fail(self, message: str) -> None:
        self._running = False
        self._stop_timer()
        try:
            self.failed.emit(message)
        except RuntimeError:                       # pragma: no cover - window closed
            pass


_active_loader: "SampleLoader | None" = None
_active_name: str = STUDIO


def active_name() -> str:
    """The sound in use: ``studio`` or the chosen key folder's name."""
    return _active_name


def changed_signal():
    """Emitted with the new name whenever the sound in use changes (both pages listen)."""
    return _SOUND_EVENTS.changed if _SOUND_EVENTS is not None else _NO_EVENTS


def set_active(name: str) -> None:
    """Remember the user's choice and tell every sound picker about it."""
    global _active_name
    clean = name.strip() if isinstance(name, str) and name.strip() else STUDIO
    if clean == _active_name:
        return
    _active_name = clean
    if _SOUND_EVENTS is not None:
        _SOUND_EVENTS.changed.emit(clean)


def _warm_async(mixer) -> None:
    """Start the synth warmup when the mixer has one."""
    warm = getattr(mixer, "warm_async", None)
    if callable(warm):
        warm()


def start(mixer, choice: str | None = None):
    """Create the folder, then use the chosen keys or the built-in piano at start-up.

    ``choice`` is ``studio`` for the built-in piano, a key folder's name, or
    ``None`` to use the best key folder.  A saved bank is loaded at once; the
    first start with a set converts it and saves the bank for the next launch.
    """
    global _active_name
    ensure_folder()
    picked = pick_sample_set(find_sample_sets(), choice)
    if picked is not None:
        _active_name = picked.name
        cached = load_sample_cache(mixer, picked)
        if cached:
            _warm_async(mixer)
            return cached
        return load_samples(mixer, picked)
    _active_name = STUDIO
    clear = getattr(mixer, "clear_samples", None)
    if callable(clear):
        clear()
    profile = apply_cached(mixer)
    _warm_async(mixer)
    return profile


def load_samples(mixer, sample_set: SampleSet) -> "SampleLoader | None":
    """Start loading a recorded key set (one loader at a time)."""
    global _active_loader, _active_name
    cancel_samples()
    _active_name = sample_set.name
    loader = SampleLoader(mixer)
    if loader.start(sample_set):
        _active_loader = loader
        return loader
    return None


def active_loader() -> "SampleLoader | None":
    """The key-sample loader the app started (the Practice page may show it)."""
    return _active_loader


def cancel_samples() -> None:
    """Stop loading and forget the loader (the samples already set stay)."""
    global _active_loader
    loader, _active_loader = _active_loader, None
    if loader is not None:
        loader.cancel()


def apply_cached(mixer) -> "Profile | None":
    """Apply the saved profile at startup, but only while its file is unchanged.

    The caller starts one warmup afterwards (``Mixer.set_partials(..., warm=False)``),
    so the 61 notes are not rendered twice.
    """
    _path, profile = current()
    if profile is not None:
        _set_partials(mixer, profile.partials, warm=False)
    return profile


# --------------------------------------------------------------------------
# PCM helpers
# --------------------------------------------------------------------------

_LITTLE = array("h", [1]).tobytes() == b"\x01\x00"


def _resample(samples, rate: int, target: int = RATE) -> array:
    """Linear resample to ``target``; the analysis only needs the shape, not Hi-Fi."""
    if rate == target or not len(samples):
        return array("f", samples)
    step = rate / target
    count = max(1, int(len(samples) / step))
    out = array("f")
    append = out.append
    last = len(samples) - 1
    for i in range(count):
        pos = i * step
        j = int(pos)
        frac = pos - j
        a = samples[j]
        b = samples[j + 1] if j < last else a
        append(a + (b - a) * frac)
    return out


def _downmix(values, channels: int):
    """One mono channel from interleaved samples."""
    if channels <= 1:
        return values
    if channels == 2:
        left = values[0::2]
        right = values[1::2]
        return array("f", ((a + b) * 0.5 for a, b in zip(left, right)))
    mono = array("f")
    for i in range(0, len(values) - channels + 1, channels):
        total = 0.0
        for c in range(channels):
            total += values[i + c]
        mono.append(total / channels)
    return mono


def _buffer_mono(buffer) -> tuple[array, int]:
    """Copy one ``QAudioBuffer`` as mono floats (native format; no Qt conversion)."""
    fmt = buffer.format()
    channels = max(1, fmt.channelCount())
    rate = max(1, fmt.sampleRate())
    raw = bytes(buffer.constData())
    kind = int(fmt.sampleFormat().value)
    if kind == 4:                                 # Float
        values = array("f")
        item = 4
    elif kind == 2:                               # Int16
        values = array("h")
        item = 2
    elif kind == 3:                               # Int32
        values = array("i")
        item = 4
    elif kind == 1:                               # UInt8
        values = array("B")
        item = 1
    else:
        raise ValueError("unsupported sample format")
    raw = raw[:len(raw) // item * item]
    values.frombytes(raw)
    if item > 1 and not _LITTLE:
        values.byteswap()
    return _downmix(values, channels), rate


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------


def _hann(window) -> list[float]:
    """Hann taper, so a partial does not smear into its neighbours."""
    n = len(window)
    scale = 2.0 * math.pi / max(1, n - 1)
    return [value * (0.5 - 0.5 * math.cos(scale * i)) for i, value in enumerate(window)]


def _goertzel(window, rate: int, freq: float) -> float:
    """Amplitude of one frequency in a window (a single-bin DFT)."""
    coeff = 2.0 * math.cos(2.0 * math.pi * freq / rate)
    s1 = s2 = 0.0
    for value in window:
        s0 = value + coeff * s1 - s2
        s2 = s1
        s1 = s0
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return math.sqrt(max(0.0, power)) * 2.0 / max(1, len(window))


def _harmonics(window, rate: int, f0: float, count: int = PARTIALS) -> list[float]:
    """Strength of partials 1..``count`` of ``f0`` in a tapered window."""
    out: list[float] = []
    for m in range(1, count + 1):
        freq = f0 * m
        if freq >= rate * 0.47:
            break
        out.append(_goertzel(window, rate, freq))
    return out


def _pitch(raw, rate: int) -> float | None:
    """Fundamental of one window by normalised autocorrelation (0 when unclear)."""
    step = 4
    n = len(raw) // step
    if n < 128:
        return None
    data = [0.0] * n
    for i in range(n):
        j = i * step
        data[i] = raw[j] + raw[j + 1] + raw[j + 2] + raw[j + 3]
    mean = sum(data) / n
    energy_prefix = [0.0] * (n + 1)
    total = 0.0
    for i, value in enumerate(data):
        value -= mean
        data[i] = value
        total += value * value
        energy_prefix[i + 1] = total
    if total <= 1e-12:
        return None
    low = max(2, int((rate / step) / _HIGHEST))
    high = min(n - 2, int((rate / step) / _LOWEST))
    if high <= low:
        return None
    values: dict[int, float] = {}
    best = -1.0
    best_lag = low
    for lag in range(low, high + 1):
        dot = 0.0
        for i in range(n - lag):
            dot += data[i] * data[i + lag]
        e1 = energy_prefix[n - lag]
        e2 = total - energy_prefix[lag]
        if e1 <= 0.0 or e2 <= 0.0:
            continue
        r = dot / math.sqrt(e1 * e2)
        values[lag] = r
        if r > best:
            best, best_lag = r, lag
    if best < 0.45:
        return None
    # Prefer the shortest lag that is almost as strong: a long lag is often
    # two or three periods, which would report a note an octave too low.
    pick = best_lag
    for lag in range(low, best_lag):
        if values.get(lag, 0.0) >= 0.90 * best:
            pick = lag
            break
    y0 = values.get(pick - 1, best)
    y1 = values.get(pick, best)
    y2 = values.get(pick + 1, y1)
    denom = y0 - 2.0 * y1 + y2
    shift = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
    shift = max(-1.0, min(1.0, shift))
    return (rate / step) / (pick + shift)


def _score(window, rate: int, f0: float) -> float:
    """How much of the window sits on harmonics of ``f0`` (0.5 is plain noise)."""
    on = _harmonics(window, rate, f0, _SCORE_PARTIALS)
    off = [_goertzel(window, rate, f0 * (m + 0.5)) for m in range(1, len(on) + 1)]
    powered = sum(on) + sum(off)
    return sum(on) / powered if powered > 0 else 0.0


def _balance(amps: list[float]) -> tuple[list[float], bool] | None:
    """Normalise one note's partials; fix a pitch that was read an octave low.

    The flag is true when the window looks like one clear note (the fundamental
    or its octave is the strongest partial).  Chords and other instruments fail
    that test; the app prefers windows that pass it.
    """
    if len(amps) < 4:
        return None
    top = max(amps)
    if top <= 1e-9:
        return None
    if amps[0] < 0.10 * top:                      # the fundamental is missing
        amps = amps[1::2]                          # the real f0 was twice as high
    top = max(amps, default=0.0)
    if top <= 1e-9:
        return None
    balance = [min(1.0, max(0.0, value / top)) for value in amps]
    clean = balance.index(1.0) <= 1 and balance[0] >= 0.20
    return balance, clean


def analyse(samples, rate: int = RATE) -> tuple[tuple[float, ...], float, int] | None:
    """Find the clearest piano notes in ``samples`` and return their balance.

    Returns ``(partials, confidence, notes)``; ``partials`` has ``PARTIALS``
    values with the strongest at 1.0.  ``None`` when no clear note was found.
    """
    if samples is None or len(samples) < _WINDOW:
        return None
    if rate != RATE:
        samples = _resample(samples, rate, RATE)
    n = len(samples)
    if n < _WINDOW + _OFFSET:
        return None

    blocks = []
    for start in range(0, n - _BLOCK + 1, _BLOCK):
        chunk = samples[start:start + _BLOCK]
        power = 0.0
        for value in chunk:
            power += value * value
        blocks.append((power / _BLOCK) ** 0.5)
    if not blocks:
        return None
    loudest = max(blocks)
    if loudest <= 1e-9:
        return None
    gate = loudest * _MIN_RMS

    starts: list[int] = []
    for index in sorted(range(len(blocks)), key=lambda i: blocks[i], reverse=True):
        if blocks[index] < gate:
            break
        start = min(max(0, index * _BLOCK - _WINDOW // 4), n - _WINDOW)
        if all(abs(start - other) >= _WINDOW // 2 for other in starts):
            starts.append(start)
        if len(starts) >= _CANDIDATES:
            break

    found: list[tuple[float, float, list[float], float]] = []
    for start in starts:
        pitch = _pitch(samples[start:start + _WINDOW], RATE)
        if pitch is None or not (_LOWEST <= pitch <= _HIGHEST):
            continue
        measure_start = min(start + _OFFSET, n - _MEASURE)
        window = _hann(samples[measure_start:measure_start + _MEASURE])
        score = _score(window, RATE, pitch)
        if score < _MIN_SCORE:
            continue
        weight = math.sqrt(blocks[min(len(blocks) - 1, start // _BLOCK)]) * score
        found.append((weight, pitch, window, score))
    if not found:
        return None
    found.sort(key=lambda item: item[0], reverse=True)

    rows: list[tuple[float, list[float], bool, float]] = []
    for weight, pitch, window, score in found:
        balanced = _balance(_harmonics(window, RATE, pitch, PARTIALS))
        if balanced is not None:
            rows.append((weight, balanced[0], balanced[1], score))
    if not rows:
        return None
    # A single clear note gives a far better tone than a chord does.  Use the
    # clear ones when the file has any; fall back to everything when it does not.
    clear = [row for row in rows if row[2]]
    chosen = sorted(clear or rows, key=lambda row: row[0], reverse=True)[:_NOTES]

    acc = [0.0] * PARTIALS
    total_weight = 0.0
    for weight, balance, _clean, _score_value in chosen:
        for i, value in enumerate(balance[:PARTIALS]):
            acc[i] += value * weight
        total_weight += weight
    if total_weight <= 0.0:
        return None
    balance = [value / total_weight for value in acc]
    # A light smooth keeps a strong single partial from turning the piano nasal.
    for i in range(1, len(balance) - 1):
        balance[i] = (0.25 * acc[i - 1] + 0.5 * acc[i] + 0.25 * acc[i + 1]) / total_weight
    top = max(balance)
    if top <= 1e-9:
        return None
    partials = tuple(min(1.0, max(0.0, value / top)) for value in balance)
    confidence = sum(row[3] for row in chosen) / len(chosen)
    return partials, confidence, len(chosen)


# --------------------------------------------------------------------------
# Reading a file
# --------------------------------------------------------------------------


class SoundReader(QObject):
    """Read one sound file and turn its piano tone into a :class:`Profile`.

    ``ready`` and ``failed`` carry the result.  Decoding runs in the window's
    event loop (Qt needs that); the analysis runs on a worker thread, so a long
    song never freezes the window.
    """

    ready = _READY
    failed = _FAILED

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._decoder = None
        self._timer = None
        self._path: Path | None = None
        self._chunks: list[array] = []
        self._seconds = 0.0
        self._done = True
        self._token = 0                       # bumps on cancel/start; stale worker results drop

    # -- public ------------------------------------------------------------

    def start(self, path: Path) -> bool:
        """Begin reading ``path``; ``False`` (with ``failed``) when that cannot start."""
        self.cancel()
        path = Path(path)
        self._path = path
        self._chunks = []
        self._seconds = 0.0
        self._done = False
        if not path.is_file():
            self._fail(f"There is no file at {path}.")
            return False
        if not _HAVE_QT:
            self._fail("This build cannot read sound files.")
            return False
        try:
            decoder = QAudioDecoder(self)
            # No setAudioFormat: Qt's own conversion can stall on MP3.  Read the
            # file in its native format and convert here instead.
            decoder.setSource(QUrl.fromLocalFile(str(path)))
            decoder.bufferReady.connect(self._on_buffer)
            decoder.finished.connect(self._on_finished)
            for name in ("errorOccurred", "error"):
                signal = getattr(decoder, name, None)
                if signal is not None:
                    signal.connect(self._on_error)
                    break
            decoder.start()
        except Exception as exc:                  # pragma: no cover - broken multimedia stack
            self._fail(f"The sound file could not be read: {exc}")
            return False
        self._decoder = decoder
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(self._on_timeout)
        timer.start(20000)
        self._timer = timer
        return True

    def cancel(self) -> None:
        """Stop reading and drop the result (the window is closing, or a new file)."""
        self._done = True
        self._token += 1
        self._stop_timer()
        decoder, self._decoder = self._decoder, None
        if decoder is not None:
            try:
                decoder.stop()
                decoder.deleteLater()
            except Exception:
                pass
        self._chunks = []

    # -- decoding ----------------------------------------------------------

    def _on_buffer(self) -> None:
        if self._done or self._decoder is None:
            return
        try:
            buffer = self._decoder.read()
            if not buffer.isValid():
                return
            mono, rate = _buffer_mono(buffer)
        except Exception:
            name = self._path.name if self._path else "This file"
            self._fail(f"'{name}' uses a sound format the app cannot read. "
                       "Use MP3, WAV, OGG, FLAC, M4A, AAC or OPUS.")
            return
        if not mono:
            return
        self._chunks.append(_resample(mono, rate))
        self._seconds += len(mono) / max(1, rate)
        if self._seconds >= MAX_SECONDS:
            self._finish()

    def _on_finished(self) -> None:
        self._finish()

    def _on_error(self, *_args) -> None:
        if self._done:
            return
        reason = ""
        if self._decoder is not None:
            try:
                reason = self._decoder.errorString()
            except Exception:
                reason = ""
        self._fail(f"The sound file could not be read. {reason}".strip())

    def _on_timeout(self) -> None:
        if not self._done:
            self._fail("The sound file took too long to read. Try a shorter file.")

    def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass

    def _finish(self) -> None:
        if self._done:
            return
        self._done = True
        self._stop_timer()
        decoder, self._decoder = self._decoder, None
        if decoder is not None:
            try:
                decoder.stop()
                decoder.deleteLater()
            except Exception:
                pass
        path = self._path
        chunks, self._chunks = self._chunks, []
        seconds = self._seconds
        if path is None:
            return
        if not chunks:
            self._fail(f"No sound was found in '{path.name}'.")
            return
        samples = array("f")
        for chunk in chunks:
            samples.extend(chunk)
        threading.Thread(target=self._analyse, args=(path, samples, seconds, self._token),
                         name="piano-sound", daemon=True).start()

    def _analyse(self, path: Path, samples: array, seconds: float, token: int) -> None:
        if token != self._token:
            return
        try:
            result = analyse(samples, RATE)
        except Exception:                          # pragma: no cover - defensive
            result = None
        if token != self._token:
            return
        if result is None:
            self._emit(self.failed,
                       f"The app found no clear piano note in '{path.name}'. Try a clearer file.")
            return
        partials, confidence, notes = result
        try:
            stat = path.stat()
        except OSError:
            if token == self._token:
                self._emit(self.failed, f"'{path.name}' could not be read again.")
            return
        profile = Profile(partials=partials, source=path.name, size=stat.st_size,
                          mtime_ns=stat.st_mtime_ns, confidence=confidence,
                          seconds=seconds)
        if token == self._token:
            self._emit(self.ready, profile)

    @staticmethod
    def _emit(signal, value) -> None:
        """Deliver from the worker thread; a closed window is not an error."""
        try:
            signal.emit(value)
        except RuntimeError:                       # pragma: no cover - window closed
            pass

    def _fail(self, message: str) -> None:
        self._done = True
        self._stop_timer()
        self._emit(self.failed, message)
