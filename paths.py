"""One owner of every folder and file the app writes.

Resolution order (first wins):

1. ``AUTOPIANO_DATA_DIR`` in the environment (tests and ``--selftest`` use this).
2. ``portable.txt`` next to the executable -> data lives next to the .exe (USB stick).
3. Running from source -> the folder that holds ``main.py`` (exactly like V2, so
   existing source users keep their library where it is).
4. The frozen .exe -> ``%LOCALAPPDATA%\\AutoPianoStudio``. Never Documents,
   OneDrive or the Desktop: sync engines and Defender's Controlled Folder Access
   break unsigned writes there. Never ``C:\\Program Files`` (not writable).
5. If that folder cannot be written -> ``%TEMP%\\AutoPianoStudio`` and the app says so.

:func:`migrate_legacy` copies (never moves) an older source install next to the
.exe into the data folder, keeping both files on a name clash. :func:`install_demos`
puts the six bundled demo songs in the data folder on first run.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

APP_ID = "AutoPianoStudio"
APP_NAME = "Auto Piano Studio"
OVERRIDE_ENV = "AUTOPIANO_DATA_DIR"
PORTABLE_MARKER = "portable.txt"
MIGRATION_MARKER = ".migrated-from-source"
DEMO_MARKER = ".demos-installed"
SETTINGS_NAME = "autopiano_settings.ini"
LIBRARY_NAME = "autopiano_library.json"
PROFILES_NAME = "autopiano_profiles.json"
GAMES_NAME = "autopiano_games.json"
EXPORTS_DIR = "Exports"
DATA_DIRS = ("Setlists", "Custom_Themes", ".history", "Backup_Archive", "Piano_Sound")
DATA_FILES = (SETTINGS_NAME, LIBRARY_NAME, PROFILES_NAME, GAMES_NAME, "autorecovery_state.tmp")

#: Song-like ``*.txt`` that are never songs (mirrors ``storage.EXCLUDED_NAMES``).
_NOT_SONGS = frozenset({"requirements.txt", "requirements-dev.txt", "readme.txt",
                        "license.txt", "changelog.txt"})

_override: Path | None = None
_cache: Path | None = None
_fallback_from: Path | None = None
_portable: bool | None = None


# --------------------------------------------------------------------------
# Where things are
# --------------------------------------------------------------------------


def exe_dir() -> Path:
    """Folder of the running executable (frozen) or of ``main.py`` (source)."""
    if getattr(sys, "frozen", False):
        try:
            return Path(sys.executable).resolve().parent
        except OSError:  # pragma: no cover - a removed drive
            return Path.cwd()
    return Path(__file__).resolve().parent


def is_frozen() -> bool:
    """True when running from the PyInstaller .exe."""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path | None:
    """The onefile unpack folder (``sys._MEIPASS``), or ``None`` when not bundled."""
    root = getattr(sys, "_MEIPASS", None)
    return Path(root) if root else None


def _local_appdata() -> Path | None:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        return Path(base) / APP_ID if base else None
    base = os.environ.get("XDG_DATA_HOME")
    return Path(base) / APP_ID if base else Path.home() / ".local" / "share" / APP_ID


def _temp_dir() -> Path:
    return Path(tempfile.gettempdir()) / APP_ID


def installed_data_dir() -> Path:
    """The per-user folder an installed copy uses (no portable marker, no probing)."""
    return _local_appdata() or _temp_dir()


def is_writable(folder: Path) -> bool:
    """True if ``folder`` can be created and a file written into it."""
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        probe = Path(folder) / ".write-test"
        probe.write_bytes(b"x")
        probe.unlink()
        return True
    except OSError:
        return False


def portable() -> bool:
    """True when ``portable.txt`` sits next to the executable."""
    global _portable
    if _portable is None:
        _portable = (exe_dir() / PORTABLE_MARKER).is_file()
    return _portable


def _resolve() -> Path:
    global _fallback_from
    if _override is not None:
        return _override
    env = os.environ.get(OVERRIDE_ENV, "").strip()
    if env:
        return Path(env).expanduser()
    if portable():
        return exe_dir()
    if not is_frozen():
        return Path(__file__).resolve().parent
    base = _local_appdata() or _temp_dir()
    if is_writable(base):
        return base
    _fallback_from = base
    return _temp_dir()


def data_dir() -> Path:
    """The folder every song, setting and export lives in (cached)."""
    global _cache
    if _cache is None:
        _cache = _resolve()
    return _cache


def set_data_dir(folder: Path | str) -> None:
    """Force the data folder (tests, ``--selftest``); ``None`` restores automatic."""
    global _cache, _override, _fallback_from, _portable
    _cache = Path(folder) if folder is not None else None
    _override = Path(folder) if folder is not None else None
    _fallback_from = None
    _portable = None


def reset() -> None:
    """Forget the cached answer (used by tests that change the environment)."""
    set_data_dir(None)  # type: ignore[arg-type]


def ensure() -> Path:
    """The data folder, created if needed."""
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def data_file(name: str) -> Path:
    """A file inside the data folder."""
    return data_dir() / name


def exports_dir() -> Path:
    """``Exports/`` in the data folder (created on demand; exports only)."""
    folder = data_dir() / EXPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def fallback_reason() -> str:
    """A sentence for the About box when ``%LOCALAPPDATA%`` was not writable."""
    if _fallback_from is None:
        return ""
    return (f"{_fallback_from} could not be written, so songs and settings are kept in "
            f"{data_dir()} for this run. Move the app somewhere writable to fix it.")


def describe() -> str:
    """One readable line about where the data lives (diagnostics / About)."""
    mode = "portable" if portable() else ("exe" if is_frozen() else "source")
    text = f"Data folder: {data_dir()}  ({mode})"
    reason = fallback_reason()
    return f"{text}\n{reason}" if reason else text


def open_folder(folder: Path | str) -> bool:
    """Open ``folder`` in the desktop file manager (best effort, never raises)."""
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            import subprocess
            subprocess.Popen(["open", str(folder)])
        else:
            import subprocess
            subprocess.Popen(["xdg-open", str(folder)])
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# One-time migration from an old source install
# --------------------------------------------------------------------------


@dataclass
class MigrationReport:
    """What :func:`migrate_legacy` copied (``copied`` and ``renamed`` are file names)."""

    source: Path
    copied: list[str] = field(default_factory=list)
    renamed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.copied)

    def summary(self) -> str:
        if not self.total:
            return "Nothing to copy from the old folder."
        text = f"Copied {self.total} item(s) from {self.source}"
        if self.renamed:
            text += f"; {len(self.renamed)} kept both copies (name clash, e.g. {self.renamed[0]})"
        if self.failed:
            text += f"; {len(self.failed)} could not be copied"
        return text


def _free_name(path: Path) -> Path:
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _copy_file(src: Path, dest_dir: Path, report: MigrationReport) -> None:
    try:
        target = dest_dir / src.name
        if target.exists():
            if target.stat().st_size == src.stat().st_size and \
                    target.read_bytes() == src.read_bytes():
                return                                   # already there: nothing to do
            target = _free_name(target)
            report.renamed.append(target.name)
        shutil.copy2(src, target)
        report.copied.append(target.name)
    except OSError as exc:
        report.failed.append(f"{src.name}: {exc}")


def _copy_tree(src: Path, dest_dir: Path, report: MigrationReport) -> None:
    for item in sorted(src.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(src)
        target = dest_dir / rel
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                continue
            shutil.copy2(item, target)
            report.copied.append(str(Path(src.name) / rel))
        except OSError as exc:
            report.failed.append(f"{rel}: {exc}")


def legacy_sources() -> list[Path]:
    """Folders an older copy of the app may have left its data in (frozen only)."""
    if not is_frozen():
        return []
    folder = exe_dir()
    return [] if folder.resolve() == data_dir().resolve() else [folder]


def migration_needed(source: Path | None = None) -> bool:
    """True when ``source`` holds an old install and this data folder is fresh."""
    if not is_frozen():
        return False
    source = Path(source) if source else exe_dir()
    if source.resolve() == data_dir().resolve():
        return False
    if (data_dir() / MIGRATION_MARKER).exists():
        return False
    return any((source / name).exists() for name in DATA_FILES + DATA_DIRS) or \
        any(p.is_file() and p.name.lower() not in _NOT_SONGS and not p.name.startswith(".")
            for p in source.glob("*.txt"))


def migrate_legacy(source: Path | None = None) -> MigrationReport | None:
    """Copy an old source install into the data folder, once. Never moves or deletes."""
    if not migration_needed(source):
        return None
    source = Path(source) if source else exe_dir()
    target = ensure()
    report = MigrationReport(source)
    for item in DATA_FILES:
        if (source / item).is_file():
            _copy_file(source / item, target, report)
    for name in DATA_DIRS:
        if (source / name).is_dir():
            _copy_tree(source / name, target / name, report)
    for song in sorted(source.glob("*.txt")):
        if song.is_file() and not song.name.startswith(".") and \
                song.name.lower() not in _NOT_SONGS:
            _copy_file(song, target, report)
    try:
        (target / MIGRATION_MARKER).write_text(
            f"copied from {source}\n", encoding="utf-8")
    except OSError:
        pass
    return report


# --------------------------------------------------------------------------
# Bundled demo songs
# --------------------------------------------------------------------------


def demo_dir() -> Path | None:
    """Where the six bundled demo songs are (``_MEIPASS/demos``, else ``tests/songs``)."""
    bundled = bundle_dir()
    if bundled is not None:
        folder = bundled / "demos"
        if folder.is_dir():
            return folder
    local = Path(__file__).resolve().parent / "tests" / "songs"
    return local if local.is_dir() else None


#: The sheets the first release shipped. They were written as note names (c, d, e ...)
#: instead of the app's piano keys, so they played nonsense. An installed copy that is
#: still exactly one of these is refreshed on the next launch; a user's edit is kept.
_V1_DEMO_SHEETS = {
    "Demo Twinkle": "c c g g a a g",
    "Demo Ode": "e e f g g f e d",
    "Demo Arpeggio": "[ceg] [dfa] [egb] [ceg] [dfa] [egb] [ceg] [dfa]",
    "Demo Scale": "c d e f g a b C",
    "Demo Waltz": "c e g e",
    "Demo Chord Study": "[ceg] [dfa] [egb] [ceg] [dfa] [egb] [ceg] [dfa]",
}


def _demo_sheet(text: str) -> str:
    """The part after ``---MUSIC---`` (or the whole file), without surrounding whitespace."""
    marker = "---MUSIC---"
    return text.split(marker, 1)[1].strip() if marker in text else text.strip()


def _replace_demo_sheet(dest: Path, bundled: Path) -> bool:
    """Replace only the sheet after ``---MUSIC---``; keep the user's header and newlines."""
    try:
        current = dest.read_bytes()
        source = bundled.read_bytes()
    except OSError:
        return False
    marker = b"---MUSIC---"
    if marker not in current or marker not in source:
        return False
    head, rest = current.split(marker, 1)
    if rest.startswith(b"\r\n"):
        newline = b"\r\n"
    elif rest.startswith(b"\n"):
        newline = b"\n"
    else:
        newline = b"\r\n"
    sheet = source.split(marker, 1)[1]
    if sheet.startswith(b"\r\n"):
        sheet = sheet[2:]
    elif sheet.startswith(b"\n"):
        sheet = sheet[1:]
    tmp_name = ""
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".demo-", suffix=".tmp", dir=dest.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(head + marker + newline + sheet)
        os.replace(tmp_name, dest)             # atomic: never truncate a demo file in place
        return True
    except OSError:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return False


def install_demos(target: Path | None = None) -> int:
    """Copy the bundled demo songs into the data folder root (never overwriting).

    Returns how many were written or refreshed. A demo that is still the first
    release's wrong sheet is corrected even without the marker, but only its
    ``---MUSIC---`` section changes: the user's category, delay and other header
    lines survive. A demo whose sheet the user changed is left completely alone.
    """
    target = Path(target) if target else ensure()
    source = demo_dir()
    if source is None:
        return 0
    marker = target / DEMO_MARKER
    songs = sorted(source.glob("*.txt"))
    refreshed = 0
    for song in songs:
        old_sheet = _V1_DEMO_SHEETS.get(song.stem)
        dest = target / song.name
        if old_sheet is None or not dest.is_file():
            continue
        try:
            current = dest.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
        except OSError:
            continue
        if _demo_sheet(current) == old_sheet and _replace_demo_sheet(dest, song):
            refreshed += 1
    if marker.exists():
        return refreshed
    written = 0
    for song in songs:
        dest = target / song.name
        if dest.exists():
            continue
        try:
            shutil.copy2(song, dest)
            written += 1
        except OSError:
            continue
    # Only remember the job as done once every demo is there: a folder that already
    # held one of the names still gets the other five on the next launch.
    if all((target / song.name).exists() for song in songs):
        try:
            marker.write_text(f"{written + refreshed} demo song(s) copied\n", encoding="utf-8")
        except OSError:
            pass
    return written + refreshed
