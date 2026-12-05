"""HUD geometry, variants and size presets (pure Python, no Qt).

Keeping the layout maths out of the painter makes it testable and keeps the
paint code short. A *variant* decides which parts of the HUD exist:

* ``full`` - title, state chip, tempo/time readout, progress, note lane, keyboard (V1 look)
* ``bar``  - one slim row: title, time, state chip and a progress line
* ``keys`` - the 61-key keyboard only (plus a thin progress line)
* ``roll`` - a tall falling-note roll above a short keyboard

All rectangles are ``(x, y, w, h)`` tuples in widget pixels.
"""

from __future__ import annotations

from dataclasses import dataclass

VARIANTS = ("full", "bar", "keys", "roll")
VARIANT_LABELS = {"full": "Full", "bar": "Bar", "keys": "Keys", "roll": "Roll"}
SIZE_PRESETS = ("S", "M", "L", "XL")
DEFAULT_VARIANT = "full"

#: (width, height) of each preset. ``full`` / ``M`` is the V1 default size.
PRESET_SIZES: dict[str, dict[str, tuple[int, int]]] = {
    "full": {"S": (560, 240), "M": (780, 310), "L": (1040, 400), "XL": (1320, 500)},
    "bar": {"S": (420, 52), "M": (560, 60), "L": (760, 72), "XL": (980, 88)},
    "keys": {"S": (520, 110), "M": (780, 150), "L": (1040, 200), "XL": (1320, 250)},
    "roll": {"S": (420, 380), "M": (560, 520), "L": (700, 680), "XL": (880, 860)},
}
MIN_SIZES: dict[str, tuple[int, int]] = {
    "full": (520, 220), "bar": (300, 44), "keys": (320, 80), "roll": (320, 260)}

FADE_ATTACK_S = 0.03      # a pressed key reaches full brightness this fast
FADE_HOLD_S = 0.05        # ... stays there (V1 HOLD_GLOW_S) ...
FADE_DECAY_S = 0.35       # ... then eases out (V1 FADE_S)

Rect = tuple[float, float, float, float]


def valid_variant(name: object) -> str:
    """``name`` if it is a known variant, else the default."""
    return name if isinstance(name, str) and name in VARIANTS else DEFAULT_VARIANT


def clamp_size(variant: str, w: int, h: int) -> tuple[int, int]:
    """Clamp a requested size to the variant's minimum."""
    mw, mh = MIN_SIZES[valid_variant(variant)]
    return max(mw, int(w)), max(mh, int(h))


def preset_size(variant: str, preset: str) -> tuple[int, int]:
    """Pixel size of ``preset`` for ``variant`` (unknown presets fall back to ``M``)."""
    sizes = PRESET_SIZES[valid_variant(variant)]
    return sizes.get(preset, sizes["M"])


def preset_for_size(variant: str, w: int, h: int, tol: int = 3) -> str:
    """Name of the preset that matches ``(w, h)`` within ``tol`` px, else ``'Custom'``."""
    for name, (pw, ph) in PRESET_SIZES[valid_variant(variant)].items():
        if abs(pw - w) <= tol and abs(ph - h) <= tol:
            return name
    return "Custom"


def key_alpha(age_s: float) -> float:
    """Brightness (0..1) of a key ``age_s`` seconds after it was pressed.

    A short attack so the highlight does not pop, a hold, then an ease-out
    fade (the V1 fade was linear).
    """
    if age_s < 0:
        return 0.0
    if age_s < FADE_ATTACK_S:
        t = age_s / FADE_ATTACK_S
        return t * (2 - t)
    if age_s <= FADE_HOLD_S:
        return 1.0
    t = (age_s - FADE_HOLD_S) / FADE_DECAY_S
    return 0.0 if t >= 1.0 else (1.0 - t) ** 2


def fade_total_s() -> float:
    """Seconds until a key highlight has fully faded."""
    return FADE_HOLD_S + FADE_DECAY_S


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def scale_factor(variant: str, w: float, h: float) -> float:
    """Text and padding scale ``k`` for a HUD size (1.0 at the preset-``M`` size)."""
    v = valid_variant(variant)
    if v == "full":
        return _clamp(min(w / 780, h / 310), 0.8, 1.8)
    if v == "bar":
        return _clamp(h / 60, 0.8, 1.8)
    if v == "keys":
        return _clamp(min(w / 780, h / 150), 0.7, 1.8)
    return _clamp(min(w / 560, h / 520), 0.75, 1.8)


@dataclass(frozen=True, slots=True)
class HudLayout:
    """Rectangles of every HUD part (``None`` when the variant has no such part)."""

    variant: str
    w: float
    h: float
    k: float
    pad: float
    header: Rect | None
    readout: Rect | None
    progress: Rect | None
    lane: Rect | None
    keys: Rect | None
    aux: Rect | None
    rows: int


def compute_layout(variant: str, w: float, h: float) -> HudLayout:
    """Place every part of ``variant`` in a ``w`` x ``h`` window."""
    v = valid_variant(variant)
    k = scale_factor(v, w, h)
    pad = 10 * k
    aux_w = 40 * k
    header = readout = progress = lane = keys = aux = None
    rows = 0
    if v == "full":
        head_h, info_h = 24 * k, 18 * k
        kb_h = max(56 * k, min(110 * k, h * 0.30))
        keys = (pad, h - pad - kb_h, w - 2 * pad - aux_w, kb_h)
        aux = (keys[0] + keys[2] + 6 * k, keys[1], aux_w - 6 * k, kb_h)
        header = (pad, pad, w - 2 * pad, head_h)
        readout = (pad, pad + head_h, w - 2 * pad, info_h)
        progress = (pad, pad + head_h + info_h + 4 * k, w - 2 * pad, 5 * k)
        top = progress[1] + progress[3] + 8 * k
        lane = (pad, top, w - 2 * pad, max(0.0, keys[1] - top - 4 * k))
        rows = 16
    elif v == "bar":
        pad = 8 * k
        bar_h = 4 * k
        progress = (pad, h - pad * 0.75 - bar_h, w - 2 * pad, bar_h)
        header = (pad, pad * 0.5, w - 2 * pad, max(0.0, progress[1] - pad * 0.5 - 2 * k))
    elif v == "keys":
        pad = 8 * k
        prog_h = 3 * k
        progress = (pad, pad, w - 2 * pad, prog_h)
        top = pad + prog_h + 4 * k
        kb_h = max(0.0, h - top - pad)
        keys = (pad, top, w - 2 * pad - aux_w * 0.9, kb_h)
        aux = (keys[0] + keys[2] + 5 * k, top, aux_w * 0.9 - 5 * k, kb_h)
    else:  # roll
        head_h = 20 * k
        header = (pad, pad, w - 2 * pad, head_h)
        progress = (pad, pad + head_h + 2 * k, w - 2 * pad, 3 * k)
        kb_h = _clamp(h * 0.14, 44 * k, 84 * k)
        keys = (pad, h - pad - kb_h, w - 2 * pad - aux_w, kb_h)
        aux = (keys[0] + keys[2] + 6 * k, keys[1], aux_w - 6 * k, kb_h)
        top = progress[1] + progress[3] + 6 * k
        lane = (pad, top, w - 2 * pad, max(0.0, keys[1] - top - 4 * k))
        rows = int(_clamp(round(lane[3] / (20 * k)), 10, 40))
    return HudLayout(v, w, h, k, pad, header, readout, progress, lane, keys, aux, rows)
