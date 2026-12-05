"""Per-game profiles: one click switches tempo, transpose and speed to a game's needs.

A profile is ``name`` + a window-title substring + transpose + delay + speed (and an
optional theme). They live in ``autopiano_games.json`` - never in
``autopiano_profiles.json``, which belongs to the humanize profiles.

Applying only ever happens while stopped or at the start of a run: a profile can
never change the tempo under a playing sheet.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

import focus_guard

GAMES_FILE = "autopiano_games.json"
MAX_NAME = 40
MAX_TITLE = 120
MIN_DELAY, MAX_DELAY = 1, 60000
MIN_SPEED, MAX_SPEED = 0.5, 3.0
MAX_TRANSPOSE = 3


@dataclass(frozen=True, slots=True)
class GameProfile:
    """One game's settings."""

    name: str
    title: str = ""
    transpose: int = 0
    delay_ms: int | None = None
    speed: float | None = None
    theme: str = ""

    def matches(self, window_title: str) -> bool:
        return focus_guard.title_matches(self.title, window_title)


def clean_name(value: object) -> str:
    return re.sub(r"[\x00-\x1f]", "", str(value or "")).strip()[:MAX_NAME].strip()


def clamp(name: str, title: str, transpose: object, delay: object, speed: object,
          theme: str = "") -> GameProfile:
    def num(value, cast, low, high, default=None):
        try:
            return max(low, min(high, cast(value)))
        except (TypeError, ValueError):
            return default

    return GameProfile(clean_name(name), str(title or "").strip()[:MAX_TITLE],
                       num(transpose, int, -MAX_TRANSPOSE, MAX_TRANSPOSE, 0),
                       num(delay, int, MIN_DELAY, MAX_DELAY),
                       num(speed, float, MIN_SPEED, MAX_SPEED),
                       clean_name(theme))


def name_error(name: str, others: Iterable[GameProfile] = ()) -> str | None:
    """Why ``name`` cannot be used (``None`` when it can)."""
    clean = clean_name(name)
    if not clean:
        return "Give the profile a name."
    if any(p.name.casefold() == clean.casefold() for p in others):
        return f"A game profile called '{clean}' already exists."
    return None


def load(folder: Path) -> list[GameProfile]:
    """The saved profiles (a missing or damaged file gives an empty list)."""
    path = Path(folder) / GAMES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        items = data.get("games", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []
    out: list[GameProfile] = []
    seen: set[str] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        profile = clamp(item.get("name"), item.get("title", ""), item.get("transpose", 0),
                        item.get("delay_ms"), item.get("speed"), item.get("theme", ""))
        if not profile.name or profile.name.casefold() in seen:
            continue
        seen.add(profile.name.casefold())
        out.append(profile)
    return out


def save(folder: Path, profiles: Iterable[GameProfile]) -> None:
    """Write the profiles atomically (no profiles removes the file)."""
    path = Path(folder) / GAMES_FILE
    items = [p for p in profiles if p.name]
    if not items:
        try:
            path.unlink()
        except OSError:
            pass
        return
    payload = {"format": "autopiano-games", "version": 1, "games": [
        {"name": p.name, "title": p.title, "transpose": p.transpose, "delay_ms": p.delay_ms,
         "speed": p.speed, "theme": p.theme} for p in items]}
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def match(profiles: Iterable[GameProfile], window_title: str) -> GameProfile | None:
    """The profile whose title substring matches ``window_title`` (longest match wins)."""
    best: GameProfile | None = None
    for profile in profiles:
        if profile.matches(window_title):
            if best is None or len(profile.title) > len(best.title):
                best = profile
    return best


def apply(profile: GameProfile, settings):
    """``settings`` with the profile's transpose / delay / speed applied."""
    changes: dict[str, object] = {"transpose_octaves": profile.transpose}
    if profile.delay_ms:
        changes["delay_ms"] = profile.delay_ms
    if profile.speed:
        changes["speed"] = profile.speed
    return replace(settings, **changes)
