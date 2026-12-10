"""Read piano keys while another window (a game) has the keyboard focus.

Practice sends no keys. This reader only asks Windows which keys are down, so a
Roblox window can keep the focus while the Practice page still sees the learner's
presses. ``PracticePage`` polls it while its game overlay is on.

The module is importable on every platform: outside Windows the key table is
empty, and the local on-page keyboard remains the way to practice.
"""

from __future__ import annotations

import ctypes
import sys

from engine import CHROMATIC
from practice import is_piano_key

VK_SHIFT = 0x10
_PRESSED = 0x8000


def _win32():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("user32", use_last_error=True)
    except OSError:                                  # pragma: no cover - Windows only
        return None


_USER32 = _win32()


def key_state(vk: int) -> int:
    """The ``GetAsyncKeyState`` value for one virtual key (0 outside Windows)."""
    if _USER32 is None:
        return 0
    return int(_USER32.GetAsyncKeyState(int(vk)))


def _key_table() -> dict[int, tuple[str, str]]:
    """Map each physical key to its unshifted and shifted piano character.

    ``VkKeyScanW`` follows the active Windows layout, so letters and digits use
    the same key a person sees. Keys the layout cannot type are left out.
    """
    if _USER32 is None:
        return {}
    try:
        scan = _USER32.VkKeyScanW
        scan.argtypes = (ctypes.c_wchar,)
        scan.restype = ctypes.c_short
    except (AttributeError, TypeError):              # pragma: no cover - Windows only
        return {}
    table: dict[int, list[str]] = {}
    for char in CHROMATIC:
        code = int(scan(char))
        if code == -1:
            continue
        vk, shifted = code & 0xFF, bool((code >> 8) & 1)
        pair = table.setdefault(vk, ["", ""])
        pair[1 if shifted else 0] = char
    return {vk: (pair[0] or pair[1], pair[1] or pair[0]) for vk, pair in table.items()}


class GlobalKeyWatcher:
    """Turn the physical key state into one character per fresh key press.

    A key counts once per press: holding it down does not repeat, and a chord is
    read in the order its keys went down. Shift chooses the black (shifted) key,
    exactly like the on-page keyboard; Caps Lock does not change it.
    """

    def __init__(self, key_state_fn=None, table: dict[int, tuple[str, str]] | None = None) -> None:
        self._state = key_state_fn or key_state
        self._table = dict(table) if table is not None else _key_table()
        self._down: set[int] = set()

    def reset(self) -> None:
        """Forget which keys are down (used when a pass starts or ends)."""
        self._down.clear()

    def poll(self) -> list[str]:
        """Return the piano characters pressed since the last poll, in press order."""
        shift = bool(self._state(VK_SHIFT) & _PRESSED)
        events: list[str] = []
        for vk, (plain, shifted) in self._table.items():
            pressed = bool(self._state(vk) & _PRESSED)
            if pressed and vk not in self._down:
                self._down.add(vk)
                key = shifted if (shift and shifted) else plain
                if is_piano_key(key):
                    events.append(key)
            elif not pressed:
                self._down.discard(vk)
        return events
