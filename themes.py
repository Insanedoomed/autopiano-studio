"""Themes: palettes, per-theme HUD skins, JSON import/export and custom themes.

The first nine skins are copied 1:1 from ``Modules/UI_Skins.ahk``
(``GetSkinColors``) and keep their exact hex values. AHK colours are
``0xRRGGBB``; they are stored here as ``#rrggbb`` strings. Field meaning is
unchanged:

* ``bg_main``        - window background (AHK ``BgMain``)
* ``bg_input``       - edits / lists / panels (AHK ``BgInput``)
* ``text_primary``   - titles (AHK ``TextPrimary``)
* ``text_secondary`` - labels and edit text (AHK ``TextSecondary``)
* ``accent``         - highlighted values (AHK ``Accent``)

V2 adds optional fields (all have defaults, so a five-colour ``Theme`` still
works): ``accent2`` (second gradient stop), ``glow``, ``light``, ``hc``
(high contrast) and ``hud`` (a :class:`HudSkin`). Everything else the UI needs
(card surface, borders, hover colours, text on accent ...) is derived from
those by :func:`derive_palette`, so a theme stays a handful of colours.

This module is pure Python (no Qt) so it can be unit-tested anywhere.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable

NOTE_STYLES = ("block", "pill", "bar", "glow", "outline")
THEME_FORMAT = "autopiano-theme"
THEME_VERSION = 1
CUSTOM_DIR = "Custom_Themes"
MAX_NAME = 40
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


# --------------------------------------------------------------------------
# Colour maths
# --------------------------------------------------------------------------


def normalize_hex(value: object) -> str | None:
    """``'#ABC'`` / ``'aabbcc'`` -> ``'#aabbcc'``; ``None`` if it is not a colour."""
    if not isinstance(value, str):
        return None
    m = _HEX_RE.match(value.strip())
    if not m:
        return None
    digits = m.group(1).lower()
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return "#" + digits


def _rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(a: str, b: str, t: float) -> str:
    """Linear blend of two ``#rrggbb`` colours; ``t=0`` is ``a``, ``t=1`` is ``b``."""
    ar, ag, ab = _rgb(a)
    br, bg, bb = _rgb(b)
    t = max(0.0, min(1.0, t))
    return "#{:02x}{:02x}{:02x}".format(
        round(ar + (br - ar) * t), round(ag + (bg - ag) * t), round(ab + (bb - ab) * t))


def luminance(color: str) -> float:
    """WCAG relative luminance (0 black .. 1 white)."""
    def lin(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(color)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(a: str, b: str) -> float:
    """WCAG contrast ratio between two colours (1 .. 21)."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def ensure_contrast(fg: str, bg: str, minimum: float) -> str:
    """Nudge ``fg`` towards white/black until it reaches ``minimum`` contrast on ``bg``."""
    if contrast_ratio(fg, bg) >= minimum:
        return fg
    target = "#ffffff" if contrast_ratio("#ffffff", bg) >= contrast_ratio("#000000", bg) else "#000000"
    for step in range(1, 21):
        cand = mix(fg, target, step / 20)
        if contrast_ratio(cand, bg) >= minimum:
            return cand
    return target


def readable_on(*backgrounds: str) -> str:
    """Black or white, whichever reads better on *all* ``backgrounds`` (worst case wins)."""
    best, best_score = "#ffffff", -1.0
    for cand in ("#ffffff", "#0b0b10"):
        score = min(contrast_ratio(cand, bg) for bg in backgrounds)
        if score > best_score:
            best, best_score = cand, score
    return best


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HudSkin:
    """Per-theme look of the HUD overlay. Empty colours are derived from the theme."""

    key_white: str = ""        # white keys; "" = a tint of text_primary (V1 look)
    key_black: str = ""        # black keys; "" = darkened bg_main (V1 look)
    key_label: str = ""        # key letters; "" = derived for contrast
    key_hot: str = ""          # pressed-key colour; "" = accent
    note_style: str = "block"  # block | pill | bar | glow | outline
    panel_alpha: float = 0.86  # HUD panel opacity 0.4 .. 1.0


@dataclass(frozen=True, slots=True)
class Theme:
    """One colour skin."""

    name: str
    bg_main: str
    bg_input: str
    text_primary: str
    text_secondary: str
    accent: str
    accent2: str = ""          # second stop of the accent gradient ("" = flat accent)
    glow: float = 0.0          # 0 .. 1 glow strength (focus, primary buttons, HUD notes)
    light: bool = False        # light theme (changes how surfaces are derived)
    hc: bool = False           # high contrast (strong borders)
    hud: HudSkin = field(default_factory=HudSkin)
    builtin: bool = True

    @property
    def has_gradient(self) -> bool:
        return bool(self.accent2) and self.accent2.lower() != self.accent.lower()


@dataclass(frozen=True, slots=True)
class Palette:
    """Every colour the widgets paint with, derived from a :class:`Theme`."""

    name: str
    light: bool
    bg: str
    sidebar: str
    surface: str
    raised: str
    overlay: str
    text: str
    text2: str
    dim: str
    border: str
    border_hi: str
    accent: str
    accent2: str
    accent_hover: str
    accent_press: str
    accent_soft: str
    on_accent: str
    focus: str
    ok: str
    warn: str
    danger: str
    glow: float
    gradient: bool
    hc: bool


def derive_palette(t: Theme) -> Palette:
    """Turn the five theme colours into the full UI palette."""
    dark = not t.light
    bg, raised = t.bg_main, t.bg_input
    surface = mix(bg, raised, 0.55)
    sidebar = mix(bg, "#000000", 0.30) if dark else mix(bg, "#000000", 0.05)
    overlay = mix(raised, t.text_primary, 0.06)
    border_amt, border_hi_amt = (0.75, 0.95) if t.hc else (0.20, 0.45)
    border = mix(surface, t.text_primary, border_amt)
    border_hi = mix(surface, t.text_primary, border_hi_amt)
    dim = ensure_contrast(mix(bg, t.text_secondary, 0.62), surface, 3.0)
    accent2 = t.accent2 or t.accent
    stops = (t.accent, accent2)
    towards = "#ffffff" if dark else "#000000"
    ok, warn, danger = (("#3fcf8e", "#f5b942", "#ff6b6b") if dark
                        else ("#15803d", "#b45309", "#c62828"))
    if t.hc:
        ok, warn, danger = (("#00ff66", "#ffd400", "#ff5252") if dark
                            else ("#006b2d", "#7a4a00", "#b00020"))
    return Palette(
        name=t.name, light=t.light, bg=bg, sidebar=sidebar, surface=surface, raised=raised,
        overlay=overlay, text=t.text_primary, text2=t.text_secondary, dim=dim, border=border,
        border_hi=border_hi, accent=t.accent, accent2=accent2,
        accent_hover=mix(t.accent, towards, 0.14), accent_press=mix(t.accent, "#000000", 0.20),
        accent_soft=mix(raised, t.accent, 0.24 if dark else 0.16),
        on_accent=readable_on(*stops), focus=t.accent, ok=ok, warn=warn, danger=danger,
        glow=max(0.0, min(1.0, t.glow)), gradient=t.has_gradient, hc=t.hc)


# --------------------------------------------------------------------------
# Built-in themes
# --------------------------------------------------------------------------

_ORIGINAL: tuple[Theme, ...] = (
    Theme("Cosmic", "#101216", "#1c1f26", "#81a1c1", "#a3be8c", "#d08770"),
    Theme("Cyber", "#0b0813", "#140f24", "#f3e600", "#00f0ff", "#ff0055"),
    Theme("Crimson", "#140505", "#240a0a", "#ff3333", "#ff8888", "#ffaa00"),
    Theme("Forest", "#0f1410", "#1a241c", "#528b5b", "#8cb894", "#d2b48c"),
    Theme("Vapor", "#120a21", "#22143b", "#bd93f9", "#ff79c6", "#8be9fd"),
    Theme("Stealth", "#121212", "#1e1e1e", "#ffffff", "#aaaaaa", "#666666"),
    Theme("Amber", "#100b00", "#221700", "#ffb000", "#ffcc55", "#996600"),
    Theme("Frost", "#2e3440", "#3b4252", "#88c0d0", "#e5e9f0", "#bf616a"),
    Theme("Amethyst", "#1a0f2e", "#2b1b47", "#d4af37", "#ba9ee2", "#ffdf00"),
)

_NEW: tuple[Theme, ...] = (
    # ---- dark, gradient accents and glow -------------------------------------
    Theme("Midnight", "#0a1020", "#111a30", "#e8eefc", "#9fb3d9", "#4f8cff", "#22d3ee", 0.25,
          hud=HudSkin(note_style="glow")),
    Theme("Aurora", "#07130f", "#0e2019", "#d9fff0", "#86c5ab", "#34d399", "#a78bfa", 0.35,
          hud=HudSkin(note_style="pill")),
    Theme("Sunset", "#170b14", "#26121f", "#ffe8dc", "#e0a9a0", "#ff7a45", "#ff3d8b", 0.25,
          hud=HudSkin(note_style="pill")),
    Theme("Synthwave", "#0d0221", "#1a0b3b", "#ffe3fb", "#b79cff", "#ff2fb9", "#00e5ff", 0.60,
          hud=HudSkin(key_white="#f1e9ff", key_black="#14072e", key_hot="#ff2fb9",
                      note_style="glow", panel_alpha=0.82)),
    Theme("Ember", "#120a08", "#211210", "#ffe4d6", "#d3a38f", "#ff5a36", "#ffb02e", 0.30,
          hud=HudSkin(note_style="bar")),
    Theme("Deep Sea", "#06161a", "#0c262c", "#dffaff", "#8cc7d1", "#22d3ee", "#3b82f6", 0.35,
          hud=HudSkin(note_style="glow")),
    Theme("Grand Piano", "#0e0e10", "#1a1a1e", "#f4efe6", "#b9b2a4", "#c9a24a",
          hud=HudSkin(key_white="#f6f1e7", key_black="#0a0a0b", key_label="#6b6558",
                      note_style="pill", panel_alpha=0.92)),
    Theme("Rosewood", "#1a0f0d", "#2a1815", "#f6e3dc", "#c9a39a", "#f0a6b8", "#d4838f", 0.0,
          hud=HudSkin(key_white="#f3e6df", key_black="#24120f", note_style="pill")),
    Theme("Graphite", "#15171c", "#1f2229", "#e6e9f0", "#9aa3b5", "#8aa4ff",
          hud=HudSkin(note_style="outline")),
    Theme("Nightfall", "#1a1b26", "#24283b", "#c0caf5", "#8f96c4", "#7aa2f7", "#bb9af7", 0.15,
          hud=HudSkin(note_style="block")),
    # ---- light ---------------------------------------------------------------
    Theme("Daylight", "#f3f5f9", "#ffffff", "#14213d", "#4a5568", "#2563eb", light=True,
          hud=HudSkin(key_white="#ffffff", key_black="#1b2437", key_label="#6b7690")),
    Theme("Ivory", "#f2f2ef", "#fcfcfa", "#1f2937", "#565b68", "#3730a3", light=True,
          hud=HudSkin(key_white="#fbf9f3", key_black="#17181c", key_label="#76716a",
                      note_style="pill")),
    Theme("Mint", "#eef7f3", "#ffffff", "#0f3d2e", "#3f6b5a", "#0f9d77", "#0ea5a5", light=True,
          hud=HudSkin(key_white="#ffffff", key_black="#14352a", key_label="#5b8274")),
    Theme("Blossom", "#fbf1f6", "#ffffff", "#4a1d3b", "#7a4b68", "#d6409f", "#8b5cf6", light=True,
          hud=HudSkin(key_white="#fffafc", key_black="#3a1530", key_label="#98708a",
                      note_style="pill")),
    Theme("Sky", "#eef5fc", "#ffffff", "#0b2a4a", "#3d5a7a", "#0284c7", "#6366f1", light=True,
          hud=HudSkin(key_white="#ffffff", key_black="#0f2744", key_label="#6482a3")),
    Theme("Slate Light", "#e9edf1", "#f8fafb", "#1e293b", "#475569", "#0f766e", light=True,
          hud=HudSkin(key_white="#fbfcfd", key_black="#1c2733", key_label="#6a7889",
                      note_style="outline")),
    # ---- high contrast ---------------------------------------------------------
    Theme("High Contrast", "#000000", "#0a0a0a", "#ffffff", "#f2f2f2", "#ffeb3b", hc=True,
          hud=HudSkin(key_white="#ffffff", key_black="#000000", key_label="#000000",
                      key_hot="#ffeb3b", note_style="outline", panel_alpha=0.97)),
    Theme("High Contrast Light", "#ffffff", "#ffffff", "#000000", "#1a1a1a", "#0033cc",
          light=True, hc=True,
          hud=HudSkin(key_white="#ffffff", key_black="#000000", key_label="#000000",
                      key_hot="#0033cc", note_style="outline", panel_alpha=0.97)),
)

_V16: tuple[Theme, ...] = (
    # ---- V1.6: three more skins, each with its own HUD palette ----------------
    Theme("Lavender", "#f4f0fa", "#ffffff", "#241b36", "#5b4d73", "#7c3aed", "#c026d3",
          light=True,
          hud=HudSkin(key_white="#fffaff", key_black="#241633", key_label="#74658a",
                      note_style="pill")),
    Theme("Citrine", "#141205", "#221d08", "#fffbe6", "#d8cf9a", "#eab308", "#84cc16", 0.22,
          hud=HudSkin(key_white="#fffdf2", key_black="#1b1706", key_label="#8a8050",
                      note_style="block")),
    Theme("Rose Gold", "#fdf3f0", "#ffffff", "#3b2020", "#7d5a55", "#b76e79", "#e0a96d",
          light=True,
          hud=HudSkin(key_white="#fffdfb", key_black="#321b1b", key_label="#98706b",
                      note_style="pill")),
)

_V14: tuple[Theme, ...] = (
    # ---- V1.4: deeper, more saturated skins with their own HUD palettes ------
    Theme("Cobalt", "#070d1a", "#0f1a2e", "#e8f1ff", "#a9c1e0", "#3b82f6", "#06b6d4", 0.30,
          hud=HudSkin(key_white="#eaf3ff", key_black="#08111f", note_style="glow",
                      panel_alpha=0.90)),
    Theme("Sakura Night", "#140b16", "#221026", "#ffe9f5", "#d9aec5", "#f472b6", "#a78bfa", 0.25,
          hud=HudSkin(key_white="#fdeef7", key_black="#1b0d1e", note_style="pill")),
    Theme("Copper", "#140e0a", "#221811", "#ffeadb", "#d0b09a", "#e08a3c", "#f2c14e", 0.20,
          hud=HudSkin(key_white="#faf0e6", key_black="#1c120c", note_style="block")),
    Theme("Abyss", "#04100f", "#0a201d", "#d8fff6", "#8dc0b3", "#14b8a6", "#38bdf8", 0.35,
          hud=HudSkin(key_white="#eafffb", key_black="#041715", note_style="glow")),
    Theme("Porcelain", "#f7f4ee", "#ffffff", "#1f1b16", "#54504a", "#b45309", "#c2410c",
          light=True,
          hud=HudSkin(key_white="#fffdf8", key_black="#2a251f", key_label="#6d675f",
                      note_style="pill", panel_alpha=0.94)),
    Theme("Cloud", "#eef2f8", "#ffffff", "#0f172a", "#475467", "#4f46e5", "#0891b2", light=True,
          hud=HudSkin(key_white="#ffffff", key_black="#111a2b", key_label="#61708a",
                      note_style="outline")),
)

#: All built-in themes. Indexes 0-8 are the original nine, in their original order.
THEMES: tuple[Theme, ...] = _ORIGINAL + _NEW + _V14 + _V16
ORIGINAL_COUNT = len(_ORIGINAL)


def theme_by_index(index: int) -> Theme:
    """Return the built-in theme at ``index`` (wraps around)."""
    return THEMES[index % len(THEMES)]


def next_theme_index(index: int) -> int:
    """Index of the built-in theme after ``index`` (F9 wraps around)."""
    return (index + 1) % len(THEMES)


# --------------------------------------------------------------------------
# Registry (built-in + custom)
# --------------------------------------------------------------------------


class ThemeRegistry:
    """Built-in and custom themes in one ordered list (F9 cycles through all of it)."""

    def __init__(self, custom: Iterable[Theme] = ()) -> None:
        self._custom: list[Theme] = []
        for theme in custom:
            self.add_custom(theme)

    @property
    def themes(self) -> tuple[Theme, ...]:
        return THEMES + tuple(self._custom)

    @property
    def custom(self) -> tuple[Theme, ...]:
        return tuple(self._custom)

    def __len__(self) -> int:
        return len(THEMES) + len(self._custom)

    def names(self) -> list[str]:
        return [t.name for t in self.themes]

    def index_of(self, name: str) -> int:
        """Index of ``name`` (case-insensitive); 0 if unknown."""
        low = name.casefold()
        for i, t in enumerate(self.themes):
            if t.name.casefold() == low:
                return i
        return 0

    def get(self, name: str) -> Theme:
        return self.themes[self.index_of(name)]

    def next_index(self, index: int) -> int:
        return (index + 1) % len(self)

    def is_custom(self, name: str) -> bool:
        return any(t.name.casefold() == name.casefold() for t in self._custom)

    def unique_name(self, wanted: str) -> str:
        """``wanted`` or ``wanted 2``, ``wanted 3`` ... if it clashes with any theme."""
        base = clean_name(wanted) or "Custom"
        taken = {n.casefold() for n in self.names()}
        if base.casefold() not in taken:
            return base
        n = 2
        while f"{base} {n}".casefold() in taken:
            n += 1
        return f"{base} {n}"

    def add_custom(self, theme: Theme) -> Theme:
        """Add (or replace a custom theme of the same name) and return the stored theme."""
        theme = replace(theme, builtin=False)
        for i, t in enumerate(self._custom):
            if t.name.casefold() == theme.name.casefold():
                self._custom[i] = theme
                return theme
        if any(t.name.casefold() == theme.name.casefold() for t in THEMES):
            theme = replace(theme, name=self.unique_name(theme.name))
        self._custom.append(theme)
        return theme

    def remove_custom(self, name: str) -> bool:
        before = len(self._custom)
        self._custom = [t for t in self._custom if t.name.casefold() != name.casefold()]
        return len(self._custom) != before


# --------------------------------------------------------------------------
# JSON import / export and custom-theme files
# --------------------------------------------------------------------------

_COLOR_FIELDS = ("bg_main", "bg_input", "text_primary", "text_secondary", "accent")
_SKIN_COLORS = ("key_white", "key_black", "key_label", "key_hot")


def clean_name(name: object) -> str:
    """A tidy theme name (no control characters, at most ``MAX_NAME`` chars)."""
    text = re.sub(r"[\x00-\x1f]", "", str(name or "")).strip()
    return text[:MAX_NAME].strip()


def theme_to_dict(theme: Theme) -> dict:
    """Serialisable form of ``theme`` (the JSON file layout)."""
    hud = theme.hud
    return {
        "format": THEME_FORMAT, "version": THEME_VERSION, "name": theme.name,
        "light": theme.light, "high_contrast": theme.hc,
        "colors": {f: getattr(theme, f) for f in _COLOR_FIELDS},
        "accent2": theme.accent2, "glow": round(theme.glow, 2),
        "hud": {**{f: getattr(hud, f) for f in _SKIN_COLORS},
                "note_style": hud.note_style, "panel_alpha": round(hud.panel_alpha, 2)},
    }


def _clamp_float(value: object, lo: float, hi: float, default: float) -> float:
    try:
        v = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return default if v != v else min(hi, max(lo, v))


def theme_from_dict(data: object) -> Theme:
    """Validate and build a custom :class:`Theme`; raises ``ValueError`` with a clear message."""
    if not isinstance(data, dict):
        raise ValueError("A theme file must contain a JSON object.")
    fmt = data.get("format", THEME_FORMAT)
    if fmt != THEME_FORMAT:
        raise ValueError(f"Not an Auto Piano theme file (format is {fmt!r}).")
    name = clean_name(data.get("name"))
    if not name:
        raise ValueError("The theme needs a name.")
    colors = data.get("colors")
    if not isinstance(colors, dict):
        raise ValueError("The theme has no 'colors' section.")
    values: dict[str, str] = {}
    problems: list[str] = []
    for fld in _COLOR_FIELDS:
        norm = normalize_hex(colors.get(fld))
        if norm is None:
            problems.append(fld)
        else:
            values[fld] = norm
    if problems:
        raise ValueError("Missing or invalid colour(s): " + ", ".join(problems)
                         + ". Use #rrggbb values.")
    accent2_raw = data.get("accent2", "")
    accent2 = normalize_hex(accent2_raw) if accent2_raw else ""
    if accent2 is None:
        raise ValueError("accent2 is not a valid #rrggbb colour.")
    hud_raw = data.get("hud") or {}
    if not isinstance(hud_raw, dict):
        raise ValueError("'hud' must be an object.")
    skin: dict[str, object] = {}
    for fld in _SKIN_COLORS:
        raw = hud_raw.get(fld, "")
        norm = normalize_hex(raw) if raw else ""
        if norm is None:
            raise ValueError(f"hud.{fld} is not a valid #rrggbb colour.")
        skin[fld] = norm
    style = str(hud_raw.get("note_style", "block")).lower()
    skin["note_style"] = style if style in NOTE_STYLES else "block"
    skin["panel_alpha"] = _clamp_float(hud_raw.get("panel_alpha", 0.86), 0.4, 1.0, 0.86)
    return Theme(name=name, accent2=accent2 or "",
                 glow=_clamp_float(data.get("glow", 0.0), 0.0, 1.0, 0.0),
                 light=bool(data.get("light", False)), hc=bool(data.get("high_contrast", False)),
                 hud=HudSkin(**skin), builtin=False, **values)


def export_json(theme: Theme) -> str:
    """Pretty JSON text for ``theme``."""
    return json.dumps(theme_to_dict(theme), indent=2, ensure_ascii=False) + "\n"


def import_json(text: str) -> Theme:
    """Parse JSON text into a custom theme (``ValueError`` on any problem)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Not valid JSON: {exc.msg} (line {exc.lineno}).") from exc
    return theme_from_dict(data)


def custom_dir(folder: Path) -> Path:
    """Folder that holds the user's custom theme files."""
    return Path(folder) / CUSTOM_DIR


def _theme_filename(name: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ") or "theme"
    return stem + ".json"


def save_custom_theme(folder: Path, theme: Theme) -> Path:
    """Write ``theme`` into ``Custom_Themes/<name>.json`` (created on demand)."""
    target = custom_dir(folder)
    target.mkdir(exist_ok=True)
    path = target / _theme_filename(theme.name)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(export_json(theme), encoding="utf-8")
    tmp.replace(path)
    return path


def load_custom_themes(folder: Path) -> tuple[list[Theme], list[str]]:
    """Load every valid custom theme; returns ``(themes, problems)`` and never raises."""
    themes: list[Theme] = []
    problems: list[str] = []
    target = custom_dir(folder)
    if not target.is_dir():
        return themes, problems
    for path in sorted(target.glob("*.json"), key=lambda p: p.name.casefold()):
        try:
            themes.append(import_json(path.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            problems.append(f"{path.name}: {exc}")
    return themes, problems


def delete_custom_theme(folder: Path, name: str) -> bool:
    """Delete the file of a custom theme; ``False`` if there was none."""
    path = custom_dir(folder) / _theme_filename(name)
    try:
        path.unlink()
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# Stylesheet (kept for compatibility with V1 callers)
# --------------------------------------------------------------------------


def build_stylesheet(theme: Theme, radius: int = 6, scale: float = 1.0) -> str:
    """Application stylesheet for ``theme`` (see :mod:`qss`)."""
    from qss import build_qss
    from tokens import Metrics
    return build_qss(derive_palette(theme), Metrics(scale=scale, radius=radius))
