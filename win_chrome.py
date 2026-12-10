"""Paint the Windows title bar in the app's theme colours.

The native frame stays. Dragging, resizing, Aero Snap, Snap Layouts, the window
menu and screen readers keep working; only the caption, its text and the window
border change colour. Windows 10 before 2004 has no caption colour, so it keeps
its own dark caption when the theme is dark. Other platforms do nothing.
"""

from __future__ import annotations

import sys

#: DwmSetWindowAttribute ids from the Windows SDK (dwmapi.h).
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_DARK_MODE_OLD = 19               # Windows 10 1809-1909


def _colorref(color: str) -> int:
    """``#rrggbb`` -> COLORREF, which stores the bytes as ``0x00bbggrr``."""
    value = color.lstrip("#")
    red, green, blue = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (blue << 16) | (green << 8) | red


def supported() -> bool:
    """True only for a real Windows window (never the offscreen test platform)."""
    if sys.platform != "win32":
        return False
    try:
        from PySide6.QtGui import QGuiApplication
        return QGuiApplication.platformName() == "windows"
    except Exception:
        return False


def apply(hwnd: int, *, dark: bool, caption: str, text: str, border: str) -> bool:
    """Set the title-bar colours of ``hwnd``; False if Windows refused every one."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD,
                                              ctypes.c_void_p, wintypes.DWORD)
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        handle = wintypes.HWND(int(hwnd))
        dark_mode = ctypes.c_int(1 if dark else 0)
        for attribute in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_DARK_MODE_OLD):
            if dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(dark_mode),
                                         ctypes.sizeof(dark_mode)) == 0:
                break
        values = (
            (DWMWA_CAPTION_COLOR, ctypes.c_uint(_colorref(caption))),
            (DWMWA_TEXT_COLOR, ctypes.c_uint(_colorref(text))),
            (DWMWA_BORDER_COLOR, ctypes.c_uint(_colorref(border))),
        )
        painted = False
        for attribute, value in values:
            result = dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(value),
                                               ctypes.sizeof(value))
            painted = painted or result == 0
        return painted
    except Exception:
        return False
