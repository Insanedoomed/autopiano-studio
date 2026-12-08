"""Feel helpers: tap tempo and swing (pure Python, no Qt).

Kept apart from the UI so the timing rules are tested without a window: the engine owns
playback, this module only turns tap timestamps into a BPM and describes the swing range.
"""

from __future__ import annotations

import statistics

MAX_TAPS = 8
MAX_GAP_S = 2.0
MAX_SWING = 60                      # percent, at the Tempo card's ceiling


def tap_tempo(times: list[float]) -> float | None:
    """Median BPM from tap timestamps, or ``None`` until there are two usable taps.

    Only the last eight taps count. A pause longer than two seconds is a new attempt and
    is ignored (the UI clears the taps when the pause happens), and non-positive gaps are
    skipped. Rounded to 0.01 BPM like the Target BPM field.
    """
    taps = [float(t) for t in times][-MAX_TAPS:]
    intervals = [b - a for a, b in zip(taps, taps[1:]) if 0.0 < b - a <= MAX_GAP_S]
    if not intervals:
        return None
    return round(60.0 / statistics.median(intervals), 2)


def swing_percent(value: object) -> float:
    """A saved or typed swing value clamped to the 0-60 % range."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:                     # NaN
        return 0.0
    return min(float(MAX_SWING), max(0.0, number))
