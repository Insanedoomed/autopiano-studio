"""Auto Piano Studio - entry point, command line and global hotkeys.

Global hotkeys use Win32 ``RegisterHotKey`` on a dedicated thread with its own
message loop, so they fire while the game has focus and never touch the UI
thread. Keys are swallowed by the registration (same as AHK's ``F4::``).

Defaults (all editable on the Hotkeys page, and saved between launches):

    F4 Play   F5 Stop   F3 Pause/Resume   F2 Preview   F6 Panic stop
    F7 HUD   F8 Suspend/resume   F9 Cycle theme   F10 HUD edit mode

Command line::

    AutoPianoStudio.exe                 start normally
    AutoPianoStudio.exe --selftest      headless smoke test, exit 0/1
    AutoPianoStudio.exe --safe-mode     no hotkeys, no tray (always opens)
    AutoPianoStudio.exe --version       print the version
    AutoPianoStudio.exe --install       install this copy for the current user, then exit
    AutoPianoStudio.exe --uninstall     remove the installed app; songs and settings stay
    AutoPianoStudio.exe song.txt        open/import a song file on launch
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

import app_install
import paths
import piano_sound
import prefs as prefs_mod
import safety
import shortcut
import single_instance
import storage
import version
import welcome as welcome_mod
from audio import AudioOutput, SynthBackend, SwitchBackend
from engine import Engine, EngineSignals, InputBackend, Win32Input
from hotkey_ui import DEFAULTS, FULLSCREEN_VK, binding_name, parse_binding
from hud import HudOverlay
from ui import MainWindow

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

# name -> virtual-key code (the defaults; a saved binding overrides it)
HOTKEYS: dict[str, int] = {name: (parse_binding(text) or (0, 0))[1] for name, text in DEFAULTS.items()}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_WM_USER = 0x0400
_WM_APP_TOGGLE = 0x8000 + 1
_WM_APP_REBIND = 0x8000 + 2
_WM_APP_RETRY = 0x8000 + 3
_PM_NOREMOVE = 0x0000


class HotkeyManager(QObject):
    """Registers the global hotkeys and reports presses as Qt signals."""

    pressed = Signal(str)             # "play" | "stop" | "pause" | "preview" | ... | "hud_edit"
    suspended_changed = Signal(bool)  # F8 toggled
    failed = Signal(str)              # hotkeys another program already owns
    recovered = Signal(str)           # a failed key could be registered after a retry

    #: False on a platform without RegisterHotKey (the UI then never watches it).
    supported = sys.platform == "win32"

    def __init__(self, bindings: dict | None = None) -> None:
        super().__init__()
        self._vk: dict[str, int] = dict(HOTKEYS)
        self._mods: dict[str, int] = {name: 0 for name in HOTKEYS}
        self._set_bindings(bindings or {})
        self._ids = {i: name for i, name in enumerate(self._vk, start=1)}
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._suspended = False
        self._pending: dict[str, tuple[int, int]] | None = None
        self._generation = 0
        self._failed: set[str] = set()    # actions whose key another program owns
        self._pending_recovered: list[str] = []   # fixed by a retry, waiting for the rest

    def _set_bindings(self, bindings: dict) -> None:
        for name, value in bindings.items():
            if name not in self._vk or not value:
                continue
            mods, vk = _binding_pair(value)
            if vk and not (mods == 0 and vk == FULLSCREEN_VK):   # F11 is window-local
                self._vk[name] = vk
                self._mods[name] = mods

    def start(self) -> None:
        """Start the message-loop thread (returns once registration finished)."""
        self._generation += 1
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="AutoPianoHotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)

    def is_alive(self) -> bool:
        """True while the hotkey thread still runs (False after it died)."""
        return self._thread is not None and self._thread.is_alive()

    def restart(self) -> bool:
        """Restart a dead hotkey thread once; True when a new thread is running."""
        self.shutdown()
        self._tid = 0
        self.start()
        return self.is_alive()

    def set_bindings(self, bindings: dict) -> None:
        """Rebind every action at runtime (the hotkey thread re-registers them)."""
        pending = {}
        for name, value in bindings.items():
            pair = _binding_pair(value)
            if pair[1] and pair != (0, FULLSCREEN_VK):          # F11 is window-local
                pending[name] = pair
        self._pending = pending
        if self._tid:
            self._user32.PostThreadMessageW(self._tid, _WM_APP_REBIND, 0, 0)

    def toggle_suspend(self) -> None:
        """Suspend / resume all hotkeys except the suspend key (which stays active)."""
        if self._tid:
            self._user32.PostThreadMessageW(self._tid, _WM_APP_TOGGLE, 0, 0)

    def retry_failed(self) -> bool:
        """Try the keys another program owned again (True when a retry was queued).

        Called by the window every few seconds after ``failed``; a game that was
        using F2 at launch no longer keeps Preview dead for the whole session.
        A suspended manager does not retry: F8 must keep every other key off.
        """
        if not self._tid or not self._failed or self._suspended or not hasattr(self, "_user32"):
            return False
        self._user32.PostThreadMessageW(self._tid, _WM_APP_RETRY, 0, 0)
        return True

    def shutdown(self) -> None:
        """Stop the thread and unregister everything."""
        if self._tid:
            try:
                self._user32.PostThreadMessageW(self._tid, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(1.0)

    # ---- hotkey thread -------------------------------------------------------

    def _bind(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        u.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        u.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                  wintypes.UINT)
        u.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                   wintypes.UINT, wintypes.UINT)
        u.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                         wintypes.LPARAM)
        self._user32 = u

    def _apply_pending(self) -> None:
        if self._pending is not None:
            self._set_bindings(self._pending)
            self._ids = {i: name for i, name in enumerate(self._vk, start=1)}
            self._pending = None

    def _modifiers(self, name: str) -> int:
        return _MOD_NOREPEAT | self._mods.get(name, 0)

    def _register(self, only_suspend_key: bool) -> list[str]:
        failed: list[str] = []
        for hk_id, name in self._ids.items():
            if only_suspend_key and name != "suspend":
                continue
            if self._user32.RegisterHotKey(None, hk_id, self._modifiers(name), self._vk[name]):
                self._failed.discard(name)
            else:
                self._failed.add(name)
                failed.append(binding_name(self._mods.get(name, 0), self._vk[name]) or "?")
        return failed

    def _unregister(self, keep_suspend: bool) -> None:
        for hk_id, name in self._ids.items():
            if keep_suspend and name == "suspend":
                continue
            self._user32.UnregisterHotKey(None, hk_id)

    def _run(self) -> None:
        if sys.platform != "win32":
            self._ready.set()
            return
        generation = self._generation
        try:
            self._bind()
            msg = wintypes.MSG()
            self._user32.PeekMessageW(ctypes.byref(msg), None, _WM_USER, _WM_USER, _PM_NOREMOVE)
            self._tid = ctypes.WinDLL("kernel32").GetCurrentThreadId()
            self._failed.clear()
            self._pending_recovered.clear()
            self._apply_pending()
            failed = self._register(only_suspend_key=False)
            self._ready.set()
            if failed:
                self.failed.emit(", ".join(failed))
            while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if generation != self._generation:
                    break
                if msg.message == _WM_HOTKEY:
                    name = self._ids.get(msg.wParam)
                    if name == "suspend":
                        self._flip()
                    elif name:
                        self.pressed.emit(name)
                elif msg.message == _WM_APP_TOGGLE:
                    self._flip()
                elif msg.message == _WM_APP_REBIND:
                    self._reload()
                elif msg.message == _WM_APP_RETRY:
                    self._retry_failed()
            self._unregister(keep_suspend=False)
        except Exception as exc:                     # pragma: no cover - Windows only
            self._ready.set()
            self.failed.emit(f"the hotkey thread stopped ({exc}); hotkeys are off. "
                             "Use --safe-mode if this keeps happening.")

    def _reload(self) -> None:
        """Re-register the hotkeys with the new keys (only from the hotkey thread)."""
        self._unregister(keep_suspend=False)
        self._failed.clear()
        self._pending_recovered.clear()
        self._apply_pending()
        failed = self._register(only_suspend_key=self._suspended)
        if failed:
            self.failed.emit(", ".join(failed))

    def _retry_failed(self) -> None:
        """Re-register only the keys that failed (never touches the working ones)."""
        if not self._failed or self._suspended:
            return
        fixed: list[str] = []
        for hk_id, name in self._ids.items():
            if name not in self._failed:
                continue
            if self._user32.RegisterHotKey(None, hk_id, self._modifiers(name), self._vk[name]):
                self._failed.discard(name)
                fixed.append(binding_name(self._mods.get(name, 0), self._vk[name]) or name)
        if fixed:
            self._pending_recovered.extend(fixed)
        # One message and one stopped timer only after every key is back, so a
        # fixed F2 never hides an F9 that is still owned by another program.
        if not self._failed and self._pending_recovered:
            self.recovered.emit(", ".join(self._pending_recovered))
            self._pending_recovered.clear()

    def _flip(self) -> None:
        self._suspended = not self._suspended
        if self._suspended:
            self._unregister(keep_suspend=True)
        else:
            self._register_all_but_suspend()
        self.suspended_changed.emit(self._suspended)

    def _register_all_but_suspend(self) -> None:
        failed: list[str] = []
        for hk_id, name in self._ids.items():
            if name == "suspend":
                continue
            if self._user32.RegisterHotKey(None, hk_id, self._modifiers(name), self._vk[name]):
                self._failed.discard(name)
            else:
                self._failed.add(name)
                failed.append(binding_name(self._mods.get(name, 0), self._vk[name]) or "?")
        if failed:
            self.failed.emit(", ".join(failed))


def _binding_pair(value) -> tuple[int, int]:
    """``F4`` / ``0x73`` / ``(mods, vk)`` / ``"Ctrl+Alt+F4"`` -> ``(mods, vk)``."""
    if isinstance(value, (tuple, list)) and len(value) == 2:
        try:
            return int(value[0]), int(value[1])
        except (TypeError, ValueError):
            return 0, 0
    if isinstance(value, str):
        return parse_binding(value) or (0, 0)
    try:
        return 0, int(value)
    except (TypeError, ValueError):
        return 0, 0


# --------------------------------------------------------------------------
# Start-up
# --------------------------------------------------------------------------


def build_app(backend: InputBackend, hotkeys: HotkeyManager | None = None,
              *, safe_mode: bool = False, folder: Path | None = None
              ) -> tuple[Engine, HudOverlay, MainWindow]:
    """Create the engine, the HUD and the main window (QApplication must already exist)."""
    folder = Path(folder) if folder else storage.app_dir()
    settings = prefs_mod.open_settings(folder / paths.SETTINGS_NAME)
    audio = AudioOutput()
    # Make the drop folder, then use the saved sound (a key folder or the built-in
    # piano) at startup, not on the first note. A saved key bank needs no decoding.
    piano_sound.ensure_main_set(settings)
    choice = settings.value("sound/set")
    if not isinstance(choice, str):
        choice = None
    piano_sound.start(audio.mixer, choice=choice)

    def reload_sound() -> None:
        """Load the recorded keys again at the sink's new rate (never upsample them)."""
        saved = settings.value("sound/set")
        piano_sound.start(audio.mixer, choice=saved if isinstance(saved, str) else None)

    audio.on_rate_change = reload_sound
    switch = SwitchBackend(backend, SynthBackend(audio.mixer))
    engine = Engine(switch, EngineSignals())
    hud = HudOverlay()
    window = MainWindow(engine, hud, folder, settings, hotkeys, audio=audio, switch=switch,
                        safe_mode=safe_mode)
    if hotkeys is not None:
        hotkeys.pressed.connect(window.on_hotkey)
        hotkeys.suspended_changed.connect(window.on_hotkeys_suspended)
        hotkeys.failed.connect(window.on_hotkey_failed)
        hotkeys.recovered.connect(window.on_hotkey_recovered)
    return engine, hud, window


def parse_args(argv: list[str]) -> argparse.Namespace:
    """``--version`` / ``--selftest`` / ``--safe-mode`` (unknown args go to Qt)."""
    parser = argparse.ArgumentParser(prog="AutoPianoStudio", add_help=True,
                                     description="Auto Piano Studio - play sheets into a game window.")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument("--selftest", action="store_true",
                        help="run the headless self test and exit 0/1")
    parser.add_argument("--safe-mode", action="store_true",
                        help="start without global hotkeys and without the tray icon")
    parser.add_argument("--install", action="store_true",
                        help="install this packaged copy for the current user, then exit")
    parser.add_argument("--uninstall", action="store_true",
                        help="remove the installed program and shortcuts, keeping songs and settings")
    parser.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("files", nargs="*", help=argparse.SUPPRESS)
    known, _rest = parser.parse_known_args(argv)
    return known


def attach_console() -> None:
    """Give a windowed .exe a stdout/stderr when it was started from a terminal.

    The release builds have no console of their own, so ``--version``, ``--install``
    and ``--uninstall`` would otherwise print nowhere. Explorer launches have no
    parent console to attach to, so this is a no-op there.
    """
    if sys.platform != "win32" or sys.stdout is not None:
        return
    try:
        import ctypes
        if not ctypes.windll.kernel32.AttachConsole(0xFFFFFFFF):   # ATTACH_PARENT_PROCESS
            return
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
    except (OSError, AttributeError):
        pass


def uninstall_app(quiet: bool = False) -> int:
    """Remove the installed copy (``--uninstall``; Settings > Apps runs the same command)."""
    if not quiet:
        app = QApplication.instance() or QApplication(sys.argv)
        app.setApplicationName(version.APP_NAME)
        app.setStyle("Fusion")
    info = app_install.installed()
    if info is None:
        message = f"{version.APP_NAME} is not installed for this user."
        if quiet:
            print(message, file=sys.stderr)
        else:
            QMessageBox.information(None, f"Uninstall {version.APP_NAME}", message)
        return 1
    if quiet:
        ok, message = app_install.uninstall()
        print(message, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    answer = QMessageBox.question(
        None, f"Uninstall {version.APP_NAME}",
        f"Uninstall {version.APP_NAME} from this PC?\n\n"
        f"The program in {info.location} and its shortcuts are removed. "
        f"Your songs and settings stay in {app_install.data_folder()}.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No)
    if answer != QMessageBox.StandardButton.Yes:
        return 0
    ok, message = app_install.uninstall()
    if ok:
        QMessageBox.information(None, f"{version.APP_NAME} was uninstalled", message)
        return 0
    QMessageBox.warning(None, "Could not uninstall", message)
    return 1


def prepare_data_folder() -> tuple[paths.MigrationReport | None, int]:
    """Create the data folder, install the demos and copy an old install (once)."""
    paths.ensure()
    demos = paths.install_demos() if paths.is_frozen() else 0
    report = paths.migrate_legacy()
    return report, demos


def main(argv: list[str] | None = None) -> int:
    attach_console()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.version:
        print(version.version_text())
        return 0
    if args.selftest:
        import selftest
        return selftest.run()
    if args.install:
        ok, message = app_install.install()
        print(message, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    if args.uninstall:
        return uninstall_app(quiet=args.quiet)

    safety.configure()
    safety.install()
    safety.attach_log()
    sys.setswitchinterval(0.001)          # keep GIL hand-offs to the playback thread short
    app = QApplication(sys.argv)
    app.setApplicationName(version.APP_NAME)
    app.setApplicationVersion(version.__version__)
    app.setStyle("Fusion")                 # one predictable base style for the custom-painted UI
    if sys.platform != "win32":
        QMessageBox.critical(None, version.APP_NAME,
                             "This program sends keys with the Windows SendInput API and only "
                             "runs on Windows.")
        return 2
    if not single_instance.acquire():
        QMessageBox.information(None, version.APP_NAME,
                                f"{version.APP_NAME} is already running.\n\n"
                                "Use the window that is already open (or its tray icon). Two "
                                "copies would register the hotkeys twice.")
        return 0
    report, demos = prepare_data_folder()
    hotkeys = None if args.safe_mode else HotkeyManager()
    engine = window = None
    try:
        engine, _hud, window = build_app(Win32Input(), hotkeys, safe_mode=args.safe_mode)
        window._interactive = True      # a user can lose work now: ask before discarding it
        if hotkeys is not None:
            hotkeys.start()
        window.show_initial()
        shortcut.ensure_desktop_shortcut(window._settings)
        for raw in args.files:
            candidate = Path(raw).expanduser()
            if candidate.is_file() and window._open_path(candidate):
                break
        window.show_migration_notice(report, demos)
        window.maybe_offer_install()      # one-time: turn a download into an installed app
        window.maybe_welcome()
        return app.exec()
    finally:
        if hotkeys is not None:
            hotkeys.shutdown()
        safety.release_all("exit")
        single_instance.release()


if __name__ == "__main__":
    sys.exit(main())
