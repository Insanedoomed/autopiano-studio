"""Layout modes: Full Studio, Compact and the tiny Mini Player (pure Python, no Qt).

A *mode* decides window size limits, whether the sidebar shows labels, how
tight the spacing is (``density``) and whether the Play page's side panel is
pinned open or tucked behind a *Tune* button.
"""

from __future__ import annotations

from dataclasses import dataclass

from tokens import COMPACT_DENSITY, clamp_scale


@dataclass(frozen=True, slots=True)
class ModeSpec:
    """Everything that differs between layout modes."""

    key: str
    label: str
    icon: str
    min_size: tuple[int, int]        # px at 100 % UI scale
    default_size: tuple[int, int]
    sidebar_expanded: bool
    density: float
    drawer_pinned: bool              # Play side panel always open (Full) or behind "Tune"
    show_chips: bool                 # hotkey key caps in the page header


MODES: dict[str, ModeSpec] = {
    "full": ModeSpec("full", "Full Studio", "layout_full", (1040, 680), (1240, 800),
                     True, 1.0, True, True),
    "compact": ModeSpec("compact", "Compact", "layout_compact", (720, 520), (880, 640),
                        False, COMPACT_DENSITY, False, False),
    "mini": ModeSpec("mini", "Mini Player", "layout_mini", (380, 76), (380, 76),
                     False, COMPACT_DENSITY, False, False),
}
MODE_KEYS = tuple(MODES)
DEFAULT_MODE = "full"
MINI_SIZE = MODES["mini"].default_size      # logical px at 100 % scale


def valid_mode(value: object) -> str:
    """``value`` if it names a layout mode, else ``'full'``."""
    return value if isinstance(value, str) and value in MODES else DEFAULT_MODE


def main_mode(value: object) -> str:
    """The windowed mode to return to (Mini falls back to Full)."""
    mode = valid_mode(value)
    return DEFAULT_MODE if mode == "mini" else mode


def fit_size(mode: str, scale: float, avail: tuple[int, int],
             size: tuple[int, int] | None = None) -> tuple[int, int]:
    """Window size for ``mode``: ``size`` (or the default) clamped to the mode's
    minimum (scaled) and to the available screen area."""
    spec = MODES[valid_mode(mode)]
    s = clamp_scale(scale)
    min_w = min(round(spec.min_size[0] * s), avail[0])
    min_h = min(round(spec.min_size[1] * s), avail[1])
    w, h = size if size is not None else (round(spec.default_size[0] * s),
                                          round(spec.default_size[1] * s))
    return max(min_w, min(int(w), avail[0])), max(min_h, min(int(h), avail[1]))
