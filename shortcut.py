"""Shortcuts to Auto Piano Studio: the Desktop and the Start menu.

Windows Search lists Start menu shortcuts as apps (with an *Uninstall* action
when an Apps & Features entry points at them), so the Start menu shortcut is
what makes an install feel like a normal program. The setup creates both; this
module creates them for the standalone .exe as well, and :mod:`app_install`
re-points them at the installed copy.

Creation goes through the Windows Script Host (``WScript.Shell``) so the result
is an ordinary ``.lnk`` that Explorer, pinning and Search all understand. The
target is always the running executable, so the shortcut launches this exact
copy.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import paths

SHORTCUT_NAME = "Auto Piano Studio.lnk"
COMMENT = "Auto Piano Studio"
SHORTCUT_DONE_KEY = "appearance/desktop_shortcut_done"

DESKTOP_ENV = "AUTOPIANO_SHORTCUT_DESKTOP"
START_MENU_ENV = "AUTOPIANO_START_MENU_DIR"
_FOLDER_ENV = "AUTOPIANO_SHORTCUT_FOLDER"
_NAME_ENV = "AUTOPIANO_SHORTCUT_NAME"
_TARGET_ENV = "AUTOPIANO_SHORTCUT_TARGET"
_ARGS_ENV = "AUTOPIANO_SHORTCUT_ARGS"
_WORKDIR_ENV = "AUTOPIANO_SHORTCUT_WORKDIR"
_ICON_ENV = "AUTOPIANO_SHORTCUT_ICON"
_COMMENT_ENV = "AUTOPIANO_SHORTCUT_COMMENT"

_CREATE = r"""
$ErrorActionPreference = 'Stop'
$folder = $env:AUTOPIANO_SHORTCUT_FOLDER
if (-not $folder) { $folder = [Environment]::GetFolderPath('Desktop') }
if (-not $folder) { throw 'Windows did not report the shortcut folder.' }
New-Item -ItemType Directory -Force -Path $folder | Out-Null
$path = Join-Path $folder $env:AUTOPIANO_SHORTCUT_NAME
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($path)
$shortcut.TargetPath = $env:AUTOPIANO_SHORTCUT_TARGET
if ($env:AUTOPIANO_SHORTCUT_ARGS) { $shortcut.Arguments = $env:AUTOPIANO_SHORTCUT_ARGS }
$shortcut.WorkingDirectory = $env:AUTOPIANO_SHORTCUT_WORKDIR
if ($env:AUTOPIANO_SHORTCUT_ICON) { $shortcut.IconLocation = $env:AUTOPIANO_SHORTCUT_ICON }
$shortcut.Description = $env:AUTOPIANO_SHORTCUT_COMMENT
$shortcut.Save()
Write-Output $path
"""


def shortcut_target() -> tuple[Path, str, Path]:
    """``(target, arguments, working directory)`` for this copy of the app."""
    target = Path(sys.executable).resolve()
    workdir = paths.exe_dir()
    if getattr(sys, "frozen", False):
        return target, "", workdir
    return target, f'"{workdir / "main.py"}"', workdir


def shortcut_icon() -> str:
    """The icon path for a source checkout; frozen builds use the exe's own icon."""
    if getattr(sys, "frozen", False):
        return ""
    icon = paths.exe_dir() / "assets" / "AutoPianoStudio.ico"
    return str(icon) if icon.is_file() else ""


def desktop_dir() -> Path | None:
    """Windows' Desktop folder, including a OneDrive-redirected one."""
    env = os.environ.get(DESKTOP_ENV, "").strip()
    if env:
        return Path(env)
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _kind = winreg.QueryValueEx(key, "Desktop")
            if value:
                return Path(os.path.expandvars(str(value)))
        except OSError:
            pass
    return Path.home() / "Desktop"


def start_menu_dir() -> Path | None:
    """The per-user Start menu Programs folder."""
    env = os.environ.get(START_MENU_ENV, "").strip()
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def _powershell(script: str, env: dict[str, str], timeout: float) -> tuple[bool, str, str]:
    """Run one PowerShell command; ``(ok, stdout, error detail)``."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=timeout, env=env, creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "", str(exc)
    if result.returncode != 0:
        return False, result.stdout or "", (result.stderr or result.stdout or "").strip()
    return True, (result.stdout or "").strip(), ""


def create_shortcut(folder: Path | None, target: Path, *, name: str = SHORTCUT_NAME,
                    arguments: str = "", workdir: Path | None = None, icon: str = "",
                    comment: str = COMMENT, timeout: float = 30) -> tuple[bool, str]:
    """Create/replace a ``.lnk``; ``folder=None`` means the Desktop.

    Returns ``(ok, created path)`` or ``(False, reason)``.
    """
    if sys.platform != "win32":
        return False, "Shortcuts are only available on Windows."
    target = Path(target)
    if not target.is_file():
        return False, f"The app executable was not found: {target}"
    env = os.environ.copy()
    env[_FOLDER_ENV] = str(folder) if folder is not None else ""
    env[_NAME_ENV] = name
    env[_TARGET_ENV] = str(target)
    env[_ARGS_ENV] = arguments
    env[_WORKDIR_ENV] = str(workdir or target.parent)
    env[_ICON_ENV] = icon
    env[_COMMENT_ENV] = comment
    ok, out, detail = _powershell(_CREATE, env, timeout)
    if not ok:
        return False, f"Could not create the shortcut. {detail}".strip()
    return True, out or name


def create_desktop_shortcut(desktop: Path | None = None, timeout: float = 30, *,
                            target: Path | None = None, arguments: str | None = None,
                            workdir: Path | None = None,
                            icon: str | None = None) -> tuple[bool, str]:
    """Create/replace ``Auto Piano Studio.lnk`` on the Desktop.

    ``desktop`` is only for tests; normally Windows' known Desktop folder is
    used, so a redirected OneDrive Desktop works too. ``target``/``workdir``/
    ``icon`` let an install point the shortcut at the installed copy.
    """
    if target is None:
        target, arguments, workdir = shortcut_target()
        icon = shortcut_icon() if icon is None else icon
    if desktop is None:
        desktop = desktop_dir()
    ok, detail = create_shortcut(desktop, target, arguments=arguments or "",
                                 workdir=workdir, icon=icon or "", timeout=timeout)
    return (True, f"Desktop shortcut created: {detail}") if ok else (False, detail)


def create_start_menu_shortcut(target: Path, name: str = SHORTCUT_NAME) -> tuple[bool, str]:
    """Create/replace the Start menu shortcut for ``target``."""
    folder = start_menu_dir()
    if folder is None:
        return False, "Windows did not report a Start menu folder."
    ok, detail = create_shortcut(folder, target, name=name)
    return (True, f"Start menu shortcut created: {detail}") if ok else (False, detail)


def ensure_desktop_shortcut(settings=None, desktop: Path | None = None) -> tuple[bool, str]:
    """Create the Desktop shortcut once for a frozen copy, even if the user
    installed the portable/standalone build instead of running the setup.

    The setup already creates one; this is the safety net for the downloaded
    single .exe and the portable zip. Once it has succeeded (or the user has
    deleted the shortcut later) the marker stops it from coming back.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False, ""
    if settings is not None:
        try:
            if bool(settings.value(SHORTCUT_DONE_KEY, False, bool)):
                return False, ""
        except (TypeError, ValueError):
            pass
    # A short timeout keeps a broken PowerShell/Desktop from holding the splash
    # screen hostage; a failure is silent and retried on the next launch.
    ok, message = create_desktop_shortcut(desktop, timeout=12)
    if ok and settings is not None:
        try:
            settings.setValue(SHORTCUT_DONE_KEY, True)
            settings.sync()
        except (TypeError, ValueError):
            pass
    return ok, message
