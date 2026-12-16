"""Tests for the V1.6 additions.

Command palette ranking, song notes in the header, practice records, the
metronome's beats per bar, the three new themes and the window-local F2 fallback
all run offscreen, with ``RecordingInput`` and no window shown.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest

import command_palette as CP
import engine as eng
import focus_guard as FG
import practice
import practice_records as PR
import storage
import test_design as base
import themes as T
from hud import HudOverlay


class PaletteTests(unittest.TestCase):
    """The pure command list, matching and ranking."""

    def commands(self) -> list[CP.Command]:
        return CP.build_commands(
            ["Blue", "Rush E"], [("play", "Play the sheet", "Start the active sheet")],
            ("Play", "Practice", "Library"))

    def test_a_page_action_and_song_are_all_found(self) -> None:
        commands = self.commands()
        self.assertEqual([c.label for c in CP.filter_commands(commands, "practice")],
                         ["Go to Practice"])
        self.assertEqual([c.label for c in CP.filter_commands(commands, "play")][0],
                         "Play the sheet")
        self.assertEqual([c.label for c in CP.filter_commands(commands, "rush")], ["Rush E"])

    def test_a_label_start_beats_a_word_start_and_a_hint_match(self) -> None:
        commands = [CP.Command("action", "Stop", "the play run"),
                    CP.Command("action", "Play the sheet", "start"),
                    CP.Command("page", "Go to Play", "open the Play page")]
        labels = [c.label for c in CP.filter_commands(commands, "play")]
        self.assertEqual(labels[0], "Play the sheet")     # a word start in the label
        self.assertEqual(labels[1], "Go to Play")
        self.assertEqual(labels[2], "Stop")               # only the hint says play

    def test_every_query_word_must_match(self) -> None:
        commands = self.commands()
        self.assertEqual([c.label for c in CP.filter_commands(commands, "go lib")],
                         ["Go to Library"])
        self.assertEqual(CP.filter_commands(commands, "rush blue"), [])

    def test_case_and_extra_spaces_do_not_matter(self) -> None:
        commands = self.commands()
        self.assertEqual([c.label for c in CP.filter_commands(commands, "  RUSH   E ")],
                         ["Rush E"])
        self.assertEqual(CP.filter_commands(commands, ""), commands)

    def test_the_palette_emits_the_highlighted_row_and_closes(self) -> None:
        palette = CP.CommandPalette(self.commands())
        self.addCleanup(palette.deleteLater)
        chosen: list[CP.Command] = []
        palette.chosen.connect(chosen.append)
        palette.show()
        palette.search.setText("rush")
        self.assertEqual(palette.current_command().label, "Rush E")
        QTest.keyClick(palette.search, Qt.Key.Key_Return)
        self.assertEqual([c.label for c in chosen], ["Rush E"])


class PracticeRecordTests(unittest.TestCase):
    """The records file and the best-pass rules."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_pass_keeps_the_best_accuracy_and_streak(self) -> None:
        records: dict[str, PR.Record] = {}
        PR.record_result(records, "Rush E", 0.80, 12, when="2026-12-11")
        PR.record_result(records, "Rush E", 0.95, 8, when="2026-12-12")
        PR.record_result(records, "Rush E", 0.60, 20, when="2026-12-12")
        record = records["Rush E"]
        self.assertAlmostEqual(record.best_accuracy, 0.95)
        self.assertEqual((record.best_streak, record.passes), (20, 3))
        self.assertEqual(record.last, "2026-12-12")
        self.assertIn("95%", record.summary())
        self.assertIn("3 passes", record.summary())

    def test_a_pasted_sheet_has_no_record(self) -> None:
        records: dict[str, PR.Record] = {}
        self.assertIsNone(PR.record_result(records, "  ", 1.0, 10))
        self.assertEqual(records, {})

    def test_the_file_round_trips_and_a_damaged_file_starts_empty(self) -> None:
        records = {"Rush E": PR.Record(0.9, 42, 3, "2026-12-12")}
        PR.save(self.tmp, records)
        self.assertTrue((self.tmp / PR.FILENAME).is_file())
        back = PR.load(self.tmp)
        self.assertAlmostEqual(back["Rush E"].best_accuracy, 0.9)
        self.assertEqual(back["Rush E"].passes, 3)
        (self.tmp / PR.FILENAME).write_text("{not json", encoding="utf-8")
        self.assertEqual(PR.load(self.tmp), {})

    def test_a_record_can_be_cleared(self) -> None:
        records = {"A": PR.Record(1.0, 1, 1, "")}
        self.assertTrue(PR.clear(records, "A"))
        self.assertFalse(PR.clear(records, "A"))
        self.assertEqual(records, {})

    def test_a_record_follows_a_rename_and_a_missing_name_is_false(self) -> None:
        records = {"Old": PR.Record(0.8, 5, 2, "2026-12-01")}
        self.assertTrue(PR.rename(records, "Old", "New"))
        self.assertEqual(set(records), {"New"})
        self.assertEqual(records["New"].passes, 2)
        self.assertFalse(PR.rename(records, "Missing", "Other"))
        self.assertFalse(PR.rename(records, "New", "  "))

    def test_reading_an_old_or_odd_record_never_crashes(self) -> None:
        (self.tmp / PR.FILENAME).write_text(json.dumps({"records": {
            "A": {"best_accuracy": "loud", "best_streak": -3, "passes": None},
            "": {"best_accuracy": 1},
            "B": "not a record",
        }}), encoding="utf-8")
        records = PR.load(self.tmp)
        self.assertEqual(set(records), {"A"})
        self.assertEqual(records["A"].best_accuracy, 0.0)
        self.assertEqual(records["A"].passes, 0)


class ThemeV16Tests(unittest.TestCase):
    def test_three_more_themes_make_36_and_names_are_unique(self) -> None:
        self.assertEqual(len(T.THEMES), 36)
        names = [theme.name for theme in T.THEMES]
        self.assertEqual(len(names), len(set(names)))
        for name in ("Lavender", "Citrine", "Rose Gold"):
            self.assertIn(name, names)
        self.assertGreaterEqual(sum(theme.light for theme in T.THEMES), 4)


class HotkeyRetryTests(unittest.TestCase):
    """A key another program owns is retried without touching the working ones."""

    def test_only_the_failed_key_is_registered_again(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager()
        calls: list[tuple[int, int]] = []

        class OwnedElsewhere:
            @staticmethod
            def RegisterHotKey(_hwnd, hk_id, _mods, vk) -> bool:
                calls.append((hk_id, vk))
                return False

        manager._user32 = OwnedElsewhere()
        manager._failed = {"preview"}
        preview_id = next(i for i, name in manager._ids.items() if name == "preview")
        manager._retry_failed()
        self.assertEqual(calls, [(preview_id, manager._vk["preview"])])
        self.assertIn("preview", manager._failed)

    def test_a_key_that_can_be_registered_is_reported_and_forgotten(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager()
        recovered: list[str] = []
        manager.recovered.connect(recovered.append)

        class FreeNow:
            @staticmethod
            def RegisterHotKey(_hwnd, _hk_id, _mods, _vk) -> bool:
                return True

        manager._user32 = FreeNow()
        manager._failed = {"preview"}
        manager._retry_failed()
        self.assertEqual(manager._failed, set())
        self.assertEqual(recovered, ["F2"])

    def test_no_retry_is_queued_before_the_thread_starts(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager()
        manager._failed = {"preview"}
        self.assertFalse(manager.retry_failed())

    def test_a_suspended_manager_keeps_every_other_key_off(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager()
        manager._tid = 123
        manager._failed = {"preview"}
        manager._suspended = True
        manager._user32 = SimpleNamespace(PostThreadMessageW=lambda *_a: True)
        self.assertFalse(manager.retry_failed())
        manager._retry_failed()                       # also does nothing while suspended
        self.assertIn("preview", manager._failed)

    def test_one_fixed_key_does_not_stop_the_retry_for_the_other(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager()
        recovered: list[str] = []
        manager.recovered.connect(recovered.append)
        state = {"preview": True, "theme": False}

        class PartlyFree:
            @staticmethod
            def RegisterHotKey(_hwnd, _hk_id, _mods, vk) -> bool:
                return state["preview"] if vk == manager._vk["preview"] else state["theme"]

        manager._user32 = PartlyFree()
        manager._failed = {"preview", "theme"}
        manager._retry_failed()
        self.assertEqual(manager._failed, {"theme"})   # F9 is still owned elsewhere
        self.assertEqual(recovered, [])                # so do not stop the timer yet
        state["theme"] = True
        manager._retry_failed()
        self.assertEqual(manager._failed, set())
        self.assertEqual(recovered, ["F2, F9"])


class PickedGameElevationTests(unittest.TestCase):
    """The picked game is checked even when this window is in front of it."""

    def test_a_game_behind_this_window_is_found(self) -> None:
        windows = [(101, "Auto Piano Studio"), (202, "Roblox - Piano")]
        states = {101: False, 202: True}
        with mock.patch.object(FG, "foreground_title", return_value="Auto Piano Studio"), \
                mock.patch.object(FG, "foreground_is_elevated", return_value=False), \
                mock.patch.object(FG, "_visible_windows", return_value=windows), \
                mock.patch.object(FG, "_elevated_for_pid", side_effect=states.get):
            self.assertTrue(FG.elevated_for_title("Roblox"))

    def test_another_elevated_window_does_not_mark_a_normal_game(self) -> None:
        windows = [(101, "Auto Piano Studio"), (202, "Roblox - Piano"), (303, "Task Manager")]
        states = {101: False, 202: False, 303: True}
        with mock.patch.object(FG, "foreground_title", return_value="Auto Piano Studio"), \
                mock.patch.object(FG, "foreground_is_elevated", return_value=False), \
                mock.patch.object(FG, "_visible_windows", return_value=windows), \
                mock.patch.object(FG, "_elevated_for_pid", side_effect=states.get):
            self.assertFalse(FG.elevated_for_title("Roblox"))

    def test_the_foreground_game_is_used_without_enumeration(self) -> None:
        with mock.patch.object(FG, "foreground_title", return_value="Roblox - Piano"), \
                mock.patch.object(FG, "foreground_is_elevated", return_value=True), \
                mock.patch.object(FG, "_visible_windows",
                                  side_effect=AssertionError("must not enumerate")):
            self.assertTrue(FG.elevated_for_title("Roblox"))

    def test_no_match_or_an_unreadable_token_means_unknown(self) -> None:
        with mock.patch.object(FG, "foreground_title", return_value="Notepad"), \
                mock.patch.object(FG, "foreground_is_elevated", return_value=False), \
                mock.patch.object(FG, "_visible_windows", return_value=[(202, "Roblox")]), \
                mock.patch.object(FG, "_elevated_for_pid", return_value=None):
            self.assertIsNone(FG.elevated_for_title("Discord"))
            self.assertIsNone(FG.elevated_for_title("Roblox"))


class WindowV16Tests(base.WindowTestCase):
    """Song notes, the palette in the real window, F2 and the metronome bar."""

    def fake_audio(self) -> SimpleNamespace:
        class Mixer:
            def __init__(self) -> None:
                self.calls: list[tuple] = []
                self.restarts = 0

            def set_metronome(self, on, bpm, beats) -> None:
                self.calls.append((on, bpm, beats))

            def restart_metronome(self) -> None:
                self.restarts += 1

            def all_off(self) -> None:
                pass

        audio = SimpleNamespace(mixer=Mixer(), running=True, error="",
                                start=lambda: True, stop=lambda: None,
                                set_volume=lambda _v: None)
        return audio

    def test_a_note_is_saved_in_the_header_and_comes_back(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e")
        win.song_note.setText("  this game needs +1 octave  ")
        song = win._song_from_ui("General")
        self.assertEqual(song.extras[storage.NOTE_KEY], "this game needs +1 octave")
        path = storage.song_path(self.tmp, "Noted")
        storage.write_song(path, song)
        win._load_song_data(storage.read_song(path), "Noted")
        self.assertEqual(win.song_note.text(), "this game needs +1 octave")
        win._mark_saved()
        win.song_note.setText("changed")
        self.assertTrue(win._tab_is_dirty(0))
        win.song_note.setText("this game needs +1 octave")
        self.assertFalse(win._tab_is_dirty(0))

    def test_a_long_note_is_cut_at_the_header_limit(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e")
        win.song_note.setText("x" * 400)
        self.assertEqual(len(win._song_from_ui("General").extras[storage.NOTE_KEY]),
                         storage.MAX_NOTE)

    def test_ctrl_k_opens_the_palette_and_a_page_command_switches_pages(self) -> None:
        win = self.make()
        win.show_initial()
        win.open_command_palette()
        palette = win._palette
        self.assertIsNotNone(palette)
        palette.search.setText("hotkeys")
        self.assertEqual(palette.current_command().kind, "page")
        palette.choose_current()
        self.pump()
        self.assertEqual(win.stack.currentIndex(), 5)
        self.assertEqual(win.page_title.text(), "Hotkeys")

    def test_the_search_icon_and_every_palette_row_have_a_callback(self) -> None:
        win = self.make()
        win.command_btn.click()
        self.assertIsNotNone(win._palette)
        specs = win._palette_specs()
        self.assertEqual([row[0] for row in specs], [row[0] for row in win._palette_actions()])
        self.assertTrue(all(callable(row[3]) for row in specs))

    def test_each_track_keeps_its_own_note(self) -> None:
        win = self.make()
        win.song_note.setText("first track note")
        win.tabs.setCurrentIndex(1)
        self.pump()
        win.song_note.setText("second track note")
        win.tabs.setCurrentIndex(0)
        self.pump()
        self.assertEqual(win.song_note.text(), "first track note")
        win.tabs.setCurrentIndex(1)
        self.pump()
        self.assertEqual(win.song_note.text(), "second track note")

    def test_a_palette_song_loads_into_the_editor(self) -> None:
        win = self.make()
        name = self.songs[0].stem
        win.open_command_palette()
        win._palette.search.setText(name)
        [row] = [command for command in win._palette._shown if command.kind == "song"]
        win._run_palette_command(row)
        self.assertEqual(win._loaded_filename, f"{name}.txt")
        self.assertIn(name, win.song_name.text())

    def test_f2_works_locally_when_the_global_key_is_unavailable(self) -> None:
        win = self.make()
        audio = self.fake_audio()
        switch = SimpleNamespace(use_preview=False)
        win._audio, win._switch = audio, switch
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        self.assertFalse(win.preview_check.isChecked())
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2,
                          Qt.KeyboardModifier.NoModifier)
        win.keyPressEvent(event)
        self.assertTrue(win.preview_check.isChecked())
        self.assertTrue(switch.use_preview)
        self.assertEqual(win.chip_box.caption("preview"), "Preview on")
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2,
                                    Qt.KeyboardModifier.NoModifier))
        self.assertFalse(win.preview_check.isChecked())
        self.assertFalse(switch.use_preview)
        self.assertEqual(win.chip_box.caption("preview"), "Preview")

    def test_the_local_key_respects_an_autorepeat_and_the_safe_preset(self) -> None:
        win = self.make()
        audio = self.fake_audio()
        win._audio, win._switch = audio, SimpleNamespace(use_preview=False)
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2,
                           Qt.KeyboardModifier.NoModifier, "", True)
        win.keyPressEvent(repeat)
        self.assertFalse(win.preview_check.isChecked())          # holding a key does not flap
        win.set_hotkey_preset(True)
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2,
                                    Qt.KeyboardModifier.NoModifier))
        self.assertFalse(win.preview_check.isChecked())          # safe preset needs Ctrl+Alt
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2,
                                    Qt.KeyboardModifier.ControlModifier
                                    | Qt.KeyboardModifier.AltModifier))
        self.assertTrue(win.preview_check.isChecked())

    def test_a_saved_preview_switch_also_sets_the_audio_route_at_startup(self) -> None:
        settings = QSettings(self.ini, QSettings.Format.IniFormat)
        settings.setValue("appearance/animations", False)
        settings.setValue("audio/preview", True)
        switch = SimpleNamespace(use_preview=False)
        win = self.U.MainWindow(eng.Engine(eng.RecordingInput(), eng.EngineSignals()),
                                HudOverlay(), self.tmp, settings, None, switch=switch)
        self.wins.append(win)
        self.assertTrue(win.preview_check.isChecked())
        self.assertTrue(switch.use_preview)          # the first F2 press turns it off, as shown
        self.assertEqual(win.chip_box.caption("preview"), "Preview on")

    def test_the_admin_warning_checks_the_picked_game_not_only_the_front(self) -> None:
        win = self.make()
        win.focus_target.setText("Roblox")
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title", return_value=True) as checked, \
                mock.patch.object(FG, "foreground_is_elevated", return_value=False):
            self.assertFalse(win._check_admin_hint())
        checked.assert_called_once_with("Roblox")
        self.assertIn("administrator", win._diag_text)

    def test_a_normal_game_is_not_warned_about_because_another_app_is_elevated(self) -> None:
        win = self.make()
        win.focus_target.setText("Roblox")
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title", return_value=False), \
                mock.patch.object(FG, "foreground_is_elevated", return_value=True):
            self.assertTrue(win._check_admin_hint())
        self.assertNotIn("administrator", win._diag_text)

    def test_with_no_picked_game_the_foreground_is_checked(self) -> None:
        win = self.make()
        win.focus_target.clear()
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title") as picked, \
                mock.patch.object(FG, "foreground_is_elevated", return_value=True):
            self.assertFalse(win._check_admin_hint())
        picked.assert_not_called()
        self.assertIn("administrator", win._diag_text)

    def test_a_normal_game_clears_the_old_administrator_warning(self) -> None:
        win = self.make()
        win.focus_target.setText("Roblox")
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title", return_value=True):
            win._check_admin_hint()
        self.assertIn("administrator", win._diag_text)
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title", return_value=False):
            self.assertTrue(win._check_admin_hint())
        self.assertNotIn("administrator", win._diag_text)
        self.assertIn("reach", win._diag_text)

    def test_clearing_the_warning_keeps_a_newer_message(self) -> None:
        win = self.make()
        win.focus_target.setText("Roblox")
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title", return_value=True):
            win._check_admin_hint()
        win._set_diag("Playing 3:06")
        with mock.patch.object(FG, "is_process_elevated", return_value=False), \
                mock.patch.object(FG, "elevated_for_title", return_value=False):
            self.assertTrue(win._check_admin_hint())
        self.assertEqual(win._diag_text, "Playing 3:06")

    def test_retry_keys_button_tries_failed_keys_now(self) -> None:
        win = self.make()

        class FakeHotkeys:
            def __init__(self) -> None:
                self.calls = 0

            def retry_failed(self) -> bool:
                self.calls += 1
                return True

        fake = FakeHotkeys()
        win._hotkeys = fake
        self.addCleanup(setattr, win, "_hotkeys", None)
        self.assertFalse(win.retry_keys_btn.isEnabled())
        win.on_hotkey_failed("F2")
        self.addCleanup(win._hotkey_retry.stop)
        self.assertTrue(win.retry_keys_btn.isEnabled())
        self.assertIn("about a minute", win._diag_text)
        win.retry_keys_btn.click()
        self.assertEqual(fake.calls, 1)
        self.assertIn("again", win._diag_text)
        win.on_hotkey_recovered("F2")
        self.assertFalse(win.retry_keys_btn.isEnabled())

    def test_the_metronome_uses_the_saved_beats_per_bar(self) -> None:
        win = self.make()
        audio = self.fake_audio()
        win._audio = audio
        self.addCleanup(setattr, win, "_audio", None)
        win.div_combo.setCurrentText("4")
        win.bpm_spin.setValue(120)
        win.beats_spin.setValue(3)
        self.assertEqual(win._prefs.text("audio/beats_per_bar"), "3")
        win._silent(win.metro_check, lambda: win.metro_check.setChecked(True))
        win.update_metronome()
        self.assertEqual(audio.mixer.calls[-1][2], 3)
        win.metro_follow(SimpleNamespace(delay_ms=500))
        self.assertEqual(audio.mixer.calls[-1][2], 3)

    def test_beats_per_bar_is_restored_on_the_next_launch(self) -> None:
        win = self.make(audio__beats_per_bar="6")
        self.assertEqual(win.beats_spin.value(), 6)
        self.assertEqual(win._metro_beats(), 6)

    def test_a_key_pressed_in_the_game_is_not_played_again_by_the_app(self) -> None:
        win = self.make()
        page = win.practice_page
        page.sheet_edit.setPlainText("[ce] d")
        page._analyse_sheet()
        page.start()
        self.addCleanup(page.stop)
        played: list[str] = []
        page._play_key = lambda key, **_kw: played.append(key)
        page._on_key("x")                      # a wrong key in this window still sounds
        self.assertEqual(played, ["x"])
        page._on_key("z", from_game=True)      # a wrong game key is silent too
        self.assertEqual(played, ["x"])
        page._on_key("c", from_game=True)      # the game already played it
        page._on_key("c", from_game=True)      # repeated game key: still silent
        self.assertEqual(played, ["x"])
        self.assertEqual(page._session.position, 0)
        page._on_key("e", from_game=True)
        self.assertEqual(page._session.position, 1)
        listens: list[bool] = []
        page.listen = lambda: listens.append(True)
        page._listen_if_running()
        self.assertEqual(len(listens), 1)      # outside the game the aid still listens
        page._game_active = True
        page._listen_if_running()
        self.assertEqual(len(listens), 1)      # in the game only the Listen button sounds
        page._game_active = False

    def test_practice_says_click_the_piano_to_play_and_hear_it(self) -> None:
        win = self.make()
        page = win.practice_page
        self.assertIn("piano", page.play_hint.text())
        self.assertIn("hear", page.play_hint.text())
        self.assertFalse(page.play_hint.isHidden())
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        try:
            self.assertTrue(page.play_hint.isHidden())
        finally:
            page.stop()
        self.assertFalse(page.play_hint.isHidden())

    def test_a_finished_library_pass_saves_a_record(self) -> None:
        win = self.make()
        page = win.practice_page
        page._title = self.songs[0].stem
        page._session = _finished_session()
        page._finish()
        self.pump()
        records = PR.load(self.tmp)
        self.assertIn(self.songs[0].stem, records)
        self.assertEqual(records[self.songs[0].stem].passes, 1)
        self.assertFalse(page.record_clear_btn.isHidden())
        page.clear_record()
        self.assertNotIn(self.songs[0].stem, PR.load(self.tmp))

    def test_a_pass_with_a_skipped_step_does_not_change_the_best_record(self) -> None:
        win = self.make()
        page = win.practice_page
        name = self.songs[0].stem
        page._title = name
        before = PR.Record(best_accuracy=0.5, best_streak=4, passes=2, last="2026-12-01")
        PR.save(self.tmp, {name: before})
        page._records = PR.load(self.tmp)
        page._refresh_record()
        session = practice.PracticeSession("c d e")
        session.skip()                         # the hard step is not played
        session.press("d")
        session.press("e")
        self.assertTrue(session.finished)
        self.assertEqual(session.accuracy, 1.0)  # every key that was tried was right
        page._session = session
        page._finish()
        self.pump()
        after = PR.load(self.tmp)[name]
        self.assertEqual(after.best_accuracy, before.best_accuracy)
        self.assertEqual(after.best_streak, before.best_streak)
        self.assertEqual(after.passes, before.passes)
        self.assertEqual(after.last, before.last)
        self.assertIn("1 skipped", page.meta_label.text())
        self.assertIn("this pass did not set a record", page.state_label.text())
        self.assertFalse(page.record_clear_btn.isHidden())

    def test_a_skip_only_or_range_pass_writes_no_record(self) -> None:
        win = self.make()
        page = win.practice_page
        name = self.songs[0].stem
        page._title = name
        page._session = practice.PracticeSession("c d e")     # every step skipped
        page._finish()
        self.assertNotIn(name, PR.load(self.tmp))
        range_session = practice.PracticeSession("c d e", first=2, last=2)
        range_session.press("d")                             # a real press, but only one step
        page._session = range_session
        page._finish()
        self.assertNotIn(name, PR.load(self.tmp))

    def test_a_failed_record_write_keeps_the_old_record_and_says_so(self) -> None:
        win = self.make()
        page = win.practice_page
        name = self.songs[0].stem
        page._title = name
        page._records = {name: PR.Record(0.5, 1, 1, "2026-12-01")}
        page._session = _finished_session()
        with mock.patch.object(PR, "save", side_effect=OSError("disk full")):
            page._finish()
        self.assertIn("could not be saved", page.state_label.text())
        self.assertEqual(page._records[name].passes, 1)       # memory was not changed
        self.assertNotIn(name, PR.load(self.tmp))              # and no fake file appeared

    def test_a_failed_clear_keeps_the_record(self) -> None:
        win = self.make()
        page = win.practice_page
        name = self.songs[0].stem
        page._title = name
        page._records = {name: PR.Record(0.5, 1, 1, "2026-12-01")}
        with mock.patch.object(PR, "save", side_effect=OSError("disk full")):
            page.clear_record()
        self.assertIn(name, page._records)
        self.assertIn("could not be saved", page.state_label.text())

    def test_a_rename_carries_the_record_and_a_delete_removes_it(self) -> None:
        win = self.make()
        page = win.practice_page
        old = self.songs[0].stem
        PR.save(self.tmp, {old: PR.Record(0.9, 3, 1, "2026-12-12")})
        page._records = PR.load(self.tmp)
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Renamed Song", True)):
            win._rename_song(old)
        self.assertIn("Renamed Song", PR.load(self.tmp))
        self.assertNotIn(old, PR.load(self.tmp))
        with mock.patch.object(self.U.QMessageBox, "question",
                               return_value=self.U.QMessageBox.StandardButton.Yes):
            win._delete_songs(["Renamed Song"])
        self.assertNotIn("Renamed Song", PR.load(self.tmp))


def _finished_session():
    """A real lesson with every step played, so ``_save_record`` has a score."""
    session = practice.PracticeSession("c d e")
    for key in ("c", "d", "e"):
        session.press(key)
    return session
