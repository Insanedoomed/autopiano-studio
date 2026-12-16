"""The one place the app's version, name and public URLs live.

``--version``, the window title, the About box, the .exe version resource (see
``win_version_info``) and the GitHub tag all read from here. Bump ``__version__``
and retag; nothing else. ``BUILD`` distinguishes rebuilds that keep the same
public version; it is shown only in the About box.

``REPO_SLUG`` is the only line to change once you publish: it powers the manual
"Check for updates" button (which just opens the Releases page, no self-update).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

#: What people read. Every window, the About box, ``--version``, the crash log
#: and the .exe's Properties all show this string.
__version__ = "V1.6"

#: Distinguishes same-version rebuilds in the About box. Bump for a new build of
#: the same release (the public version stays ``__version__``).
BUILD = "2026-12-15.07"

#: Owner / publisher of the app (shown in the About box and in the .exe's
#: Properties > Details as the company name).
AUTHOR = "InsaneDoomed"
PUBLISHER = AUTHOR
AUTHOR_URL = "https://github.com/InsaneDoomed"

APP_NAME = "Auto Piano Studio"
APP_TITLE = f"{APP_NAME} {__version__}"
ORGANISATION = PUBLISHER

#: <owner>/<repo> on GitHub (this is the published repository).
REPO_SLUG = "Insanedoomed/autopiano-studio"
REPO_URL = f"https://github.com/{REPO_SLUG}"
RELEASES_URL = f"{REPO_URL}/releases"
ISSUES_URL = f"{REPO_URL}/issues"
UPDATE_CHECK_URL = RELEASES_URL

#: The Roblox piano sheet library the Play page's Browse button opens.
SHEET_SITE_URL = "https://www.sheetmusicgo.com/en/robloxpiano"


def sheet_url(text: str) -> str | None:
    """A safe https SheetMusicGo URL from pasted text, or None for another site."""
    text = (text or "").strip().strip("\"'")
    if (not text or any(ch.isspace() for ch in text)
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in text)):
        return None
    if text.startswith("//"):
        text = "https:" + text
    elif "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if host not in ("sheetmusicgo.com", "www.sheetmusicgo.com"):
        return None
    if parts.username or parts.password or port is not None:
        return None
    return urlunsplit(("https", "www.sheetmusicgo.com", parts.path or "/",
                       parts.query, parts.fragment))


def version_tuple() -> tuple[int, int, int]:
    """``(1, 1, 0)`` for the Windows version resource.

    ``__version__`` is a display string ("V1.1"), so the digits are pulled out of
    it and padded: the .exe resource is always three numbers, as Windows wants.
    """
    numbers = [int(part) for part in re.findall(r"\d+", __version__)] or [0]
    major, minor, patch = (numbers + [0, 0, 0])[:3]
    return major, minor, patch


def win_version_info() -> str:
    """The PyInstaller ``version=`` resource, generated from ``__version__``.

    The build specs write this to ``build/version_info.txt``, so the .exe's
    Properties > Details can never disagree with ``--version``.
    """
    major, minor, patch = version_tuple()
    numbers = f"{major}, {minor}, {patch}, 0"
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({numbers}),
    prodvers=({numbers}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', '{PUBLISHER}'),
        StringStruct('FileDescription', '{APP_NAME} - auto piano player'),
        StringStruct('FileVersion', '{__version__}'),
        StringStruct('InternalName', 'AutoPianoStudio'),
        StringStruct('LegalCopyright', 'MIT License - {AUTHOR}'),
        StringStruct('OriginalFilename', 'AutoPianoStudio.exe'),
        StringStruct('ProductName', '{APP_NAME}'),
        StringStruct('ProductVersion', '{__version__}')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def version_text() -> str:
    """The line ``--version`` prints and the About box shows."""
    return f"{APP_NAME} {__version__} by {AUTHOR} (Windows x64, PySide6)"
