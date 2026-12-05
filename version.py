"""The one place the app's version, name and release URL live.

``--version``, the window title, the About box, the .exe version resource (see
``win_version_info``) and the GitHub tag all read from here. Bump ``__version__``
and retag; nothing else.

``REPO_SLUG`` is the only line to change once you publish: it powers the manual
"Check for updates" button (which just opens the Releases page, no self-update).
"""

from __future__ import annotations

__version__ = "3.0.0"

APP_NAME = "Auto Piano Studio"
APP_TITLE = f"{APP_NAME} {__version__}"
ORGANISATION = "Auto Piano Studio"

#: <owner>/<repo> on GitHub. Change this once before the first release.
REPO_SLUG = "your-name/autopiano-studio"
REPO_URL = f"https://github.com/{REPO_SLUG}"
RELEASES_URL = f"{REPO_URL}/releases"
ISSUES_URL = f"{REPO_URL}/issues"
UPDATE_CHECK_URL = RELEASES_URL


def version_tuple() -> tuple[int, ...]:
    """``(3, 0, 0)`` for the Windows version resource."""
    return tuple(int(part) for part in __version__.split(".") if part.isdigit()) or (0,)


def win_version_info() -> str:
    """The PyInstaller ``version=`` resource, generated from ``__version__``.

    The build specs write this to ``build/version_info.txt``, so the .exe's
    Properties > Details can never disagree with ``--version``.
    """
    major, minor, patch = (tuple(version_tuple()) + (0, 0))[:3]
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
        StringStruct('CompanyName', '{ORGANISATION}'),
        StringStruct('FileDescription', '{APP_NAME} - auto piano player'),
        StringStruct('FileVersion', '{__version__}'),
        StringStruct('InternalName', 'AutoPianoStudio'),
        StringStruct('LegalCopyright', 'MIT License'),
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
    return f"{APP_NAME} {__version__} (Windows x64, PySide6)"
