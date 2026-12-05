"""Song categories: naming rules and a minimal, byte-preserving edit of a song's category line.

Where the category lives (see ``storage.py``):

* **Legacy file** (AHK format): line 1 is the delay, **line 2 is the category**, then a tags line,
  ``---MUSIC---`` and the sheet.
* **New-format file**: a ``category: <name>`` line in the ``key: value`` header.

Changing a category therefore means changing *one line*. :func:`edit_category_bytes` does exactly
that: the encoding (UTF-8, BOM, Windows-1252, UTF-16), the line endings and every other byte of the
file stay as they were, and a legacy file stays a legacy file. Setting the original category back
restores the original bytes. The caller keeps the previous file in version history first
(see ``history.py``), so nothing is ever lost.

Pure Python (no Qt). ``engine.py`` and ``storage.py`` are not modified.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path
from typing import Iterable

from storage import KNOWN_KEYS, MARKER

DEFAULT_CATEGORY = "General"
MAX_LENGTH = 60
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_KV = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$")
_NEWLINE = re.compile(r"(\r?\n)")


def normalize_category(raw: object) -> str:
    """A tidy category name: no control characters, single spaces, at most 60 characters.

    An empty result becomes ``General`` (the name every song without a category uses).
    """
    text = _CONTROL.sub(" ", str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip()[:MAX_LENGTH].strip()
    return text or DEFAULT_CATEGORY


def canonical_category(raw: object, existing: Iterable[str]) -> str:
    """Normalize ``raw`` and reuse the spelling of an existing category that matches ignoring case."""
    name = normalize_category(raw)
    for known in existing:
        if known.casefold() == name.casefold():
            return known
    return name


def category_error(name: str) -> str | None:
    """Why ``name`` cannot be used as a category (``None`` when it is fine).

    Two names would corrupt the file: the music marker, and anything that looks like a header key
    (``bpm: 5``), because a legacy file would then be read as a new-format file.
    """
    if MARKER in name:
        return f"A category cannot contain {MARKER}."
    m = _KV.match(name)
    if m and m.group(1).lower() in KNOWN_KEYS:
        return f"'{m.group(1)}: ...' is reserved for the song file's own settings. Pick another name."
    return None


# --------------------------------------------------------------------------
# Text level
# --------------------------------------------------------------------------


def _split(text: str) -> list[list[str]]:
    """``[[line, line_ending], ...]``; the ending is ``''`` for the last line."""
    parts = _NEWLINE.split(text)
    lines = [[parts[i], parts[i + 1] if i + 1 < len(parts) else ""] for i in range(0, len(parts), 2)]
    return lines


def set_category_text(text: str, category: str) -> str:
    """Return ``text`` (a whole song file) with only its category changed.

    Raises ``ValueError`` when the file has no ``---MUSIC---`` line or the name is unusable.
    """
    name = normalize_category(category)
    problem = category_error(name)
    if problem:
        raise ValueError(problem)
    lines = _split(text)
    contents = [ln[0] for ln in lines]
    marker = next((i for i in range(1, len(contents)) if contents[i].strip("\r").strip() == MARKER), None)
    if marker is None:
        raise ValueError(f"The file has no {MARKER} line, so its header cannot be edited safely.")
    header = contents[1:marker]
    eol = next((ln[1] for ln in lines if ln[1]), "\r\n")
    first = _KV.match(header[0].strip("\r")) if header else None
    new_format = first is not None and first.group(1).lower() in KNOWN_KEYS
    if not new_format:                                  # legacy: line 2 is the category
        if header:
            lines[1][0] = name
        else:
            lines.insert(1, [name, eol])
    else:
        at = next((1 + i for i, ln in enumerate(header)
                   if (m := _KV.match(ln.strip("\r"))) and m.group(1).lower() == "category"), None)
        if at is not None:
            prefix = re.match(r"^(\s*[A-Za-z_]+\s*:\s*)", lines[at][0])
            lines[at][0] = (prefix.group(1) if prefix else "category: ") + name
        else:                                           # no category line yet: add it after "format:"
            fmt = next((1 + i for i, ln in enumerate(header)
                        if (m := _KV.match(ln.strip("\r"))) and m.group(1).lower() == "format"), 0)
            lines.insert(fmt + 1, [f"category: {name}", eol])
    return "".join(c + e for c, e in lines)


def read_category_text(text: str) -> str:
    """The category a file's text declares (``General`` when it has none)."""
    from storage import parse_song_text
    return normalize_category(parse_song_text(text).category)


# --------------------------------------------------------------------------
# Byte level (keeps the file's encoding)
# --------------------------------------------------------------------------


def _decode(data: bytes) -> tuple[str, bytes, str]:
    """``(encoding, bom, text)`` decoded the way ``storage.decode_bytes`` does."""
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le", b"\xff\xfe", data[2:].decode("utf-16-le", errors="replace")
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be", b"\xfe\xff", data[2:].decode("utf-16-be", errors="replace")
    bom = b""
    if data.startswith(b"\xef\xbb\xbf"):
        bom, data = b"\xef\xbb\xbf", data[3:]
    try:
        return "utf-8", bom, data.decode("utf-8")
    except UnicodeDecodeError:
        return "cp1252", bom, data.decode("cp1252", errors="replace")


def edit_category_bytes(data: bytes, category: str) -> bytes:
    """Return the file bytes with only the category changed (everything else stays byte-identical)."""
    encoding, bom, text = _decode(data)
    if "\ufffd" in text:
        raise ValueError("The file contains bytes that cannot be read as text, so it is left alone.")
    new_text = set_category_text(text, category)
    try:
        body = new_text.encode(encoding)
    except UnicodeEncodeError:                          # e.g. a new name outside Windows-1252
        body, bom = new_text.encode("utf-8"), b""
    return bom + body


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write via a temp file in the same folder and ``os.replace`` (the song is never half-written)."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(5):                        # Windows: AV / indexers may hold the target
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def edit_category(path: Path, category: str) -> bool:
    """Change the category of the song file at ``path``; ``True`` when the file was rewritten.

    A file that already has exactly that category is not touched at all.
    """
    path = Path(path)
    old = path.read_bytes()
    new = edit_category_bytes(old, category)
    if new == old:
        return False
    write_bytes_atomic(path, new)
    return True
