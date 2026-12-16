"""Best practice results per Library song, kept in ``practice_records.json``.

A record is written only when a whole-song pass is finished with no skipped steps
(not when it is stopped early), so the card's best score always means "I played
the whole song once".  The file is plain JSON next to the songs and a damaged
file simply starts empty; it never stops the app from opening.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

FILENAME = "practice_records.json"
FORMAT = 1
MAX_NAME = 200
MAX_RECORDS = 500


@dataclass(slots=True)
class Record:
    """The best result for one song name."""

    best_accuracy: float = 0.0
    best_streak: int = 0
    passes: int = 0
    last: str = ""

    def summary(self) -> str:
        """One short line for the Practice page."""
        accuracy = max(0.0, min(1.0, float(self.best_accuracy)))
        return (f"Best {round(accuracy * 100)}%  \u00b7  streak {self.best_streak}  "
                f"\u00b7  {self.passes} pass" + ("es" if self.passes != 1 else "")
                + (f"  \u00b7  last {self.last}" if self.last else ""))


def _number(value: object, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and abs(number) != float("inf") else default


def _count(value: object) -> int:
    return max(0, int(_number(value)))


def load(folder: Path) -> dict[str, Record]:
    """Read the records file; a missing or damaged file gives an empty dict."""
    path = Path(folder) / FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = raw.get("records") if isinstance(raw, dict) else None
    if not isinstance(items, dict):
        return {}
    records: dict[str, Record] = {}
    for name, value in list(items.items())[:MAX_RECORDS]:
        if not isinstance(name, str) or not name.strip() or not isinstance(value, dict):
            continue
        key = name.strip()[:MAX_NAME]
        records[key] = Record(
            best_accuracy=max(0.0, min(1.0, _number(value.get("best_accuracy")))),
            best_streak=_count(value.get("best_streak")),
            passes=_count(value.get("passes")),
            last=str(value.get("last") or "")[:40],
        )
    return records


def save(folder: Path, records: dict[str, Record]) -> None:
    """Write the records atomically (a half-written file is never left behind)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    items = {}
    for name, record in sorted(records.items(), key=lambda item: item[0].casefold()):
        if not name.strip():
            continue
        items[name[:MAX_NAME]] = {
            "best_accuracy": round(max(0.0, min(1.0, float(record.best_accuracy))), 4),
            "best_streak": max(0, int(record.best_streak)),
            "passes": max(0, int(record.passes)),
            "last": str(record.last or "")[:40],
        }
    text = json.dumps({"format": FORMAT, "records": items}, indent=2, ensure_ascii=False)
    fd, temp = tempfile.mkstemp(prefix=".~practice-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, folder / FILENAME)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def record_result(records: dict[str, Record], name: str, accuracy: float,
                  best_streak: int, when: str | None = None) -> Record | None:
    """Add one finished pass for ``name`` and return its updated record.

    A blank name is ignored: a pasted sheet has no stable identity, so it only
    shows the result of the pass on screen.
    """
    key = (name or "").strip()[:MAX_NAME]
    if not key:
        return None
    old = records.get(key) or Record()
    record = Record(old.best_accuracy, old.best_streak, old.passes, old.last)
    record.best_accuracy = max(record.best_accuracy, max(0.0, min(1.0, float(accuracy))))
    record.best_streak = max(record.best_streak, max(0, int(best_streak)))
    record.passes = max(0, int(record.passes)) + 1
    record.last = when or time.strftime("%Y-%m-%d")
    records[key] = record
    return record


def rename(records: dict[str, Record], old: str, new: str) -> bool:
    """Move a record to a renamed song; True when a record moved.

    If a record already exists under the new name (only possible for a leftover
    orphan), the two histories merge instead of one being lost.
    """
    old_key = (old or "").strip()[:MAX_NAME]
    new_key = (new or "").strip()[:MAX_NAME]
    if not old_key or not new_key or old_key == new_key:
        return False
    record = records.pop(old_key, None)
    if record is None:
        return False
    existing = records.get(new_key)
    if existing is not None:
        existing.passes = max(0, int(existing.passes)) + max(0, int(record.passes))
        existing.best_accuracy = max(existing.best_accuracy, record.best_accuracy)
        existing.best_streak = max(existing.best_streak, record.best_streak)
        existing.last = max(existing.last, record.last)
    else:
        records[new_key] = record
    return True


def clear(records: dict[str, Record], name: str) -> bool:
    """Forget one song's record; True when something was removed."""
    return records.pop((name or "").strip()[:MAX_NAME], None) is not None
