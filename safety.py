"""The one owner of "let go of every key" and of the crash log.

Every exit path goes through :func:`release_all`:

* Stop / Panic / window close / tray quit (the UI calls it),
* Qt's ``aboutToQuit`` and Python's ``atexit``,
* an uncaught exception on any thread (``sys.excepthook`` / ``threading.excepthook``),
* the watchdog, when the playback thread stops making progress.

If the process is killed outright (Task Manager, power loss) no code can run; the
next launch releases nothing because Windows already did when the process died —
held keys belong to a process only while it lives.
"""

from __future__ import annotations

import atexit
import os
import platform
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import paths
import version

#: Engine watchdog baseline (mirrors ``engine.WATCHDOG_SECONDS``); a long chord
#: raises the timeout so a slow, deliberate run is never cut in the middle.
WATCHDOG_BASE_S = 20.0
KEY_HOLD_S = 0.035
CRASH_LOG_MAX_BYTES = 64 * 1024


class Safety:
    """Holds the input backends and the crash log. One instance, made below."""

    def __init__(self) -> None:
        self._inputs: list[Any] = []
        self._lock = threading.RLock()
        self._installed = False
        self.release_count = 0
        self.last_reason = ""
        self.folder: Path | None = None
        self._crash_hook: Any = None
        self._qt_attached = False
        self.hotkey_restarts = 0

    # ---- data folder / log -------------------------------------------------

    def configure(self, folder: Path | str | None = None) -> None:
        """Point the crash log at the data folder (the default is ``paths``)."""
        self.folder = Path(folder) if folder else None

    @property
    def data_dir(self) -> Path:
        folder = self.folder or paths.data_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return folder

    def log_path(self) -> Path:
        return self.data_dir / "autopiano.log"

    def crash_log_path(self) -> Path:
        return self.data_dir / "crash_log.txt"

    def attach_log(self) -> Path | None:
        """Send ``print``/traceback output to ``autopiano.log`` (windowed .exe only).

        A ``console=False`` build has ``sys.stdout is None``; writing to a log keeps
        diagnostics instead of crashing on the first print. Never raises.
        """
        if not paths.is_frozen():
            return None
        try:
            handle = open(self.log_path(), "a", encoding="utf-8", buffering=1)
        except OSError:
            return None
        sys.stdout = handle
        sys.stderr = handle
        return self.log_path()

    # ---- key release -------------------------------------------------------

    def register_input(self, backend: Any) -> Any:
        """Remember a backend whose ``release_all()`` must be called on exit."""
        with self._lock:
            if backend is not None and all(b is not backend for b in self._inputs):
                self._inputs.append(backend)
        return backend

    def unregister_input(self, backend: Any) -> None:
        with self._lock:
            self._inputs = [b for b in self._inputs if b is not backend]

    def release_all(self, reason: str = "") -> int:
        """Release every held key through every known backend; returns how many ran."""
        with self._lock:
            backends = list(self._inputs)
        done = 0
        for backend in backends:
            try:
                backend.release_all()
                done += 1
            except Exception:                      # a broken backend must not stop the rest
                continue
        self.release_count += done
        self.last_reason = reason or self.last_reason
        return done

    def reset_counters(self) -> None:
        """Forget the counters (tests)."""
        self.release_count = 0
        self.last_reason = ""
        self.hotkey_restarts = 0

    # ---- crash log ---------------------------------------------------------

    def write_crash(self, exc_type=None, exc=None, tb=None, note: str = "") -> Path:
        """Append a readable crash report (dated, with version and traceback)."""
        if exc_type is None:
            exc_type, exc, tb = sys.exc_info()
        body = "".join(traceback.format_exception(exc_type, exc, tb)) if exc is not None else ""
        lines = [
            "=" * 72,
            f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {version.version_text()}",
            f"python {platform.python_version()} on {platform.platform()}",
            paths.describe(),
            f"reason: {note or (exc_type.__name__ if exc_type else 'error')}",
            "",
            body.rstrip() or "(no traceback)",
            "",
        ]
        return self._append(self.crash_log_path(), "\n".join(lines))

    def _append(self, path: Path, text: str) -> Path:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > CRASH_LOG_MAX_BYTES:
                try:
                    os.replace(path, path.with_suffix(".old.txt"))
                except OSError:
                    pass
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(text)
        except OSError:
            return path
        return path

    def last_crash(self, limit: int = 4000) -> str:
        """The tail of the crash log (empty when there is none)."""
        try:
            data = self.crash_log_path().read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return data[-limit:].strip()

    # ---- diagnostics -------------------------------------------------------

    def diagnostics(self) -> str:
        """Plain text the user can paste into a bug report ("Copy diagnostics")."""
        import storage
        lines = [
            version.version_text(),
            f"Frozen build: {paths.is_frozen()}",
            paths.describe(),
            f"Portable: {paths.portable()}",
            f"Python: {platform.python_version()} ({platform.machine()})",
            f"OS: {platform.platform()}",
        ]
        try:
            songs = storage.list_songs(paths.data_dir())
            lines.append(f"Songs in the data folder: {len(songs)}")
        except Exception as exc:                    # diagnostics must never fail
            lines.append(f"Songs in the data folder: (could not list: {exc})")
        lines.append(f"Released keys on exit: {self.release_count} time(s), "
                     f"last reason: {self.last_reason or '-'}")
        crash = self.last_crash()
        if crash:
            lines += ["", "Last crash:", crash]
        return "\n".join(lines)

    # ---- global hooks ------------------------------------------------------

    def attach_qt(self, app: Any) -> None:
        """Release the keys when Qt quits (tray Quit, ``app.quit()``, a session end)."""
        if app is None or self._qt_attached:
            return
        try:
            app.aboutToQuit.connect(lambda: self.release_all("qt quit"))
            self._qt_attached = True
        except Exception:                         # a test double without the signal
            pass

    def install(self) -> None:
        """Install ``atexit`` and both exception hooks once (idempotent)."""
        if self._installed:
            return
        self._installed = True
        atexit.register(self.release_all, "atexit")
        self._crash_hook = sys.excepthook
        sys.excepthook = self._excepthook
        threading.excepthook = self._thread_excepthook

    def _excepthook(self, exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            if self._crash_hook:
                self._crash_hook(exc_type, exc, tb)
            return
        self.write_crash(exc_type, exc, tb, "uncaught exception")
        self.release_all("uncaught exception")
        if self._crash_hook:
            self._crash_hook(exc_type, exc, tb)

    def _thread_excepthook(self, args) -> None:
        exc_type, exc, tb = args.exc_type, args.exc_value, args.exc_traceback
        name = getattr(args.thread, "name", "thread")
        if not issubclass(exc_type, SystemExit):
            self.write_crash(exc_type, exc, tb, f"uncaught exception in thread {name}")
            self.release_all(f"thread {name} crashed")
        original = getattr(threading, "__excepthook__", None)
        if original is not None:
            original(args)


_SAFETY = Safety()


def shared() -> Safety:
    """The one Safety instance the whole app uses."""
    return _SAFETY


def configure(folder: Path | str | None = None) -> Safety:
    _SAFETY.configure(folder)
    return _SAFETY


def attach_log() -> Path | None:
    """Send print/traceback output to ``autopiano.log`` (windowed .exe only)."""
    return _SAFETY.attach_log()


def register_input(backend: Any) -> Any:
    return _SAFETY.register_input(backend)


def release_all(reason: str = "") -> int:
    return _SAFETY.release_all(reason)


def install() -> None:
    _SAFETY.install()


def diagnostics() -> str:
    return _SAFETY.diagnostics()


@dataclass(frozen=True, slots=True)
class WatchdogPlan:
    """The timeout and why it is that long (shown in diagnostics)."""

    seconds: float
    chord_seconds: float

    def describe(self) -> str:
        return (f"watchdog {self.seconds:.1f}s (longest chord {self.chord_seconds:.1f}s)"
                if self.chord_seconds else f"watchdog {self.seconds:.1f}s")


def chord_seconds(polyphony: int = 8, strum_ms: int = 0, arpeggio: bool = False) -> float:
    """How long one chord can occupy the playback thread."""
    notes = max(1, int(polyphony or 1))
    gap = 0.015 if arpeggio else max(0, int(strum_ms or 0)) / 1000.0
    return (notes - 1) * gap + KEY_HOLD_S


def watchdog_plan(settings: Any) -> WatchdogPlan:
    """Timeout for the stalled-player watchdog: always longer than the longest chord.

    ``settings`` is a ``PlaySettings`` (or ``None`` for the baseline). Two chords plus
    five seconds of slack means a deliberate 32-note strum is never cut in the middle,
    while a truly dead thread is still caught in reasonable time.
    """
    if settings is None:
        chord = chord_seconds(8, 0, False)
    else:
        chord = chord_seconds(getattr(settings, "polyphony", 8), getattr(settings, "strum_ms", 0),
                              getattr(settings, "arpeggio", False))
    return WatchdogPlan(max(WATCHDOG_BASE_S, chord * 2.0 + 5.0), chord)


def watchdog_seconds(settings: Any = None) -> float:
    """Just the timeout (see :func:`watchdog_plan`)."""
    return watchdog_plan(settings).seconds
