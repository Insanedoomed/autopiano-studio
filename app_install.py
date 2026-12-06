"""Make a downloaded copy a normal installed Windows app - and remove it again.

The setup already installs the app properly: it writes the per-user *Uninstall*
key that **Settings > Apps** lists (with its Uninstall button), adds a **Start
menu** shortcut (which is what Windows Search lists as an app, with an Uninstall
action) and a Desktop shortcut. A downloaded single ``.exe`` or portable folder
has none of that, so Windows says the app is not installed and there is nothing
to uninstall anywhere.

:func:`install` closes that gap without an installer: it copies the program to
``%LOCALAPPDATA%\\Programs\\Auto Piano Studio`` (never ``Program Files``, never an
administrator prompt), creates both shortcuts and writes the *same* Uninstall
entry the setup writes, so an install made either way is one app that upgrades in
place instead of appearing twice. :func:`uninstall` removes the program, both
shortcuts and the entry, and leaves the songs and settings in
``%LOCALAPPDATA%\\AutoPianoStudio`` where they are.

The ``AUTOPIANO_INSTALL_*`` variables exist for the tests and CI: they point the
whole install/uninstall cycle at a temporary folder and a throwaway registry key,
so a test never touches the real app entry or the user's shortcuts.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import paths
import shortcut
import single_instance
import version

#: The setup's own AppId (``installer/AutoPianoStudio.iss``), so a self-install
#: and a setup install share one Apps & Features entry.
APP_KEY = "{B0F2A0A1-3C6D-4E2B-9A6A-1D2F7A9C4E10}_is1"
UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
EXE_NAME = "AutoPianoStudio.exe"

DIR_ENV = "AUTOPIANO_INSTALL_DIR"
KEY_ENV = "AUTOPIANO_INSTALL_KEY"
#: QSettings key: the first-run install offer is shown once, never again.
OFFER_KEY = "app/install_offered"

_SKIP_NAMES = frozenset({"portable.txt", "crash_log.txt", ".migrated-from-source",
                         ".demos-installed", *paths.DATA_FILES})

if sys.platform == "win32":
    import winreg
else:  # pragma: no cover - the app is Windows-only; this keeps imports harmless
    winreg = None  # type: ignore[assignment]


@dataclass(frozen=True)
class InstallInfo:
    """One registered install: where it lives and which registry entry says so."""

    location: Path
    exe: Path
    key: str
    hive: int


# --------------------------------------------------------------------------
# Where the program goes
# --------------------------------------------------------------------------


def target_dir() -> Path:
    """``%LOCALAPPDATA%\\Programs\\Auto Piano Studio`` (a test can override it)."""
    override = os.environ.get(DIR_ENV, "").strip()
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if not base:
        return Path.home() / "AppData" / "Local" / "Programs" / "Auto Piano Studio"
    return Path(base) / "Programs" / "Auto Piano Studio"


def key_name() -> str:
    """The Uninstall subkey name (a test can override it)."""
    return os.environ.get(KEY_ENV, "").strip() or APP_KEY


def can_install() -> bool:
    """True for a packaged copy that is not deliberately portable."""
    return paths.is_frozen() and not paths.portable()


def _uninstall_path() -> str:
    return f"{UNINSTALL_ROOT}\\{key_name()}"


def data_folder() -> Path:
    """Where the installed app keeps songs and settings (for the messages).

    ``paths.data_dir()`` answers for *this* process, which may be a source
    checkout or a portable copy; the installed app always uses the per-user
    folder (or an explicit ``AUTOPIANO_DATA_DIR``).
    """
    override = os.environ.get(paths.OVERRIDE_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return paths.installed_data_dir()


# --------------------------------------------------------------------------
# Reading the registry
# --------------------------------------------------------------------------


def _views() -> tuple[int, ...]:
    """Both registry views, so a 32-bit Python still sees a 64-bit entry."""
    if winreg is None:
        return (0,)
    views: list[int] = []
    for name in ("KEY_WOW64_64KEY", "KEY_WOW64_32KEY"):
        value = getattr(winreg, name, 0)
        if value and value not in views:
            views.append(value)
    return tuple(views) or (0,)


def _values(hive: int, subkey: str, view: int) -> dict[str, object] | None:
    """Every value of one key, or ``None`` when it does not exist."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
            out: dict[str, object] = {}
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                out[name] = value
                index += 1
            return out
    except OSError:
        return None


def _exe_from(command: str) -> Path | None:
    """The executable in an ``UninstallString`` (quoted or bare)."""
    text = command.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            return Path(text[1:end])
    match = re.match(r"(?i)^(.+?\.exe)\b", text)
    return Path(match.group(1)) if match else None


def _location_from(values: dict[str, object]) -> Path:
    """Where the program lives, from ``InstallLocation``, then the uninstaller."""
    text = str(values.get("InstallLocation") or "").strip()
    if text:
        return Path(text)
    exe = _exe_from(str(values.get("UninstallString") or ""))
    if exe is not None:
        return exe.parent
    icon = str(values.get("DisplayIcon") or "").split(",")[0].strip().strip('"')
    return Path(icon).parent if icon else target_dir()


def _entry_at(hive: int, subkey: str, view: int) -> InstallInfo | None:
    values = _values(hive, subkey, view)
    if not values:
        return None
    if not str(values.get("DisplayName") or "").strip():
        return None                              # not an app entry
    location = _location_from(values)
    return InstallInfo(location, location / EXE_NAME, subkey, hive)


def installed() -> InstallInfo | None:
    """The install Windows knows about (this app's), or ``None``."""
    if winreg is None:
        return None
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in _views():
            entry = _entry_at(hive, _uninstall_path(), view)
            if entry is not None:
                return entry
    return None


def is_installed() -> bool:
    """True when an Apps & Features entry points at a program that is really there."""
    info = installed()
    return bool(info and info.exe.is_file())


def running_from_install() -> bool:
    """True when this process is the installed copy (uninstall may delete itself)."""
    info = installed()
    return bool(info and _same_dir(paths.exe_dir(), info.location))


# --------------------------------------------------------------------------
# Installing
# --------------------------------------------------------------------------


def install() -> tuple[bool, str]:
    """Copy this packaged copy into place, add shortcuts and register it."""
    if sys.platform != "win32":
        return False, "Installing is only available on Windows."
    if not paths.is_frozen():
        return False, "Only the packaged app can install itself; this is a source checkout."
    if paths.portable():
        return False, ("This copy is deliberately portable (portable.txt next to the app), so it "
                       "is not installed. Delete its folder to remove it.")
    source = paths.exe_dir()
    target = target_dir()
    if _is_inside(target, source) and not _same_dir(target, source):
        return False, f"Refusing to install into a folder inside the app itself: {target}"
    try:
        if not _same_dir(source, target):
            _copy_app(source, target)
    except OSError as exc:
        return False, f"Could not copy the app to {target}: {exc}"
    exe = target / EXE_NAME
    if not exe.is_file():
        return False, f"The copy finished, but {exe} is missing. Try again from the .exe itself."
    ok, message = shortcut.create_start_menu_shortcut(exe)
    if not ok:
        return False, message
    desktop_ok, desktop_message = shortcut.create_desktop_shortcut(target=exe)
    try:
        _write_uninstall(exe, target)
    except OSError as exc:
        return False, f"The app was copied, but Windows could not be told about it: {exc}"
    _refresh_shell()
    result = (f"{version.APP_NAME} is installed in {target}. Windows lists it in the Start menu "
              f"and in Settings > Apps, with an Uninstall button. Songs and settings stay in "
              f"{data_folder()}.")
    if not desktop_ok:
        result += f" (The Desktop shortcut was not created: {desktop_message})"
    return True, result


def _copy_app(source: Path, target: Path) -> None:
    """Copy the one-file .exe, or the whole one-folder bundle, minus user files."""
    target.mkdir(parents=True, exist_ok=True)
    if (source / "_internal").is_dir():          # one-folder build: carry the bundle across
        def skip(folder: str, names: list[str]) -> set[str]:
            """No portable marker, logs, or songs/settings from beside the .exe."""
            skipped = {name for name in names
                       if name.lower() in _SKIP_NAMES or name.lower().endswith(".log")}
            if Path(folder) == source:
                skipped.update(name for name in names if name.lower().endswith(".txt"))
            return skipped

        shutil.copytree(source, target, dirs_exist_ok=True, ignore=skip)
        return
    shutil.copy2(Path(sys.executable), target / EXE_NAME)


def _write_uninstall(exe: Path, location: Path) -> None:
    """Write the per-user entry Settings > Apps and the Start menu read."""
    if winreg is None:
        raise OSError("The Windows registry is not available.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _uninstall_path(), 0,
                            winreg.KEY_WRITE) as key:
        def text(name: str, value: str) -> None:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

        text("DisplayName", version.APP_NAME)
        text("DisplayVersion", version.__version__)
        text("Publisher", version.PUBLISHER)
        text("DisplayIcon", f"{exe},0")
        text("InstallLocation", str(location))
        text("UninstallString", f'"{exe}" --uninstall')
        text("QuietUninstallString", f'"{exe}" --uninstall --quiet')
        text("URLInfoAbout", version.REPO_URL)
        text("HelpLink", version.ISSUES_URL)
        text("Comments", "Plays piano sheets into a game window.")
        text("InstallDate", time.strftime("%Y%m%d"))
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, _size_kb(location))


def _size_kb(folder: Path) -> int:
    """The folder size Settings > Apps shows, in KiB (0 is not allowed)."""
    total = 0
    for item in folder.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return max(1, total // 1024)


# --------------------------------------------------------------------------
# Uninstalling
# --------------------------------------------------------------------------


def uninstall(*, allow_running_self: bool = False) -> tuple[bool, str]:
    """Remove the installed copy and its shortcuts; keep songs and settings.

    ``allow_running_self`` is for the in-app Uninstall button, where this process
    *is* the copy being removed and holds the single-instance lock. Every other
    caller (Settings > Apps, ``--uninstall``) must not delete a folder a running
    copy still needs, so it asks the user to close the app first.
    """
    if sys.platform != "win32":
        return False, "Uninstalling is only available on Windows."
    info = installed()
    if info is None:
        return False, f"{version.APP_NAME} is not installed for this user."
    if not allow_running_self and _another_copy_runs():
        return False, (f"{version.APP_NAME} is open, so nothing was removed. Close it (and any "
                       f"other copy of {version.APP_NAME}) and try again.")
    target = info.location
    keep = f"Your songs and settings are still in {data_folder()}."
    if _same_dir(target, paths.exe_dir()) and _looks_like_install(target):
        # The folder holds the running .exe, so it is deleted after this process ends.
        _remove_registry(info)
        _remove_shortcuts()
        _refresh_shell()
        if not _schedule_delete(target, os.getpid()):
            return False, (f"{version.APP_NAME}'s shortcuts and Apps entry were removed, but "
                           f"{target} could not be deleted. Delete that folder by hand.")
        return True, f"{version.APP_NAME} was uninstalled. {keep}"
    removed = _remove_tree(target)
    _remove_registry(info)
    _remove_shortcuts()
    _refresh_shell()
    if not removed:
        if not _looks_like_install(target):
            return False, (f"{version.APP_NAME} was removed from the Start menu and Settings > Apps. "
                           f"{target} was left alone because it no longer holds AutoPianoStudio.exe.")
        return False, (f"{version.APP_NAME} was removed from the Start menu and Settings > Apps, "
                       f"but {target} could not be deleted. Close any copy running from it and "
                       f"delete that folder.")
    return True, f"{version.APP_NAME} was uninstalled from {target}. {keep}"


def _remove_registry(info: InstallInfo | None) -> None:
    """Delete this entry (and our canonical one, if it is a different key)."""
    if winreg is None:
        return
    targets: list[tuple[int, str]] = []
    if info is not None:
        targets.append((info.hive, info.key))
    targets.append((winreg.HKEY_CURRENT_USER, _uninstall_path()))
    seen: set[tuple[int, str]] = set()
    for hive, subkey in targets:
        if (hive, subkey) in seen:
            continue
        seen.add((hive, subkey))
        try:
            winreg.DeleteKey(hive, subkey)
        except OSError:
            pass


def _remove_shortcuts() -> None:
    """Delete our Desktop and Start menu shortcuts (never anybody else's files)."""
    for folder in (shortcut.desktop_dir(), shortcut.start_menu_dir()):
        if folder is None:
            continue
        link = Path(folder) / shortcut.SHORTCUT_NAME
        try:
            link.unlink()
        except OSError:
            pass


def _looks_like_install(folder: Path) -> bool:
    """Only a folder that really holds our program may be deleted recursively."""
    try:
        if folder.parent == folder or folder == Path.home():
            return False
        return (folder / EXE_NAME).is_file()
    except OSError:
        return False


def _remove_tree(folder: Path) -> bool:
    if not _looks_like_install(folder):
        return False                    # never rmtree a folder that is not this app
    try:
        shutil.rmtree(folder)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _another_copy_runs() -> bool:
    """True when a copy of the app holds the single-instance lock."""
    if sys.platform != "win32":
        return False
    lock = single_instance.InstanceLock()
    if lock.acquire():
        lock.release()
        return False
    return True


def _schedule_delete(folder: Path, pid: int) -> bool:
    """Delete ``folder`` just after this process exits (PowerShell, no window)."""
    script = Path(tempfile.gettempdir()) / f"autopiano-cleanup-{pid}.ps1"
    folder_literal = str(folder).replace("'", "''")
    script_literal = str(script).replace("'", "''")
    body = (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        f"try {{ Wait-Process -Id {int(pid)} -Timeout 90 }} catch {{}}\n"
        "Start-Sleep -Milliseconds 800\n"
        # A one-file build's bootloader exits a moment after the app itself, so retry.
        "for ($i = 0; $i -lt 20; $i++) {\n"
        f"  Remove-Item -LiteralPath '{folder_literal}' -Recurse -Force\n"
        f"  if (-not (Test-Path -LiteralPath '{folder_literal}')) {{ break }}\n"
        "  Start-Sleep -Milliseconds 500\n"
        "}\n"
        f"Remove-Item -LiteralPath '{script_literal}' -Force\n"
    )
    try:
        script.write_text(body, encoding="utf-8")
    except OSError:
        return False
    # CREATE_NO_WINDOW, not DETACHED_PROCESS: a detached powershell.exe has no
    # console and exits without running the script.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(script)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, cwd=str(Path(tempfile.gettempdir())), creationflags=flags)
    except OSError:
        return False
    return True


def _refresh_shell() -> None:
    """Tell Explorer that the Start menu and Apps list changed."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.WinDLL("shell32").SHChangeNotify(0x08000000, 0x0000, None, None)  # SHCNE_ASSOCCHANGED
    except Exception:                                    # pragma: no cover - cosmetic only
        pass


# --------------------------------------------------------------------------
# Small path helpers (Windows compares paths case-insensitively)
# --------------------------------------------------------------------------


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return False


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child_text = os.path.normcase(str(Path(child).resolve()))
        parent_text = os.path.normcase(str(Path(parent).resolve()))
    except OSError:
        return False
    return child_text.startswith(parent_text + os.sep)
