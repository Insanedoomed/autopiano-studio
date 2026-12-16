"""Data-file helpers shared by the PyInstaller specs."""

from __future__ import annotations

from pathlib import Path

README_NAME = "READ ME - put a piano sound here.txt"
_SOUND_SUFFIXES = frozenset({".flac", ".wav", ".mp3", ".ogg", ".m4a", ".aac", ".opus",
                             ".sf2", ".sfz"})


def sound_datas(root: Path | str) -> list[tuple[str, str]]:
    """The bundled ``Piano_Sound`` files as PyInstaller ``(source, dest)`` pairs.

    Hidden files (such as a ``.key-cache``) and the READ ME are left out.  A
    missing folder or a folder with no sound files stops the build instead of
    making a packaged app with no bundled fonts.
    """
    root = Path(root)
    source = root / "Piano_Sound"
    if not source.is_dir():
        raise FileNotFoundError(f"Bundled sound folder is missing: {source}")
    files: list[tuple[str, str]] = []
    sound_files = 0
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source)
        if path.name == README_NAME or any(part.startswith(".") for part in rel.parts):
            continue
        files.append((str(path), str(Path("Piano_Sound") / path.parent.relative_to(source))))
        if path.suffix.lower() in _SOUND_SUFFIXES:
            sound_files += 1
    if not sound_files:
        raise RuntimeError(f"No bundled sound files were found in {source}")
    return files
