"""A second launch says "already running" instead of registering the hotkeys twice.

On Windows this is a named kernel mutex (``Local\\`` = the current user's session,
so two users on one PC do not block each other). Elsewhere a lock file in the temp
folder is the fallback. ``--selftest`` never takes the lock, so it can always run
next to a normal copy.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

MUTEX_NAME = "Local\\AutoPianoStudio.SingleInstance"
ERROR_ALREADY_EXISTS = 183


class InstanceLock:
    """A named single-instance lock; ``acquire()`` is idempotent per object."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self.name = name
        self._handle = None
        self._path: Path | None = None
        self._fd = None

    def acquire(self) -> bool:
        """True when this process is the only one; False when another already runs."""
        if self._handle is not None or self._fd is not None:
            return True
        if sys.platform == "win32":
            return self._acquire_win()
        return self._acquire_file()

    def _acquire_win(self) -> bool:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, self.name)
        error = ctypes.get_last_error()
        if not handle:
            return True                                  # no mutex available: be permissive
        if error == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            return False
        self._handle = (kernel32, handle)
        return True

    def _acquire_file(self) -> bool:
        path = Path(tempfile.gettempdir()) / f"{self.name.split(chr(92))[-1]}.lock"
        try:
            self._fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.write(self._fd, str(os.getpid()).encode())
            self._path = path
            return True
        except FileExistsError:
            return False

    def release(self) -> None:
        """Drop the lock (a normal exit does this; the OS does it on any exit)."""
        if self._handle is not None:
            kernel32, handle = self._handle
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
            self._handle = None
        if self._fd is not None:
            try:
                os.close(self._fd)
            finally:
                self._fd = None
            if self._path is not None:
                try:
                    self._path.unlink()
                except OSError:
                    pass
                self._path = None


_LOCK: InstanceLock | None = None


def acquire(name: str = MUTEX_NAME) -> bool:
    """Take the app-wide lock (kept until the process ends)."""
    global _LOCK
    if _LOCK is None:
        _LOCK = InstanceLock(name)
    return _LOCK.acquire()


def release() -> None:
    global _LOCK
    if _LOCK is not None:
        _LOCK.release()
        _LOCK = None
