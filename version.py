"""The one place the app's version, name and release URL live.

``--version``, the window title, the About box, the .exe version resource and the
GitHub tag all read from here. Bump ``__version__`` and retag; nothing else.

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


def version_text() -> str:
    """The line ``--version`` prints and the About box shows."""
    return f"{APP_NAME} {__version__} (Windows x64, PySide6)"
