"""Design tokens: the one place where spacing, radius, type and motion are decided.

Pure Python (no Qt) so it can be tested without a display. Every size in the UI
is derived from here, so there are no stray hard-coded pixel values:

* **Spacing** follows an 8 px grid. ``Metrics.sp(1)`` is one grid unit (8 px),
  ``sp(0.5)`` the half step (4 px), ``sp(3)`` is 24 px ...
* **Type scale** is a fixed set of roles (``display`` ... ``caption``).
* **Radius** comes from the user's corner-rounding slider (0-15) and is turned
  into a small hierarchy (controls < cards < pills).
* **Scale** is the UI-scale multiplier (75 % - 200 %). ``Metrics`` is immutable;
  changing scale, density or rounding creates a new ``Metrics``.
"""

from __future__ import annotations

from dataclasses import dataclass

GRID = 8                                   # px, the base spacing unit

#: Windows ships Segoe UI; Inter / DejaVu are only fallbacks for other systems.
FONT_UI: tuple[str, ...] = ("Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue",
                            "Arial", "DejaVu Sans")
FONT_MONO: tuple[str, ...] = ("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New")

#: Font size in px at 100 % scale, by role.
TYPE_SCALE: dict[str, int] = {
    "display": 22,    # page titles
    "title": 15,      # card titles, song title
    "body": 13,       # default text
    "small": 12,      # secondary text, buttons
    "caption": 11,    # hints, diagnostics, key caps
    "mono": 13,       # numbers in monospace
    "editor": 15,     # sheet editor
}

#: Control heights in px at 100 % scale, regular density.
CONTROL_H: dict[str, int] = {"sm": 24, "md": 32, "lg": 40, "xl": 48}

#: Icon edge lengths in px at 100 % scale.
ICON_PX: dict[str, int] = {"sm": 14, "md": 18, "lg": 22, "xl": 28}

#: Animation durations in ms.
MOTION_MS: dict[str, int] = {"fast": 120, "base": 180, "slow": 260, "theme": 240}

MIN_SCALE = 0.75
MAX_SCALE = 2.0
SCALE_STEPS: tuple[float, ...] = (0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)
DEFAULT_RADIUS = 6
RADIUS_MIN, RADIUS_MAX = 0, 15
COMPACT_DENSITY = 0.75                     # spacing factor of the Compact layout


def clamp_scale(value: float) -> float:
    """Clamp a UI-scale value to 0.75 .. 2.0 (NaN and junk become 1.0)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 1.0
    if v != v:
        return 1.0
    return min(MAX_SCALE, max(MIN_SCALE, v))


def auto_scale(logical_height: int) -> float:
    """UI scale for \"Auto\", from the primary screen's *logical* height in px.

    Windows display scaling already shrinks the logical size (a 4K screen at
    150 % reports 1440), so only screens that are still huge in logical pixels
    - e.g. 4K at 100 % - get a boost.
    """
    if logical_height <= 1440:
        return 1.0
    if logical_height <= 1800:
        return 1.25
    if logical_height <= 2400:
        return 1.5
    return 2.0


def clamp_radius(value: int) -> int:
    """Clamp the corner-rounding slider value to 0 .. 15."""
    try:
        return max(RADIUS_MIN, min(RADIUS_MAX, int(value)))
    except (TypeError, ValueError):
        return DEFAULT_RADIUS


@dataclass(frozen=True, slots=True)
class Metrics:
    """All pixel values for the current scale, density and corner rounding."""

    scale: float = 1.0
    density: float = 1.0          # 1.0 regular, ``COMPACT_DENSITY`` for the Compact layout
    radius: int = DEFAULT_RADIUS

    def sp(self, units: float) -> int:
        """Spacing in px for ``units`` grid steps (0.5 = 4 px, 1 = 8 px ...)."""
        return max(0, round(units * GRID * self.scale * self.density))

    def px(self, value: float) -> int:
        """Scale a raw pixel value (for things that are not spacing, e.g. widths)."""
        return round(value * self.scale)

    def fs(self, role: str) -> int:
        """Font size in px for a type-scale ``role``."""
        return max(8, round(TYPE_SCALE[role] * self.scale))

    def h(self, size: str = "md") -> int:
        """Control height in px (compact density trims 4 px from the default)."""
        base = CONTROL_H[size]
        if self.density < 1.0 and size in ("md", "lg"):
            base -= 4
        return round(base * self.scale)

    def icon(self, size: str = "md") -> int:
        """Icon edge length in px."""
        return max(10, round(ICON_PX[size] * self.scale))

    def r(self, kind: str = "control") -> int:
        """Corner radius in px: ``control`` < ``card`` ; ``pill`` is fully round."""
        base = clamp_radius(self.radius)
        if kind == "pill":
            return 999
        if kind == "card":
            return round(base * 1.5) if base else 0
        if kind == "chip":
            return min(base, 6) * max(1, round(self.scale))
        return round(base * self.scale)

    def ms(self, name: str = "base") -> int:
        """Animation duration in ms."""
        return MOTION_MS[name]
