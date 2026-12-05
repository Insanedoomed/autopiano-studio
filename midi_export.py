"""Minimal Standard MIDI File writer (format 0, one track, tempo-mapped).

One sheet step is one beat, so the file plays at exactly the app's tempo and keeps
its tempo changes (a tempo mark at a text offset becomes a tempo event at the step
that offset starts). Notes are pitched from the same 61-key layout the importer
uses, so a round trip through :mod:`midi_import` gets the notes back.
"""

from __future__ import annotations

import struct
from typing import Iterable

import engine
import marks as mark_mod
from midi_import import LOWEST_PITCH
from storage import SongData

TICKS_PER_BEAT = 480
DEFAULT_TEMPO_US = 500_000              # 120 BPM


def _vlq(value: int) -> bytes:
    """MIDI variable-length quantity."""
    value = max(0, int(value))
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(out))


def _meta(kind: int, payload: bytes) -> bytes:
    return bytes([0xFF, kind]) + _vlq(len(payload)) + payload


def pitch_of(char: str) -> int | None:
    """The MIDI note number of a piano character, or ``None`` if it is not a key."""
    index = engine._CHROMATIC_INDEX.get(char) if hasattr(engine, "_CHROMATIC_INDEX") else None
    if index is None:
        try:
            index = engine.CHROMATIC.index(char)
        except ValueError:
            return None
    return LOWEST_PITCH + index


def _step_tempo_us(song: SongData) -> int:
    delay = max(1, int(song.resolved_delay() or song.delay_ms or 120))
    return delay * 1000


def _tempo_marks(song: SongData) -> list[tuple[int, int]]:
    """``(text offset, bpm)`` tempo marks from the song's extras."""
    found = mark_mod.from_extras(song.extras)
    return [(m.offset, m.bpm) for m in found if m.kind == mark_mod.TEMPO]


def export_midi(song: SongData, max_notes: int = 20000) -> bytes:
    """The song as a single-track MIDI file (bytes)."""
    spaces = bool(song.space_is_separator)
    parsed = engine.parse_sheet(song.sheet, space_is_separator=spaces)
    events = [ev for ev in parsed.events]
    if not events:
        raise ValueError("There is nothing to export: the sheet has no steps.")
    base_tempo = _step_tempo_us(song)
    # step index of each tempo change (the step whose source starts at/after the offset)
    changes: dict[int, int] = {}
    for offset, bpm in _tempo_marks(song):
        if not bpm or bpm <= 0:
            continue
        step = sum(1 for ev in events if getattr(ev, "src_start", 0) < offset)
        step = min(max(0, step), len(events) - 1)
        changes[step] = int(round(60_000_000 / float(bpm)))
        changes.setdefault(0, base_tempo)

    track = bytearray()
    track += _vlq(0) + _meta(0x51, struct.pack(">I", base_tempo)[1:])
    track += _vlq(0) + _meta(0x58, bytes([4, 2, 24, 8]))          # 4/4
    note_len = max(1, TICKS_PER_BEAT * 3 // 5)
    pending: list[tuple[int, int, bytes]] = []
    for index, ev in enumerate(events):
        tick = index * TICKS_PER_BEAT
        if index in changes and (index > 0 or changes[index] != base_tempo):
            pending.append((tick, 1, _meta(0x51, struct.pack(">I", changes[index])[1:])))
        for char in ev.keys:
            pitch = pitch_of(char)
            if pitch is None:
                continue
            pending.append((tick, 3, bytes([0x90, pitch, 96])))
            pending.append((tick + note_len, 0, bytes([0x80, pitch, 0])))
        if len(pending) > max_notes * 2:
            break
    pending.sort(key=lambda item: (item[0], item[1]))             # note-offs before note-ons
    last = 0
    for tick, _order, data in pending:
        track += _vlq(max(0, tick - last)) + data
        last = tick
    track += _vlq(0) + _meta(0x2F, b"")                           # end of track

    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, TICKS_PER_BEAT)
    return header + b"MTrk" + struct.pack(">I", len(track)) + bytes(track)


def write_midi(path, song: SongData) -> None:
    """Write :func:`export_midi` to ``path`` atomically (through ``song_export``)."""
    import song_export
    song_export.atomic_write_bytes(path, export_midi(song))
