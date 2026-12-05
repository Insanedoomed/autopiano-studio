"""MIDI import (pure Python, no Qt, no dependencies).

* :func:`parse_midi` reads a Standard MIDI File: format 0/1/2, running status, tempo and time-signature
  meta events, note on/off pairing per channel. A damaged file gives a clear :class:`MidiError` (or a
  warning when only the end of a track is cut off); it never crashes.
* :func:`convert` turns the chosen tracks into a sheet for the 61-key layout:

  1. notes are **quantized** to a step grid (1, 2 or 4 steps per beat = beat division 4, 8 or 16);
  2. notes that land on the same step become a **chord** ``[abc]``, empty steps become rests (spaces);
  3. pitches are **fitted** to the 61 keys (MIDI 36-96, C2-C7): the best whole-octave shift first, then
     leftover notes are folded by octaves or dropped;
  4. the **tempo** becomes the song delay (and BPM); later MIDI tempo changes become tempo marks.

  Bar lines (``/``) and line breaks are added for readability; the parser ignores both, so they never
  change timing.

Nothing here writes a file or starts playback; the Import dialog shows the result first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from engine import CHROMATIC, PlaySettings, bpm_to_ms, build_plan, ms_to_bpm, parse_sheet
from marks import Mark, tempo as tempo_mark

LOWEST_PITCH = 36                    # C2, key "1"
HIGHEST_PITCH = LOWEST_PITCH + len(CHROMATIC) - 1     # C7, key "m"
MAX_STEPS = 12000                    # refuse absurdly long imports
DRUM_CHANNEL = 9
DEFAULT_TEMPO_US = 500000            # 120 BPM, the MIDI default


class MidiError(ValueError):
    """The file cannot be imported (the message says why, in plain words)."""


@dataclass(slots=True)
class MidiNote:
    start: int
    duration: int
    pitch: int
    velocity: int
    channel: int


@dataclass(slots=True)
class MidiTrack:
    index: int
    name: str = ""
    notes: list[MidiNote] = field(default_factory=list)
    program: int | None = None

    @property
    def channels(self) -> set[int]:
        return {n.channel for n in self.notes}

    @property
    def is_drums(self) -> bool:
        return bool(self.notes) and self.channels == {DRUM_CHANNEL}

    @property
    def pitch_range(self) -> tuple[int, int] | None:
        return (min(n.pitch for n in self.notes), max(n.pitch for n in self.notes)) if self.notes else None


@dataclass(slots=True)
class MidiFile:
    format: int
    ppq: int
    tracks: list[MidiTrack]
    tempos: list[tuple[int, int]]                    # (tick, microseconds per quarter note)
    time_signature: tuple[int, int] = (4, 4)
    warnings: list[str] = field(default_factory=list)

    @property
    def initial_bpm(self) -> float:
        first = min(self.tempos)[1] if self.tempos else DEFAULT_TEMPO_US
        return 60_000_000 / first


def _vlq(data: bytes, i: int) -> tuple[int, int]:
    value = 0
    for _ in range(4):
        b = data[i]
        i += 1
        value = (value << 7) | (b & 0x7F)
        if not b & 0x80:
            return value, i
    raise MidiError("A variable-length number is longer than the MIDI format allows.")


def _parse_track(body: bytes, index: int, tempos: list[tuple[int, int]], sigs: list[tuple[int, int]],
                 warnings: list[str]) -> MidiTrack:
    track = MidiTrack(index)
    pending: dict[tuple[int, int], list[tuple[int, int]]] = {}
    tick, i, status = 0, 0, 0
    try:
        while i < len(body):
            delta, i = _vlq(body, i)
            tick += delta
            b = body[i]
            if b == 0xFF:                                           # meta event
                kind = body[i + 1]
                length, j = _vlq(body, i + 2)
                payload = body[j:j + length]
                i = j + length
                if kind == 0x51 and len(payload) == 3:
                    tempos.append((tick, int.from_bytes(payload, "big")))
                elif kind == 0x58 and len(payload) >= 2:
                    sigs.append((payload[0], 2 ** payload[1]))
                elif kind == 0x03 and not track.name:
                    track.name = payload.decode("latin-1", errors="replace").strip()
                elif kind == 0x2F:
                    break
                continue
            if b in (0xF0, 0xF7):                                   # system exclusive: skip
                length, j = _vlq(body, i + 1)
                i = j + length
                continue
            if b & 0x80:
                status = b
                i += 1
            elif not status:
                raise MidiError("The file starts a track with data but no event type.")
            if status >= 0xF0:
                raise MidiError("The file contains an unsupported system message.")
            kind, channel = status >> 4, status & 0x0F
            count = 1 if kind in (0xC, 0xD) else 2
            data = body[i:i + count]
            if len(data) < count:
                raise IndexError
            i += count
            if kind == 0x9 and data[1] > 0:
                pending.setdefault((channel, data[0]), []).append((tick, data[1]))
            elif kind == 0x8 or (kind == 0x9 and data[1] == 0):
                stack = pending.get((channel, data[0]))
                if stack:
                    start, vel = stack.pop(0)
                    track.notes.append(MidiNote(start, max(0, tick - start), data[0], vel, channel))
            elif kind == 0xC:
                track.program = data[0]
    except IndexError:
        warnings.append(f"Track {index + 1} ends in the middle of an event; the rest of it was ignored.")
    for (channel, pitch), starts in pending.items():                # notes that never got a note-off
        for start, vel in starts:
            track.notes.append(MidiNote(start, max(0, tick - start), pitch, vel, channel))
    track.notes.sort(key=lambda n: (n.start, n.pitch))
    return track


def parse_midi(data: bytes) -> MidiFile:
    """Parse the bytes of a ``.mid`` file."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise MidiError("This is not a MIDI file (it does not start with 'MThd').")
    header_len = int.from_bytes(data[4:8], "big")
    fmt = int.from_bytes(data[8:10], "big")
    ntracks = int.from_bytes(data[10:12], "big")
    division = int.from_bytes(data[12:14], "big")
    if division & 0x8000:
        raise MidiError("This MIDI file uses SMPTE time codes, which are not supported. "
                        "Export it again with the normal 'ticks per quarter note' timing.")
    if division == 0:
        raise MidiError("The MIDI file has a timing resolution of 0.")
    pos = 8 + max(6, header_len)
    tempos: list[tuple[int, int]] = []
    sigs: list[tuple[int, int]] = []
    warnings: list[str] = []
    tracks: list[MidiTrack] = []
    while pos + 8 <= len(data) and len(tracks) < max(ntracks, 1) + 64:
        chunk_id = data[pos:pos + 4]
        length = int.from_bytes(data[pos + 4:pos + 8], "big")
        body = data[pos + 8:pos + 8 + length]
        if len(body) < length:
            warnings.append("The file is shorter than it says; the last track may be incomplete.")
        pos += 8 + length
        if chunk_id == b"MTrk":
            tracks.append(_parse_track(body, len(tracks), tempos, sigs, warnings))
    if not tracks:
        raise MidiError("The MIDI file contains no tracks.")
    return MidiFile(fmt, division, tracks, sorted(tempos), sigs[0] if sigs else (4, 4), warnings)


OCTAVE_AUTO = "auto"       # best whole-octave shift, then fold stragglers into range
OCTAVE_DROP = "drop"       # best whole-octave shift, then drop notes still outside the 61 keys
OCTAVE_NONE = "none"       # no shift; fold notes outside the range by octaves


@dataclass(frozen=True, slots=True)
class ImportOptions:
    """What the Import dialog lets you choose."""

    tracks: tuple[int, ...] = ()
    steps_per_beat: int = 2               # 1, 2 or 4  ->  beat division 4, 8 or 16
    octave: str = OCTAVE_AUTO
    skip_drums: bool = True
    tempo_changes: bool = True
    max_chord: int = 6                    # more notes than this in one step: keep the highest ones
    shift: int = 0                        # extra semitones before fitting
    bar_lines: bool = True
    steps_per_line: int = 16
    match_speed: bool = True              # subtract the key-hold time so the real speed matches


@dataclass(slots=True)
class ImportResult:
    sheet: str
    delay_ms: int
    bpm: float
    beat_div: int
    marks: list[Mark]
    title: str
    notes: int = 0
    chords: int = 0
    steps: int = 0
    shifted_octaves: int = 0
    folded: int = 0
    dropped: int = 0
    out_of_range: int = 0                 # notes outside the keys before fitting
    midi_bpm: float = 120.0
    warnings: list[str] = field(default_factory=list)


def usable_tracks(midi: MidiFile, skip_drums: bool = True) -> list[int]:
    """Indexes of the tracks that have notes (and are not drum tracks when ``skip_drums``)."""
    return [t.index for t in midi.tracks if t.notes and not (skip_drums and t.is_drums)]


def suggest_steps_per_beat(midi: MidiFile, tracks: Iterable[int]) -> int:
    """The coarsest grid (1, 2 or 4 steps per beat) the notes fit well, else 4."""
    chosen = set(tracks)
    starts = [n.start for t in midi.tracks if t.index in chosen for n in t.notes]
    if not starts:
        return 2
    for spb in (1, 2, 4):
        grid = midi.ppq / spb
        error = sum(abs(s - round(s / grid) * grid) for s in starts) / len(starts) / grid
        if error < 0.08:
            return spb
    return 4


def _best_octave_shift(pitches: list[int]) -> int:
    best, best_count = 0, -1
    for k in range(-60, 61, 12):
        count = sum(1 for p in pitches if LOWEST_PITCH <= p + k <= HIGHEST_PITCH)
        if count > best_count or (count == best_count and abs(k) < abs(best)):
            best, best_count = k, count
    return best


def convert(midi: MidiFile, options: ImportOptions, title: str = "") -> ImportResult:
    """Quantize the chosen tracks into a sheet (see the module docstring)."""
    spb = options.steps_per_beat if options.steps_per_beat in (1, 2, 4) else 2
    beat_div = 4 * spb
    chosen = set(options.tracks) or set(usable_tracks(midi, options.skip_drums))
    notes: list[MidiNote] = []
    for t in midi.tracks:
        if t.index in chosen and not (options.skip_drums and t.is_drums):
            notes.extend(n for n in t.notes if not (options.skip_drums and n.channel == DRUM_CHANNEL))
    if not notes:
        raise MidiError("There are no notes in the selected tracks.")
    result = ImportResult("", 0, 0.0, beat_div, [], title, midi_bpm=midi.initial_bpm,
                          warnings=list(midi.warnings))

    pitches = [n.pitch + options.shift for n in notes]
    result.out_of_range = sum(1 for p in pitches if not LOWEST_PITCH <= p <= HIGHEST_PITCH)
    k = 0 if options.octave == OCTAVE_NONE else _best_octave_shift(pitches)
    result.shifted_octaves = k // 12
    grid = midi.ppq / spb
    by_step: dict[int, set[int]] = {}
    for n, p in zip(notes, pitches):
        p += k
        if not LOWEST_PITCH <= p <= HIGHEST_PITCH:
            if options.octave == OCTAVE_DROP:
                result.dropped += 1
                continue
            while p < LOWEST_PITCH:
                p += 12
            while p > HIGHEST_PITCH:
                p -= 12
            result.folded += 1
        by_step.setdefault(round(n.start / grid), set()).add(p)
    if not by_step:
        raise MidiError("Every note was outside the 61 keys. Try another octave setting.")
    first, last = min(by_step), max(by_step)
    if last - first + 1 > MAX_STEPS:
        result.warnings.append(f"The song is longer than {MAX_STEPS} steps; only the first {MAX_STEPS} are kept.")
        last = first + MAX_STEPS - 1

    tokens: list[str] = []
    for step in range(first, last + 1):
        keys = sorted(by_step.get(step, ()))
        if len(keys) > options.max_chord:
            result.dropped += len(keys) - options.max_chord
            keys = keys[-options.max_chord:]
        if not keys:
            tokens.append(" ")
        elif len(keys) == 1:
            tokens.append(CHROMATIC[keys[0] - LOWEST_PITCH])
            result.notes += 1
        else:
            tokens.append("[" + "".join(CHROMATIC[p - LOWEST_PITCH] for p in keys) + "]")
            result.notes += len(keys)
            result.chords += 1
    result.steps = len(tokens)

    beats_per_bar = max(1, midi.time_signature[0]) * 4 / max(1, midi.time_signature[1])
    bar_steps = max(1, round(beats_per_bar * spb))
    parts: list[str] = []
    offsets: list[int] = []
    pos = 0
    for i, tok in enumerate(tokens):
        offsets.append(pos)
        parts.append(tok)
        pos += len(tok)
        if options.bar_lines and (i + 1) % bar_steps == 0 and i + 1 < len(tokens):
            parts.append("/")
            pos += 1
        if (i + 1) % max(1, options.steps_per_line) == 0 and i + 1 < len(tokens):
            parts.append("\n")
            pos += 1
    result.sheet = "".join(parts)

    body_ms = 0.0                       # mean key-hold time per step, so the real speed matches the MIDI's
    if options.match_speed:
        probe = PlaySettings(delay_ms=100, humanize_on=False, strum_on=False, fatigue_on=False)
        plan = build_plan(parse_sheet(result.sheet), probe)
        body_ms = sum(plan.body_s) / max(1, len(plan.body_s)) * 1000

    def delay_for(us_per_quarter: int) -> int:
        step_ms = us_per_quarter / 1000 / spb
        if options.match_speed:
            return max(1, round(step_ms - body_ms))
        return bpm_to_ms(60_000_000 / us_per_quarter, beat_div)

    initial = DEFAULT_TEMPO_US
    changes: list[tuple[int, int]] = []
    for tick, us in sorted(midi.tempos):
        step = round(tick / grid) - first
        if step <= 0:
            initial = us
        else:
            changes.append((step, us))
    result.delay_ms = delay_for(initial)
    result.bpm = round(ms_to_bpm(result.delay_ms, beat_div), 2)
    if options.tempo_changes:
        for step, us in changes:
            if step < len(offsets):
                bpm = round(ms_to_bpm(delay_for(us), beat_div), 2)
                if abs(bpm - result.bpm) > 0.5:
                    result.marks.append(tempo_mark(offsets[step], bpm))
    return result
