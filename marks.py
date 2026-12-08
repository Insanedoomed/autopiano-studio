"""Tempo changes and bookmarks inside a song (pure Python, no Qt).

They are stored in the song's **header** as one extra line (``marks: ...``), never inside the sheet, so
the sheet text is untouched and V1 reads the file exactly as before (V1 keeps unknown header lines).

A mark is anchored to a *character offset* in the sheet text; the offsets are re-anchored to the same
notes when the sheet is formatted, transposed, quantized or replaced (``remap_for_text_change``), and
clamped to the text when the song loads and when it is saved. Playback maps an offset to a step
through the engine's own ``src_start`` (see ``engine.build_plan``).

Header format (one line)::

    marks: t@532=120.5;b@120=Chorus%20one

``t@<offset>=<bpm>`` is a tempo change (BPM at the song's beat division), ``b@<offset>=<label>`` a
bookmark. Labels are percent-encoded. Garbage entries are skipped, never fatal.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from typing import Iterable
from urllib.parse import quote, unquote

from engine import bpm_to_ms, clean_with_map, tokenize

TEMPO = "tempo"
BOOKMARK = "bookmark"
KEY = "marks"                      # the header key
MAX_MARKS = 200
MAX_LABEL = 60
MIN_BPM, MAX_BPM = 10.0, 3000.0
_CODES = {"t": TEMPO, "b": BOOKMARK}


@dataclass(frozen=True, slots=True)
class Mark:
    """One mark. ``bpm`` is only used by tempo changes, ``label`` mostly by bookmarks."""

    kind: str
    offset: int
    label: str = ""
    bpm: float = 0.0


def clean_label(label: object) -> str:
    """A short single-line label."""
    text = " ".join(str(label or "").split())
    return text[:MAX_LABEL].strip()


def clamp_bpm(bpm: float) -> float:
    return min(MAX_BPM, max(MIN_BPM, float(bpm)))


def tempo(offset: int, bpm: float, label: str = "") -> Mark:
    return Mark(TEMPO, max(0, int(offset)), clean_label(label), round(clamp_bpm(bpm), 2))


def bookmark(offset: int, label: str) -> Mark:
    return Mark(BOOKMARK, max(0, int(offset)), clean_label(label) or "Bookmark")


def normalize(marks: Iterable[Mark], text_length: int | None = None) -> list[Mark]:
    """Sorted, de-duplicated (one tempo and one bookmark per offset), offsets clamped to the text."""
    out: dict[tuple[str, int], Mark] = {}
    for m in marks:
        off = max(0, int(m.offset))
        if text_length is not None:
            off = min(off, text_length)
        out[(m.kind, off)] = replace(m, offset=off)
    ordered = sorted(out.values(), key=lambda m: (m.offset, m.kind))
    return ordered[:MAX_MARKS]


# ---- header encoding -----------------------------------------------------------------


def encode(marks: Iterable[Mark]) -> str:
    """The value of the ``marks:`` header line (empty string when there are no marks)."""
    parts = []
    for m in normalize(marks):
        if m.kind == TEMPO:
            parts.append(f"t@{m.offset}={m.bpm:g}" + (f"~{quote(m.label, safe='')}" if m.label else ""))
        else:
            parts.append(f"b@{m.offset}={quote(m.label, safe='')}")
    return ";".join(parts)


def decode(value: object) -> list[Mark]:
    """Parse a ``marks:`` value; anything malformed is ignored."""
    marks: list[Mark] = []
    for part in str(value or "").split(";"):
        head, _, body = part.strip().partition("=")
        letter, _, off = head.partition("@")
        kind = _CODES.get(letter.strip())
        try:
            offset = int(off)
        except ValueError:
            continue
        if kind is None or offset < 0:
            continue
        if kind == TEMPO:
            num, _, label = body.partition("~")
            try:
                bpm = float(num)
            except ValueError:
                continue
            if bpm != bpm or bpm < MIN_BPM or bpm > MAX_BPM:
                continue
            marks.append(Mark(TEMPO, offset, clean_label(unquote(label)), round(bpm, 2)))
        else:
            marks.append(Mark(BOOKMARK, offset, clean_label(unquote(body)) or "Bookmark"))
    return normalize(marks)


def from_extras(extras: dict[str, str] | None) -> list[Mark]:
    """Marks stored in a song's header extras."""
    return decode((extras or {}).get(KEY, ""))


def rescale(marks: Iterable[Mark], old_div: int, new_div: int) -> list[Mark]:
    """The same marks read at another beat division, each tempo keeping its step delay.

    A tempo change is a quarter-note BPM at the song's division, and
    ``bpm_to_ms(bpm, div) = 60000 / bpm * 4 / div``. Moving 1/4 -> 1/16 therefore divides
    every tempo by four and leaves every mark's delay exactly as it was.
    """
    marks = list(marks)
    if old_div == new_div or old_div <= 0 or new_div <= 0:
        return normalize(marks)
    factor = old_div / new_div
    out = []
    for m in marks:
        if m.kind == TEMPO:
            bpm = min(MAX_BPM, max(MIN_BPM, round(m.bpm * factor, 2)))
            out.append(replace(m, bpm=bpm))
        else:
            out.append(m)
    return normalize(out)


def to_extras(extras: dict[str, str] | None, marks: Iterable[Mark]) -> dict[str, str]:
    """A copy of ``extras`` with the ``marks`` line set (removed when there are no marks)."""
    out = dict(extras or {})
    value = encode(marks)
    if value:
        out[KEY] = value
    else:
        out.pop(KEY, None)
    return out


# ---- following edits ---------------------------------------------------------------------


def shift_marks(marks: list[Mark], pos: int, removed: int, added: int) -> list[Mark]:
    """Move marks after an edit that replaced ``removed`` characters at ``pos`` with ``added``.

    A mark at or before ``pos`` stays; a mark after the edit moves by the length difference; a mark
    inside the removed text collapses to ``pos``.
    """
    out = []
    for m in marks:
        o = m.offset
        if added and not removed:
            if o >= pos:                                # typing before the mark moves its note right
                o += added
        elif o > pos:
            o = o + added - removed if o >= pos + removed else pos
        out.append(replace(m, offset=max(0, o)))
    return normalize(out)


def remap_for_text_change(marks: list[Mark], old: str, new: str) -> list[Mark]:
    """Re-anchor marks when the text was rewritten (format, transpose, quantize, replace).

    Marks follow their *step* (the n-th token), so reflowing lines or transposing keeps every mark on
    the same note. If the number of steps changed (quantize), they follow the same relative position.
    """
    if not marks:
        return []
    old_clean, old_map = clean_with_map(old)
    new_clean, new_map = clean_with_map(new)
    old_tokens, new_tokens = tokenize(old_clean), tokenize(new_clean)
    if not old_tokens or not new_tokens:
        return normalize([replace(m, offset=0) for m in marks], len(new))
    out = []
    for m in marks:
        idx = next((i for i, (s, _e) in enumerate(old_tokens) if old_map[s] >= m.offset),
                   len(old_tokens))
        if len(old_tokens) != len(new_tokens):
            idx = round(idx * len(new_tokens) / len(old_tokens))
        if idx >= len(new_tokens):
            out.append(replace(m, offset=len(new)))
        else:
            out.append(replace(m, offset=new_map[new_tokens[idx][0]]))
    return normalize(out, len(new))


# ---- playback --------------------------------------------------------------------------


def tempo_changes_for(marks: Iterable[Mark], beat_div: int, start: int = 0,
                      end: int | None = None) -> tuple[tuple[int, int], ...]:
    """``(offset, delay_ms)`` pairs for ``PlaySettings.tempo_changes``.

    For a part of the sheet (``start`` .. ``end``; play-from-cursor / selection) offsets are made relative
    to ``start`` and the tempo already in effect at ``start`` is carried in at offset 0.
    """
    tempos = [m for m in normalize(marks) if m.kind == TEMPO]
    carried = [m for m in tempos if m.offset <= start]
    inside = [m for m in tempos if m.offset > start and (end is None or m.offset < end)]
    result: list[tuple[int, int]] = []
    if carried:
        result.append((0, bpm_to_ms(carried[-1].bpm, beat_div)))
    for m in inside:
        result.append((max(0, m.offset - start), bpm_to_ms(m.bpm, beat_div)))
    return tuple(result)


def token_starts(text: str, space_is_separator: bool = False) -> list[int]:
    """The character offset where each step's token starts (one pass, for many marks)."""
    cleaned, src_map = clean_with_map(text, space_is_separator)
    return [src_map[s] for s, _e in tokenize(cleaned)]


def step_index_at(text: str, offset: int, space_is_separator: bool = False) -> int:
    """Number of steps before ``offset`` (so the first step is 0).

    ``space_is_separator`` must match the sheet's reading: a space is a rest step when off
    (the default) and only a gap between notes when on, so the step numbers line up with
    what the player actually counts.
    """
    return bisect_left(token_starts(text, space_is_separator), offset)


def fraction_at(text: str, offset: int, space_is_separator: bool = False) -> float:
    """Where ``offset`` falls along the song (0..1), by steps."""
    cleaned, _map = clean_with_map(text, space_is_separator)
    total = len(tokenize(cleaned))
    return 0.0 if total == 0 else min(1.0, step_index_at(text, offset, space_is_separator) / total)


def bookmarks(marks: Iterable[Mark]) -> list[Mark]:
    return [m for m in normalize(marks) if m.kind == BOOKMARK]


def tempos(marks: Iterable[Mark]) -> list[Mark]:
    return [m for m in normalize(marks) if m.kind == TEMPO]
