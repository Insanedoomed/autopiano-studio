"""Create a Desktop shortcut to this copy of Auto Piano Studio.

The installer creates one automatically. This module backs the **Create desktop
shortcut** button in *About and help*, so the standalone .exe can do the same
without an installer. It uses the Windows Script Host through PowerShell and the
current executable, so the shortcut always launches this exact copy.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import paths

SHORTCUT_NAME = "Auto Piano Studio.lnk"
SHORTCUT_DONE_KEY = "appearance/desktop_shortcut_done"
DESKTOP_SHORTCUT_ENV = "AUTOPIANO_SHORTCUT_DESKTOP"
_TARGET_ENV = "AUTOPIANO_SHORTCUT_TARGET"
_ARGS_ENV = "AUTOPIANO_SHORTCUT_ARGS"
_WORKDIR_ENV = "AUTOPIANO_SHORTCUT_WORKDIR"
_ICON_ENV = "AUTOPIANO_SHORTCUT_ICON"

_POWERSHELL = r"""
$ErrorActionPreference = 'Stop'
if ($env:AUTOPIANO_SHORTCUT_DESKTOP) {
    $desktop = $env:AUTOPIANO_SHORTCUT_DESKTOP
} else {
    $desktop = [Environment]::GetFolderPath('Desktop')
}
if (-not $desktop) { throw 'Windows did not report a Desktop folder.' }
$path = Join-Path $desktop 'Auto Piano Studio.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($path)
$shortcut.TargetPath = $env:AUTOPIANO_SHORTCUT_TARGET
if ($env:AUTOPIANO_SHORTCUT_ARGS) { $shortcut.Arguments = $env:AUTOPIANO_SHORTCUT_ARGS }
$shortcut.WorkingDirectory = $env:AUTOPIANO_SHORTCUT_WORKDIR
if ($env:AUTOPIANO_SHORTCUT_ICON) { $shortcut.IconLocation = $env:AUTOPIANO_SHORTCUT_ICON }
$shortcut.Description = 'Auto Piano Studio'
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


def create_desktop_shortcut(desktop: Path | None = None, timeout: float = 30) -> tuple[bool, str]:
    """Create/replace ``Auto Piano Studio.lnk`` and return ``(ok, message)``.

    ``desktop`` is only for tests; normally Windows' known Desktop folder is
    used, so a redirected OneDrive Desktop works too.
    """
    if sys.platform != "win32":
        return False, "Desktop shortcuts are only available on Windows."
    target, arguments, workdir = shortcut_target()
    if not target.is_file():
        return False, f"The app executable was not found: {target}"

    env = os.environ.copy()
    env[_TARGET_ENV] = str(target)
    env[_ARGS_ENV] = arguments
    env[_WORKDIR_ENV] = str(workdir)
    env[_ICON_ENV] = shortcut_icon()
    if desktop is not None:
        env[DESKTOP_SHORTCUT_ENV] = str(desktop)
    else:
        env.pop(DESKTOP_SHORTCUT_ENV, None)

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL],
            capture_output=True, text=True, timeout=timeout, env=env,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not create the desktop shortcut: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return False, f"Could not create the desktop shortcut. {detail}".strip()
    path = (result.stdout or "").strip() or SHORTCUT_NAME
    return True, f"Desktop shortcut created: {path}"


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
