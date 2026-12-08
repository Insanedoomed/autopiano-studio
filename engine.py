"""Sheet parsing, tempo math and the playback engine.

Everything that decides *what* is played and *when* lives here:

* tempo helpers (``bpm_to_ms`` ...), AHK-compatible rounding
* the 61-key virtual-piano layout, case mirroring and a real transpose
* one shared parser that turns a sheet into an event list (used by the stats
  panel, the duration estimate, the HUD and the playback thread)
* the drift-free scheduler (absolute ``time.perf_counter`` targets)
* ``Win32Input`` (SendInput with scan codes) and ``RecordingInput`` (tests)
* ``Engine`` - the playback thread, which talks to the UI only through Qt
  signals (``EngineSignals``)

Behavioural model carried over from the AHK script
--------------------------------------------------
The AHK used ``SetKeyDelay 0,35`` with ``SendMode Event``: every ``Send`` blocked
for the 35 ms key hold *before* the following ``Sleep``. So a note step really
lasted ``35 ms + delay`` and a chord ``n * 35 ms + strum gaps + delay``; a rest
lasted just ``delay``. In **ms** mode the scheduler keeps exactly that step length
(so tuned songs sound the same) and places every step on an absolute timeline.
In **BPM** mode (``PlaySettings.tempo_exact``) the key work happens inside the
delay instead, so a step is exactly one division of the beat and the BPM you type
is the tempo you hear - the BPM printed on a sheet plays at that tempo. Humanize
and Fatigue are skipped there, so the grid stays even (they still apply in ms mode).
"""

from __future__ import annotations

import ctypes
import bisect
import math
import random
import re
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Protocol, Sequence

from PySide6.QtCore import QObject, Signal

# --------------------------------------------------------------------------
# Constants and compatibility switches
# --------------------------------------------------------------------------

KEY_HOLD_MS = 35          # SetKeyDelay 0,35 -> press duration
MIN_DELAY_MS = 25         # Max(25, ActualDelay)
MIN_DELAY_S = MIN_DELAY_MS / 1000
SUSTAIN_FACTOR = 1.25     # ApplySustainPedal multiplier
ARP_STEP_MS = 15          # ArpeggiateChord StepDelay
STRUM_MIN_MS = 2          # Random, Sl, 2, ChordHumanize
FATIGUE_MIN_MS = 3        # Random, FatigueScalar, 3, 12
FATIGUE_MAX_MS = 12
WATCHDOG_SECONDS = 20.0   # AutoRecoveryDaemon: 20000 ms with no progress
QUEUE_GAP_S = 1.0         # pause between queued tracks
START_LEAD_S = 0.03       # first step fires this long after Play
RESYNC_LATE_S = 0.200     # if a step is this late, re-anchor instead of bursting
SPIN_S = 0.0015           # final busy-wait window of the scheduler
SLEEP_SLICE_S = 0.010     # coarse sleep slice (also stop/pause latency)

#: AHK's fatigue added 3-12 ms to *every* later delay, so the tail of a song
#: slowly dragged. The port applies it as a per-step offset that does not
#: accumulate (as requested). Set True to get the old cumulative drag back.
FATIGUE_COMPOUNDS = False

#: The AHK quantizer deleted everything except letters, digits, whitespace,
#: brackets and "-", which also deletes the sharps ``! @ $ % ^ * (`` and ``|``.
#: The port keeps every playable character. Set True for the exact AHK strip.
QUANTIZER_STRIPS_SYMBOLS = False

STOPPED = "stopped"
PLAYING = "playing"
PAUSED = "paused"

# --------------------------------------------------------------------------
# Tempo math
# --------------------------------------------------------------------------


def round_half_up(value: float) -> int:
    """AHK-style ``Round()``: halves round up (Python's ``round`` is banker's)."""
    return int(math.floor(value + 0.5))


def bpm_to_ms(bpm: float, beat_div: int = 4) -> int:
    """``delay_ms = round((60000 / BPM) * (4 / beat_div))`` (AHK ``RefreshBPMCalculations``)."""
    if bpm <= 0 or beat_div <= 0:
        raise ValueError("bpm and beat_div must be positive")
    return round_half_up((60000 / bpm) * (4 / beat_div))


def ms_to_bpm(delay_ms: float, beat_div: int = 4) -> float:
    """Inverse of :func:`bpm_to_ms` (unrounded)."""
    if delay_ms <= 0 or beat_div <= 0:
        raise ValueError("delay_ms and beat_div must be positive")
    return (60000 / delay_ms) * (4 / beat_div)


#: The BPM window pieces are written in. A reading outside it is a step rate, not a tempo.
MUSICAL_BPM = (20.0, 300.0)
#: The tempo a repaired division aims at (the middle of the usual range).
DEFAULT_BPM = 120.0


def musical_division(delay_ms: float, current: int = 4, *,
                     keep_if_musical: bool = True) -> int:
    """The division that makes ``delay_ms`` read as a real tempo.

    A sheet copied from a site stores a step length but not the note value one step stands
    for. Saved with the wrong division it shows the step rate as the BPM - Rush E's 95 ms
    step reads 632 BPM at 1/4 notes, though the piece is about 158 BPM at 1/16 notes - so a
    reading outside :data:`MUSICAL_BPM` is re-read at the division closest to a normal tempo.

    ``keep_if_musical`` keeps ``current`` when its reading is already musical, so a saved
    choice is respected. A legacy file never had a division (1/4 is only the default), so it
    is read at the musical one even when the default happens to give a plausible number.
    """
    div = current if current in (4, 8, 16) else 4
    if delay_ms <= 0:
        return div
    bpm = ms_to_bpm(delay_ms, div)
    if keep_if_musical and MUSICAL_BPM[0] <= bpm <= MUSICAL_BPM[1]:
        return div
    return min((4, 8, 16),
               key=lambda d: abs(math.log2(ms_to_bpm(delay_ms, d) / DEFAULT_BPM)))


def effective_delay_ms(delay_ms: float, speed: float, sustain: bool) -> int:
    """Base delay after speed and Sustain Simulation (before jitter and clamp).

    ``Round(KeyDelay / PlaySpeed)``, then ``Round(x * 1.25)`` with sustain.
    """
    delay = round_half_up(delay_ms / speed)
    if sustain:
        delay = round_half_up(delay * SUSTAIN_FACTOR)
    return delay


def step_period_s(delay_s: float, body_s: float, exact: bool = False) -> float:
    """How long one step lasts on the timeline (never shorter than 1 ms).

    The AHK's ``Send`` blocked for the 35 ms key hold *before* the following
    ``Sleep``, so a step lasted ``key work + delay``. With ``exact`` (BPM mode)
    the key work happens *inside* the delay instead, so a step is exactly the
    delay and the BPM you type is the tempo you hear (no slower). A step still
    needs its key work plus :data:`MIN_DELAY_MS`, which only matters for chords
    faster than one can physically be typed.
    """
    period = max(delay_s, body_s + MIN_DELAY_S) if exact else body_s + delay_s
    return max(period, MIN_DELAY_S)


def format_clock(seconds: float) -> str:
    """``83.2`` -> ``'1:23'``."""
    s = max(0, int(round(seconds)))
    return f"{s // 60}:{s % 60:02d}"


# --------------------------------------------------------------------------
# Virtual piano layout, case mirroring, transpose
# --------------------------------------------------------------------------

#: The 36 natural keys, C2 .. C7, left to right.
WHITE_KEYS = "1234567890qwertyuiopasdfghjklzxcvbnm"
_NOTE_NAMES = "CDEFGAB"
_DIGIT_SHIFT = {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%",
                "6": "^", "7": "&", "8": "*", "9": "(", "0": ")"}


def _shifted_of(ch: str) -> str:
    return _DIGIT_SHIFT.get(ch, ch.upper())


def _build_layout() -> tuple[list[str], dict[int, str]]:
    chromatic: list[str] = []
    sharp_after: dict[int, str] = {}
    last = len(WHITE_KEYS) - 1
    for i, ch in enumerate(WHITE_KEYS):
        chromatic.append(ch)
        if i != last and _NOTE_NAMES[i % 7] in "CDFGA":
            sharp = _shifted_of(ch)
            sharp_after[i] = sharp
            chromatic.append(sharp)
    return chromatic, sharp_after


#: All 61 piano keys in pitch order (naturals and sharps interleaved).
CHROMATIC, SHARP_AFTER_WHITE = _build_layout()
_CHROMATIC_INDEX = {ch: i for i, ch in enumerate(CHROMATIC)}
SHARP_KEYS = "".join(SHARP_AFTER_WHITE.values())  # '!@$%^*(QWETYIOPSDGHJLZCVB'

# US-QWERTY set-1 scan codes of the unshifted keys.
_SCAN_ROWS = (
    ("1234567890-=", 0x02),
    ("qwertyuiop[]", 0x10),
    ("asdfghjkl;'", 0x1E),
    ("zxcvbnm,./", 0x2C),
)
_SCAN: dict[str, int] = {" ": 0x39, "`": 0x29, "\\": 0x2B}
for _row, _first in _SCAN_ROWS:
    for _i, _c in enumerate(_row):
        _SCAN[_c] = _first + _i
_SHIFTED_SYMBOLS = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
                    "&": "7", "*": "8", "(": "9", ")": "0", "_": "-", "+": "=",
                    "{": "[", "}": "]", "|": "\\", ":": ";", '"': "'", "~": "`",
                    "<": ",", ">": ".", "?": "/"}
SC_LSHIFT = 0x2A

#: char -> (scan code, needs Shift). "/" is never a key: the parser strips it.
KEYMAP: dict[str, tuple[int, bool]] = {c: (sc, False) for c, sc in _SCAN.items() if c != "/"}
for _c, _base in _SHIFTED_SYMBOLS.items():
    KEYMAP[_c] = (_SCAN[_base], True)
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEYMAP[_c.upper()] = (_SCAN[_c], True)


def is_playable(ch: str) -> bool:
    """True if ``ch`` can be sent as a key on the standard US layout."""
    return ch in KEYMAP


def transpose_char(ch: str, semitones: int) -> str:
    """Shift one piano key by ``semitones`` along the 61-key chromatic order.

    Characters that are not piano keys (``-``, ``|``, space ...) are returned
    unchanged. A note that would leave the range wraps by whole octaves back
    into it (pitch class is preserved) instead of being dropped or clamped.
    """
    idx = _CHROMATIC_INDEX.get(ch)
    if idx is None or semitones == 0:
        return ch
    top = len(CHROMATIC) - 1
    new = idx + semitones
    while new > top:
        new -= 12
    while new < 0:
        new += 12
    return CHROMATIC[new]


def build_key_map(invert: bool, semitones: int) -> dict[int, str]:
    """``str.translate`` table: Mirror Case first, then transpose (AHK order).

    Mirror Case only swaps a letter when the swapped letter is a piano key too:
    ``u`` has no black key above it, so ``U`` is a dead key. Such a note is kept
    as it is instead of being turned into a key the game (and the site) ignores.
    """
    table: dict[int, str] = {}
    chars = set(KEYMAP) | set(CHROMATIC)
    for ch in chars:
        out = ch
        if invert and ch.isascii() and ch.isalpha():
            swapped = ch.swapcase()
            if swapped in _CHROMATIC_INDEX:
                out = swapped
        out = transpose_char(out, semitones)
        if out != ch:
            table[ord(ch)] = out
    return table


def invert_case(text: str) -> str:
    """Mirror Case: swap the case of piano keys only, leave everything else alone."""
    return text.translate(build_key_map(True, 0))


def transpose_text(text: str, semitones: int) -> str:
    """Transpose every piano key in ``text`` by ``semitones``."""
    return text.translate(build_key_map(False, semitones))


# --------------------------------------------------------------------------
# Parsing (one parser for stats, estimate, HUD and playback)
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Event:
    """One timed step of a sheet.

    ``keys`` are the characters to press (``''`` for a timed rest).
    ``start``/``end`` index the cleaned text, ``src_start``/``src_end`` the
    text exactly as typed in the editor (used for the playing highlight).
    """

    keys: str
    start: int
    end: int
    src_start: int
    src_end: int

    @property
    def is_rest(self) -> bool:
        return not self.keys

    @property
    def is_chord(self) -> bool:
        return len(self.keys) > 1


@dataclass(frozen=True, slots=True)
class ParsedSheet:
    """Result of :func:`parse_sheet`."""

    cleaned: str
    events: tuple[Event, ...]


def clean_with_map(text: str, space_is_separator: bool = False) -> tuple[str, list[int]]:
    """Strip CR, LF, ``/`` and ``.`` and remember where each kept char came from.

    ``/`` and ``.`` are separators, never keys or rests: sites such as
    sheetmusicgo.com write a group of notes as ``3.0.W.r.``, so a dot must not
    become a silent step (that would stretch the song by one step per note).
    With ``space_is_separator`` the spaces go too: a sheet copied from the
    *rendered* page of such a site has a space where the dot was.
    """
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text):
        if ch in "\r\n/." or (space_is_separator and ch == " "):
            continue
        out.append(ch)
        idx.append(i)
    return "".join(out), idx


def tokenize(cleaned: str) -> list[tuple[int, int]]:
    """Split cleaned text into token spans.

    ``[...]`` up to the *first* ``]`` is one chord token (AHK lazy regex
    ``\\[.*\\]``); a ``[`` with no later ``]`` and everything else is a
    single-character token.
    """
    spans: list[tuple[int, int]] = []
    pos, n = 0, len(cleaned)
    while pos < n:
        if cleaned[pos] == "[":
            close = cleaned.find("]", pos + 1)
            if close != -1:
                spans.append((pos, close + 1))
                pos = close + 1
                continue
        spans.append((pos, pos + 1))
        pos += 1
    return spans


def parse_sheet(text: str, dash_is_rest: bool = False,
                space_is_separator: bool = False) -> ParsedSheet:
    """Parse a sheet into events.

    Mirrors the AHK loop: ``Keys := Trim(token, "[]")``; empty or a lone space
    is a timed rest. Characters with no key on the US layout are dropped (a
    step made only of them is a silent timed step, as in the AHK). With
    ``dash_is_rest`` the ``-`` character produces no keypress. ``/`` and ``.``
    are stripped before tokenizing, so they only separate notes; with
    ``space_is_separator`` so is every space (a site's dots copied as spaces).
    """
    cleaned, src_map = clean_with_map(text, space_is_separator)
    events: list[Event] = []
    for start, end in tokenize(cleaned):
        keys = cleaned[start:end].strip("[]")
        if keys not in ("", " "):
            keys = "".join(c for c in keys if c in KEYMAP and not (dash_is_rest and c == "-"))
        if keys == " ":
            keys = ""
        events.append(Event(keys, start, end, src_map[start], src_map[end - 1] + 1))
    return ParsedSheet(cleaned, tuple(events))


@dataclass(frozen=True, slots=True)
class SheetStats:
    """Note and chord counters shown in the statistics panel."""

    notes: int
    chords: int


def sheet_stats(events: Iterable[Event]) -> SheetStats:
    """Count notes (every pressed key) and chords (steps with >1 key)."""
    notes = chords = 0
    for ev in events:
        n = len(ev.keys)
        if n > 1:
            chords += 1
        notes += n
    return SheetStats(notes, chords)


def quantize_sheet(text: str, strip_symbols: bool | None = None) -> str:
    """Intelligent Chord Quantizer.

    Collapses runs of spaces, removes empty chords ``[ ]`` and strips clutter.
    By default every playable character (including the sharps) is kept; with
    ``strip_symbols`` (or ``QUANTIZER_STRIPS_SYMBOLS``) the exact AHK
    behaviour is used.
    """
    if strip_symbols is None:
        strip_symbols = QUANTIZER_STRIPS_SYMBOLS
    out = re.sub(r" {2,}", " ", text)
    out = re.sub(r"\[\s*\]", "", out)
    if strip_symbols:
        return re.sub(r"[^a-zA-Z0-9\s\[\]\-]", "", out)
    return "".join(c for c in out if c in KEYMAP or c.isspace() or c in "[]")


def scrubber_text(cleaned: str, start: int, end: int) -> str:
    """Rolling scrubber line: 12 chars before, ``>current<``, 15 chars after."""
    return f"{cleaned[max(0, start - 12):start]} >{cleaned[start:end]}< {cleaned[end:end + 15]}"


# --------------------------------------------------------------------------
# Settings, plan, estimate
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlaySettings:
    """Everything the engine needs, snapshotted when Play is pressed."""

    delay_ms: int = 120
    speed: float = 1.0
    humanize_on: bool = True
    humanize_ms: int = 15
    strum_on: bool = True
    strum_ms: int = 10
    fatigue_on: bool = True
    sustain: bool = False
    arpeggio: bool = False
    polyphony: int = 8
    invert_case: bool = False
    transpose_octaves: int = 0
    dash_is_rest: bool = False
    #: Spaces only separate notes (a site's dots copied as spaces), so no rest is played.
    space_is_separator: bool = False
    loop_start_pct: float = 0.0
    loop_end_pct: float = 100.0
    # (sheet offset, delay_ms) pairs: from that character on, steps use that base delay.
    tempo_changes: tuple[tuple[int, int], ...] = ()
    #: BPM mode: a step lasts exactly one division of the beat (the key hold is not added and
    #: Humanize / Fatigue are skipped, so the grid is metronomic).
    tempo_exact: bool = False
    #: Swing fraction (0..0.6) for ms mode: the first step of each pair waits longer and the
    #: second starts sooner. BPM mode ignores it because the exact grid is the point there.
    swing: float = 0.0
    #: How long a key is held before it is released. Typing a key needs the 35 ms hold; Preview
    #: plays a synth, so it uses 0 and a step is exactly the delay the tempo controls show.
    key_hold_ms: int = KEY_HOLD_MS

    def normalized(self) -> "PlaySettings":
        """Clamp every field to a sane range."""
        return replace(
            self,
            delay_ms=max(1, int(self.delay_ms)),
            speed=min(3.0, max(0.5, float(self.speed))),
            humanize_ms=max(0, int(self.humanize_ms)),
            strum_ms=max(0, int(self.strum_ms)),
            polyphony=max(1, int(self.polyphony)),
            transpose_octaves=max(-3, min(3, int(self.transpose_octaves))),
            loop_start_pct=min(100.0, max(0.0, float(self.loop_start_pct))),
            loop_end_pct=min(100.0, max(0.0, float(self.loop_end_pct))),
            tempo_changes=tuple(sorted((max(0, int(o)), max(1, int(d))) for o, d in self.tempo_changes)),
            tempo_exact=bool(self.tempo_exact),
            swing=min(0.6, max(0.0, float(self.swing))),
            key_hold_ms=max(0, min(200, int(self.key_hold_ms))),
        )


@dataclass(frozen=True, slots=True)
class Job:
    """One track to play: a title, its sheet text and its settings."""

    title: str
    sheet: str
    settings: PlaySettings
    from_editor: bool = True


def _limited_keys(keys: str, st: PlaySettings) -> str:
    """Apply Polyphony (only chords are limited, like ``A_Index <= MaxPolyphonyVoices``)."""
    return keys[: st.polyphony] if len(keys) > 1 else keys


def _gap_bounds_s(st: PlaySettings) -> tuple[float, float]:
    """(min, max) seconds between consecutive notes of one chord."""
    if st.arpeggio:
        return ARP_STEP_MS / 1000, ARP_STEP_MS / 1000
    if st.strum_on and st.strum_ms > 0:
        lo, hi = sorted((STRUM_MIN_MS, st.strum_ms))
        return lo / 1000, hi / 1000
    return 0.0, 0.0


def step_body_s(keys: str, st: PlaySettings) -> float:
    """Nominal (expected) duration of a step's key work, excluding the delay."""
    n = len(_limited_keys(keys, st))
    if n == 0:
        return 0.0
    lo, hi = _gap_bounds_s(st)
    return n * st.key_hold_ms / 1000 + (n - 1) * (lo + hi) / 2


@dataclass(slots=True)
class Plan:
    """A sheet prepared for playback (events transformed and range-limited)."""

    title: str
    steps: tuple[Event, ...]
    body_s: tuple[float, ...]
    suffix_body_s: tuple[float, ...]   # suffix_body_s[i] = sum(body_s[i:]); len n + 1
    cleaned: str                       # cleaned + transformed text (scrubber source)
    total_steps: int                   # steps in the whole sheet
    first_step: int                    # index of steps[0] in the whole sheet
    step_delay_ms: tuple[int, ...] = ()    # per-step base delay (tempo changes and/or swing)
    delay_suffix_ms: tuple[int, ...] = ()  # delay_suffix_ms[i] = sum(step_delay_ms[i:]); len n + 1
    _delay_cache_key: tuple[float, bool] | None = field(default=None, repr=False, compare=False)
    _delay_cache_s: tuple[float, ...] = field(default=(), repr=False, compare=False)
    _exact_cache_key: tuple[float, bool] | None = field(default=None, repr=False, compare=False)
    _exact_cache_s: tuple[float, ...] = field(default=(), repr=False, compare=False)

    def delay_at(self, i: int, st: PlaySettings, speed: float | None = None) -> float:
        """Delay after step ``i``: the global delay, or that step's own base delay."""
        if not self.step_delay_ms:
            return self.delay_s(st, speed)
        d = effective_delay_ms(self.step_delay_ms[i], st.speed if speed is None else speed, st.sustain)
        return max(MIN_DELAY_MS, d) / 1000

    def _delay_total_s(self, i: int, st: PlaySettings, speed: float | None) -> float:
        """The delay of steps ``i..end``: each step's own with tempo changes, else the global one."""
        if self.step_delay_ms:
            speed_now = st.speed if speed is None else speed
            key = (speed_now, st.sustain)
            if self._delay_cache_key != key or len(self._delay_cache_s) != len(self.steps) + 1:
                sums = [0.0] * (len(self.steps) + 1)
                total = 0.0
                for j in range(len(self.steps) - 1, -1, -1):
                    d = effective_delay_ms(self.step_delay_ms[j], speed_now, st.sustain)
                    total += max(MIN_DELAY_MS, d) / 1000
                    sums[j] = total
                self._delay_cache_key = key
                self._delay_cache_s = tuple(sums)
            return self._delay_cache_s[i]
        return (len(self.steps) - i) * self.delay_s(st, speed)

    def delay_s(self, st: PlaySettings, speed: float | None = None) -> float:
        """Clamped delay after each step, in seconds."""
        d = effective_delay_ms(st.delay_ms, st.speed if speed is None else speed, st.sustain)
        return max(MIN_DELAY_MS, d) / 1000

    def exact_period_s(self, i: int, st: PlaySettings, speed: float | None = None) -> float:
        """Step ``i`` on the exact tempo grid: its delay, with the key work inside it."""
        return step_period_s(self.delay_at(i, st, speed), self.body_s[i], exact=True)

    def _exact_total_s(self, i: int, st: PlaySettings, speed: float | None) -> float:
        """Exact-grid length of steps ``i..end`` with the speed-adjusted delay and key work."""
        if not self.steps:
            return 0.0
        speed_now = st.speed if speed is None else speed
        key = (speed_now, st.sustain)
        if self._exact_cache_key != key or len(self._exact_cache_s) != len(self.steps) + 1:
            sums = [0.0] * (len(self.steps) + 1)
            total = 0.0
            for j in range(len(self.steps) - 1, -1, -1):
                total += step_period_s(self.delay_at(j, st, speed_now), self.body_s[j], exact=True)
                sums[j] = total
            self._exact_cache_key = key
            self._exact_cache_s = tuple(sums)
        return self._exact_cache_s[i]

    def duration_s(self, st: PlaySettings, speed: float | None = None) -> float:
        """Estimated length: rests, chord/strum time, speed and delay included."""
        if st.tempo_exact and self.steps:
            return self._exact_total_s(0, st, speed)
        return self.suffix_body_s[0] + self._delay_total_s(0, st, speed)

    def remaining_s(self, i: int, st: PlaySettings, speed: float | None = None) -> float:
        """Estimated time left when step ``i`` starts."""
        if st.tempo_exact and self.steps:
            return self._exact_total_s(i, st, speed)
        return self.suffix_body_s[i] + self._delay_total_s(i, st, speed)


def loop_slice(n: int, start_pct: float, end_pct: float) -> tuple[int, int]:
    """Step range for Loop Start % / Loop End % (``(0, 0)`` if empty)."""
    s = min(100.0, max(0.0, start_pct))
    e = min(100.0, max(0.0, end_pct))
    # A step belongs to the range if its start position lies in [start, end):
    # consecutive ranges (0-50, 50-100) partition the sheet with no overlap or gap.
    lo = int(math.ceil(n * s / 100 - 1e-9))
    hi = min(n, int(math.ceil(n * e / 100 - 1e-9)))
    return (lo, hi) if hi > lo else (0, 0)


def build_plan(parsed: ParsedSheet, st: PlaySettings, title: str = "") -> Plan:
    """Apply Mirror Case / transpose, cut the loop range and precompute timing."""
    st = st.normalized()
    table = build_key_map(st.invert_case, st.transpose_octaves * 12)
    events = parsed.events
    lo, hi = loop_slice(len(events), st.loop_start_pct, st.loop_end_pct)
    steps: list[Event] = []
    for ev in events[lo:hi]:
        keys = ev.keys.translate(table) if table and ev.keys else ev.keys
        steps.append(Event(keys, ev.start, ev.end, ev.src_start, ev.src_end))
    body = tuple(step_body_s(ev.keys, st) for ev in steps)
    suffix = [0.0] * (len(body) + 1)
    for i in range(len(body) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + body[i]
    cleaned = parsed.cleaned.translate(table) if table else parsed.cleaned
    plan = Plan(title, tuple(steps), body, tuple(suffix), cleaned, len(events), lo)
    if st.tempo_changes and steps:
        offsets = [o for o, _d in st.tempo_changes]
        per_step: list[int] = []
        for ev in steps:                       # the last tempo change at or before the step wins
            k = bisect.bisect_right(offsets, ev.src_start) - 1
            per_step.append(st.tempo_changes[k][1] if k >= 0 else st.delay_ms)
    elif steps and (st.tempo_exact or st.swing > 0):
        per_step = [st.delay_ms] * len(steps)   # kept per step for swing and/or the estimates
    else:
        per_step = []
    if per_step and st.swing > 0 and not st.tempo_exact:
        # A swung pair normally lasts 2 x the step: the first step waits longer, the second
        # starts sooner. The 25 ms floor can make the fast step longer at extreme settings.
        # Applying it to the per-step delays keeps tempo marks intact.
        per_step = [max(MIN_DELAY_MS,
                        round(d * (1.0 + st.swing if i % 2 == 0 else 1.0 - st.swing)))
                    for i, d in enumerate(per_step)]
    if per_step:
        tail = [0] * (len(per_step) + 1)
        for i in range(len(per_step) - 1, -1, -1):
            tail[i] = tail[i + 1] + per_step[i]
        plan.step_delay_ms, plan.delay_suffix_ms = tuple(per_step), tuple(tail)
    return plan


def estimate_duration_s(parsed: ParsedSheet, st: PlaySettings) -> float:
    """Convenience wrapper used by the stats panel."""
    return build_plan(parsed, st).duration_s(st.normalized())


def fit_length_bpm(steps: int, seconds: float, st: PlaySettings,
                   beat_div: int = 4) -> tuple[float, int]:
    """BPM and base delay that make ``steps`` steps last ``seconds``.

    Speed and Sustain shorten or stretch the played step, so they are undone here
    and the returned delay is the one the Tempo card holds. Rounded to 0.01 BPM
    like the Target BPM field, and clamped to what that field accepts.
    """
    if steps <= 0 or seconds <= 0:
        raise ValueError("steps and seconds must be positive")
    played_ms = seconds * 1000.0 / steps          # how long each step has to last
    base_ms = played_ms * st.speed
    if st.sustain:
        base_ms /= SUSTAIN_FACTOR
    bpm = min(9999.0, max(1.0, round(ms_to_bpm(max(1.0, base_ms), beat_div), 2)))
    return bpm, bpm_to_ms(bpm, beat_div)


# --------------------------------------------------------------------------
# Input backends
# --------------------------------------------------------------------------


class InputBackend(Protocol):
    """Where the engine sends its keys."""

    def key_down(self, ch: str) -> bool: ...
    def key_up(self, ch: str) -> None: ...
    def release_all(self) -> None: ...


class RecordingInput:
    """Test/dry-run backend that records ``(perf_counter, 'down'|'up', char)``."""

    def __init__(self) -> None:
        self.log: list[tuple[float, str, str]] = []
        self.gates: list[tuple[float, float]] = []
        self.deadlines: list[float | None] = []
        self._down: set[str] = set()

    def set_note_seconds(self, seconds: float, deadline: float | None = None) -> None:
        self.gates.append((time.perf_counter(), seconds))
        self.deadlines.append(deadline)

    def key_down(self, ch: str) -> bool:
        if ch not in KEYMAP:
            return False
        self._down.add(ch)
        self.log.append((time.perf_counter(), "down", ch))
        return True

    def key_up(self, ch: str) -> None:
        if ch in self._down:
            self._down.discard(ch)
            self.log.append((time.perf_counter(), "up", ch))

    def release_all(self) -> None:
        for ch in list(self._down):
            self.key_up(ch)


if sys.platform == "win32":
    from ctypes import wintypes

    _ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", _ULONG_PTR)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _INPUT_KEYBOARD = 1
    _KEYEVENTF_KEYUP = 0x0002
    _KEYEVENTF_SCANCODE = 0x0008


class Win32Input:
    """SendInput with scan codes. No admin rights needed (but see README: UIPI)."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("Win32Input is only available on Windows")
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
        self._user32.SendInput.restype = wintypes.UINT
        self._down: dict[str, bool] = {}

    def _send(self, items: Sequence[tuple[int, bool]]) -> None:
        """Send ``(scan_code, is_keyup)`` pairs as one atomic SendInput batch."""
        arr = (_INPUT * len(items))()
        for i, (scan, up) in enumerate(items):
            arr[i].type = _INPUT_KEYBOARD
            arr[i].ki = _KEYBDINPUT(0, scan, _KEYEVENTF_SCANCODE | (_KEYEVENTF_KEYUP if up else 0),
                                    0, 0)
        self._user32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))

    def key_down(self, ch: str) -> bool:
        entry = KEYMAP.get(ch)
        if entry is None:
            return False
        scan, shift = entry
        self._down[ch] = shift
        self._send(([(SC_LSHIFT, False)] if shift else []) + [(scan, False)])
        return True

    def key_up(self, ch: str) -> None:
        entry = KEYMAP.get(ch)
        if entry is None:
            return
        scan, shift = entry
        self._down.pop(ch, None)
        self._send([(scan, True)] + ([(SC_LSHIFT, True)] if shift else []))

    def release_all(self) -> None:
        for ch in list(self._down):
            self.key_up(ch)
        self._send([(SC_LSHIFT, True)])


def _boost_timing() -> Callable[[], None]:
    """1 ms timer resolution + slightly higher thread priority; returns an undo callable."""
    if sys.platform != "win32":
        return lambda: None
    try:
        winmm = ctypes.WinDLL("winmm")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentThread.restype = wintypes.HANDLE
        kernel32.SetThreadPriority.argtypes = (wintypes.HANDLE, ctypes.c_int)
        kernel32.GetThreadPriority.argtypes = (wintypes.HANDLE,)
        winmm.timeBeginPeriod(1)
        handle = kernel32.GetCurrentThread()
        old = kernel32.GetThreadPriority(handle)
        kernel32.SetThreadPriority(handle, 1)  # THREAD_PRIORITY_ABOVE_NORMAL

        def undo() -> None:
            kernel32.SetThreadPriority(handle, old)
            winmm.timeEndPeriod(1)

        return undo
    except Exception:  # pragma: no cover - best effort only
        return lambda: None


# --------------------------------------------------------------------------
# Engine -> UI payloads and signals
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlayInfo:
    """Sent once per track when it starts."""

    title: str
    plan: Plan
    settings: PlaySettings
    track_index: int
    track_count: int
    from_editor: bool


@dataclass(frozen=True, slots=True)
class StepInfo:
    """Sent each time a step fires. Times are ``time.perf_counter`` values."""

    index: int
    total: int
    t_fire: float
    t_next: float
    elapsed_s: float
    remaining_s: float
    notes_played: int
    nps: float
    delay_ms: int          # effective delay (speed and sustain applied)
    speed: float
    keys: str
    avg_late_ms: float
    max_late_ms: float


class EngineSignals(QObject):
    """Qt signals emitted from the playback thread (queued to the UI thread)."""

    started = Signal(object)        # PlayInfo
    step = Signal(object)           # StepInfo
    keys = Signal(str, float)       # characters pressed, perf_counter time
    state_changed = Signal(str)     # STOPPED / PLAYING / PAUSED
    finished = Signal(str)          # completed / stopped / watchdog / error / empty
    message = Signal(str)


class PlaybackClock:
    """UI-side interpolation between ``StepInfo`` anchors (UI thread only).

    Gives smooth elapsed / remaining / progress values for the HUD and the
    main window without extra signals, and freezes while paused.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.state = STOPPED
        self.info: PlayInfo | None = None
        self.step: StepInfo | None = None
        self._frozen_at: float | None = None
        self._shift = 0.0

    def on_started(self, info: PlayInfo) -> None:
        self.info, self.step = info, None
        self._shift, self._frozen_at = 0.0, None
        if self.state == STOPPED:          # a stale STOPPED may have raced a quick restart
            self.state = PLAYING

    def on_step(self, step: StepInfo) -> None:
        self.step = step
        self._shift = 0.0
        if self.state == STOPPED:
            self.state = PLAYING
        if self.state == PAUSED:
            self._frozen_at = time.perf_counter()

    def on_state(self, state: str) -> None:
        now = time.perf_counter()
        if state == PAUSED and self.state == PLAYING:
            self._frozen_at = now
        elif state == PLAYING and self.state == PAUSED and self._frozen_at is not None:
            self._shift += now - self._frozen_at
            self._frozen_at = None
        elif state == STOPPED:
            self.reset()
            return
        self.state = state

    def _dt(self) -> float:
        if self.step is None:
            return 0.0
        now = self._frozen_at if self._frozen_at is not None else time.perf_counter()
        return max(0.0, now - (self.step.t_fire + self._shift))

    def elapsed(self) -> float:
        return 0.0 if self.step is None else self.step.elapsed_s + self._dt()

    def remaining(self) -> float:
        return 0.0 if self.step is None else max(0.0, self.step.remaining_s - self._dt())

    def fraction(self) -> float:
        """0..1 progress through the current step (drives the lane scroll)."""
        if self.step is None:
            return 0.0
        span = max(1e-6, self.step.t_next - self.step.t_fire)
        return min(1.0, self._dt() / span)

    def progress(self) -> float:
        """0..1 progress through the played range."""
        if self.step is None or self.step.total <= 0:
            return 0.0
        return min(1.0, (self.step.index + self.fraction()) / self.step.total)


# --------------------------------------------------------------------------
# The playback engine
# --------------------------------------------------------------------------


class Engine:
    """Plays jobs on a dedicated thread with an absolute-time scheduler.

    The UI never touches input: it calls :meth:`start`, :meth:`stop`,
    :meth:`toggle_pause` and :meth:`set_speed` and listens to ``signals``.
    """

    def __init__(self, backend: InputBackend, signals: EngineSignals | None = None) -> None:
        self.signals = signals or EngineSignals()
        self._input = backend
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._paused = False
        self._state = STOPPED
        self._gen = 0
        self._thread: threading.Thread | None = None
        self._speed = 1.0
        self._beat_t = time.perf_counter()
        self._rng = random.Random()
        #: Checked before every key: may a key be sent right now? ``None`` means always.
        self.guard: Callable[[], bool] | None = None

    # ---- public control (any thread) -----------------------------------

    @property
    def state(self) -> str:
        return self._state

    def start(self, jobs: Sequence[Job], repeat: bool = False) -> bool:
        """Start playing ``jobs`` in order. Returns False if busy or empty."""
        if not jobs:
            return False
        with self._lock:
            if self._state != STOPPED:
                return False
            self._gen += 1
            gen = self._gen
            self._stop.clear()
            self._paused = False
            self._resume.set()
            self._state = PLAYING
            self._speed = jobs[0].settings.normalized().speed
            self._beat()
        self.signals.state_changed.emit(PLAYING)
        self._thread = threading.Thread(target=self._run, args=(gen, tuple(jobs), repeat),
                                        name="AutoPianoPlayback", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        """Ask the playback thread to stop (it releases all keys itself)."""
        self._stop.set()
        self._resume.set()

    @property
    def backend(self) -> InputBackend:
        """Where keys are sent (can be swapped while stopped, e.g. for the audio preview)."""
        return self._input

    @backend.setter
    def backend(self, backend: InputBackend) -> None:
        with self._lock:
            if self._state == STOPPED:
                self._input = backend

    def set_paused(self, paused: bool) -> bool:
        """Pause or resume explicitly; a no-op if already so or stopped. True if it changed.

        The change happens atomically under the lock (two callers cannot double-toggle).
        """
        with self._lock:
            if self._state == STOPPED or self._paused == paused:
                return False
            state = self._set_paused_locked(paused)
        self.signals.state_changed.emit(state)
        return True

    def toggle_pause(self) -> bool:
        """Pause or resume. Returns True if the engine is now paused."""
        with self._lock:
            if self._state == STOPPED:
                return False
            state = self._set_paused_locked(not self._paused)
        self.signals.state_changed.emit(state)
        return state == PAUSED

    def _set_paused_locked(self, paused: bool) -> str:
        """Apply a pause or resume while ``_lock`` is held; returns the new state."""
        self._paused = paused
        if paused:
            self._resume.clear()
            self._state = PAUSED
        else:
            self._resume.set()
            self._state = PLAYING
        return self._state

    def set_speed(self, speed: float) -> None:
        """Live speed change; takes effect from the next step."""
        self._speed = min(3.0, max(0.5, float(speed)))

    def heartbeat_age(self) -> float:
        """Seconds since the playback thread last made progress (0 if idle/paused)."""
        if self._state != PLAYING:
            return 0.0
        return time.perf_counter() - self._beat_t

    def force_reset(self) -> None:
        """Watchdog: abandon a stuck run and return to STOPPED immediately."""
        with self._lock:
            if self._state == STOPPED:
                return
            self._gen += 1                 # the old thread's signals are ignored from now on
            self._state = STOPPED
            self._paused = False
        self._stop.set()
        self._resume.set()
        threading.Thread(target=self._input.release_all, daemon=True).start()
        self.signals.state_changed.emit(STOPPED)
        self.signals.finished.emit("watchdog")

    def join(self, timeout: float | None = None) -> None:
        """Wait for the playback thread (used by tests and on exit)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    # ---- internals (playback thread) -----------------------------------

    def _beat(self) -> None:
        self._beat_t = time.perf_counter()

    def _alive(self, gen: int) -> bool:
        return gen == self._gen and not self._stop.is_set()

    def _wait_until(self, target: float, pausable: bool) -> float | None:
        """Sleep until ``target`` (perf_counter time).

        Coarse ``sleep`` in <=10 ms slices, then a busy-wait for the last
        ~1.5 ms. Returns the seconds spent paused (callers shift their
        timeline by it) or ``None`` if a stop was requested.
        """
        shifted = 0.0
        while True:
            if self._stop.is_set():
                return None
            if pausable and self._paused:
                t_pause = time.perf_counter()
                while self._paused and not self._stop.is_set():
                    self._resume.wait(0.05)
                if self._stop.is_set():
                    return None
                spent = time.perf_counter() - t_pause
                shifted += spent
                target += spent
                continue
            now = time.perf_counter()
            self._beat_t = now
            remaining = target - now
            if remaining <= 0:
                return shifted
            if remaining > SPIN_S:
                time.sleep(min(remaining - SPIN_S, SLEEP_SLICE_S))
            else:
                while time.perf_counter() < target:
                    pass
                return shifted

    def _press_step(self, keys: str, st: PlaySettings, t_fire: float,
                    on_first: Callable[[], None]) -> tuple[float, int] | None:
        """Send one step. Returns (release time of the last key, keys pressed) or ``None``."""
        notes = _limited_keys(keys, st)
        if not notes:
            on_first()
            return t_fire, 0
        lo, hi = _gap_bounds_s(st)
        t_note = t_fire
        last_up = t_fire
        pressed = 0
        hold = st.key_hold_ms / 1000
        for idx, ch in enumerate(notes):
            if idx > 0 and self._wait_until(t_note, pausable=False) is None:
                return None
            if self.guard is not None and not self.guard():
                return last_up, pressed        # the game lost the focus: drop the rest of the chord
            if not self._input.key_down(ch):
                continue
            pressed += 1
            t_down = time.perf_counter()
            if idx == 0:
                on_first()
            self.signals.keys.emit(ch, t_down)
            alive = self._wait_until(t_down + hold, pausable=False) is not None
            self._input.key_up(ch)
            last_up = time.perf_counter()
            if not alive:
                return None
            if hi > lo:
                gap = self._rng.randint(round(lo * 1000), round(hi * 1000)) / 1000
            else:
                gap = lo
            t_note = t_note + hold + gap
        return last_up, pressed

    def _play_plan(self, gen: int, plan: Plan, st: PlaySettings, nominal: float) -> float | None:
        """Play one plan. Returns the nominal end time, or ``None`` if stopped."""
        steps = plan.steps
        n = len(steps)
        half = n / 2.0
        prev_end = 0.0
        t_track = nominal
        paused_total = 0.0
        notes_played = 0
        late_sum = late_max = 0.0
        for i, ev in enumerate(steps):
            if not self._alive(gen):
                return None
            delay_s = plan.delay_at(i, st, self._speed)
            body_s = plan.body_s[i]
            jitter = 0.0
            if i > 0 and not st.tempo_exact:   # BPM mode is metronomic: no human drift
                if st.humanize_on and st.humanize_ms > 0:
                    jitter += self._rng.randint(-st.humanize_ms, st.humanize_ms) / 1000
                if st.fatigue_on and (i + 1) > half:
                    fatigue = self._rng.randint(FATIGUE_MIN_MS, FATIGUE_MAX_MS) / 1000
                    if FATIGUE_COMPOUNDS:
                        nominal += fatigue
                    else:
                        jitter += fatigue
            target = nominal + jitter
            if i > 0:
                target = max(target, prev_end + MIN_DELAY_S)
            spent = self._wait_until(target, pausable=True)
            if spent is None or not self._alive(gen):
                return None
            nominal += spent
            target += spent
            paused_total += spent
            t_fire = time.perf_counter()
            late = max(0.0, t_fire - target)
            if late > RESYNC_LATE_S:          # e.g. the PC stalled: do not burst-catch-up
                nominal += late
            late_sum += late
            late_max = max(late_max, late)
            t_next = nominal + (plan.exact_period_s(i, st, self._speed) if st.tempo_exact
                                else body_s + delay_s)
            n_keys = len(_limited_keys(ev.keys, st))
            info_keys = ev.keys

            def on_first(i=i, t_fire=t_fire, t_next=t_next, n_keys=n_keys, keys=info_keys,
                         delay_s=delay_s, spent_total=paused_total) -> None:
                elapsed = max(0.0, t_fire - t_track - spent_total)
                played = notes_played + n_keys
                self.signals.step.emit(StepInfo(
                    index=i, total=n, t_fire=t_fire, t_next=t_next, elapsed_s=elapsed,
                    remaining_s=plan.remaining_s(i, st, self._speed),
                    notes_played=played, nps=(played / elapsed) if elapsed > 0.25 else 0.0,
                    delay_ms=round(delay_s * 1000), speed=self._speed, keys=keys,
                    avg_late_ms=late_sum / (i + 1) * 1000, max_late_ms=late_max * 1000))

            # The input backend needs the current step length before the first
            # key, not after it: tempo marks and queue tracks would otherwise
            # start with the previous step's gate.
            setter = getattr(self._input, "set_note_seconds", None)
            if callable(setter):
                setter(step_period_s(delay_s, body_s, st.tempo_exact), t_next)
            result = self._press_step(ev.keys, st, t_fire, on_first)
            if result is None:
                return None
            end, pressed = result
            notes_played += pressed
            prev_end = end
            nominal = t_next
        spent = self._wait_until(nominal, pausable=True)   # let the last delay ring out
        return None if spent is None else nominal + spent

    def _run(self, gen: int, jobs: tuple[Job, ...], repeat: bool) -> None:
        undo_boost = _boost_timing()
        reason = "completed"
        try:
            prepared: list[tuple[Job, Plan, PlaySettings]] = []
            for job in jobs:
                st = job.settings.normalized()
                plan = build_plan(parse_sheet(job.sheet, st.dash_is_rest, st.space_is_separator),
                                  st, job.title)
                if plan.steps:
                    prepared.append((job, plan, st))
                else:
                    self.signals.message.emit(f"Skipped '{job.title}': nothing to play in range.")
            if not prepared:
                reason = "empty"
                return
            nominal = time.perf_counter() + START_LEAD_S
            running = True
            while running:
                for ti, (job, plan, st) in enumerate(prepared):
                    if not self._alive(gen):
                        running = False
                        break
                    if len(prepared) > 1:
                        self._speed = st.speed   # queued tracks bring their own speed
                    info = PlayInfo(job.title, plan, st, ti, len(prepared), job.from_editor)
                    if gen == self._gen:
                        self.signals.started.emit(info)
                    end = self._play_plan(gen, plan, st, nominal)
                    if end is None:
                        running = False
                        break
                    nominal = end
                    if ti < len(prepared) - 1:
                        nominal += QUEUE_GAP_S
                        if self._wait_until(nominal, pausable=True) is None:
                            running = False
                            break
                if running and not repeat:
                    break
            if not self._alive(gen) or self._stop.is_set():
                reason = "stopped"
        except Exception as exc:  # keep the app alive, report it
            reason = "error"
            if gen == self._gen:
                self.signals.message.emit(f"Playback error: {exc!r}")
        finally:
            try:
                self._input.release_all()
            finally:
                undo_boost()
                with self._lock:
                    current = gen == self._gen
                    if current:
                        self._state = STOPPED
                        self._paused = False
                if current:
                    self.signals.state_changed.emit(STOPPED)
                    self.signals.finished.emit(reason)

