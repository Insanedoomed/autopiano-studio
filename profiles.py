"""Humanize profiles (pure Python, no Qt).

A profile is a named set of the humanize controls. The three built-in presets are exactly V1's
(``Balanced``, ``Flawless Robot``, ``Concert Pianist``) and, like V1, only change the two millisecond values.
Your own profiles also remember the three on/off switches. They live in ``autopiano_profiles.json``.

Per song, the header keeps (as extra lines V1 ignores): ``profile: <name>`` plus
``humanize_on`` / ``strum_on`` / ``fatigue_on`` (only written when one of them is off).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

PROFILES_FILE = "autopiano_profiles.json"
MAX_NAME = 40
MAX_MS = 500
CUSTOM = "Custom"                       # what the combo shows when the values match no profile


@dataclass(frozen=True, slots=True)
class Profile:
    """One humanize profile. ``toggles`` is ``None`` for the V1 presets (they leave the switches alone)."""

    name: str
    humanize_ms: int
    strum_ms: int
    toggles: tuple[bool, bool, bool] | None = None      # (humanize_on, strum_on, fatigue_on)

    @property
    def builtin(self) -> bool:
        return self.toggles is None


BUILTIN: tuple[Profile, ...] = (
    Profile("Balanced", 15, 10),
    Profile("Flawless Robot", 0, 0),
    Profile("Concert Pianist", 32, 22),
)


def clean_name(name: object) -> str:
    return re.sub(r"[\x00-\x1f]", "", str(name or "")).strip()[:MAX_NAME].strip()


def clamp_ms(value: object) -> int:
    try:
        return max(0, min(MAX_MS, int(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def name_error(name: str) -> str | None:
    """Why ``name`` cannot be a new profile name (``None`` if fine)."""
    clean = clean_name(name)
    if not clean:
        return "Give the profile a name."
    if clean.casefold() in {p.name.casefold() for p in BUILTIN} | {CUSTOM.casefold()}:
        return f"'{clean}' is a built-in name. Pick another one."
    return None


def load(folder: Path) -> list[Profile]:
    """The saved custom profiles (a missing or damaged file gives an empty list)."""
    path = Path(folder) / PROFILES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        items = data.get("profiles", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []
    out: list[Profile] = []
    seen: set[str] = set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        name = clean_name(it.get("name"))
        if not name or name_error(name) or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        out.append(Profile(name, clamp_ms(it.get("humanize")), clamp_ms(it.get("strum")),
                           (bool(it.get("humanize_on", True)), bool(it.get("strum_on", True)),
                            bool(it.get("fatigue_on", True)))))
    return out


def save(folder: Path, profiles: Iterable[Profile]) -> None:
    """Write the custom profiles atomically (an empty set removes the file)."""
    path = Path(folder) / PROFILES_FILE
    custom = [p for p in profiles if not p.builtin and p.toggles]
    if not custom:
        try:
            path.unlink()
        except OSError:
            pass
        return
    payload = {"format": "autopiano-profiles", "version": 1, "profiles": [
        {"name": p.name, "humanize": p.humanize_ms, "strum": p.strum_ms, "humanize_on": p.toggles[0],
         "strum_on": p.toggles[1], "fatigue_on": p.toggles[2]} for p in custom]}
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def all_profiles(custom: Iterable[Profile]) -> list[Profile]:
    """Built-ins first (V1 order), then the custom ones alphabetically."""
    return list(BUILTIN) + sorted(custom, key=lambda p: p.name.casefold())


def find(profiles: Iterable[Profile], name: str) -> Profile | None:
    low = name.casefold()
    return next((p for p in profiles if p.name.casefold() == low), None)


def match(profiles: Iterable[Profile], humanize_ms: int, strum_ms: int,
          toggles: tuple[bool, bool, bool]) -> Profile | None:
    """The profile the current controls correspond to (``None`` -> show ``Custom``)."""
    for p in profiles:
        if p.humanize_ms == humanize_ms and p.strum_ms == strum_ms and (p.toggles is None or p.toggles == toggles):
            return p
    return None


_BOOL_KEYS = ("humanize_on", "strum_on", "fatigue_on")


def to_extras(extras: dict[str, str] | None, profile: str | None,
              toggles: tuple[bool, bool, bool]) -> dict[str, str]:
    """``extras`` with the per-song humanize keys set (and removed when they are the defaults)."""
    out = dict(extras or {})
    for key in ("profile", *_BOOL_KEYS):
        out.pop(key, None)
    if profile and profile != CUSTOM:
        out["profile"] = profile
    if not all(toggles):
        for key, on in zip(_BOOL_KEYS, toggles):
            out[key] = "1" if on else "0"
    return out


def from_extras(extras: dict[str, str] | None) -> tuple[str, tuple[bool, bool, bool] | None]:
    """``(profile name or '', toggles or None)`` stored in a song's header."""
    ex = extras or {}
    name = clean_name(ex.get("profile", ""))
    if not any(k in ex for k in _BOOL_KEYS):
        return name, None
    flags = tuple(str(ex.get(k, "1")).strip().lower() not in ("0", "false", "no", "off") for k in _BOOL_KEYS)
    return name, flags  # type: ignore[return-value]
