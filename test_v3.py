"""V3 tests: paths and migration, the .exe/data folder, save/export/copy/import,
the safety net, game profiles, the hotkey preset, settings recovery and --selftest.

Everything works on temporary folders and the six committed fixtures; no test sends
a key or touches the user's library.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

import engine as eng
import focus_guard
import game_profiles
import hotkey_ui
import shortcut
import main as M
import midi_import
import paths
import prefs
import profiles as prof
import safety
import selftest
import single_instance
import song_export
import storage
import version
import welcome as welcome_mod
from game_profiles import GameProfile
from hud import HudOverlay
from tests import fixtures
from test_library import WindowCase, _app

REPO = Path(__file__).resolve().parent


def _tmp(case: unittest.TestCase) -> Path:
    folder = Path(tempfile.mkdtemp())
    case.addCleanup(shutil.rmtree, folder, True)
    return folder


# --------------------------------------------------------------------------
# paths: the data folder, fallback, migration, demos
# --------------------------------------------------------------------------


class ShortcutTests(unittest.TestCase):
    """The standalone app can create its own Desktop shortcut."""

    @staticmethod
    def _read_shortcut(path: Path) -> list[str]:
        env = dict(os.environ, AUTOPIANO_SHORTCUT_FILE=str(path))
        script = (
            "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:AUTOPIANO_SHORTCUT_FILE)\n"
            "Write-Output $s.TargetPath; Write-Output $s.Arguments; "
            "Write-Output $s.WorkingDirectory; Write-Output $s.IconLocation\n"
        )
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, timeout=30, env=env)
        if result.returncode != 0:
            raise AssertionError(result.stderr or result.stdout)
        return (result.stdout or "").splitlines()

    @unittest.skipUnless(sys.platform == "win32", "Windows shortcuts only")
    def test_first_run_creates_the_shortcut_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(str(Path(tmp) / "s.ini"), QSettings.Format.IniFormat)
            with mock.patch.object(shortcut, "create_desktop_shortcut",
                                   return_value=(True, "created")) as create, \
                    mock.patch.object(shortcut.sys, "frozen", True, create=True):
                self.assertEqual(shortcut.ensure_desktop_shortcut(settings), (True, "created"))
                self.assertEqual(shortcut.ensure_desktop_shortcut(settings), (False, ""))
                create.assert_called_once()

    @unittest.skipUnless(sys.platform == "win32", "Windows shortcuts only")
    def test_it_creates_a_shortcut_that_launches_this_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ok, message = shortcut.create_desktop_shortcut(Path(tmp))
            lnk = Path(tmp) / shortcut.SHORTCUT_NAME
            self.assertTrue(ok, message)
            self.assertTrue(lnk.is_file(), message)
            target, args, workdir, icon = self._read_shortcut(lnk)[:4]
            expected_target, expected_args, expected_workdir = shortcut.shortcut_target()
            self.assertEqual(Path(target).resolve(), expected_target)
            self.assertIn(expected_args.strip('"'), args)
            self.assertEqual(Path(workdir).resolve(), expected_workdir.resolve())
            if shortcut.shortcut_icon():
                self.assertIn(shortcut.shortcut_icon(), icon)


class PathsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _tmp(self)
        self._env = os.environ.pop(paths.OVERRIDE_ENV, None)
        paths.reset()
        self.addCleanup(paths.reset)
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        if self._env is None:
            os.environ.pop(paths.OVERRIDE_ENV, None)
        else:
            os.environ[paths.OVERRIDE_ENV] = self._env

    def test_env_override_wins_and_storage_follows_it(self) -> None:
        target = self.tmp / "data"
        os.environ[paths.OVERRIDE_ENV] = str(target)
        paths.reset()
        self.assertEqual(paths.data_dir(), target)
        self.assertEqual(storage.app_dir(), target)
        self.assertEqual(paths.data_file("x.ini"), target / "x.ini")

    def test_portable_marker_next_to_the_exe(self) -> None:
        exe = self.tmp / "app"
        exe.mkdir()
        (exe / paths.PORTABLE_MARKER).write_text("", encoding="utf-8")
        with mock.patch.object(paths, "exe_dir", return_value=exe), \
                mock.patch.object(paths, "is_frozen", return_value=True):
            paths.reset()
            self.assertTrue(paths.portable())
            self.assertEqual(paths.data_dir(), exe)

    def test_frozen_build_uses_local_appdata(self) -> None:
        local = self.tmp / "localappdata" / paths.APP_ID
        with mock.patch.object(paths, "is_frozen", return_value=True), \
                mock.patch.object(paths, "exe_dir", return_value=self.tmp / "downloads"), \
                mock.patch.object(paths, "_local_appdata", return_value=local):
            paths.reset()
            self.assertEqual(paths.data_dir(), local)
            self.assertNotIn("Program Files", str(paths.data_dir()))

    def test_unwritable_local_appdata_falls_back_to_temp_and_says_so(self) -> None:
        blocker = self.tmp / "a-file"
        blocker.write_text("not a folder", encoding="utf-8")
        local = blocker / paths.APP_ID              # mkdir fails: its parent is a file
        with mock.patch.object(paths, "is_frozen", return_value=True), \
                mock.patch.object(paths, "exe_dir", return_value=self.tmp / "downloads"), \
                mock.patch.object(paths, "_local_appdata", return_value=local):
            paths.reset()
            self.assertEqual(paths.data_dir(), paths._temp_dir())
            self.assertIn("could not be written", paths.fallback_reason())
            self.assertIn("could not be written", paths.describe())

    def test_source_run_keeps_using_the_script_folder(self) -> None:
        with mock.patch.object(paths, "is_frozen", return_value=False), \
                mock.patch.object(paths, "exe_dir", return_value=self.tmp):
            paths.reset()
            self.assertEqual(paths.data_dir(), REPO)

    def test_frozen_exe_dir_is_the_exe_folder(self) -> None:
        exe = self.tmp / "AutoPianoStudio.exe"
        exe.write_bytes(b"")
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", str(exe)):
            # resolve() both sides: a CI runner's %TEMP% may be an 8.3 short name
            # (C:\Users\RUNNER~1\...) while the exe path resolves to the long one.
            self.assertEqual(paths.exe_dir().resolve(), Path(self.tmp).resolve())

    def test_migration_copies_keeps_both_on_a_clash_and_never_moves(self) -> None:
        src = self.tmp / "old install"
        dst = self.tmp / "new data"
        (src / paths.DATA_DIRS[2]).mkdir(parents=True)          # .history
        (src / "A.txt").write_bytes(b"old a")
        (src / "B.txt").write_bytes(b"old b")
        (src / paths.SETTINGS_NAME).write_text("[hud]\nx=1\n", encoding="utf-8")
        (src / paths.DATA_DIRS[2] / "A.txt").write_bytes(b"history")
        dst.mkdir()
        (dst / "A.txt").write_bytes(b"new a")
        with mock.patch.object(paths, "is_frozen", return_value=True), \
                mock.patch.object(paths, "data_dir", return_value=dst):
            report = paths.migrate_legacy(src)
        self.assertIsNotNone(report)
        self.assertEqual((dst / "A.txt").read_bytes(), b"new a")        # the new file wins
        self.assertEqual((dst / "A (2).txt").read_bytes(), b"old a")    # the old one is kept
        self.assertEqual((dst / "B.txt").read_bytes(), b"old b")
        self.assertTrue((dst / paths.SETTINGS_NAME).is_file())
        self.assertTrue((dst / paths.DATA_DIRS[2] / "A.txt").is_file())
        self.assertTrue((src / "A.txt").is_file())                     # nothing was moved
        self.assertIn("A (2).txt", report.renamed)
        with mock.patch.object(paths, "is_frozen", return_value=True), \
                mock.patch.object(paths, "data_dir", return_value=dst):
            self.assertIsNone(paths.migrate_legacy(src))               # once only

    def test_migration_never_runs_from_source(self) -> None:
        src = self.tmp / "old"
        src.mkdir()
        (src / "A.txt").write_bytes(b"a")
        with mock.patch.object(paths, "is_frozen", return_value=False):
            self.assertIsNone(paths.migrate_legacy(src))

    def test_demo_songs_install_once_and_never_overwrite(self) -> None:
        target = self.tmp / "data"
        target.mkdir()
        with mock.patch.object(paths, "demo_dir", return_value=fixtures.SONGS_DIR):
            self.assertEqual(paths.install_demos(target), fixtures.COUNT)
            self.assertEqual(len(storage.list_songs(target)), fixtures.COUNT)
            (target / paths.DEMO_MARKER).unlink()
            (target / "Demo Ode.txt").write_text("mine", encoding="utf-8")
            self.assertEqual(paths.install_demos(target), 0)      # nothing is ever overwritten
        self.assertEqual((target / "Demo Ode.txt").read_text(encoding="utf-8"), "mine")

    def test_a_folder_that_already_has_one_demo_name_still_gets_the_others(self) -> None:
        target = _tmp(self)
        (target / "Demo Ode.txt").write_text("mine", encoding="utf-8")
        self.assertEqual(paths.install_demos(target), fixtures.COUNT - 1)
        self.assertTrue((target / paths.DEMO_MARKER).exists())
        self.assertEqual((target / "Demo Ode.txt").read_text(encoding="utf-8"), "mine")
        self.assertEqual(paths.install_demos(target), 0)

    def test_the_first_release_demos_are_corrected_but_user_edits_are_kept(self) -> None:
        target = self.tmp / "data"
        target.mkdir()
        with mock.patch.object(paths, "demo_dir", return_value=fixtures.SONGS_DIR):
            self.assertEqual(paths.install_demos(target), fixtures.COUNT)
            # Put back the old note-name sheets as 3.0.x copied them, plus one edit.
            (target / "Demo Twinkle.txt").write_text(
                "300\r\nMy Category\r\nNone\r\n---MUSIC---\r\nc c g g a a g", encoding="utf-8")
            (target / "Demo Ode.txt").write_text(
                "250\r\nDemo\r\nNone\r\n---MUSIC---\r\nu u i o o i u y\r\nmine", encoding="utf-8")
            self.assertEqual(paths.install_demos(target), 1)      # only the untouched old one
        refreshed = storage.read_song(target / "Demo Twinkle.txt")
        self.assertEqual(refreshed.sheet, "ttooppoiiuuyyt")
        self.assertEqual(refreshed.category, "My Category")       # a header edit survives
        self.assertIn("mine", (target / "Demo Ode.txt").read_text(encoding="utf-8"))

    def test_an_old_demo_is_found_even_without_the_install_marker(self) -> None:
        target = self.tmp / "data"
        target.mkdir()
        with mock.patch.object(paths, "demo_dir", return_value=fixtures.SONGS_DIR):
            self.assertEqual(paths.install_demos(target), fixtures.COUNT)
            (target / paths.DEMO_MARKER).unlink()
            (target / "Demo Twinkle.txt").write_text(
                "300\r\nMy Category\r\nNone\r\n---MUSIC---\r\nc c g g a a g", encoding="utf-8")
            self.assertEqual(paths.install_demos(target), 1)
        self.assertTrue((target / paths.DEMO_MARKER).exists())
        song = storage.read_song(target / "Demo Twinkle.txt")
        self.assertEqual((song.sheet, song.category), ("ttooppoiiuuyyt", "My Category"))

    def test_exports_folder_lives_in_the_data_folder(self) -> None:
        target = self.tmp / "data"
        os.environ[paths.OVERRIDE_ENV] = str(target)
        paths.reset()
        self.assertEqual(paths.exports_dir(), target / paths.EXPORTS_DIR)
        self.assertTrue(paths.exports_dir().is_dir())


# --------------------------------------------------------------------------
# safety: release, crash log, diagnostics, watchdog
# --------------------------------------------------------------------------


class _FakeInput:
    def __init__(self) -> None:
        self.calls = 0

    def release_all(self) -> None:
        self.calls += 1


class SafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _tmp(self)
        self.safety = safety.Safety()
        self.safety.configure(self.tmp)

    def test_release_all_reaches_every_backend_once(self) -> None:
        one, two = _FakeInput(), _FakeInput()
        self.safety.register_input(one)
        self.safety.register_input(two)
        self.safety.register_input(one)                 # registering twice is harmless
        self.assertEqual(self.safety.release_all("test"), 2)
        self.assertEqual((one.calls, two.calls), (1, 1))
        self.assertEqual(self.safety.last_reason, "test")
        self.safety.unregister_input(two)
        self.safety.release_all("again")
        self.assertEqual((one.calls, two.calls), (2, 1))

    def test_a_broken_backend_does_not_stop_the_others(self) -> None:
        class Broken:
            def release_all(self) -> None:
                raise RuntimeError("nope")

        good = _FakeInput()
        self.safety.register_input(Broken())
        self.safety.register_input(good)
        self.safety.release_all("test")
        self.assertEqual(good.calls, 1)

    def test_crash_log_is_readable_and_rotates(self) -> None:
        try:
            1 / 0
        except ZeroDivisionError:
            path = self.safety.write_crash(note="unit test")
        text = path.read_text(encoding="utf-8")
        self.assertIn("ZeroDivisionError", text)
        self.assertIn(version.__version__, text)
        self.assertIn(version.version_text(), text)
        self.assertIn("unit test", text)
        big = self.safety.crash_log_path()
        big.write_text("x" * (safety.CRASH_LOG_MAX_BYTES + 100), encoding="utf-8")
        self.safety.write_crash(ValueError, ValueError("second"), None)
        self.assertTrue(big.with_suffix(".old.txt").exists())

    def test_uncaught_exception_releases_keys_and_logs(self) -> None:
        fake = _FakeInput()
        self.safety.register_input(fake)
        self.safety._crash_hook = lambda *a: None       # keep the test output clean
        self.safety._excepthook(ValueError, ValueError("boom"), None)
        self.assertEqual(fake.calls, 1)
        self.assertIn("boom", self.safety.crash_log_path().read_text(encoding="utf-8"))

    def test_thread_exception_releases_keys_and_logs(self) -> None:
        fake = _FakeInput()
        self.safety.register_input(fake)
        with mock.patch.object(safety.threading, "__excepthook__", lambda args: None):
            self.safety._thread_excepthook(SimpleNamespace(
                exc_type=RuntimeError, exc_value=RuntimeError("thread boom"),
                exc_traceback=None, thread=SimpleNamespace(name="AutoPianoPlayback")))
        self.assertEqual(fake.calls, 1)
        text = self.safety.crash_log_path().read_text(encoding="utf-8")
        self.assertIn("thread boom", text)
        self.assertIn("AutoPianoPlayback", text)

    def test_diagnostics_name_version_folder_and_last_crash(self) -> None:
        self.safety.write_crash(ValueError, ValueError("diagnostic"), None)
        text = self.safety.diagnostics()
        self.assertIn(version.version_text(), text)
        self.assertIn("Data folder:", text)
        self.assertIn("diagnostic", text)
        self.assertIn("Released keys", text)

    def test_watchdog_is_longer_than_the_longest_chord(self) -> None:
        plan = safety.watchdog_plan(eng.PlaySettings(polyphony=32, strum_ms=500, arpeggio=False))
        chord = safety.chord_seconds(32, 500, False)
        self.assertGreater(plan.seconds, chord * 2)
        self.assertGreater(plan.seconds, safety.WATCHDOG_BASE_S)
        self.assertEqual(safety.watchdog_seconds(None), safety.WATCHDOG_BASE_S)
        small = safety.watchdog_plan(eng.PlaySettings(polyphony=4, strum_ms=10))
        self.assertEqual(small.seconds, safety.WATCHDOG_BASE_S)
        self.assertIn("watchdog", small.describe())

    def test_install_is_idempotent_and_stops_systemexit_reports(self) -> None:
        original = sys.excepthook
        self.addCleanup(setattr, sys, "excepthook", original)
        self.safety.install()
        installed = sys.excepthook
        self.safety.install()
        self.assertIs(sys.excepthook, installed)
        self.assertIsNot(sys.excepthook, original)


# --------------------------------------------------------------------------
# Export / copy / import (pure)
# --------------------------------------------------------------------------


class ExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _tmp(self)

    def test_v1_export_of_an_untouched_legacy_fixture_is_byte_identical(self) -> None:
        for path in fixtures.song_files():
            if path.stem not in fixtures.LEGACY_NAMES:
                continue
            self.assertEqual(song_export.v1_text(storage.read_song(path)).encode("utf-8"),
                             path.read_bytes(), path.name)

    def test_project_round_trip_keeps_header_extras_and_marks(self) -> None:
        song = storage.SongData(sheet="[ceg] d e", delay_ms=250, category="Demo", bpm=120.0,
                                beat_div=8, mode="bpm", speed=1.3, transpose=-1, humanize=7,
                                strum=3, space_is_separator=True, name="Round Trip",
                                extras={"profile": "Mine", "mark_1": "tempo:120@4"})
        back = song_export.song_from_project(song_export.project_json(song))
        self.assertEqual((back.sheet, back.category, back.mode, back.beat_div),
                         (song.sheet, song.category, song.mode, song.beat_div))
        self.assertEqual((back.speed, back.transpose, back.humanize, back.strum),
                         (song.speed, song.transpose, song.humanize, song.strum))
        self.assertTrue(back.space_is_separator)
        self.assertEqual(back.extras, song.extras)
        self.assertEqual(back.resolved_delay(), song.resolved_delay())

    def test_project_rejects_other_json_with_a_human_message(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            song_export.song_from_project('{"format": "something-else", "sheet": "x"}')
        self.assertIn("not an Auto Piano Studio project", str(ctx.exception))
        with self.assertRaises(ValueError):
            song_export.song_from_project("not json at all")

    def test_song_pack_round_trip(self) -> None:
        songs = [storage.read_song(p) for p in fixtures.song_files()[:3]]
        for song, path in zip(songs, fixtures.song_files()):
            song.name = path.stem
        data = song_export.pack_bytes(songs)
        back = song_export.unpack_pack(data)
        self.assertEqual([s.name for s in back], [s.name for s in songs])
        self.assertEqual([s.sheet for s in back], [s.sheet for s in songs])
        with __import__("zipfile").ZipFile(__import__("io").BytesIO(data)) as zf:
            manifest = json.loads(zf.read("manifest.json"))
        self.assertEqual(manifest["format"], song_export.PACK_FORMAT)
        self.assertEqual(len(manifest["songs"]), 3)

    def test_pack_rejects_damaged_and_empty_zips(self) -> None:
        with self.assertRaises(ValueError):
            song_export.unpack_pack(b"definitely not a zip")
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("readme.md", "nothing here")
        with self.assertRaises(ValueError) as ctx:
            song_export.unpack_pack(buffer.getvalue())
        self.assertIn("no .txt songs", str(ctx.exception))

    def test_export_writes_atomically_and_refuses_to_overwrite_by_default(self) -> None:
        target = self.tmp / "out.txt"
        song_export.write_export(target, "one")
        self.assertEqual(target.read_text(encoding="utf-8"), "one")
        with self.assertRaises(FileExistsError):
            song_export.write_export(target, "two")
        self.assertEqual(target.read_text(encoding="utf-8"), "one")
        song_export.write_export(target, "three", overwrite=True)
        self.assertEqual(target.read_text(encoding="utf-8"), "three")
        self.assertEqual([p.name for p in self.tmp.glob(".~*")], [])

    def test_exporting_never_edits_the_original(self) -> None:
        source = self.tmp / "Original.txt"
        shutil.copy2(fixtures.song_files()[0], source)
        before = source.read_bytes()
        song = storage.read_song(source)
        for kind in (song_export.SHEET, song_export.PROJECT, song_export.PACK, song_export.MIDI):
            written = song_export.export_song(song, kind, self.tmp / "Exports")
            self.assertTrue(written.is_file(), kind)
        self.assertEqual(source.read_bytes(), before)

    def test_default_file_names_carry_the_right_extension(self) -> None:
        song = storage.SongData(sheet="c", name="My Song")
        self.assertEqual(song_export.filename_for(song, song_export.SHEET), "My Song.txt")
        self.assertEqual(song_export.filename_for(song, song_export.PROJECT), "My Song.autopiano.json")
        self.assertEqual(song_export.filename_for(song, song_export.PACK), "My Song.autopiano.zip")
        self.assertEqual(song_export.filename_for(song, song_export.MIDI), "My Song.mid")

    def test_midi_export_is_a_tempo_mapped_midi_file(self) -> None:
        song = storage.SongData(sheet="c d e f", delay_ms=200, name="Four")
        data = song_export.render(song, song_export.MIDI)
        self.assertTrue(data.startswith(b"MThd"))
        midi = midi_import.parse_midi(data)
        notes = [n for track in midi.tracks for n in track.notes]
        self.assertEqual(len(notes), 4)
        self.assertAlmostEqual(midi.initial_bpm, 300.0, delta=0.5)   # one step = one beat
        back = "".join(sorted(midi_import.CHROMATIC[n.pitch - midi_import.LOWEST_PITCH]
                              for n in notes))
        self.assertEqual(back, "cdef")                               # the importer reads it back

    def test_load_any_reads_txt_project_and_pack(self) -> None:
        song = storage.read_song(fixtures.song_files()[0])
        txt = self.tmp / "One.txt"
        txt.write_bytes(fixtures.song_files()[0].read_bytes())
        self.assertEqual(song_export.load_any(txt)[0].sheet, song.sheet)
        project = self.tmp / "Two.autopiano.json"
        project.write_text(song_export.project_json(song), encoding="utf-8")
        self.assertEqual(song_export.load_any(project)[0].sheet, song.sheet)
        pack = self.tmp / "Three.autopiano.zip"
        pack.write_bytes(song_export.pack_bytes([song]))
        self.assertEqual(len(song_export.load_any(pack)), 1)
        with self.assertRaises(ValueError):
            song_export.load_any(self.tmp / "nope.pdf")

    def test_import_songs_never_overwrites(self) -> None:
        folder = self.tmp / "lib"
        folder.mkdir()
        song = storage.SongData(sheet="a b", name="Clash")
        storage.write_song(folder / "Clash.txt", storage.SongData(sheet="old", name="Clash"))
        written = song_export.import_songs([song], folder)
        self.assertEqual(written[0].name, "Clash (2).txt")
        self.assertEqual(storage.read_song(folder / "Clash.txt").sheet, "old")


# --------------------------------------------------------------------------
# Window: save / save a copy / export / copy / import / recovery
# --------------------------------------------------------------------------


class WindowSaveExportTests(WindowCase):
    def test_save_creates_a_new_song_from_the_card(self) -> None:
        win = self.make()
        win.song_name.setText("Saved From Card")
        win.editor.setPlainText("[ceg] d e")
        win._save()
        saved = self.tmp / "Saved From Card.txt"
        self.assertTrue(saved.is_file())
        self.assertEqual(storage.read_song(saved).sheet, "[ceg] d e")
        self.assertEqual(win._loaded_filename, "Saved From Card.txt")

    def test_save_updates_the_loaded_file_and_keeps_a_history_copy(self) -> None:
        win = self.make()
        target = self.songs[0]
        win._load_name(target.stem)
        win.editor.setPlainText("[abc] x y z")
        win._save()
        self.assertEqual(storage.read_song(target).sheet, "[abc] x y z")
        self.assertTrue(any((self.tmp / ".history").rglob("*.txt")))

    def test_save_a_copy_never_touches_the_original(self) -> None:
        win = self.make()
        target = self.songs[0]
        win._load_name(target.stem)
        before = target.read_bytes()
        win.editor.setPlainText("c o p y")
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Copy Of Song", True)):
            win._save_copy()
        copy = self.tmp / "Copy Of Song.txt"
        self.assertTrue(copy.is_file())
        self.assertEqual(storage.read_song(copy).sheet, "c o p y")
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(win._loaded_filename, "Copy Of Song.txt")

    def test_export_to_writes_and_asks_before_overwriting(self) -> None:
        win = self.make()
        win.editor.setPlainText("e x p o r t")
        win.song_name.setText("Export Me")
        target = self.tmp / "Export Me.json"
        written = win._export_to(target, song_export.PROJECT)
        self.assertEqual(written, target)
        self.assertEqual(song_export.song_from_project(target.read_text(encoding="utf-8")).sheet,
                         "e x p o r t")
        with mock.patch.object(self.U.QMessageBox, "question",
                               return_value=QMessageBox.StandardButton.No):
            self.assertIsNone(win._export_to(target, song_export.PROJECT))

    def test_export_while_playing_uses_the_saved_song_not_the_editor(self) -> None:
        win = self.make()
        target = self.songs[0]
        win._load_name(target.stem)
        saved_sheet = storage.read_song(target).sheet
        win.editor.setPlainText("half typed text that must never be exported")
        self.engine.start([eng.Job("run", "a b c d e f g h" * 8,
                                   eng.PlaySettings(delay_ms=200))])
        self.pump()
        try:
            exported = win.song_for_export()
            self.assertEqual(exported.sheet, saved_sheet)
        finally:
            self.engine.stop()
            self.wait_stopped()

    def test_copy_puts_the_sheet_and_the_v1_text_on_the_clipboard(self) -> None:
        win = self.make()
        win.editor.setPlainText("c l i p")
        win.song_name.setText("Clip")
        self.assertEqual(win._copy("sheet"), "c l i p")
        self.assertEqual(QApplication.clipboard().text(), "c l i p")
        v1 = win._copy("v1")
        self.assertTrue(v1.startswith("120\r\n"))
        self.assertIn(storage.MARKER, v1)

    def test_new_song_clears_the_editor(self) -> None:
        win = self.make()
        win._load_name(self.songs[0].stem)
        with mock.patch.object(self.U.QMessageBox, "question",
                               return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(win._new_song())
        self.assertEqual(win.editor.toPlainText(), "")
        self.assertEqual(win._loaded_filename, "")
        self.assertEqual(win.song_name.text(), "New Track")

    def test_parse_args_accepts_a_song_file_path(self) -> None:
        args = M.parse_args(["my song.txt", "--safe-mode"])
        self.assertEqual(args.files, ["my song.txt"])
        self.assertTrue(args.safe_mode)

    def test_open_path_loads_a_txt_without_copying_it_into_the_library(self) -> None:
        win = self.make()
        outside = _tmp(self) / "Elsewhere.txt"
        outside.write_bytes(fixtures.song_files()[0].read_bytes())
        before = sorted(p.name for p in self.tmp.glob("*.txt"))
        self.assertTrue(win._open_path(outside))
        self.assertEqual(win.editor.toPlainText(), storage.read_song(outside).sheet)
        self.assertEqual(win._loaded_filename, "")
        self.assertEqual(sorted(p.name for p in self.tmp.glob("*.txt")), before)

    def test_open_path_imports_a_pack_into_the_library(self) -> None:
        win = self.make()
        song = storage.read_song(self.songs[0])
        pack = _tmp(self) / "Pack.autopiano.zip"
        pack.write_bytes(song_export.pack_bytes([song]))
        count = len(list(self.tmp.glob("*.txt")))
        self.assertTrue(win._open_path(pack))
        self.assertEqual(len(list(self.tmp.glob("*.txt"))), count + 1)

    def _sheets_to_import(self, count: int) -> list[Path]:
        """Copies of the fixtures under new names: a folder of songs to add."""
        out = []
        for i, song in enumerate(self.songs[:count]):
            path = _tmp(self) / f"Imported {i}.txt"
            path.write_bytes(song.read_bytes())
            out.append(path)
        return out

    def test_open_dialog_imports_every_song_when_several_are_chosen(self) -> None:
        win = self.make()
        paths = self._sheets_to_import(3)
        before = len(list(self.tmp.glob("*.txt")))
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(p) for p in paths], "")):
            win._open_dialog()
        self.assertEqual(len(list(self.tmp.glob("*.txt"))), before + 3)
        for i in range(3):
            self.assertTrue((self.tmp / f"Imported {i}.txt").exists(), i)
        self.assertEqual(set(win.library_panel.selected_names()),
                         {"Imported 0", "Imported 1", "Imported 2"})
        self.assertIn("Imported 3 songs", win._diag_text)

    def test_the_open_button_imports_every_song_when_several_are_chosen(self) -> None:
        """The reported path: the Play page's Open button, with a folder selected."""
        win = self.make()
        paths = self._sheets_to_import(3)
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(p) for p in paths], "")):
            win.open_btn.click()
        for i in range(3):
            self.assertTrue((self.tmp / f"Imported {i}.txt").exists(), i)
        self.assertIn("Imported 3 songs", win._diag_text)

    def test_open_dialog_with_one_song_still_opens_it_for_editing(self) -> None:
        win = self.make()
        path = self._sheets_to_import(1)[0]
        before = len(list(self.tmp.glob("*.txt")))
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(path)], "")):
            win._open_dialog()
        self.assertEqual(len(list(self.tmp.glob("*.txt"))), before)
        self.assertEqual(win.editor.toPlainText(), storage.read_song(path).sheet)

    def test_add_songs_button_imports_into_the_library(self) -> None:
        win = self.make()
        path = self._sheets_to_import(1)[0]
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(path)], "")):
            win.add_songs_btn.click()
        self.assertTrue((self.tmp / "Imported 0.txt").exists())
        self.assertIn("Imported 1 song", win._diag_text)

    def test_adding_a_song_that_is_already_there_keeps_one_copy(self) -> None:
        win = self.make()
        path = self._sheets_to_import(1)[0]
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(path)], "")):
            win._import_dialog()
            win._import_dialog()
        self.assertTrue((self.tmp / "Imported 0.txt").exists())
        self.assertFalse((self.tmp / "Imported 0 (2).txt").exists())
        self.assertIn("already in your library", win._diag_text)

    def test_a_pack_opened_under_a_filter_still_shows_its_songs(self) -> None:
        win = self.make()
        win.show_page(2)
        win.library_panel.filter_seg.setCurrentIndex(1)
        self.pump(3)
        song = storage.read_song(self.songs[0])
        pack = _tmp(self) / "Pack.autopiano.zip"
        pack.write_bytes(song_export.pack_bytes([song]))
        self.assertTrue(win._open_path(pack))
        self.assertEqual(win.library_panel.filter_mode(), "all")
        self.assertTrue(win.library_panel.selected_names())

    def test_saving_a_new_song_under_a_filter_still_shows_it(self) -> None:
        win = self.make()
        win.show_page(2)
        win.library_panel.filter_seg.setCurrentIndex(1)
        self.pump(3)
        win.song_name.setText("Brand New")
        win.editor.setPlainText("[abc] d e")
        win._save()
        self.assertEqual(win.library_panel.filter_mode(), "all")
        self.assertIn("Brand New", win.library_panel.selected_names())

    def test_imported_songs_show_up_even_with_a_filter_active(self) -> None:
        win = self.make()
        win.show_page(2)
        win.library_panel.filter_seg.setCurrentIndex(1)        # Favorites only
        win.library_panel.search.setText("zzz")
        self.pump(3)
        self.assertEqual(win.library_panel.tree.topLevelItemCount(), 0)
        path = self._sheets_to_import(1)[0]
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(path)], "")):
            win._import_dialog()
        self.assertEqual(win.library_panel.filter_mode(), "all")
        self.assertEqual(win.library_panel.search.text(), "")
        self.assertIn("Imported 0", win.library_panel.selected_names())
        self.assertGreater(win.library_panel.tree.topLevelItemCount(), 0)

    def test_dropping_several_songs_imports_them(self) -> None:
        from PySide6.QtCore import QMimeData, QPoint, QUrl, Qt
        from PySide6.QtGui import QDropEvent
        win = self.make()
        paths = self._sheets_to_import(2)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        event = QDropEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        win.dropEvent(event)
        for i in range(2):
            self.assertTrue((self.tmp / f"Imported {i}.txt").exists(), i)

    def test_a_bad_sheet_is_reported_without_losing_the_good_ones(self) -> None:
        win = self.make()
        good = self._sheets_to_import(1)[0]
        bad = _tmp(self) / "Broken.txt"
        bad.write_text("", encoding="utf-8")
        with mock.patch.object(self.U.QFileDialog, "getOpenFileNames",
                               return_value=([str(good), str(bad)], "")), \
                mock.patch.object(self.U.QMessageBox, "warning") as warning:
            win._import_dialog()
        self.assertTrue((self.tmp / "Imported 0.txt").exists())
        warning.assert_called_once()
        self.assertIn("Broken.txt", warning.call_args[0][2])

    def test_import_from_the_clipboard_reads_it_as_a_site_copy(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("3 0 W r [ Wx ] 0 W " * 20)
        self.assertTrue(win._import_clipboard())
        self.assertIn("W", win.editor.toPlainText())
        self.assertEqual(win._loaded_filename, "")

    def test_browse_button_opens_sheetmusicgo(self) -> None:
        win = self.make()
        with mock.patch.object(self.U.QDesktopServices, "openUrl", return_value=True) as opened:
            win.browse_btn.click()
        opened.assert_called_once()
        self.assertEqual(opened.call_args[0][0].toString(), version.SHEET_SITE_URL)
        self.assertIn("SheetMusicGo", win._diag_text)

    def test_paste_sheet_button_loads_the_copied_sheet(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("3 0 W r [ Wx ] 0 W " * 20)
        win.paste_btn.click()
        self.assertIn("W", win.editor.toPlainText())

    def test_paste_button_reads_a_short_site_sheet(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("3 0 W r [ Wx ] 0 W 3 0 W r")
        win.paste_btn.click()
        self.assertTrue(win.space_check.isChecked())
        self.assertTrue(win.editor.space_is_separator)
        parsed = eng.parse_sheet(win.editor.toPlainText(), False, True)
        self.assertEqual(len(parsed.events), 11)

    def test_import_from_clipboard_leaves_a_short_plain_sheet_alone(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("a b c d e f g h")
        self.assertTrue(win._import_clipboard())
        self.assertFalse(win.space_check.isChecked())

    def test_browse_reports_a_browser_that_will_not_open(self) -> None:
        win = self.make()
        with mock.patch.object(self.U.QDesktopServices, "openUrl", return_value=False), \
                mock.patch.object(self.U.QMessageBox, "warning") as warning:
            self.assertFalse(win._browse_sheets())
        warning.assert_called_once()

    def test_song_link_opens_a_specific_sheetmusicgo_page(self) -> None:
        win = self.make()
        win.song_link_edit.setText("sheetmusicgo.com/en/robloxpiano/rush-e")
        with mock.patch.object(self.U.QDesktopServices, "openUrl", return_value=True) as opened:
            win.open_link_btn.click()
        opened.assert_called_once()
        url = "https://www.sheetmusicgo.com/en/robloxpiano/rush-e"
        self.assertEqual(opened.call_args[0][0].toString(), url)
        self.assertEqual(win.song_link_edit.text(), url)
        self.assertEqual(win._tab_source[win._tab_index], url)
        self.assertIn("Opened", win._diag_text)

    def test_song_link_rejects_another_site(self) -> None:
        win = self.make()
        win.song_link_edit.setText("https://example.com/en/robloxpiano/song")
        with mock.patch.object(self.U.QDesktopServices, "openUrl") as opened:
            self.assertFalse(win._open_song_link())
        opened.assert_not_called()
        self.assertIn("Song link", win._diag_text)
        self.assertIn("sheetmusicgo.com", win._diag_text)

    def test_song_link_helper_only_accepts_sheetmusicgo(self) -> None:
        self.assertEqual(version.sheet_url("https://sheetmusicgo.com/x"),
                         "https://www.sheetmusicgo.com/x")
        self.assertEqual(version.sheet_url("http://www.sheetmusicgo.com/x"),
                         "https://www.sheetmusicgo.com/x")
        self.assertIsNone(version.sheet_url("https://example.com/x"))
        self.assertIsNone(version.sheet_url("https://sheetmusicgo.com.evil.example/x"))
        self.assertIsNone(version.sheet_url("https://sheetmusicgo.com@evil.example/x"))
        self.assertIsNone(version.sheet_url("https://www.sheetmusicgo.com/\x00x"))
        self.assertIsNone(version.sheet_url("javascript:alert(1)"))

    def test_batch_export_writes_one_sheet_per_song_without_clashes(self) -> None:
        win = self.make()
        dest = _tmp(self) / "Sheets"
        songs = [storage.read_song(p) for p in self.songs[:2]]
        win._export_sheets_to(dest, songs)
        names = sorted(p.name for p in dest.glob("*.txt"))
        self.assertEqual(len(names), 2)
        win._export_sheets_to(dest, songs)                       # again: (2) names, no overwrite
        self.assertEqual(len(list(dest.glob("*.txt"))), 4)

    def test_recovery_sheet_comes_back_after_a_crash(self) -> None:
        win = self.make()
        storage.write_recovery(self.tmp, "r e c o v e r y")
        old = time.time() - 60                      # written by the previous, crashed run
        os.utime(self.tmp / storage.RECOVERY_NAME, (old, old))
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Yes):
            win._offer_recovery()
        self.assertEqual(win.editor.toPlainText(), "r e c o v e r y")

    def test_a_sheet_autosaved_by_this_session_is_not_offered(self) -> None:
        win = self.make()
        storage.write_recovery(self.tmp, "just now")           # this window's own autosave
        with mock.patch.object(self.U.QMessageBox, "exec") as exec_:
            win._offer_recovery()
        exec_.assert_not_called()
        self.assertEqual(win.editor.toPlainText().strip() != "just now", True)

    def test_autosave_writes_the_sheet_every_few_seconds(self) -> None:
        win = self.make()
        win._last_recovery = ""
        win.editor.setPlainText("a u t o s a v e")
        win._autosave_tick()
        self.assertEqual(storage.read_recovery(self.tmp), "a u t o s a v e")

    def test_copy_diagnostics_and_about_show_the_version_and_folder(self) -> None:
        win = self.make()
        win.copy_diagnostics()
        self.assertIn(version.version_text(), QApplication.clipboard().text())
        self.assertIn("Data folder:", QApplication.clipboard().text())
        self.assertIn(version.__version__, win.about_text())
        self.assertIn(str(self.tmp), win.about_text())

    def test_demo_without_audio_refuses_and_sends_no_key(self) -> None:
        win = self.make()
        self.assertIsNone(win._audio)
        self.assertFalse(win.start_demo())
        self.assertEqual(self.backend.log, [])
        self.assertIn("audio output", win.diag.text())

    def test_the_demo_source_is_a_bundled_demo_not_a_user_song(self) -> None:
        # A user song that sorts first must not become "the demo".
        (self.tmp / "AAA My Song.txt").write_text(
            "200\r\nGeneral\r\nNone\r\n---MUSIC---\r\nc d e f", encoding="utf-8")
        win = self.make()
        name, path = win._demo_source()
        self.assertTrue(name.startswith("Demo "), name)
        self.assertEqual(path.parent, fixtures.SONGS_DIR)
        self.assertNotEqual(name, "AAA My Song")


# --------------------------------------------------------------------------
# Unsaved work: never thrown away silently
# --------------------------------------------------------------------------


class UnsavedWorkTests(WindowCase):
    def test_a_loaded_song_is_not_dirty(self) -> None:
        win = self.make()
        win._load_name("Demo Waltz")
        self.assertFalse(win._is_dirty())
        win.editor.setPlainText("t y p e d   s o m e t h i n g")
        self.assertTrue(win._is_dirty())

    def test_the_demo_does_not_replace_unsaved_text_without_asking(self) -> None:
        win = self.make()
        win._audio, win._switch = object(), object()          # past the audio check
        win._loaded_filename = "Keep Me.txt"
        win.editor.setPlainText("k e e p   m e")
        with mock.patch.object(win, "_confirm_discard", return_value=False) as ask:
            self.assertFalse(win.start_demo())
        ask.assert_called_once()
        self.assertIn("k e e p", win.editor.toPlainText())

    def test_cancel_keeps_the_sheet(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.editor.setPlainText("m i n e")
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(win._confirm_discard("close"))
        self.assertIn("m i n e", win.editor.toPlainText())

    def test_discard_allows_the_action(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.editor.setPlainText("d r o p   m e")
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(win._confirm_discard("close"))

    def test_save_from_the_prompt_writes_the_song(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.song_name.setText("Prompted Song")
        win.editor.setPlainText("s a v e   m e")
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(win._confirm_discard("close"))
        self.assertTrue((self.tmp / "Prompted Song.txt").exists())
        self.assertFalse(win._is_dirty())

    def test_closing_saves_a_dirty_inactive_track(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win._load_name("Demo Waltz")
        win.tabs.setCurrentIndex(1)
        win.song_name.setText("Inactive Song")
        win.editor.setPlainText("i n a c t i v e")
        win.tabs.setCurrentIndex(0)                     # the dirty tab is not the one on screen
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(win._confirm_discard("close"))
        self.assertTrue((self.tmp / "Inactive Song.txt").exists())
        self.assertFalse(win._is_dirty())

    def test_library_load_asks_before_discarding_unsaved_text(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.editor.setPlainText("k e e p   m e")
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Cancel) as box:
            win._on_library_action("load", ["Demo Waltz"])
        box.assert_called_once()
        self.assertIn("k e e p", win.editor.toPlainText())

    def test_library_load_proceeds_after_discard(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.editor.setPlainText("k e e p   m e")
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Discard):
            win._on_library_action("load", ["Demo Waltz"])
        self.assertNotIn("k e e p", win.editor.toPlainText())
        self.assertEqual(win.current_song.text(), "Demo Waltz")

    def test_restoring_a_version_asks_first(self) -> None:
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.editor.setPlainText("k e e p   m e")
        old = storage.read_song(self.songs[0])
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Cancel) as box:
            win._restore_version(old, self.songs[0].stem)
        box.assert_called_once()
        self.assertIn("k e e p", win.editor.toPlainText())

    def test_midi_import_asks_before_replacing_the_sheet(self) -> None:
        class _FakeMidi:
            class DialogCode:
                Accepted = 1

            def __init__(self, *args, **kwargs) -> None:
                pass

            def exec(self) -> int:
                return 1

            def result_data(self):
                return object()

        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win.editor.setPlainText("k e e p   m e")
        with mock.patch("phase3.midi_ui.MidiDialog", _FakeMidi), \
                mock.patch.object(win, "_apply_import_result") as apply_, \
                mock.patch.object(win, "_confirm_discard", return_value=False) as ask:
            win._import_midi()
        ask.assert_called_once()
        apply_.assert_not_called()

    def test_closing_with_unsaved_text_can_be_cancelled(self) -> None:
        win = self.make()
        win._interactive = True
        win.editor.setPlainText("d o   n o t   c l o s e")
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(win.close())
        win._interactive = False                     # let the cleanup close it
        self.assertIn("n o t", win.editor.toPlainText())


# --------------------------------------------------------------------------
# Welcome
# --------------------------------------------------------------------------


class WelcomeTests(WindowCase):
    def test_first_run_shows_it_and_finishing_remembers(self) -> None:
        win = self.make()
        self.assertTrue(welcome_mod.should_show(win._prefs))
        welcome_mod.finish(win._prefs)
        self.assertFalse(welcome_mod.should_show(win._prefs))

    def test_three_steps_with_their_buttons(self) -> None:
        win = self.make()
        dialog = welcome_mod.WelcomeDialog(win)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(len(dialog.buttons), 3)
        self.assertEqual([b.text() for b in dialog.buttons],
                         [step[2] for step in welcome_mod.STEPS])
        self.assertEqual([step[0] for step in welcome_mod.STEPS],
                         ["Open your songs folder", "Play the demo (sound only)",
                          "Pick your game window"])

    def test_the_demo_button_calls_the_sound_only_demo(self) -> None:
        win = self.make()
        dialog = welcome_mod.WelcomeDialog(win)
        self.addCleanup(dialog.deleteLater)
        with mock.patch.object(win, "start_demo", return_value=False) as demo:
            dialog.buttons[1].click()
        demo.assert_called_once_with()

    def test_show_marks_the_welcome_as_done(self) -> None:
        win = self.make()
        with mock.patch.object(welcome_mod.WelcomeDialog, "exec", return_value=0):
            welcome_mod.show(win)
        self.assertFalse(welcome_mod.should_show(win._prefs))


# --------------------------------------------------------------------------
# Hotkey preset, the thread watchdog and game profiles
# --------------------------------------------------------------------------


class HotkeyPresetTests(WindowCase):
    def test_parse_and_name_bindings(self) -> None:
        self.assertEqual(hotkey_ui.parse_binding("Ctrl+Alt+F4"), (hotkey_ui.SAFE_MODS, 0x73))
        self.assertEqual(hotkey_ui.parse_binding("F4"), (0, 0x73))
        self.assertEqual(hotkey_ui.parse_binding("ctrl + alt + f10"), (hotkey_ui.SAFE_MODS, 0x79))
        self.assertIsNone(hotkey_ui.parse_binding("Ctrl+U"))
        self.assertIsNone(hotkey_ui.parse_binding(""))
        self.assertEqual(hotkey_ui.binding_name(*hotkey_ui.parse_binding("Ctrl+Alt+F4")), "Ctrl+Alt+F4")
        self.assertEqual(hotkey_ui.key_name(0x73, 0), "F4")
        self.assertEqual(hotkey_ui.preset_bindings("safe")["play"], "Ctrl+Alt+F4")

    def test_switching_presets_never_changes_the_other_preset(self) -> None:
        win = self.make()
        win.set_hotkey_preset(True)
        self.assertEqual(win._prefs.text("hotkeys/preset"), "safe")
        self.assertEqual(win._hotkey_bindings["play"], "Ctrl+Alt+F4")
        self.assertEqual(win._prefs.text("hotkeys/play"), "F4")     # the F-keys are kept
        self.assertEqual(win.chip_box.cap_text("preview"), "Ctrl+Alt+F2")
        win.set_hotkey_preset(False)
        self.assertEqual(win._hotkey_bindings["play"], "F4")
        self.assertEqual(win._prefs.text("hotkeys/safe/play"), "Ctrl+Alt+F4")
        self.assertEqual(win.chip_box.cap_text("preview"), "F2")

    def test_a_saved_f_key_binding_is_used_and_never_silently_changed(self) -> None:
        settings = QSettings(self.ini, QSettings.Format.IniFormat)
        settings.setValue("hotkeys/play", "F6")
        settings.sync()
        del settings
        win = self.make()
        self.assertEqual(win._hotkey_bindings["play"], "F6")
        win.set_hotkey_preset(True)
        win.set_hotkey_preset(False)
        self.assertEqual(win._hotkey_bindings["play"], "F6")

    def test_a_saved_plain_f11_falls_back_to_the_default(self) -> None:
        settings = QSettings(self.ini, QSettings.Format.IniFormat)
        settings.setValue("hotkeys/play", "F11")
        settings.sync()
        del settings
        win = self.make()
        self.assertEqual(win._hotkey_bindings["play"], "F4")

    def test_f11_cannot_be_recorded_as_a_global_hotkey(self) -> None:
        from unittest import mock

        class _F11Dialog:
            class DialogCode:
                Accepted = 1

            def __init__(self, *_args, **_kwargs) -> None:
                self.vk = hotkey_ui.parse_key("F11")

            def exec(self) -> int:
                return self.DialogCode.Accepted

        win = self.make()
        with mock.patch.object(hotkey_ui, "KeyCaptureDialog", _F11Dialog):
            win.change_hotkey("play")
        self.assertEqual(win._hotkey_bindings["play"], "F4")
        self.assertIn("F11", win.diag.text())


class _StubHotkeys:
    supported = True

    def __init__(self, restart_works: bool) -> None:
        self.restart_works = restart_works
        self.restarts = 0
        self.bindings = None

    def is_alive(self) -> bool:
        return False

    def restart(self) -> bool:
        self.restarts += 1
        return self.restart_works

    def set_bindings(self, bindings) -> None:
        self.bindings = bindings


class HotkeyWatchdogTests(WindowCase):
    def test_a_dead_thread_is_restarted_once(self) -> None:
        win = self.make()
        stub = _StubHotkeys(True)
        win._hotkeys = stub
        win._hotkey_watch_tick()
        self.assertEqual(stub.restarts, 1)
        self.assertIn("restarted", win.diag.text())
        win._hotkey_watch_tick()
        self.assertEqual(stub.restarts, 1)                  # never a restart loop

    def test_a_failed_restart_says_how_to_get_in(self) -> None:
        win = self.make()
        win._hotkeys = _StubHotkeys(False)
        win._hotkey_watch_tick()
        self.assertIn("safe-mode", win.diag.text())
        self.assertIn("safe-mode", win.subtitle.text())

    def test_a_dead_thread_releases_the_keys_first(self) -> None:
        win = self.make()
        win._hotkeys = _StubHotkeys(True)          # is_alive() is False: the thread died
        safety.shared().last_reason = ""
        win._hotkey_watch_tick()
        self.assertEqual(safety.shared().last_reason, "hotkey thread")

    def test_safe_mode_banner_wins_over_the_subtitle(self) -> None:
        win = self.make()
        win._safe_mode = True
        win._update_subtitle(True)
        self.assertIn("Safe mode", win.subtitle.text())


class GameProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _tmp(self)

    def test_save_load_match_and_apply(self) -> None:
        profiles = [GameProfile("Genshin", "Genshin Impact", 1, 300, 1.2, "Cosmic"),
                    GameProfile("Minecraft", "Minecraft", 0, 250, None, "")]
        game_profiles.save(self.tmp, profiles)
        loaded = game_profiles.load(self.tmp)
        self.assertEqual([p.name for p in loaded], ["Genshin", "Minecraft"])
        self.assertEqual(loaded[0].theme, "Cosmic")
        self.assertEqual(game_profiles.match(loaded, "Genshin Impact - 1.2").name, "Genshin")
        self.assertIsNone(game_profiles.match(loaded, "Notepad"))
        settings = eng.PlaySettings(delay_ms=120, speed=1.0, transpose_octaves=0)
        applied = game_profiles.apply(loaded[0], settings)
        self.assertEqual((applied.delay_ms, applied.speed, applied.transpose_octaves),
                         (300, 1.2, 1))

    def test_damaged_or_missing_file_is_an_empty_list(self) -> None:
        (self.tmp / game_profiles.GAMES_FILE).write_text("{not json", encoding="utf-8")
        self.assertEqual(game_profiles.load(self.tmp), [])
        self.assertEqual(game_profiles.load(self.tmp / "nope"), [])

    def test_names_are_validated_and_clamped(self) -> None:
        existing = [GameProfile("Mine", "x")]
        self.assertIn("already exists", game_profiles.name_error("mine", existing) or "")
        self.assertIn("name", game_profiles.name_error("  ", existing) or "")
        self.assertIsNone(game_profiles.name_error("Other", existing))
        profile = game_profiles.clamp("x" * 80, "t" * 400, 99, -5, 9.5, "")
        self.assertLessEqual(len(profile.name), game_profiles.MAX_NAME)
        self.assertEqual(profile.transpose, game_profiles.MAX_TRANSPOSE)
        self.assertEqual(profile.delay_ms, game_profiles.MIN_DELAY)
        self.assertEqual(profile.speed, game_profiles.MAX_SPEED)

    def test_an_empty_set_removes_the_file(self) -> None:
        game_profiles.save(self.tmp, [GameProfile("Mine", "x")])
        self.assertTrue((self.tmp / game_profiles.GAMES_FILE).exists())
        game_profiles.save(self.tmp, [])
        self.assertFalse((self.tmp / game_profiles.GAMES_FILE).exists())

    def test_humanize_profiles_still_save_and_load(self) -> None:
        prof.save(self.tmp, [prof.Profile("Mine", 5, 6, (True, False, True))])
        loaded = prof.load(self.tmp)
        self.assertEqual(loaded, [prof.Profile("Mine", 5, 6, (True, False, True))])


class GameProfileWindowTests(WindowCase):
    def test_the_matching_profile_is_applied_at_the_start(self) -> None:
        win = self.make()
        game_profiles.save(self.tmp, [GameProfile("Mine", "MyGame", 2, 330, 1.5)])
        win._games = game_profiles.load(self.tmp)
        win.focus_target.setText("MyGame - Launcher")
        self.assertEqual(win.profile_for_game().name, "Mine")
        st = win._game_adjusted_settings(win._settings_from_ui())
        self.assertEqual((st.delay_ms, st.speed, st.transpose_octaves), (330, 1.5, 2))

    def test_the_profile_is_never_applied_mid_run(self) -> None:
        win = self.make()
        win._games = [GameProfile("Mine", "MyGame", 2, 330, 1.5)]
        win._refresh_game_profiles()
        win.focus_target.setText("MyGame")
        self.engine.start([eng.Job("run", "a b c d e f g h" * 8, eng.PlaySettings(delay_ms=200))])
        self.pump()
        try:
            before = win._settings_from_ui()
            self.assertFalse(win.apply_game_profile())
            self.assertIn("Stop the run first", win.diag.text())
            self.assertEqual(win._game_adjusted_settings(before), before)
        finally:
            self.engine.stop()
            self.wait_stopped()

    def test_save_and_delete_a_profile_through_the_window(self) -> None:
        win = self.make()
        win.focus_target.setText("MyGame - Window")
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Mine", True)):
            self.assertTrue(win.save_game_profile())
        self.assertEqual([p.name for p in game_profiles.load(self.tmp)], ["Mine"])
        self.assertEqual(win.game_combo.currentText(), "Mine")
        with mock.patch.object(self.U.QMessageBox, "question",
                               return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(win.delete_game_profile())
        self.assertEqual(game_profiles.load(self.tmp), [])


# --------------------------------------------------------------------------
# Settings recovery, single instance, diagnostics, exit paths
# --------------------------------------------------------------------------


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _tmp(self)

    def test_a_good_ini_is_backed_up(self) -> None:
        path = self.tmp / "autopiano_settings.ini"
        path.write_text("[hud]\nx=1\n", encoding="utf-8")
        settings = prefs.open_settings(path)
        self.assertEqual(settings.value("hud/x"), "1")
        self.assertTrue(path.with_name(path.name + prefs.BACKUP_SUFFIX).is_file())

    def test_garbage_is_kept_aside_and_the_app_still_starts(self) -> None:
        path = self.tmp / "autopiano_settings.ini"
        path.write_bytes(b"\x00\x01\x02 not an ini")
        self.assertTrue(prefs.looks_corrupt(path))
        settings = prefs.open_settings(path)
        self.assertIsNone(settings.value("appearance/theme"))
        self.assertTrue(list(self.tmp.glob("autopiano_settings.ini.corrupt-*")))
        self.assertEqual(prefs.Prefs(settings).theme, prefs.DEFAULT_THEME)

    def test_an_empty_file_is_treated_as_missing(self) -> None:
        path = self.tmp / "autopiano_settings.ini"
        path.write_bytes(b"")
        self.assertTrue(prefs.looks_corrupt(path))
        prefs.open_settings(path)
        self.assertFalse(path.exists())


class SingleInstanceTests(unittest.TestCase):
    def test_only_one_lock_can_be_held(self) -> None:
        name = f"Local\\AutoPianoStudio.Test.{os.getpid()}.{time.time_ns()}"
        first = single_instance.InstanceLock(name)
        second = single_instance.InstanceLock(name)
        self.addCleanup(first.release)
        self.addCleanup(second.release)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        third = single_instance.InstanceLock(name)
        self.addCleanup(third.release)
        self.assertTrue(third.acquire())


class ExitPathTests(WindowCase):
    def test_closing_the_window_releases_every_key(self) -> None:
        win = self.make()
        win.close()
        self.assertTrue(safety.shared().release_count >= 1)
        self.assertEqual(safety.shared().last_reason, "window close")

    def test_panic_releases_keys_and_stops(self) -> None:
        win = self.make()
        self.engine.start([eng.Job("run", "a b c d e f g h" * 8, eng.PlaySettings(delay_ms=200))])
        self.pump()
        win.panic()
        self.wait_stopped()
        self.assertEqual(self.engine.state, eng.STOPPED)
        self.assertEqual(self.backend._down, set())
        self.assertEqual(safety.shared().last_reason, "panic")

    def test_the_watchdog_releases_keys_when_the_player_stalls(self) -> None:
        win = self.make()
        with mock.patch.object(eng.Engine, "state", new=eng.PLAYING), \
                mock.patch.object(self.engine, "heartbeat_age", return_value=10_000.0), \
                mock.patch.object(self.engine, "force_reset") as reset:
            win._watchdog_tick()
        reset.assert_called_once()
        self.assertEqual(safety.shared().last_reason, "watchdog")

    def test_the_watchdog_leaves_a_healthy_run_alone(self) -> None:
        win = self.make()
        with mock.patch.object(eng.Engine, "state", new=eng.PLAYING), \
                mock.patch.object(self.engine, "heartbeat_age", return_value=0.1), \
                mock.patch.object(self.engine, "force_reset") as reset, \
                mock.patch.object(safety, "release_all") as release:
            win._watchdog_tick()
        reset.assert_not_called()
        release.assert_not_called()

    def test_qt_quit_releases_every_key(self) -> None:
        win = self.make()
        self.assertIsNotNone(win)
        QApplication.instance().aboutToQuit.emit()
        self.assertEqual(safety.shared().last_reason, "qt quit")

    def test_100_start_stop_panic_cycles_leave_nothing_held(self) -> None:
        win = self.make()
        settings = eng.PlaySettings(delay_ms=15, humanize_on=False, fatigue_on=False,
                                    strum_on=False)
        for i in range(100):
            self.assertTrue(self.engine.start([eng.Job("cycle", "a b c d e f", settings)]))
            if i % 3 == 0:
                self.engine.stop()
            elif i % 3 == 1:
                win.panic()
            else:
                self.engine.stop()
            self.engine.join(5)
            self.assertEqual(self.engine.state, eng.STOPPED, f"cycle {i}")
            self.assertEqual(self.backend._down, set(), f"cycle {i}")

    def test_a_raising_backend_still_gets_release_all(self) -> None:
        class Raising:
            def __init__(self) -> None:
                self.released = 0

            def key_down(self, ch: str) -> bool:
                raise RuntimeError("input died")

            def key_up(self, ch: str) -> None:
                pass

            def release_all(self) -> None:
                self.released += 1

        backend = Raising()
        engine = eng.Engine(backend)
        engine.start([eng.Job("boom", "a b c", eng.PlaySettings(delay_ms=10))])
        engine.join(5)
        self.assertEqual(engine.state, eng.STOPPED)
        self.assertEqual(backend.released, 1)


class DiagnosticsAndArgsTests(unittest.TestCase):
    def test_command_line_flags_parse(self) -> None:
        self.assertTrue(M.parse_args(["--version"]).version)
        self.assertTrue(M.parse_args(["--selftest"]).selftest)
        self.assertTrue(M.parse_args(["--safe-mode"]).safe_mode)
        self.assertFalse(M.parse_args([]).selftest)
        self.assertFalse(M.parse_args(["-style", "fusion"]).version)   # Qt's own args are ignored

    def test_version_flag_prints_and_exits_zero(self) -> None:
        self.assertEqual(M.main(["--version"]), 0)

    def test_the_exe_version_resource_comes_from_version_py(self) -> None:
        text = version.win_version_info()
        major, minor, patch = version.version_tuple()[:3]
        self.assertIn(f"filevers=({major}, {minor}, {patch}, 0)", text)
        self.assertIn(f"'{version.__version__}'", text)
        for spec in ("AutoPianoStudio.spec", "AutoPianoStudio-portable.spec"):
            source = (REPO / spec).read_text(encoding="utf-8")
            self.assertIn("version.win_version_info()", source)
            self.assertIn("VERSION_FILE", source)

    def test_elevated_hint_is_pure_and_names_the_fix(self) -> None:
        self.assertIn("administrator", focus_guard.elevated_hint(False, True) or "")
        self.assertIsNone(focus_guard.elevated_hint(True, True))
        self.assertIsNone(focus_guard.elevated_hint(False, False))
        self.assertIsNone(focus_guard.elevated_hint(False, None))


class ImportAndSelftestTests(unittest.TestCase):
    def test_no_module_creates_a_pixmap_at_import_time(self) -> None:
        """A QPixmap before QApplication aborts in a windowed build (PySide6 hook pitfall)."""
        code = ("import ui, hud, pages, phase3, phase3_ui, library_ui, theme_editor, miniplayer, "
                "welcome, main, selftest; print('ok')")
        env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
        result = subprocess.run([sys.executable, "-c", code], cwd=str(REPO), capture_output=True,
                                text=True, timeout=120, env=env)
        self.assertEqual(result.returncode, 0,
                         (result.stdout + result.stderr)[-3000:])
        self.assertIn("ok", result.stdout)

    def test_selftest_runs_headless_and_passes(self) -> None:
        result = subprocess.run([sys.executable, "main.py", "--selftest"], cwd=str(REPO),
                                capture_output=True, text=True, timeout=240,
                                env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        output = (result.stdout or "") + (result.stderr or "")
        self.assertEqual(result.returncode, 0, output[-4000:])
        self.assertIn("selftest PASSED", output)

    def test_selftest_never_writes_into_the_user_data_folder(self) -> None:
        before = sorted(p.name for p in REPO.glob("*.txt"))
        result = subprocess.run([sys.executable, "main.py", "--selftest"], cwd=str(REPO),
                                capture_output=True, text=True, timeout=240,
                                env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(sorted(p.name for p in REPO.glob("*.txt")), before)
        self.assertFalse((REPO / "autorecovery_state.tmp").exists())


class StartupPreludeTests(unittest.TestCase):
    """What ``main()`` runs before it builds the window must exist and work.

    3.0.0 shipped with a crash here: ``main.py`` called ``safety.attach_log()``, but
    ``safety.py`` only had the ``Safety.attach_log`` method, and every test (and
    ``--selftest``) returned before this code ran.
    """

    def test_main_only_calls_safety_functions_that_safety_exposes(self) -> None:
        import ast
        tree = ast.parse((REPO / "main.py").read_text(encoding="utf-8"))
        used = {node.attr for node in ast.walk(tree)
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == "safety"}
        self.assertTrue(used, "main.py no longer calls safety.* - update this test")
        missing = sorted(name for name in used if not hasattr(safety, name))
        self.assertEqual(missing, [],
                         f"main.py calls safety.{missing[0] if missing else ''}() but safety.py "
                         "has no such module-level function")

    def test_the_startup_prelude_runs_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            safety.configure(tmp)
            try:
                safety.install()
                self.assertIsNone(safety.attach_log())          # not frozen: no redirect
                self.assertEqual(safety.shared().log_path().parent, Path(tmp))
                self.assertIn(version.version_text(), safety.diagnostics())
            finally:
                safety.configure(None)


if __name__ == "__main__":
    unittest.main()
