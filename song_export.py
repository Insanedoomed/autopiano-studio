"""Save, Save a copy, Export, Copy and Import (pure Python, no Qt).

Three export shapes and two copy shapes:

* ``sheet``   - the sheet as a plain ``.txt`` (line 1 delay, category, V1 header),
                byte-identical to a legacy file that has not changed.
* ``project`` - ``.autopiano.json``: the whole song (header, extras such as tempo
                marks and the humanize profile, and the sheet).
* ``pack``    - ``.autopiano.zip`` with ``manifest.json`` and one new-format
                ``.txt`` per song (many songs at once, e.g. a whole setlist).
* ``midi``    - a minimal single-track, tempo-mapped Standard MIDI File.

Every write is atomic (temp file + ``os.replace``) and refuses to overwrite unless
told to. Exporting never edits the original: the caller passes the song it read
from disk or the text on screen, and this module only writes a new file.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import time
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Iterable, Sequence

import storage
from storage import MARKER, SongData

SHEET = "sheet"
PROJECT = "project"
PACK = "pack"
MIDI = "midi"
KINDS = (SHEET, PROJECT, PACK, MIDI)
KIND_LABELS = {SHEET: "Sheet .txt (V1 text)", PROJECT: "Project .autopiano.json",
               PACK: "Song pack .autopiano.zip", MIDI: "MIDI .mid"}
FILTERS = {SHEET: "Sheet text (*.txt)", PROJECT: "Project (*.autopiano.json *.json)",
           PACK: "Song pack (*.autopiano.zip *.zip)", MIDI: "MIDI (*.mid)"}
PROJECT_FORMAT = "autopiano-project"
PACK_FORMAT = "autopiano-pack"
PACK_VERSION = 1
MAX_PACK_BYTES = 8 * 1024 * 1024
MAX_PACK_FILES = 500


# --------------------------------------------------------------------------
# Text shapes
# --------------------------------------------------------------------------


def default_name(song: SongData, fallback: str = "song") -> str:
    """A safe file stem for an export (no extension)."""
    stem = storage.sanitize_filename((song.name or "").strip())
    return stem or storage.sanitize_filename(fallback) or "song"


def v1_text(song: SongData) -> str:
    """The classic AHK/V1 file: ``delay / category / None / ---MUSIC--- / sheet``.

    A legacy song that was loaded and not edited exports byte for byte the same.
    """
    delay = max(1, int(song.resolved_delay() or song.delay_ms or 120))
    category = (song.category or "").replace("\r", " ").replace("\n", " ")
    return storage.to_crlf(f"{delay}\n{category}\nNone\n{MARKER}\n{song.sheet}")


def sheet_text(song: SongData) -> str:
    """Just the playable sheet (what a virtual-piano site wants pasted)."""
    return song.sheet


def project_json(song: SongData) -> str:
    """The whole song as readable JSON (round-trips through :func:`song_from_project`)."""
    payload = {
        "format": PROJECT_FORMAT,
        "version": 1,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "app": "Auto Piano Studio",
        "name": song.name,
        "delay_ms": int(song.resolved_delay() or song.delay_ms or 120),
        "stored_delay_ms": song.delay_ms,
        "category": song.category,
        "bpm": song.bpm,
        "beat_div": song.beat_div,
        "mode": song.mode,
        "speed": song.speed,
        "transpose": song.transpose,
        "humanize": song.humanize,
        "strum": song.strum,
        "spaces": song.space_is_separator,
        "legacy": song.legacy,
        "extras": dict(song.extras),
        "sheet": song.sheet,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _num(data: dict, key: str, cast, default=None):
    value = data.get(key, default)
    if value is None:
        return None
    try:
        return cast(value)
    except (TypeError, ValueError):
        return default


def song_from_project(text: str, fallback_name: str = "") -> SongData:
    """Parse a project file (``ValueError`` with a human message when it is not one)."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"Not valid JSON ({exc}).") from exc
    if not isinstance(data, dict) or data.get("format") != PROJECT_FORMAT:
        raise ValueError("This is not an Auto Piano Studio project file "
                         f"(expected \"format\": \"{PROJECT_FORMAT}\").")
    sheet = data.get("sheet")
    if not isinstance(sheet, str) or not sheet.strip():
        raise ValueError("The project file has no sheet.")
    extras = data.get("extras") if isinstance(data.get("extras"), dict) else {}
    name = data.get("name") if isinstance(data.get("name"), str) and data.get("name") else fallback_name
    spaces = data.get("spaces")
    song = SongData(
        sheet=sheet,
        delay_ms=_num(data, "delay_ms", int),
        category=str(data.get("category") or "General"),
        bpm=_num(data, "bpm", float),
        beat_div=_num(data, "beat_div", int),
        mode=data.get("mode") if data.get("mode") in (None, "ms", "bpm") else None,
        speed=_num(data, "speed", float),
        transpose=_num(data, "transpose", int),
        humanize=_num(data, "humanize", int),
        strum=_num(data, "strum", int),
        space_is_separator=spaces if isinstance(spaces, bool) else None,
        legacy=bool(data.get("legacy")),
        name=name or "",
        extras={str(k): str(v) for k, v in extras.items()},
    )
    if song.delay_ms is None:
        song.delay_ms = 120
    return song


# --------------------------------------------------------------------------
# Song packs
# --------------------------------------------------------------------------


def _unique_stem(stem: str, taken: set[str]) -> str:
    candidate, n = stem, 2
    while candidate.casefold() in taken:
        candidate = f"{stem} ({n})"
        n += 1
    taken.add(candidate.casefold())
    return candidate


def pack_bytes(songs: Sequence[SongData]) -> bytes:
    """A ``.zip`` song pack: ``manifest.json`` plus one new-format ``.txt`` per song."""
    if not songs:
        raise ValueError("There is nothing to pack.")
    buffer = io.BytesIO()
    taken: set[str] = set()
    entries: list[dict[str, str]] = []
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for song in songs:
            stem = _unique_stem(default_name(song), taken)
            filename = f"{stem}.txt"
            with zf.open(filename, "w") as raw:
                raw.write(storage.to_crlf(storage.format_song(replace(song, name=stem))).encode("utf-8"))
            entries.append({"name": stem, "file": filename, "category": song.category})
        manifest = {
            "format": PACK_FORMAT,
            "version": PACK_VERSION,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "app": "Auto Piano Studio",
            "songs": entries,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    return buffer.getvalue()


def unpack_pack(data: bytes) -> list[SongData]:
    """Read a song pack (``ValueError`` when it is not one or is unsafe)."""
    if len(data) > MAX_PACK_BYTES:
        raise ValueError(f"The pack is larger than {MAX_PACK_BYTES // (1024 * 1024)} MB.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("That file is not a zip song pack.") from exc
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_PACK_FILES:
            raise ValueError(f"The pack holds more than {MAX_PACK_FILES} files.")
        total = sum(i.file_size for i in infos)
        if total > MAX_PACK_BYTES:
            raise ValueError(f"The unpacked pack is larger than {MAX_PACK_BYTES // (1024 * 1024)} MB.")
        names: dict[str, str] = {}
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8-sig"))
        except KeyError:
            manifest = None
        except (ValueError, UnicodeDecodeError):
            manifest = None
        except zipfile.BadZipFile as exc:
            raise ValueError(f"The pack is damaged ({exc}).") from exc
        if isinstance(manifest, dict) and manifest.get("format") == PACK_FORMAT:
            for entry in manifest.get("songs", []):
                if isinstance(entry, dict) and isinstance(entry.get("file"), str):
                    names[entry["file"]] = str(entry.get("name") or Path(entry["file"]).stem)
        songs: list[SongData] = []
        for info in infos:
            filename = info.filename.replace("\\", "/").split("/")[-1]
            if not filename.lower().endswith(".txt"):
                continue
            try:
                raw = zf.read(info)
            except (zipfile.BadZipFile, RuntimeError) as exc:
                raise ValueError(f"The pack is damaged ({exc}).") from exc
            song = storage.parse_song_text(storage.decode_bytes(raw))
            song.name = names.get(info.filename) or Path(filename).stem
            songs.append(song)
        if not songs:
            raise ValueError("The pack has no .txt songs in it.")
        return songs


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` through a temp file in the same folder + ``os.replace``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_export(path: Path, data: str | bytes, overwrite: bool = False) -> Path:
    """Write an export atomically; ``FileExistsError`` unless ``overwrite``."""
    path = Path(path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"'{path.name}' already exists.")
    blob = data.encode("utf-8") if isinstance(data, str) else data
    atomic_write_bytes(path, blob)
    return path


def filename_for(song: SongData, kind: str) -> str:
    """The default file name of one export kind."""
    stem = default_name(song)
    return {SHEET: f"{stem}.txt", PROJECT: f"{stem}.autopiano.json",
            PACK: f"{stem}.autopiano.zip", MIDI: f"{stem}.mid"}.get(kind, f"{stem}.txt")


def render(song: SongData, kind: str) -> bytes:
    """The bytes of one export kind."""
    if kind == SHEET:
        return v1_text(song).encode("utf-8")
    if kind == PROJECT:
        return project_json(song).encode("utf-8")
    if kind == PACK:
        return pack_bytes([song])
    if kind == MIDI:
        import midi_export                       # imported late: only needed for .mid
        return midi_export.export_midi(song)
    raise ValueError(f"Unknown export kind '{kind}'.")


def export_song(song: SongData, kind: str, folder: Path | str, name: str | None = None,
                overwrite: bool = False) -> Path:
    """Export one song into ``folder`` (created on demand) and return the new path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (name or filename_for(song, kind))
    return write_export(target, render(song, kind), overwrite=overwrite)


def export_pack(songs: Sequence[SongData], folder: Path | str, name: str = "song pack",
                overwrite: bool = False) -> Path:
    """Export many songs as one pack."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = storage.sanitize_filename(name) or "song pack"
    return write_export(folder / f"{stem}.autopiano.zip", pack_bytes(songs), overwrite=overwrite)


def song_from_sheet_text(text: str, name: str = "", category: str = "General") -> SongData:
    """A new song from pasted/imported sheet text (line 1 is never treated as a delay)."""
    body = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return SongData(sheet=body, delay_ms=120, category=category or "General", name=name)


def load_any(path: Path) -> list[SongData]:
    """Songs in a dropped/opened file: ``.txt`` (one), ``.json`` (project) or ``.zip`` (pack).

    ``.mid`` is handled by the MIDI dialog, not here. ``ValueError`` carries a
    message fit to show the user.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Could not read '{path.name}': {exc}") from exc
    if suffix == ".zip" or (suffix != ".json" and zipfile.is_zipfile(io.BytesIO(data))):
        return unpack_pack(data)
    if suffix == ".json":
        return [song_from_project(storage.decode_bytes(data), fallback_name=path.stem)]
    if suffix == ".txt":
        song = storage.parse_song_text(storage.decode_bytes(data))
        song.name = path.stem
        if not song.sheet.strip():
            raise ValueError(f"'{path.name}' has no sheet after the {MARKER} line.")
        return [song]
    raise ValueError(f"'{path.name}' is not a song file this app can read "
                     "(use .txt, .json, .zip or .mid).")


def unique_name(folder: Path | str, stem: str) -> str:
    """``Name``, ``Name (2)``, ``Name (3)`` ... - a stem no song file uses yet."""
    folder = Path(folder)
    base = storage.sanitize_filename(stem) or "song"
    candidate, n = base, 2
    while storage.song_path(folder, candidate).exists():
        candidate = f"{base} ({n})"
        n += 1
    return candidate


def import_songs(songs: Iterable[SongData], folder: Path | str, overwrite: bool = False,
                 suffix: str = "") -> list[Path]:
    """Write imported songs into the library folder.

    By default a name clash never overwrites: the imported one becomes ``Name (2)``.
    Returns the paths written.
    """
    folder = Path(folder)
    written: list[Path] = []
    for song in songs:
        stem = storage.sanitize_filename((song.name or "") + suffix) or unique_name(folder, "song")
        path = storage.song_path(folder, stem)
        if path.exists() and not overwrite:
            stem = unique_name(folder, stem)
            path = storage.song_path(folder, stem)
        if path.exists():
            try:
                import history
                history.snapshot(folder, path)
            except Exception:
                pass
        storage.write_song(path, replace(song, name=stem))
        written.append(path)
    return written
