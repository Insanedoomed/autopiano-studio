"""Remembered preferences (theme, layout mode, window size ...).

A thin typed wrapper over the ``QSettings`` object the app already uses for the
HUD geometry (``autopiano_settings.ini``). All new keys live in their own groups
(``appearance/``, ``layout/``, ``window/``, ``mini/``, ``cards/``), so V1's
``[hud]`` keys are untouched. Every getter validates, so a hand-edited or
corrupt ini can never crash start-up.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import QSettings

from layout_modes import DEFAULT_MODE, main_mode, valid_mode
from tokens import DEFAULT_RADIUS, clamp_radius, clamp_scale

DEFAULT_THEME = "Cosmic"
LIBRARY_COLUMNS = ("fav", "name", "category", "delay", "bpm", "notes", "time", "variants", "played")
AUTO = "auto"
BACKUP_SUFFIX = ".bak"


def looks_corrupt(path: Path) -> bool:
    """True when an ini file cannot be an ini file (empty, binary, or no section at all)."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if not data.strip():
        return True
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        return True
    return "\x00" in text or "[" not in text


def open_settings(path: Path) -> QSettings:
    """Load ``autopiano_settings.ini``, surviving a missing, empty or garbage file.

    A damaged file is kept as ``autopiano_settings.ini.corrupt-<stamp>`` so nothing is
    lost, the good copy is refreshed in ``.bak``, and the app starts on V1 defaults.
    """
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if path.exists() and looks_corrupt(path):
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            path.replace(path.with_name(f"{path.name}.corrupt-{stamp}"))
        except OSError:
            pass
    elif path.exists():
        try:
            shutil.copy2(path, path.with_name(path.name + BACKUP_SUFFIX))
        except OSError:
            pass
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    if settings.status() != QSettings.Status.NoError:
        try:
            backup = path.with_name(path.name + BACKUP_SUFFIX)
            if backup.is_file():
                shutil.copy2(backup, path)
                settings = QSettings(str(path), QSettings.Format.IniFormat)
        except OSError:
            pass
    return settings


def as_bool(value: object, default: bool) -> bool:
    """INI files give back ``'true'`` / ``'false'`` strings; accept both forms."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    return default


def parse_pair(value: object, sep: str = "x") -> tuple[int, int] | None:
    """``'1240x800'`` -> ``(1240, 800)``; ``None`` if it is not a pair of positive ints."""
    if not isinstance(value, str) or sep not in value:
        return None
    a, _, b = value.partition(sep)
    try:
        x, y = int(a), int(b)
    except ValueError:
        return None
    return (x, y) if x > 0 and y > 0 else None


def parse_scale(value: object) -> str | float:
    """``'auto'`` or a clamped float (junk becomes ``'auto'``)."""
    if isinstance(value, str) and value.strip().lower() == AUTO:
        return AUTO
    try:
        return clamp_scale(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return AUTO


class Prefs:
    """Typed access to the remembered appearance and window settings."""

    def __init__(self, settings: QSettings) -> None:
        self._s = settings

    # ---- appearance -----------------------------------------------------------

    @property
    def theme(self) -> str:
        value = self._s.value("appearance/theme", DEFAULT_THEME)
        return value if isinstance(value, str) and value else DEFAULT_THEME

    @theme.setter
    def theme(self, name: str) -> None:
        self._s.setValue("appearance/theme", name)

    @property
    def radius(self) -> int:
        try:
            return clamp_radius(int(self._s.value("appearance/radius", DEFAULT_RADIUS)))
        except (TypeError, ValueError):
            return DEFAULT_RADIUS

    @radius.setter
    def radius(self, value: int) -> None:
        self._s.setValue("appearance/radius", clamp_radius(value))

    @property
    def scale(self) -> str | float:
        return parse_scale(self._s.value("appearance/scale", AUTO))

    @scale.setter
    def scale(self, value: str | float) -> None:
        self._s.setValue("appearance/scale", AUTO if value == AUTO else clamp_scale(float(value)))

    @property
    def v14_look(self) -> bool:
        """True once the V1.4 signature skin has been offered (one-time)."""
        return as_bool(self._s.value("appearance/v14_look", False), False)

    @v14_look.setter
    def v14_look(self, on: bool) -> None:
        self._s.setValue("appearance/v14_look", bool(on))

    @property
    def animations(self) -> bool:
        return as_bool(self._s.value("appearance/animations", True), True)

    @animations.setter
    def animations(self, on: bool) -> None:
        self._s.setValue("appearance/animations", bool(on))

    # ---- layout and window ----------------------------------------------------

    @property
    def layout_mode(self) -> str:
        return valid_mode(self._s.value("layout/mode", DEFAULT_MODE))

    @layout_mode.setter
    def layout_mode(self, mode: str) -> None:
        self._s.setValue("layout/mode", valid_mode(mode))

    @property
    def last_main_mode(self) -> str:
        """The windowed mode (full / compact) to return to from the Mini Player."""
        return main_mode(self._s.value("layout/last_main", DEFAULT_MODE))

    @last_main_mode.setter
    def last_main_mode(self, mode: str) -> None:
        self._s.setValue("layout/last_main", main_mode(mode))

    def window_size(self, mode: str) -> tuple[int, int] | None:
        return parse_pair(self._s.value(f"window/size_{valid_mode(mode)}", ""))

    def set_window_size(self, mode: str, w: int, h: int) -> None:
        self._s.setValue(f"window/size_{valid_mode(mode)}", f"{int(w)}x{int(h)}")

    def window_maximized(self, mode: str) -> bool:
        """Whether that layout mode's window was maximized when it was last left."""
        return as_bool(self._s.value(f"window/maximized_{valid_mode(mode)}", False), False)

    def set_window_maximized(self, mode: str, on: bool) -> None:
        self._s.setValue(f"window/maximized_{valid_mode(mode)}", bool(on))

    def window_pos(self) -> tuple[int, int] | None:
        return _pos(self._s.value("window/pos", ""))

    def set_window_pos(self, x: int, y: int) -> None:
        self._s.setValue("window/pos", f"{int(x)},{int(y)}")

    def mini_pos(self) -> tuple[int, int] | None:
        return _pos(self._s.value("mini/pos", ""))

    def set_mini_pos(self, x: int, y: int) -> None:
        self._s.setValue("mini/pos", f"{int(x)},{int(y)}")

    # ---- library and editor ---------------------------------------------------

    @property
    def history_keep(self) -> int:
        from history import clamp_keep
        return clamp_keep(self._s.value("library/history_keep", 10))

    @history_keep.setter
    def history_keep(self, value: int) -> None:
        from history import clamp_keep
        self._s.setValue("library/history_keep", clamp_keep(value))

    @property
    def library_group(self) -> bool:
        return as_bool(self._s.value("library/group", True), True)

    @library_group.setter
    def library_group(self, on: bool) -> None:
        self._s.setValue("library/group", bool(on))

    @property
    def library_filter(self) -> int:
        try:
            return max(0, min(3, int(self._s.value("library/filter", 0))))
        except (TypeError, ValueError):
            return 0

    @library_filter.setter
    def library_filter(self, index: int) -> None:
        self._s.setValue("library/filter", max(0, min(3, int(index))))

    def library_sort(self) -> tuple[str, bool]:
        key = str(self._s.value("library/sort_key", "name"))
        return (key if key in LIBRARY_COLUMNS else "name"), as_bool(self._s.value("library/sort_desc", False), False)

    def set_library_sort(self, key: str, descending: bool) -> None:
        self._s.setValue("library/sort_key", key if key in LIBRARY_COLUMNS else "name")
        self._s.setValue("library/sort_desc", bool(descending))

    @property
    def format_steps(self) -> int:
        try:
            return max(1, min(64, int(self._s.value("editor/format_steps", 8))))
        except (TypeError, ValueError):
            return 8

    @format_steps.setter
    def format_steps(self, n: int) -> None:
        self._s.setValue("editor/format_steps", max(1, min(64, int(n))))

    # ---- notation --------------------------------------------------------------

    @property
    def notation_spaces(self) -> bool:
        """Spaces separate notes (a sheet copied from a site) instead of being rests."""
        return as_bool(self._s.value("notation/spaces_separate", False), False)

    @notation_spaces.setter
    def notation_spaces(self, on: bool) -> None:
        self._s.setValue("notation/spaces_separate", bool(on))

    @property
    def notation_dash(self) -> bool:
        """A dash is a rest step instead of the '-' key; on by default."""
        return as_bool(self._s.value("notation/dash_rest", True), True)

    @notation_dash.setter
    def notation_dash(self, on: bool) -> None:
        self._s.setValue("notation/dash_rest", bool(on))

    # ---- small generic helpers (Phase 3 features keep their settings here) ----

    def flag(self, key: str, default: bool = False) -> bool:
        """An on/off setting stored under ``key``."""
        return as_bool(self._s.value(key), default)

    def set_flag(self, key: str, on: bool) -> None:
        self._s.setValue(key, bool(on))

    def text(self, key: str, default: str = "") -> str:
        """A single-line setting stored under ``key`` (``default`` when missing)."""
        return str(self._s.value(key, default) or default)

    def set_text(self, key: str, value: str) -> None:
        self._s.setValue(key, str(value))

    def key_binding(self, name: str, default: str) -> str:
        """The key stored for global hotkey ``name`` (``F4`` ...), else ``default``."""
        return str(self._s.value(f"hotkeys/{name}", default) or default)

    def set_key_binding(self, name: str, key: str) -> None:
        self._s.setValue(f"hotkeys/{name}", str(key))

    # ---- collapsible cards ------------------------------------------------------

    def card_collapsed(self, key: str) -> bool:
        return as_bool(self._s.value(f"cards/{key}", False), False)

    def set_card_collapsed(self, key: str, collapsed: bool) -> None:
        self._s.setValue(f"cards/{key}", bool(collapsed))


def _pos(value: object) -> tuple[int, int] | None:
    if not isinstance(value, str) or "," not in value:
        return None
    a, _, b = value.partition(",")
    try:
        return int(a), int(b)
    except ValueError:
        return None
