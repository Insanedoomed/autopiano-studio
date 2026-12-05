"""Song analysis (pure Python, no Qt): difficulty, speed, range and key.

Everything is computed from the engine's own plan, so it reflects what will actually be played: Mirror Case,
octave transpose, tempo changes, chords and rests. The loop range and the random humanize / strum / fatigue
jitter are left out, so the numbers are stable.

**Difficulty score** (0-100) is a weighted sum, each part capped at 1:

====================  ======  =====================================================
part                  weight  1.0 means
====================  ======  =====================================================
peak speed            35 %    12 notes in any one second
average speed         15 %    6 notes per second over the whole song
widest chord          10 %    a chord spread over 24 semitones (two octaves)
average chord size    10 %    5 notes per chord
pitch range           10 %    48 semitones (four octaves) between lowest and highest
sharps                10 %    every note is a sharp (needs the shifted keys)
length                10 %    a song of 5 minutes or more
====================  ======  =====================================================

0-19 Beginner, 20-39 Easy, 40-59 Medium, 60-79 Hard, 80-100 Expert.

The key is estimated with the Krumhansl-Schmuckler algorithm on how often each of the 12 note names occurs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from engine import CHROMATIC, ParsedSheet, PlaySettings, build_plan, parse_sheet, step_period_s

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
LOWEST_OCTAVE = 2                         # key 1 on the 61-key layout is C2 (the lowest key)
_INDEX = {ch: i for i, ch in enumerate(CHROMATIC)}
_SHARP_PITCH_CLASSES = {1, 3, 6, 8, 10}
_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
LABELS = ((20, "Beginner"), (40, "Easy"), (60, "Medium"), (80, "Hard"), (101, "Expert"))


def note_name(index: int) -> str:
    """``0`` -> ``C2`` ... ``60`` -> ``C7`` (the 61-key layout)."""
    return f"{NOTE_NAMES[index % 12]}{LOWEST_OCTAVE + index // 12}"


def difficulty_label(score: float) -> str:
    for limit, label in LABELS:
        if score < limit:
            return label
    return LABELS[-1][1]


@dataclass(frozen=True, slots=True)
class SongAnalysis:
    """The numbers the Analysis card shows."""

    notes: int = 0                       # piano key presses (a chord of 3 counts as 3)
    steps: int = 0
    duration_s: float = 0.0
    avg_nps: float = 0.0
    peak_nps: float = 0.0
    lowest: int | None = None            # key indexes 0..60
    highest: int | None = None
    widest_chord: int = 0                # semitones between the lowest and highest key of one chord
    avg_chord_size: float = 0.0
    sharp_ratio: float = 0.0
    key: str = ""                        # e.g. "A minor"
    key_confidence: float = 0.0          # 0..1 (correlation)
    difficulty: float = 0.0
    label: str = ""

    @property
    def range_text(self) -> str:
        if self.lowest is None or self.highest is None:
            return "-"
        span = self.highest - self.lowest
        return f"{note_name(self.lowest)} to {note_name(self.highest)}  ({span} semitones)"

    @property
    def key_text(self) -> str:
        if not self.key:
            return "-"
        return self.key if self.key_confidence >= 0.5 else f"{self.key} (unclear)"


def _pearson(a, b) -> float:
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0


def estimate_key(histogram: list[float]) -> tuple[str, float]:
    """Best matching major / minor key for a 12-bin pitch-class histogram (C = 0)."""
    if sum(histogram) <= 0:
        return "", 0.0
    best, name = -2.0, ""
    for tonic in range(12):
        rotated = histogram[tonic:] + histogram[:tonic]
        for profile, mode in ((_MAJOR, "major"), (_MINOR, "minor")):
            r = _pearson(rotated, profile)
            if r > best:
                best, name = r, f"{NOTE_NAMES[tonic]} {mode}"
    return name, max(0.0, min(1.0, best))


def difficulty_score(a: SongAnalysis) -> float:
    """The 0-100 score (see the module docstring for the weights)."""
    span = (a.highest - a.lowest) if (a.lowest is not None and a.highest is not None) else 0
    parts = (
        (35, a.peak_nps / 12), (15, a.avg_nps / 6), (10, a.widest_chord / 24),
        (10, max(0.0, a.avg_chord_size - 1) / 4), (10, span / 48), (10, a.sharp_ratio),
        (10, a.duration_s / 300),
    )
    return round(sum(w * min(1.0, max(0.0, v)) for w, v in parts), 1)


def analyze(sheet: str, settings: PlaySettings, parsed: ParsedSheet | None = None) -> SongAnalysis:
    """Analyze ``sheet`` as it would be played with ``settings``.

    ``parsed`` may be passed when the caller already parsed the same sheet (it saves
    the second parse on every keystroke).
    """
    st = replace(settings, humanize_on=False, strum_on=False, fatigue_on=False,
                 loop_start_pct=0.0, loop_end_pct=100.0).normalized()
    if parsed is None:
        parsed = parse_sheet(sheet, st.dash_is_rest, st.space_is_separator)
    plan = build_plan(parsed, st)
    if not plan.steps:
        return SongAnalysis()
    starts: list[float] = []             # nominal start time of every step, seconds
    t = 0.0
    for i, _ev in enumerate(plan.steps):
        starts.append(t)
        t += step_period_s(plan.delay_at(i, st), plan.body_s[i], st.tempo_exact)
    duration = plan.duration_s(st)
    note_times: list[float] = []
    histogram = [0.0] * 12
    lowest = highest = None
    widest, chord_notes, chords, sharps, notes = 0, 0, 0, 0, 0
    for ev, start in zip(plan.steps, starts):
        idx = [_INDEX[c] for c in ev.keys if c in _INDEX]
        if not idx:
            continue
        notes += len(idx)
        note_times.extend([start] * len(idx))
        for k in idx:
            histogram[k % 12] += 1
            sharps += (k % 12) in _SHARP_PITCH_CLASSES
        lo, hi = min(idx), max(idx)
        lowest = lo if lowest is None else min(lowest, lo)
        highest = hi if highest is None else max(highest, hi)
        if len(idx) > 1:
            chords += 1
            chord_notes += len(idx)
            widest = max(widest, hi - lo)
    peak, j = 0, 0
    for i, ti in enumerate(note_times):  # busiest one-second window (two pointers)
        while note_times[j] <= ti - 1.0:
            j += 1
        peak = max(peak, i - j + 1)
    key, conf = estimate_key(histogram)
    draft = SongAnalysis(
        notes=notes, steps=len(plan.steps), duration_s=duration,
        avg_nps=notes / duration if duration > 0 else 0.0, peak_nps=float(peak), lowest=lowest, highest=highest,
        widest_chord=widest, avg_chord_size=(chord_notes / chords) if chords else 1.0,
        sharp_ratio=sharps / notes if notes else 0.0, key=key, key_confidence=conf)
    score = difficulty_score(draft)
    return replace(draft, difficulty=score, label=difficulty_label(score))
