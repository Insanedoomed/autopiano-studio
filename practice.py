"""Practice mode: learn a sheet one step at a time (pure Python, no Qt).

Playback sends the sheet for you. Practice turns the sheet around: it shows the
next key (or chord), waits without a clock, and only moves on when you press it.
That makes a pasted sheet a lesson instead of a performance.

* A **step** is one sheet event that has a key the drawn 61-key piano has. Rests
  and characters with no piano key (a site's ``|`` or ``-``) are not steps, so the
  learner never waits through silence or for a key that cannot be pointed at.
* A **chord** is done when every key in it has been pressed once, in any order.
* A **wrong key** is counted and shown, but the cursor stays where it is: the
  learner can try again as often as needed.
* **Ranges** let one hard passage be practiced: ``first`` and ``last`` are the
  practice-step numbers of the whole sheet (1-based, rests not counted).

``practice_ui.PracticePage`` owns the Qt view; this module can be tested with no
display, like ``sheet_tools`` and ``midi_import``.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine import CHROMATIC, KEYMAP, parse_sheet

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_CHROMATIC_INDEX = {ch: i for i, ch in enumerate(CHROMATIC)}


def is_piano_key(text: str) -> bool:
    """True for one character that has a key on the drawn 61-key piano.

    ``KEYMAP`` also carries keys such as ``|``, ``-`` and ``;`` that playback can
    send but the piano does not draw. Practice must never ask for one of those:
    a learner cannot point at a key that is not there.
    """
    return len(text) == 1 and text in _CHROMATIC_INDEX


def note_name(key: str) -> str:
    """``'C4'`` for the key ``'c'`` (the lowest key is C2); other text is returned unchanged."""
    index = _CHROMATIC_INDEX.get(key)
    if index is None:
        return key
    return f"{_NOTE_NAMES[index % 12]}{2 + index // 12}"


def key_name(key: str) -> str:
    """How one key is shown to the learner.

    ``Space`` for a space, ``Shift+C`` for a black key (the sheet's uppercase and
    shifted-symbol keys need Shift), and the plain character for a white key.
    """
    if key == " ":
        return "Space"
    entry = KEYMAP.get(key)
    if entry is not None and entry[1]:                 # the key needs Shift
        scan = entry[0]
        for base, (other_scan, shifted) in KEYMAP.items():
            if other_scan == scan and not shifted:
                return f"Shift+{base}"
        return f"Shift+{key}"
    return key


def _piano_keys(keys: str) -> tuple[str, ...]:
    """The keys of a chord that the drawn piano has, in sheet order, with repeats removed."""
    return tuple(dict.fromkeys(key for key in keys if key in _CHROMATIC_INDEX))


@dataclass(frozen=True, slots=True)
class PracticeStep:
    """One step to learn: the piano keys it needs, in sheet order."""

    keys: tuple[str, ...]

    @property
    def size(self) -> int:
        """How many keys this step needs."""
        return len(self.keys)

    @property
    def note_text(self) -> str:
        """``C4 + E4 + G4``: the musical names of the keys."""
        return " + ".join(note_name(key) for key in self.keys)

    @property
    def key_text(self) -> str:
        """``c e g``: the computer keys to press."""
        return "  ".join(key_name(key) for key in self.keys)


@dataclass(frozen=True, slots=True)
class PressResult:
    """What one key press did to the session."""

    key: str
    correct: bool = False       # the key belongs to the current step
    repeated: bool = False      # it was already pressed for this chord
    completed: bool = False     # this press finished the step
    finished: bool = False      # the session is now complete
    wrong: bool = False         # the key is not in the step
    ignored: bool = False       # not a piano key, or the session is already finished


class PracticeSession:
    """The learner's place in a sheet and the score of the current pass."""

    def __init__(self, text: str, first: int = 1, last: int | None = None) -> None:
        steps: list[PracticeStep] = []
        for event in parse_sheet(text).events:
            keys = _piano_keys(event.keys)
            if keys:
                steps.append(PracticeStep(keys))
        self.sheet_total = len(steps)
        if steps:
            lo = min(max(1, int(first)), len(steps))
            hi = len(steps) if last is None else min(len(steps), max(lo, int(last)))
        else:
            lo = hi = 0
        self.first_step, self.last_step = lo, hi       # 1-based, inside the whole sheet
        self.steps = tuple(steps[lo - 1:hi])
        self.position = 0
        self.done: set[str] = set()
        self.correct_keys = 0
        self.wrong_keys = 0
        self.completed_steps = 0
        self.skipped_steps = 0
        self.streak = 0
        self.best_streak = 0

    # ---- what is on screen --------------------------------------------------

    @property
    def total(self) -> int:
        """Number of steps in this session (the chosen range only)."""
        return len(self.steps)

    @property
    def finished(self) -> bool:
        """True after the last step has been completed or skipped."""
        return self.position >= self.total

    @property
    def whole_sheet(self) -> bool:
        """True when this session covers every step of the sheet."""
        return (self.total > 0 and self.first_step == 1
                and self.last_step == self.sheet_total)

    @property
    def current(self) -> PracticeStep | None:
        """The step to play now, or ``None`` when the session is finished."""
        return self.steps[self.position] if not self.finished else None

    @property
    def done_keys(self) -> tuple[str, ...]:
        """Keys of the current step that are already pressed, in sheet order."""
        step = self.current
        return tuple(key for key in step.keys if key in self.done) if step else ()

    @property
    def remaining_keys(self) -> tuple[str, ...]:
        """Keys of the current step that are still needed, in sheet order."""
        step = self.current
        return tuple(key for key in step.keys if key not in self.done) if step else ()

    @property
    def step_text(self) -> str:
        """``Step 12 of 40`` (``Finished`` after the last one)."""
        return "Finished" if self.finished else f"Step {self.position + 1} of {self.total}"

    @property
    def attempted(self) -> int:
        """Correct plus wrong key presses (repeats are not counted twice)."""
        return self.correct_keys + self.wrong_keys

    @property
    def accuracy(self) -> float:
        """Share of key presses that were right, 0.0 .. 1.0 (1.0 before any press)."""
        return 1.0 if not self.attempted else self.correct_keys / self.attempted

    @property
    def accuracy_text(self) -> str:
        """``96%`` (``-`` before any press)."""
        return "-" if not self.attempted else f"{round(self.accuracy * 100)}%"

    def range_text(self) -> str:
        """``Song steps 10-30 of 200`` for a range, ``whole sheet`` for all of it."""
        if self.whole_sheet:
            return "whole sheet"
        if self.first_step == self.last_step:
            return f"Song step {self.first_step} of {self.sheet_total}"
        return f"Song steps {self.first_step}-{self.last_step} of {self.sheet_total}"

    def summary(self) -> str:
        """One line for the end of a pass."""
        parts = [f"Finished: {self.total} steps"]
        if self.attempted:                     # a pass of only skips has no accuracy to report
            parts.append(f"{self.accuracy_text} accuracy")
        parts.append(f"best streak {self.best_streak}")
        if self.skipped_steps:
            parts.append(f"{self.skipped_steps} skipped")
        if self.wrong_keys:
            parts.append(f"{self.wrong_keys} wrong keys")
        return ", ".join(parts)

    # ---- the lesson ---------------------------------------------------------

    def press(self, key: str) -> PressResult:
        """Play one key. Only the current step decides whether it is right."""
        if not is_piano_key(key):
            return PressResult(key, ignored=True)
        step = self.current
        if step is None:
            return PressResult(key, ignored=True, finished=True)
        if key not in step.keys:
            self.wrong_keys += 1
            self.streak = 0
            return PressResult(key, wrong=True)
        if key in self.done:
            return PressResult(key, correct=True, repeated=True)
        self.done.add(key)
        self.correct_keys += 1
        self.streak += 1
        self.best_streak = max(self.best_streak, self.streak)
        if all(needed in self.done for needed in step.keys):
            self.completed_steps += 1
            self._advance()
            return PressResult(key, correct=True, completed=True, finished=self.finished)
        return PressResult(key, correct=True)

    def skip(self) -> PracticeStep | None:
        """Move past the current step without counting a mistake."""
        step = self.current
        if step is None:
            return None
        self.skipped_steps += 1
        self.streak = 0
        self._advance()
        return step

    def restart(self) -> None:
        """Start the same pass again from the first step, with a fresh score."""
        self.position = 0
        self.done.clear()
        self.correct_keys = 0
        self.wrong_keys = 0
        self.completed_steps = 0
        self.skipped_steps = 0
        self.streak = 0
        self.best_streak = 0

    def _advance(self) -> None:
        self.position += 1
        self.done.clear()
