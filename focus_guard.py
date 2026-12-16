"""Game-focus guard: pause playback when the chosen game is not the foreground window.

* :func:`decide` and :class:`FocusGuard` are pure logic (tested everywhere).
* :func:`foreground_title` and :func:`list_window_titles` are the only Windows-specific parts
  (``ctypes`` calls to ``user32``). They return ``""`` / ``[]`` on other systems and never raise.

The guard only ever calls the engine's pause / resume. It resumes **only** what it paused itself, so a
pause you pressed (F3) is never undone behind your back.
"""

from __future__ import annotations

import os
import sys
import threading
from typing import Callable

from engine import PAUSED, PLAYING, STOPPED

PAUSE = "pause"
RESUME = "resume"


def title_matches(target: str, title: str) -> bool:
    """True when ``target`` (a part of the window title, any case) occurs in ``title``."""
    target = target.strip().casefold()
    return bool(target) and target in title.casefold()


def decide(enabled: bool, target: str, foreground: str, state: str, guard_paused: bool) -> str | None:
    """What the guard should do now: ``'pause'``, ``'resume'`` or ``None``."""
    if not enabled or not target.strip():
        return RESUME if guard_paused and state == PAUSED else None   # switched off while holding a pause
    focused = title_matches(target, foreground)
    if state == PLAYING and not focused:
        return PAUSE
    if state == PAUSED and guard_paused and focused:
        return RESUME
    return None


class FocusGuard:
    """Holds the guard's settings and remembers whether *it* paused playback.

    ``check`` is called from the UI timer **and** from the playback thread (before a key),
    so its decision and ``guard_paused`` are serialized by a lock.
    """

    def __init__(self, get_foreground: Callable[[], str] | None = None) -> None:
        self.enabled = False
        self.target = ""
        self.guard_paused = False
        self._lock = threading.Lock()
        self._get_foreground = get_foreground or foreground_title

    def check(self, state: str) -> str | None:
        """Look at the foreground window and return the action to take (or ``None``)."""
        with self._lock:
            if state == STOPPED or (state == PLAYING and self.guard_paused):
                self.guard_paused = False        # the run ended, or someone resumed it by hand
            needs_window = self.enabled and bool(self.target.strip()) and state in (PLAYING, PAUSED)
            foreground = self._get_foreground() if needs_window else ""
            action = decide(self.enabled, self.target, foreground, state, self.guard_paused)
            if action == PAUSE:
                self.guard_paused = True
            elif action == RESUME:
                self.guard_paused = False
            return action


# --------------------------------------------------------------------------
# Windows only
# --------------------------------------------------------------------------


def elevated_hint(app_elevated: bool, game_elevated: bool | None) -> str | None:
    """The sentence to show when the game is elevated and this app is not (pure).

    Windows' UIPI drops input from a lower-integrity process, so the game silently
    ignores every key. The user must restart the app as administrator themselves;
    nothing here ever tries to elevate.
    """
    if game_elevated and not app_elevated:
        return ("The game runs as administrator, so Windows ignores keys from this normal "
                "program. Close it, right-click Auto Piano Studio and choose "
                "\"Run as administrator\".")
    return None


def _elevated_for_pid(pid: int | None) -> bool | None:
    """True/False for a process token, ``None`` when it cannot be read (Windows only)."""
    if sys.platform != "win32" or not pid:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _TOKEN_ELEVATION(ctypes.Structure):
            _fields_ = [("TokenIsElevated", wintypes.DWORD)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            token = wintypes.HANDLE()
            advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                                  ctypes.POINTER(wintypes.HANDLE))
            if not advapi32.OpenProcessToken(handle, 0x0008, ctypes.byref(token)):
                return None
            try:
                info = _TOKEN_ELEVATION()
                size = wintypes.DWORD(ctypes.sizeof(info))
                advapi32.GetTokenInformation.argtypes = (
                    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                    ctypes.POINTER(wintypes.DWORD))
                if not advapi32.GetTokenInformation(token, 20, ctypes.byref(info), size,
                                                   ctypes.byref(size)):
                    return None
                return bool(info.TokenIsElevated)
            finally:
                kernel32.CloseHandle(token)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def is_process_elevated() -> bool:
    """True when this app itself runs elevated (``False`` off Windows / when unknown)."""
    return bool(_elevated_for_pid(os.getpid()))


def foreground_pid() -> int | None:
    """Process id of the foreground window (``None`` when unknown)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None
    except Exception:
        return None


def foreground_is_elevated() -> bool | None:
    """Whether the focused window's process is elevated (``None`` when unknown)."""
    return _elevated_for_pid(foreground_pid())


def foreground_title() -> str:
    """Title of the window that has the focus right now (``''`` if unknown or not on Windows)."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
        user32.GetWindowTextW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _visible_windows() -> list[tuple[int, str]]:
    """(process id, title) for each visible top-level window (empty off Windows)."""
    if sys.platform != "win32":
        return []
    windows: list[tuple[int, str]] = []
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.IsWindowVisible.argtypes = (ctypes.c_void_p,)
        user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
        user32.GetWindowTextW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
        user32.GetWindowThreadProcessId.argtypes = (ctypes.c_void_p,
                                                     ctypes.POINTER(wintypes.DWORD))

        def visit(hwnd, _lparam) -> bool:
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    pid = wintypes.DWORD(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    windows.append((int(pid.value), buf.value))
            return True

        user32.EnumWindows(callback_type(visit), 0)
    except Exception:
        return []
    return windows


def elevated_for_title(target: str) -> bool | None:
    """Whether a visible window whose title matches ``target`` is elevated.

    The picked game is usually behind this window when Play is clicked, so the
    foreground check alone misses it. ``None`` means no matching window was
    found, or its process token could not be read; the caller then falls back
    to the foreground window.
    """
    target = (target or "").strip()
    if not target:
        return None
    if title_matches(target, foreground_title()):
        state = foreground_is_elevated()
        if state is not None:
            return state
    pids = [pid for pid, title in _visible_windows()
            if pid and title_matches(target, title)]
    if not pids:
        return None
    states = {state for state in (_elevated_for_pid(pid) for pid in pids) if state is not None}
    if True in states:                      # any matching window is elevated: warn
        return True
    if states:
        return False
    return None


def list_window_titles(exclude: tuple[str, ...] = ()) -> list[str]:
    """Titles of the visible top-level windows (for the picker); empty off Windows."""
    titles = {title for _pid, title in _visible_windows()}
    skip = tuple(x.casefold() for x in exclude)
    return sorted((t for t in titles if t.strip() and not any(s in t.casefold() for s in skip)),
                  key=str.casefold)
