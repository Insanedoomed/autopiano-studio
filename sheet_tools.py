"""Sheet editing helpers (pure Python, no Qt), all built on the engine's own parser.

Every character of a sheet is a timed step (a space is a rest); only line breaks
and ``/`` are ignored by the parser. These tools respect that:

* :func:`classify_sheet` colours characters by *exactly* what the parser does with them.
* :func:`format_steps` only ever changes line breaks, so playback cannot change
  (``clean_with_map(format_steps(t, n))`` equals ``clean_with_map(t)``).
* :func:`transpose_text` (engine) wraps out-of-range notes by whole octaves;
  :func:`count_wrapped` tells you how many notes that affected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine import CHROMATIC, KEYMAP, SHARP_KEYS, WHITE_KEYS, clean_with_map, tokenize

# Span kinds, in the order the editor documents them.
NOTE = "note"                  # natural piano key
SHARP = "sharp"                # sharp / black piano key
BRACKET = "bracket"            # [ or ] that opens / closes a chord
REST = "rest"                  # a space outside a chord: a timed rest step
DASH = "dash"                  # '-' key
DASH_REST = "dash_rest"        # '-' while "Treat '-' as rest" is on
AUX = "aux"                    # other playable key (space inside a chord, | _ ; ...)
BAD = "bad"                    # no key on the US layout: a silent timed step
STRAY = "stray"                # a [ with no closing ] or a lone ]: a silent timed step
SEPARATOR = "separator"        # '/', ignored by the parser
KINDS = (NOTE, SHARP, BRACKET, REST, DASH, DASH_REST, AUX, BAD, STRAY, SEPARATOR)


@dataclass(frozen=True, slots=True)
class Span:
    """``[start, end)`` of the text as typed, its kind, and whether it is inside a chord."""

    start: int
    end: int
    kind: str
    in_chord: bool = False


def char_kind(ch: str, dash_is_rest: bool = False, in_chord: bool = False) -> str:
    """What one character means to the parser."""
    if ch in WHITE_KEYS:
        return NOTE
    if ch in SHARP_KEYS:
        return SHARP
    if ch == "-":
        return DASH_REST if dash_is_rest else DASH
    if ch == " " and not in_chord:
        return REST
    if ch in KEYMAP:
        return AUX
    return BAD


def classify_sheet(text: str, dash_is_rest: bool = False,
                   space_is_separator: bool = False) -> list[Span]:
    """Classify every character the parser keeps (positions are indexes into ``text``).

    Characters the parser strips (line breaks) get no span; ``/`` and ``.`` get a
    ``separator`` span, and so does every space when ``space_is_separator`` is on.
    Neighbouring characters of the same kind are merged.
    """
    spans: list[Span] = []
    cleaned, src_map = clean_with_map(text, space_is_separator)

    def add(pos: int, kind: str, in_chord: bool) -> None:
        if spans and spans[-1].kind == kind and spans[-1].in_chord == in_chord and spans[-1].end == pos:
            spans[-1] = Span(spans[-1].start, pos + 1, kind, in_chord)
        else:
            spans.append(Span(pos, pos + 1, kind, in_chord))

    for start, end in tokenize(cleaned):
        is_chord = end - start >= 2 and cleaned[start] == "["
        if is_chord:
            add(src_map[start], BRACKET, False)
            for i in range(start + 1, end - 1):
                add(src_map[i], char_kind(cleaned[i], dash_is_rest, True), True)
            add(src_map[end - 1], BRACKET, False)
        else:
            ch = cleaned[start]
            kind = STRAY if ch in "[]" else char_kind(ch, dash_is_rest)
            add(src_map[start], kind, False)
    for i, ch in enumerate(text):
        if ch in "/." or (space_is_separator and ch == " "):
            spans.append(Span(i, i + 1, SEPARATOR))
    spans.sort(key=lambda s: s.start)
    return spans


def step_count(text: str) -> int:
    """Number of timed steps in ``text`` (every token, rests included)."""
    return len(tokenize(clean_with_map(text)[0]))


def format_steps(text: str, per_line: int) -> str:
    """Reflow ``text`` so each line holds ``per_line`` steps.

    Only line breaks change: spaces (rests), ``/`` and every note stay exactly
    where they are, so the song plays identically. Existing line breaks are
    replaced by the new ones.
    """
    per_line = max(1, int(per_line))
    cleaned, src_map = clean_with_map(text)
    tokens = tokenize(cleaned)
    if not tokens:
        return ""
    pieces: list[str] = []
    for i, (start, _end) in enumerate(tokens):
        begin = 0 if i == 0 else src_map[start]          # the first piece also keeps any leading '/'
        stop = src_map[tokens[i + 1][0]] if i + 1 < len(tokens) else len(text)
        pieces.append(re.sub(r"[\r\n]", "", text[begin:stop]))
    lines = ["".join(pieces[i:i + per_line]) for i in range(0, len(pieces), per_line)]
    return "\n".join(lines)


def count_wrapped(text: str, semitones: int) -> int:
    """How many piano keys in ``text`` would leave the 61-key range (and so wrap by octaves)."""
    if semitones == 0:
        return 0
    top = len(CHROMATIC) - 1
    index = {ch: i for i, ch in enumerate(CHROMATIC)}
    return sum(1 for ch in text if ch in index and not 0 <= index[ch] + semitones <= top)


# ---- find / replace ----------------------------------------------------------


def find_all(text: str, needle: str, case_sensitive: bool = False) -> list[tuple[int, int]]:
    """Non-overlapping ``(start, end)`` matches of ``needle`` (empty needle: none)."""
    if not needle:
        return []
    flags = 0 if case_sensitive else re.IGNORECASE
    return [(m.start(), m.end()) for m in re.finditer(re.escape(needle), text, flags)]


def replace_all(text: str, needle: str, replacement: str, case_sensitive: bool = False
                ) -> tuple[str, int]:
    """Replace every match; returns ``(new_text, count)``."""
    if not needle:
        return text, 0
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.subn(re.escape(needle), lambda _m: replacement, text, flags=flags)
