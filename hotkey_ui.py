"""Global hotkey bindings: ``F1``..``F24`` names and a tiny capture dialog.

The Windows registration itself lives in ``main.HotkeyManager``; this module is the pure
part (parsing a binding back and forth) plus the dialog that records a new F-key.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

VK_F1 = 0x70
MAX_FKEY = 24

#: Win32 modifier bits for ``RegisterHotKey`` (MOD_CONTROL | MOD_ALT).
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
SAFE_MODS = MOD_CONTROL | MOD_ALT
SAFE_PREFIX = "Ctrl+Alt+"
PRESETS = ("default", "safe")
PRESET_LABELS = {"default": "F1-F24 only (default)",
                 "safe": "Safe: Ctrl+Alt+F2-F10 (for games that use F-keys)"}

#: Every rebindable action, its default key and what it does (the Hotkeys page shows these).
DEFAULTS: dict[str, str] = {
    "play": "F4",
    "stop": "F5",
    "pause": "F3",
    "preview": "F2",
    "hud": "F7",
    "suspend": "F8",
    "theme": "F9",
    "panic": "F6",
    "hud_edit": "F10",
}

ACTION_LABELS: dict[str, str] = {
    "play": "Play",
    "stop": "Stop",
    "pause": "Pause / resume",
    "preview": "Preview through the speakers",
    "hud": "Show / hide HUD",
    "suspend": "Suspend hotkeys",
    "theme": "Cycle theme",
    "panic": "Panic stop",
    "hud_edit": "Edit the HUD position",
}

ACTION_HINTS: dict[str, str] = {
    "play": "Starts the active sheet, even while the game has focus.",
    "stop": "Stops playback and releases every key.",
    "pause": "Pauses playback; press again to continue.",
    "preview": "Turns the preview sound on or off; a playing run stops first, so no key can change hands mid-step.",
    "hud": "Turns the HUD overlay on or off without leaving the game.",
    "suspend": "Turns F2\u2013F7, F9 and F10 off so a game can use them; this one keeps working.",
    "theme": "Switches to the next theme, including your own.",
    "panic": "Stops instantly and lets go of every key (use it if something is stuck).",
    "hud_edit": "Turns the HUD's drag-to-move / drag-to-resize mode on or off.",
}


def key_name(vk: int, mods: int = 0) -> str:
    """``0x73`` -> ``'F4'`` (``'Ctrl+Alt+F4'`` with ``SAFE_MODS``); '' for a non-F-key."""
    try:
        vk = int(vk)
    except (TypeError, ValueError):
        return ""
    if not VK_F1 <= vk < VK_F1 + MAX_FKEY:
        return ""
    name = f"F{vk - VK_F1 + 1}"
    prefix = ""
    if mods & MOD_CONTROL:
        prefix += "Ctrl+"
    if mods & MOD_ALT:
        prefix += "Alt+"
    if mods & MOD_SHIFT:
        prefix += "Shift+"
    return prefix + name


#: The window-local full-screen key. A global binding of plain F11 would take
#: this key, and the game's own F11, before the window could see it.
FULLSCREEN_VK = VK_F1 + 10
FULLSCREEN_KEY = key_name(FULLSCREEN_VK)


def is_local_key(mods: int, vk: int) -> bool:
    """True for plain F11: the window's full-screen key, never a global hotkey."""
    return mods == 0 and int(vk) == FULLSCREEN_VK


def parse_key(text: object) -> int | None:
    """The virtual-key code for ``'F1'``..``'F24'`` (any case, spaces ignored), else ``None``."""
    name = str(text or "").strip().upper()
    if not name.startswith("F") or not name[1:].isdigit():
        return None
    number = int(name[1:])
    return VK_F1 + number - 1 if 1 <= number <= MAX_FKEY else None


def parse_binding(text: object) -> tuple[int, int] | None:
    """``'Ctrl+Alt+F4'`` -> ``(SAFE_MODS, 0x73)``; ``'F4'`` -> ``(0, 0x73)``; else ``None``.

    Only Ctrl, Alt and Shift are accepted as modifiers: the F-key is the key that is
    registered, and a letter would steal a piano note from the game.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    mods = 0
    parts = [p.strip() for p in raw.split("+")]
    key = parts[-1] if parts else ""
    for part in parts[:-1]:
        low = part.casefold()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low == "alt":
            mods |= MOD_ALT
        elif low == "shift":
            mods |= MOD_SHIFT
        elif part:
            return None
    vk = parse_key(key)
    return (mods, vk) if vk is not None else None


def binding_name(mods: int, vk: int) -> str:
    """The display/storage text of a binding (``Ctrl+Alt+F4``)."""
    return key_name(vk, mods)


def preset_bindings(preset: str) -> dict[str, str]:
    """The bindings a preset starts from (the safe one adds Ctrl+Alt to every default)."""
    if preset == "safe":
        return {name: f"{SAFE_PREFIX}{key}" for name, key in DEFAULTS.items()}
    return dict(DEFAULTS)


def cleaned(bindings: dict[str, object]) -> dict[str, str]:
    """``bindings`` with only the valid F-key names kept (invalid entries are dropped)."""
    out: dict[str, str] = {}
    for action in DEFAULTS:
        parsed = parse_binding(bindings.get(action, ""))
        if parsed is not None and not is_local_key(*parsed):
            out[action] = binding_name(*parsed)
    return out


class KeyCaptureDialog(QDialog):
    """Press an F-key and it becomes the binding; Esc cancels."""

    def __init__(self, action: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Change hotkey")
        self.vk: int | None = None
        outer = QVBoxLayout(self)
        outer.setSpacing(8)
        outer.addWidget(QLabel(f"Press the new F-key for '{action}'."))
        self.hint = QLabel("Waiting for a key ... (Esc cancels)")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        outer.addWidget(self.hint)
        self.setMinimumWidth(340)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's own name
        key = event.key()
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            self.vk = VK_F1 + (key - Qt.Key.Key_F1)
            self.accept()
        elif key == Qt.Key.Key_Escape:
            self.reject()
        else:
            self.hint.setText("Hotkeys are F1..F24 only: letters like U are piano notes, so a U "
                              "hotkey would take that note from the game. Press an F-key, or Esc "
                              "to cancel.")
