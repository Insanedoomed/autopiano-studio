"""The one place the app's version, name and release URL live.

``--version``, the window title, the About box, the .exe version resource (see
``win_version_info``) and the GitHub tag all read from here. Bump ``__version__``
and retag; nothing else. ``BUILD`` distinguishes rebuilds that keep the same
public version; it is shown only in the About box.

``REPO_SLUG`` is the only line to change once you publish: it powers the manual
"Check for updates" button (which just opens the Releases page, no self-update).
"""

from __future__ import annotations

import re

#: What people read. Every window, the About box, ``--version``, the crash log
#: and the .exe's Properties all show this string.
__version__ = "V1.3.6"

#: Distinguishes same-version rebuilds in the About box. Bump for a new build of
#: the same release (the public version stays ``__version__``).
BUILD = "2026-12-07.4"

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
