"""Tests for Phase 3: hotkey names, preview / metronome, count-in, the focus guard,
tempo marks and bookmarks, song analysis, humanize profiles, MIDI import and the tray.

Like ``test_design`` these run with the ``offscreen`` Qt platform, so no window is
shown and no key is ever sent (the window is built with ``RecordingInput``).
"""

from __future__ import annotations

import math
import shutil
import tempfile
import time
import unittest
from array import array
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

import audio
import engine as eng
import hotkey_ui as H
import marks as MK
import midi_ui as MIDIUI
import profiles as PR
import storage
import test_design as base
import tray as TRAY
from hud import HudOverlay
from prefs import Prefs


# --------------------------------------------------------------------------
# Hotkey names
# --------------------------------------------------------------------------


class HotkeyNameTests(unittest.TestCase):
    def test_every_f_key_names_and_parses_back(self) -> None:
        for number in range(1, 25):
            vk = H.VK_F1 + number - 1
            self.assertEqual(H.key_name(vk), f"F{number}")
            self.assertEqual(H.parse_key(H.key_name(vk)), vk)
            self.assertEqual(H.parse_key(f" f{number} "), vk)

    def test_parse_key_rejects_everything_else(self) -> None:
        for text in ("", None, "F0", "F25", "Q4", "4", "FF4", "F4x"):
            self.assertIsNone(H.parse_key(text))

    def test_cleaned_keeps_valid_names_and_drops_the_rest(self) -> None:
        cleaned = H.cleaned({"play": "f9", "stop": "Q4", "pause": "", "theme": None})
        self.assertEqual(cleaned, {"play": "F9"})

    def test_plain_f11_is_kept_for_the_window_not_a_global_action(self) -> None:
        cleaned = H.cleaned({"play": "F11", "stop": "Ctrl+Alt+F11"})
        self.assertEqual(cleaned, {"stop": "Ctrl+Alt+F11"})

    def test_the_defaults_are_nine_distinct_f_keys(self) -> None:
        self.assertEqual(len(H.DEFAULTS), 9)
        self.assertEqual({H.parse_key(text) for text in H.DEFAULTS.values()},
                         {H.VK_F1 + n for n in range(1, 10)})        # F2..F10
        self.assertEqual(H.DEFAULTS["play"], "F4")                   # V1's keys did not move
        self.assertEqual(H.DEFAULTS["stop"], "F5")
        self.assertEqual(H.DEFAULTS["pause"], "F3")
        self.assertEqual(H.DEFAULTS["preview"], "F2")                # V1.4: the preview sound
        self.assertEqual(H.DEFAULTS["suspend"], "F8")
        self.assertEqual(H.DEFAULTS["theme"], "F9")
        self.assertEqual(H.DEFAULTS["panic"], "F6")                  # V2 additions
        self.assertEqual(H.DEFAULTS["hud_edit"], "F10")

    def test_a_letter_is_rejected_and_the_dialog_says_why(self) -> None:
        dialog = H.KeyCaptureDialog("play")
        dialog.show()
        QTest.keyClick(dialog, Qt.Key.Key_U)                   # a piano note, not a hotkey
        self.assertIsNone(dialog.vk)
        self.assertIn("F1", dialog.hint.text())
        self.assertIn("piano", dialog.hint.text())
        QTest.keyClick(dialog, Qt.Key.Key_F11)                  # the next F-key still works
        self.assertEqual(dialog.vk, H.VK_F1 + 10)
        dialog.close()

    def test_the_manager_queues_runtime_bindings_and_keeps_them(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager({"play": H.parse_key("F12")})
        self.assertEqual((manager._vk["play"], manager._vk["stop"]), (0x7B, 0x74))
        self.assertEqual(len(manager._ids), len(H.DEFAULTS))
        manager.set_bindings({"play": H.parse_key("F13"), "stop": 0})  # 0 is ignored
        self.assertEqual(manager._pending, {"play": (0, 0x7C)})        # (modifiers, virtual key)
        manager.set_bindings({"hud": (H.SAFE_MODS, H.parse_key("F7"))})  # Ctrl+Alt+F7
        self.assertEqual(manager._pending, {"hud": (H.SAFE_MODS, 0x76)})
        self.assertIsNone(manager._thread)                             # nothing was registered

    def test_the_manager_never_takes_plain_f11(self) -> None:
        import main as MAIN
        manager = MAIN.HotkeyManager({"play": H.parse_key("F11")})
        self.assertEqual(manager._vk["play"], H.parse_key("F4"))      # the default stays
        manager.set_bindings({"play": H.parse_key("F11")})
        self.assertEqual(manager._pending, {})
        manager.set_bindings({"play": (H.SAFE_MODS, H.parse_key("F11"))})
        self.assertEqual(manager._pending, {"play": (H.SAFE_MODS, 0x7A)})


# --------------------------------------------------------------------------
# Preferences helpers
# --------------------------------------------------------------------------


class PrefsPhase3Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.prefs = Prefs(QSettings(str(self.tmp / "p.ini"), QSettings.Format.IniFormat))

    def test_flags_texts_and_key_bindings_round_trip(self) -> None:
        self.assertFalse(self.prefs.flag("demo/on"))
        self.assertTrue(self.prefs.flag("demo/on", True))
        self.prefs.set_flag("demo/on", True)
        self.assertTrue(self.prefs.flag("demo/on"))
        self.assertEqual(self.prefs.text("demo/name", "none"), "none")
        self.prefs.set_text("demo/name", "hello")
        self.assertEqual(self.prefs.text("demo/name", "none"), "hello")
        self.assertEqual(self.prefs.key_binding("play", "F4"), "F4")
        self.prefs.set_key_binding("play", "F9")
        self.assertEqual(self.prefs.key_binding("play", "F4"), "F9")


# --------------------------------------------------------------------------
# Tempo marks and bookmarks
# --------------------------------------------------------------------------


class MarksExtrasTests(unittest.TestCase):
    def test_extras_round_trip_keeps_other_headers(self) -> None:
        marks = [MK.tempo(0, 120), MK.bookmark(10, "Verse"), MK.tempo(20, 90.5, "chorus")]
        extras = MK.to_extras({"category": "Pop", "bpm": "120.5"}, marks)
        self.assertEqual((extras["category"], extras["bpm"]), ("Pop", "120.5"))
        back = MK.from_extras(extras)
        self.assertEqual([(m.kind, m.offset) for m in back],
                         [(m.kind, m.offset) for m in MK.normalize(marks)])

    def test_marks_clamp_to_the_end_of_the_sheet(self) -> None:
        marks = MK.normalize([MK.tempo(0, 120), MK.bookmark(99, "End")], 5)
        self.assertEqual([m.offset for m in marks], [0, 5])

    def test_tempo_changes_for_playback(self) -> None:
        marks = [MK.tempo(0, 120), MK.tempo(8, 60)]
        self.assertEqual(MK.tempo_changes_for(marks, 8), ((0, 250), (8, 500)))
        self.assertEqual(MK.tempo_changes_for(marks, 8, start=8), ((0, 500),))
        self.assertEqual(MK.encode([]), "")

    def test_step_index_follows_the_space_reading(self) -> None:
        text = "c d e f"
        self.assertEqual(MK.step_index_at(text, 4), 4)                  # rest spaces: 5th step
        self.assertEqual(MK.step_index_at(text, 4, space_is_separator=True), 2)  # 3rd step

    def test_build_plan_applies_tempo_changes_to_each_step(self) -> None:
        st = eng.PlaySettings(delay_ms=500, tempo_changes=((0, 250), (6, 500)),
                              humanize_on=False, strum_on=False, fatigue_on=False,
                              space_is_separator=True)
        plan = eng.build_plan(eng.parse_sheet("c d e f g a", False, True), st)
        self.assertEqual(plan.step_delay_ms, (250, 250, 250, 500, 500, 500))
        self.assertAlmostEqual(plan.delay_at(0, st), 0.25)
        self.assertAlmostEqual(plan.delay_at(4, st), 0.5)


# --------------------------------------------------------------------------
# The main window: extras, tempo marks, count-in, preview and the guard
# --------------------------------------------------------------------------


class WindowPhase3Tests(base.WindowTestCase):
    def _wait(self, cond, timeout: float = 5.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.pump()
            if cond():
                return
            time.sleep(0.01)
        self.fail("the engine did not reach the expected state in time")

    def test_mirror_case_keeps_a_note_the_piano_has(self) -> None:
        win = self.make()
        win.editor.setPlainText("u u")                           # E4: no black key above it
        win.delay_spin.setValue(35)
        win.human_spin.setValue(0)
        win.strum_spin.setValue(0)
        win.invert_check.setChecked(True)
        win.play()
        self._wait(lambda: self.engine.state != eng.STOPPED)
        self._wait(lambda: self.engine.state == eng.STOPPED)
        self.pump(3)
        downs = [ch for _t, kind, ch in self.backend.log if kind == "down"]
        self.assertEqual(downs, ["u", "u"])                     # not the dead uppercase U

    def test_tempo_marks_become_play_settings(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a")
        win.div_combo.setCurrentText("8")
        win._marks = [MK.tempo(0, 120), MK.tempo(4, 60)]
        self.assertEqual(win._settings_from_ui().tempo_changes, ((0, 250), (4, 500)))
        win.div_combo.setCurrentText("16")
        self.assertEqual(win._settings_from_ui().tempo_changes, ((0, 125), (4, 250)))

    def test_tempo_change_at_cursor_can_be_added_edited_jumped_to_and_removed(self) -> None:
        win = self.make()
        win.show_initial()
        self.pump(3)
        win.editor.setPlainText("c d e f g a b c")
        win.bpm_spin.setValue(120)
        win.editor.set_cursor(0)
        win._sync_tempo_here()
        win.tempo_here.setValue(90)
        win.add_tempo_mark()
        self.assertEqual([(m.kind, m.offset, m.bpm) for m in win._marks], [("tempo", 0, 90)])
        self.assertEqual(win.bpm_spin.value(), 120)              # the base tempo did not move
        self.assertEqual(win.tempo_marks_list.count(), 1)
        self.assertIn("90 BPM", win.tempo_marks_list.item(0).text())
        self.assertTrue(win.tempo_empty.isHidden())
        self.assertFalse(win.tempo_marks_list.isHidden())
        self.assertFalse(win.tempo_edit_box.isHidden())

        win.editor.set_cursor(4)
        win._sync_tempo_here()
        self.assertEqual(win.tempo_here.value(), 90)             # the spot after the mark follows it

        win.tempo_marks_list.setCurrentRow(0)
        win.tempo_mark_bpm.setValue(60)
        self.assertEqual([m.bpm for m in win._marks], [60])
        self.assertIn("60 BPM", win.tempo_marks_list.item(0).text())

        win.go_to_tempo_mark()
        self.assertEqual(win.editor.textCursor().position(), 0)
        win.remove_tempo_mark()
        self.assertEqual(win._marks, [])
        self.assertTrue(win.tempo_marks_list.isHidden())
        self.assertFalse(win.tempo_empty.isHidden())
        self.assertTrue(win.tempo_edit_box.isHidden())

    def test_tap_tempo_sets_the_target_bpm_after_the_second_tap(self) -> None:
        from unittest import mock
        win = self.make()
        self.assertEqual(win._mode, "ms")
        with mock.patch("ui.time.monotonic", side_effect=[10.0, 10.5]):
            win.tap_target_bpm()
            self.assertEqual(win._mode, "ms")              # one tap does not change the tempo
            self.assertIn("Tap again", win.diag.text())
            win.tap_target_bpm()
        self.assertAlmostEqual(win.bpm_spin.value(), 120.0)
        self.assertEqual(win._mode, "bpm")

    def test_tap_tempo_is_counted_as_unsaved_work(self) -> None:
        from unittest import mock
        win = self.make()
        win._load_name("Demo Ode")
        self.assertFalse(win._is_dirty())
        with mock.patch("ui.time.monotonic", side_effect=[1.0, 1.5]):
            win.tap_target_bpm()
            win.tap_target_bpm()
        self.assertTrue(win._is_dirty())                    # a tapped BPM can no longer be lost silently

    def test_swing_is_saved_restored_and_only_used_in_ms_mode(self) -> None:
        win = self.make()
        win.swing_spin.setValue(25)
        self.assertAlmostEqual(win._settings_from_ui().swing, 0.25)
        self.assertEqual(win.song_extras()["swing"], "25")
        win._set_mode("bpm")
        self.assertAlmostEqual(win._settings_from_ui().swing, 0.0)
        self.assertFalse(win.swing_spin.isEnabled())
        win._set_mode("ms")
        win.apply_song_extras(storage.SongData(sheet=win.editor.toPlainText(),
                                               extras={"swing": "40"}))
        self.assertEqual(win.swing_spin.value(), 40)
        self.assertAlmostEqual(win._settings_from_ui().swing, 0.4)
        win.apply_song_extras(storage.SongData(sheet=win.editor.toPlainText(), extras={}))
        self.assertEqual(win.swing_spin.value(), 0)         # a legacy song is straight

    def test_a_queued_song_uses_its_own_swing(self) -> None:
        win = self.make()
        base = win._settings_from_ui()
        swung = storage.SongData(sheet="c d e", delay_ms=120, extras={"swing": "25"})
        straight = storage.SongData(sheet="c d e", delay_ms=120, extras={})
        self.assertAlmostEqual(win._song_play_settings(swung, base).swing, 0.25)
        self.assertEqual(win._song_play_settings(straight, base).swing, 0.0)

    def test_a_queued_song_uses_its_own_division_for_tempo_marks(self) -> None:
        win = self.make()
        win.div_combo.setCurrentText("4")
        song = storage.SongData(sheet="c d e", delay_ms=500, bpm=120, beat_div=8, mode="bpm",
                                extras={"marks": "t@0=120"})
        st = win._song_play_settings(song, win._settings_from_ui())
        self.assertEqual(st.tempo_changes, ((0, 250),))   # 120 BPM on an eighth-note grid

    def test_each_track_keeps_its_own_bpm_delay_mode_and_division(self) -> None:
        win = self.make()
        win._load_name("Demo Chord Study")
        first = (win.bpm_spin.value(), win.delay_spin.value(), win._mode,
                 int(win.div_combo.currentText()))
        win.tabs.setCurrentIndex(1)
        win._load_song_data(storage.SongData(sheet="c d e", delay_ms=250, bpm=120, beat_div=4,
                                             mode="bpm", category="Test"), "Other")
        second = (win.bpm_spin.value(), win.delay_spin.value(), win._mode,
                  int(win.div_combo.currentText()))
        self.assertNotEqual(first, second)
        win.tabs.setCurrentIndex(0)
        self.assertEqual((win.bpm_spin.value(), win.delay_spin.value(), win._mode,
                          int(win.div_combo.currentText())), first)
        saved = win._song_from_ui("Test")
        self.assertEqual((saved.bpm, saved.beat_div, saved.mode), (90.0, 8, "bpm"))
        self.assertEqual(saved.resolved_delay(), 333)     # not the other track's 4-division 667 ms
        self.assertFalse(win._is_dirty())

    def test_switching_tracks_clears_a_tap_attempt(self) -> None:
        from unittest import mock
        win = self.make()
        with mock.patch("ui.time.monotonic", side_effect=[1.0, 1.5]):
            win.tap_target_bpm()
            win.tap_target_bpm()
        self.assertEqual(len(win._taps), 2)
        win.tabs.setCurrentIndex(1)
        self.assertEqual(win._taps, [])
        with mock.patch("ui.time.monotonic", return_value=2.0):
            win.tap_target_bpm()
        self.assertIn("Tap again", win.diag.text())

    def test_swing_follows_its_track_and_counts_as_unsaved(self) -> None:
        win = self.make()
        win._load_name("Demo Ode")
        self.assertFalse(win._is_dirty())
        win.swing_spin.setValue(25)
        self.assertTrue(win._is_dirty())                 # a new swing can no longer be lost silently
        win._mark_saved()
        self.assertFalse(win._is_dirty())
        win.tabs.setCurrentIndex(1)
        self.assertEqual(win.swing_spin.value(), 0)       # Track 2 starts straight
        win.swing_spin.setValue(10)
        win.tabs.setCurrentIndex(0)
        self.assertEqual(win.swing_spin.value(), 25)      # Track 1 kept its own value

    def test_mark_edits_make_the_song_dirty(self) -> None:
        win = self.make()
        win._load_name("Demo Ode")
        self.assertFalse(win._is_dirty())
        win.editor.set_cursor(0)
        win.tempo_here.setValue(90)
        win.add_tempo_mark()
        self.assertTrue(win._is_dirty())                    # a mark can no longer be lost silently
        win._mark_saved()                                   # pretend the song was just saved
        self.assertFalse(win._is_dirty())
        win.remove_tempo_mark()
        self.assertTrue(win._is_dirty())

    def test_tempo_list_steps_follow_the_space_reading(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f")
        win.space_check.setChecked(True)                    # a site copy: spaces only separate notes
        win.editor.set_cursor(4)
        win.tempo_here.setValue(90)
        win.add_tempo_mark()
        self.assertIn("step 3", win.tempo_marks_list.item(0).text())
        win.space_check.setChecked(False)                   # the same note is step 5 with rest spaces
        self.assertIn("step 5", win.tempo_marks_list.item(0).text())

    def test_typing_before_a_tempo_change_moves_it_with_its_note(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f")
        win._marks = [MK.tempo(4, 90)]                     # the mark sits on 'e'
        win._refresh_marks()
        cur = win.editor.textCursor()
        cur.setPosition(0)
        win.editor.setTextCursor(cur)
        win.editor.insertPlainText("x")
        self.assertEqual([m.offset for m in win._marks], [5])
        self.assertEqual(win.editor.toPlainText()[5], "e")
        cur = win.editor.textCursor()
        cur.setPosition(4)                                 # typing exactly at the mark moves its note too
        win.editor.setTextCursor(cur)
        win.editor.insertPlainText("y")
        self.assertEqual([m.offset for m in win._marks], [6])
        self.assertEqual(win.editor.toPlainText()[6], "e")

    def test_a_tempo_change_past_the_last_note_is_refused(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e")
        win.editor.set_cursor(5)                           # after the last note
        win.tempo_here.setValue(90)
        win.add_tempo_mark()
        self.assertEqual(win._marks, [])
        self.assertIn("note", win.diag.text())

    def test_undoing_a_format_restores_the_marks(self) -> None:
        from unittest import mock
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win._marks = [MK.tempo(12, 240)]
        win._refresh_marks()
        with mock.patch("ui.QInputDialog.getInt", return_value=(4, True)):
            win._format_steps()
        self.assertEqual(win.editor.toPlainText()[win._marks[0].offset], "b")
        win.editor.undo()
        self.assertEqual([m.offset for m in win._marks], [12])
        self.assertEqual(win.editor.toPlainText()[12], "b")

    def test_each_track_keeps_its_own_tempo_changes(self) -> None:
        win = self.make()
        win.tabs.setCurrentIndex(0)
        win.editor.setPlainText("c d e f")
        win.editor.set_cursor(0)
        win.tempo_here.setValue(90)
        win.add_tempo_mark()
        win.tabs.setCurrentIndex(1)
        self.assertEqual(win._marks, [])
        self.assertEqual(win.tempo_marks_list.count(), 0)
        win.editor.setPlainText("g a b c")
        win.editor.set_cursor(0)
        win.tempo_here.setValue(120)
        win.add_tempo_mark()
        self.assertEqual(len(win._marks), 1)
        win.tabs.setCurrentIndex(0)
        self.assertEqual([(m.offset, m.bpm) for m in win._marks], [(0, 90)])
        self.assertEqual(win.tempo_marks_list.count(), 1)

    def test_a_bookmark_change_does_not_restart_a_run(self) -> None:
        from unittest import mock
        win = self.make()
        win.editor.setPlainText("c d e f")
        win._marks = [MK.bookmark(0, "Start")]
        win._refresh_marks()
        win.marks_list.setCurrentRow(0)
        with mock.patch.object(win, "restart_from_marks") as restart:
            win.remove_bookmark()
        restart.assert_not_called()
        self.assertEqual(win._marks, [])

    def test_bpm_at_cursor_follows_the_active_track(self) -> None:
        win = self.make()
        win.tabs.setCurrentIndex(1)
        win.editor.setPlainText("c d e f g a")
        win._marks = [MK.tempo(0, 60), MK.tempo(8, 120)]
        win._refresh_marks()
        win.editor.set_cursor(8)
        self.assertEqual(win.tempo_here.value(), 120)
        win.editor.set_cursor(0)
        self.assertEqual(win.tempo_here.value(), 60)

    def test_saving_on_a_scratch_track_never_overwrites_another_track_file(self) -> None:
        from unittest import mock
        win = self.make()
        win._load_name("Demo Arpeggio")
        path = win._folder / "Demo Arpeggio.txt"
        original = storage.read_song(path).sheet
        win.tabs.setCurrentIndex(1)
        win.editor.setPlainText("x y z")
        with mock.patch.object(self.U.QMessageBox, "warning") as warning:
            win._update_current()
        warning.assert_called_once()
        self.assertEqual(storage.read_song(path).sheet, original)

    def test_closing_asks_about_marks_in_another_track(self) -> None:
        from unittest import mock
        win = self.make()
        win._interactive = True
        self.addCleanup(setattr, win, "_interactive", False)
        win._load_name("Demo Arpeggio")
        win.tabs.setCurrentIndex(1)
        win.editor.setPlainText("g a b")
        win.editor.set_cursor(0)
        win.tempo_here.setValue(90)
        win.add_tempo_mark()
        win.tabs.setCurrentIndex(0)
        self.assertTrue(win._is_dirty())                   # Track 2's mark is still unsaved
        with mock.patch.object(self.U.QMessageBox, "exec",
                               return_value=self.U.QMessageBox.StandardButton.Cancel) as box:
            self.assertFalse(win._confirm_discard("close"))
        box.assert_called_once()
        self.assertTrue(win._tab_is_dirty(1))               # cancel kept Track 2's tempo mark

    def test_changing_the_space_reading_makes_the_song_dirty(self) -> None:
        win = self.make()
        win._load_name("Demo Ode")
        self.assertFalse(win._is_dirty())
        win.space_check.toggle()
        self.assertTrue(win._is_dirty())

    def test_slice_settings_keep_only_the_marks_inside(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c")
        win.div_combo.setCurrentText("8")
        win._marks = [MK.tempo(0, 120), MK.tempo(4, 60), MK.tempo(12, 240)]
        self.assertEqual(win.slice_settings(4, 8).tempo_changes, ((0, 500),))
        self.assertEqual(win.slice_settings(0, 100).tempo_changes, ((0, 250), (4, 500), (12, 125)))
        self.assertEqual(win.slice_settings().tempo_changes, ((0, 250), (4, 500), (12, 125)))

    def test_marks_and_the_profile_round_trip_through_a_song(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f")
        win._marks = [MK.tempo(0, 150), MK.bookmark(2, "Bridge")]
        win.human_spin.setValue(23)
        win.strum_spin.setValue(17)
        win.chord_check.setChecked(False)
        song = win._song_from_ui("General")
        extras = song.extras
        self.assertEqual(extras["marks"], MK.encode(win._marks))     # readable header lines
        self.assertNotIn("profile", extras)                          # 23/17 is no preset
        self.assertEqual(extras["strum_on"], "0")
        self.assertEqual(PR.from_extras(extras)[0], "")
        win.editor.setPlainText("c d e f")         # the marks clamp to the new text
        win._marks = []
        win.chord_check.setChecked(True)
        win.apply_song_extras(song)
        self.assertEqual([(m.kind, m.offset) for m in win._marks],
                         [("tempo", 0), ("bookmark", 2)])
        self.assertFalse(win.chord_check.isChecked())
        self.assertEqual(win.marks_list.count(), 1)         # Studio lists bookmarks; tempo is on Play
        self.assertEqual(win.profile_combo.currentText(), PR.CUSTOM)
        self.assertIn("Bridge", win.marks_list.item(0).text())

    def test_builtin_profiles_leave_the_switches_alone(self) -> None:
        win = self.make()
        win.chord_check.setChecked(False)
        win.profile_combo.setCurrentIndex(2)                        # Concert Pianist
        self.assertEqual((win.human_spin.value(), win.strum_spin.value()), (32, 22))
        self.assertFalse(win.chord_check.isChecked())               # it had no toggles to apply

    def test_count_in_runs_three_two_one_then_plays(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")   # long enough to still be playing
        self.assertFalse(win.start_count_in())                      # the switch is off by default
        win.count_check.setChecked(True)
        self.assertFalse(win.start_count_in())                      # the HUD is hidden
        win.hud.show()
        self.assertTrue(win.start_count_in())
        self.assertEqual((win._count_left, win._counting, win.hud._count_in), (3, True, 3))
        win._count_tick()
        self.assertEqual((win._count_left, win.hud._count_in), (2, 2))
        win._count_tick()
        self.assertEqual((win._count_left, win.hud._count_in), (1, 1))
        win._count_tick()
        self.assertEqual((win._counting, win.hud._count_in), (False, 0))
        self._wait(lambda: self.engine.state != eng.STOPPED)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_default_saves_do_not_write_a_profile_line(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d")
        self.assertNotIn("profile", win._song_from_ui("General").extras)

    def test_stop_cancels_the_count_in(self) -> None:
        win = self.make()
        win.editor.setPlainText("c")
        win.count_check.setChecked(True)
        win.hud.show()
        self.assertTrue(win.start_count_in())
        self.assertTrue(win._count_timer.isActive())
        win.stop()
        self.assertFalse(win._counting or win._counted)
        self.assertFalse(win._count_timer.isActive())
        self.assertEqual(win.hud._count_in, 0)
        self.assertEqual(self.engine.state, eng.STOPPED)             # nothing ever started

    def test_queue_and_selection_also_run_the_count_in(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d")
        win.count_check.setChecked(True)
        win.hud.show()
        win.queue_panel.add([self.songs[0].stem])
        win.play_queue()
        self.assertTrue(win._counting)                              # it waits for the 3-2-1
        self.assertEqual(self.engine.state, eng.STOPPED)
        win.cancel_count_in()
        win._play_from("cursor")
        self.assertTrue(win._counting)
        self.assertEqual(self.engine.state, eng.STOPPED)
        win.cancel_count_in()

    def test_a_hand_edited_volume_does_not_stop_startup(self) -> None:
        win = self.make(audio__volume="loud")
        self.assertEqual(win.volume_slider.value(), 70)

    def test_the_metronome_follows_tempo_changes(self) -> None:
        from types import SimpleNamespace
        win = self.make()
        win.div_combo.setCurrentText("8")
        fake = _FakeAudio()
        win._audio = fake
        win._silent(win.metro_check, lambda: win.metro_check.setChecked(True))
        bpm = eng.ms_to_bpm(250, 8)
        win.metro_follow(SimpleNamespace(delay_ms=250))
        self.assertEqual(fake.mixer.calls, [(True, round(bpm, 2), 4)])
        win.metro_follow(SimpleNamespace(delay_ms=250))             # same tempo: no new call
        self.assertEqual(len(fake.mixer.calls), 1)
        win.metro_follow(SimpleNamespace(delay_ms=500))
        self.assertEqual(len(fake.mixer.calls), 2)
        self.assertEqual(fake.mixer.calls[-1][1], round(eng.ms_to_bpm(500, 8), 2))

    def test_a_tempo_mark_added_during_a_run_is_heard_at_once(self) -> None:
        win = self.make()
        sheet = "c d e f g a b c d e f g a b c d e f g a b c d e f g a b"
        win.editor.setPlainText(sheet)
        win._recalc_stats()
        win.bpm_spin.setValue(240)
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        win.editor.set_cursor(0)
        win.add_tempo_mark()
        self._wait(lambda: win._plan is not None and bool(win._plan.step_delay_ms)
                   and abs(eng.ms_to_bpm(win._plan.step_delay_ms[0], 4) - 240) < 1, 8.0)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_formatting_keeps_marks_on_the_same_notes(self) -> None:
        from unittest import mock
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win._marks = MK.normalize([MK.tempo(12, 240)], len(win.editor.toPlainText()))
        with mock.patch("ui.QInputDialog.getInt", return_value=(4, True)):
            win._format_steps()
        [mark] = win._marks
        self.assertEqual(win.editor.toPlainText()[mark.offset], "b")   # still the second 'b'
        win._marks = []

    def test_metronome_starts_at_the_songs_first_tempo(self) -> None:
        win = self.make()
        win._audio = _FakeAudio()
        win._switch = None
        win.metro_check.setChecked(True)
        win._marks = [MK.tempo(0, 120)]
        win.editor.setPlainText("c d e f")
        win._recalc_stats()
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        self.assertGreaterEqual(win._audio.mixer.restarts, 1)
        self.assertAlmostEqual(win._metro_bpm, 120.0, delta=0.5)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)
        win._audio = None
        win._marks = []

    def test_starts_are_ignored_while_the_count_in_runs(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.count_check.setChecked(True)
        win.hud.show()
        self.assertTrue(win.start_count_in(win._play_now))
        win.play()                                                 # F4 again: ignored
        win.play_queue()
        win._play_from("cursor")
        self.assertTrue(win._counting)
        self.assertEqual(self.engine.state, eng.STOPPED)            # nothing started yet
        win.cancel_count_in()

    def test_a_placeholder_sheet_never_starts_a_count_in(self) -> None:
        win = self.make()
        win.count_check.setChecked(True)
        win.hud.show()
        win.tabs.setCurrentIndex(1)                                # the untouched placeholder tab
        win.play()
        self.assertFalse(win._counting)
        self.assertIn("Empty", win._diag_text)

    def test_clearing_the_sheet_clears_the_analysis(self) -> None:
        win = self.make()
        win.editor.setPlainText("[ceg] d e")
        win._recalc_stats()
        self.assertIn("(", win.stat_difficulty.text())
        win.editor.setPlainText("")
        win._recalc_stats()
        self.assertIn("0/100", win.stat_difficulty.text())
        self.assertIn("0.0", win.stat_peak.text())

    def test_loading_a_song_refreshes_the_analysis(self) -> None:
        import song_stats as SS
        win = self.make()
        win.editor.setPlainText("c d e f")
        win._recalc_stats()
        song = storage.SongData(sheet="c d e f", delay_ms=300, extras={"marks": "t@0=60"})
        win.apply_song_extras(song)
        expected = win._fmt_duration(SS.analyze(song.sheet, win._settings_from_ui()).duration_s)
        self.assertEqual(win.stat_duration.value_text(), expected)

    def test_preview_switch_during_a_run_stops_it_once_and_then_applies(self) -> None:
        from types import SimpleNamespace
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        fake = _FakeAudio()
        switch = SimpleNamespace(use_preview=False)
        win._audio, win._switch = fake, switch
        try:
            win.preview_check.setChecked(True)               # one click, no snap-back
            self.assertTrue(win.preview_check.isChecked())
            self.assertIn("Stopping the run", win._diag_text)
            self._wait(lambda: self.engine.state == eng.STOPPED)
            self._wait(lambda: switch.use_preview)            # applied after the release
            self.assertTrue(switch.use_preview)
        finally:
            win.stop()
            self._wait(lambda: self.engine.state == eng.STOPPED)
            win._audio = None
            win._switch = None
            win._pending_preview = None

    def test_the_preview_hotkey_uses_the_same_switch(self) -> None:
        from types import SimpleNamespace
        win = self.make()
        fake = _FakeAudio()
        switch = SimpleNamespace(use_preview=False)
        win._audio, win._switch = fake, switch
        try:
            win.on_hotkey("preview")
            self.assertTrue(win.preview_check.isChecked())
            self.assertTrue(switch.use_preview)
            win.on_hotkey("preview")
            self.assertFalse(win.preview_check.isChecked())
            self.assertFalse(switch.use_preview)
        finally:
            win._audio = None
            win._switch = None

    def test_a_header_preview_cap_clicks_like_the_preview_key(self) -> None:
        from types import SimpleNamespace
        win = self.make()
        win.show_initial()
        self.pump(3)
        fake = _FakeAudio()
        switch = SimpleNamespace(use_preview=False)
        win._audio, win._switch = fake, switch
        try:
            QTest.mouseClick(win.chip_box._items["preview"], Qt.MouseButton.LeftButton)
            self.pump()
            self.assertTrue(win.preview_check.isChecked())
            self.assertTrue(switch.use_preview)
            QTest.mouseClick(win.chip_box._items["preview"], Qt.MouseButton.LeftButton)
            self.pump()
            self.assertFalse(win.preview_check.isChecked())
            self.assertFalse(switch.use_preview)
        finally:
            win._audio = None
            win._switch = None

    def test_the_audio_watchdog_reopens_a_stopped_sink(self) -> None:
        from types import SimpleNamespace

        class StoppedAudio(_FakeAudio):
            def __init__(self) -> None:
                super().__init__()
                self.running = False
                self.starts = 0

            def start(self) -> bool:
                self.starts += 1
                self.running = True
                return True

        win = self.make()
        fake = StoppedAudio()
        win._audio, win._switch = fake, SimpleNamespace(use_preview=True)
        try:
            win._audio_watch_tick()
            self.assertEqual((fake.starts, fake.running), (1, True))
            self.assertIn("restarted", win._diag_text)
        finally:
            win._audio = None
            win._switch = None

    def test_preview_stays_on_and_retries_when_the_sink_cannot_start(self) -> None:
        from types import SimpleNamespace

        class DeadAudio(_FakeAudio):
            def __init__(self) -> None:
                super().__init__()
                self.running = False
                self.error = "No audio output device was found."
                self.starts = 0

            def start(self) -> bool:
                self.starts += 1
                return False

        win = self.make()
        fake = DeadAudio()
        win._audio, win._switch = fake, SimpleNamespace(use_preview=False)
        try:
            win.preview_check.setChecked(True)
            self.assertTrue(win.preview_check.isChecked())       # the choice is kept
            self.assertTrue(win._switch.use_preview)              # no key goes to the game
            self.assertIn("retries", win._diag_text)
            win._audio_watch_tick()
            self.assertGreaterEqual(win._audio_watch.interval(), 6000)   # backoff, no 3 s spam
        finally:
            win._audio = None
            win._switch = None
            win._pending_preview = None
            win._audio_watch.setInterval(3000)

    def test_a_preview_run_with_no_speakers_is_canceled_not_faked(self) -> None:
        from types import SimpleNamespace

        class DeadAudio(_FakeAudio):
            def __init__(self) -> None:
                super().__init__()
                self.running = False
                self.error = "No audio output device was found."

            def start(self) -> bool:
                return False

        win = self.make()
        win._audio, win._switch = DeadAudio(), SimpleNamespace(use_preview=True)
        win.editor.setPlainText("c d e f")
        try:
            win._play_now()
            self.assertEqual(self.engine.state, eng.STOPPED)
            self.assertIn("no keys were sent", win._diag_text)
        finally:
            win._audio = None
            win._switch = None

    def test_the_metronome_refuses_to_start_while_a_run_is_playing(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        win._audio = _FakeAudio()
        win.metro_check.setChecked(True)
        self.assertFalse(win.metro_check.isChecked())
        self.assertIn("Stop the run first", win._diag_text)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)
        win._audio = None

    def test_a_cold_preview_run_waits_for_its_notes_without_blocking(self) -> None:
        from types import SimpleNamespace
        import piano_sound as PS
        PS.set_active(PS.STUDIO)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        mixer = audio.Mixer(rate=8000)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="",
                                     set_volume=lambda _v: None,
                                     warm_keys=mixer.warm_keys)
        win._switch = SimpleNamespace(use_preview=True)
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        win.editor.setPlainText("c d e f")
        win._play_now()
        self.assertEqual(self.engine.state, eng.STOPPED)       # the window was not blocked
        self.assertIsNotNone(win._pending_start)
        self.assertIn("Preparing", win._diag_text)
        self.assertIn("Preparing", win.preview_sound_status.text())
        self.assertTrue(win._pending_start_timer.isActive())
        self._wait(lambda: self.engine.state != eng.STOPPED, 5.0)
        self.assertIsNone(win._pending_start)
        self.assertFalse(win._pending_start_timer.isActive())
        self.assertEqual(mixer.missing_keys("cdef"), ())
        self._wait(lambda: self.engine.state == eng.STOPPED, 5.0)

    def test_stop_cancels_a_preview_run_that_is_still_waiting(self) -> None:
        from types import SimpleNamespace
        import piano_sound as PS
        PS.set_active(PS.STUDIO)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        mixer = SimpleNamespace(missing_keys=lambda _keys: (24,),
                                warm_keys_async=lambda _keys, **_kw: None)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="",
                                     set_volume=lambda _v: None)
        win._switch = SimpleNamespace(use_preview=True)
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        win.editor.setPlainText("c d e")
        win._play_now()
        self.assertIsNotNone(win._pending_start)
        win.stop()
        self.assertIsNone(win._pending_start)
        self.assertFalse(win._pending_start_timer.isActive())
        self.assertEqual(self.engine.state, eng.STOPPED)
        self.assertIn("Stopped before the run started", win._diag_text)

    def test_turning_preview_off_cancels_a_waiting_run(self) -> None:
        from types import SimpleNamespace
        import piano_sound as PS
        win = self.make()
        mixer = SimpleNamespace(missing_keys=lambda _keys: (24,),
                                warm_keys_async=lambda _keys, **_kw: None,
                                all_off=lambda *_a: None)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, stop=lambda: None,
                                     error="", set_volume=lambda _v: None)
        win._switch = SimpleNamespace(use_preview=False)
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        win.preview_check.setChecked(True)
        self.assertTrue(win._switch.use_preview)
        win.editor.setPlainText("c d e")
        win._play_now()
        self.assertIsNotNone(win._pending_start)
        win.preview_check.setChecked(False)
        self.assertIsNone(win._pending_start)
        self.assertFalse(win._pending_start_timer.isActive())
        self.assertFalse(win._switch.use_preview)
        self.assertEqual(self.engine.state, eng.STOPPED)

    def test_a_broken_warmer_does_not_leave_a_run_waiting(self) -> None:
        from types import SimpleNamespace
        import piano_sound as PS
        PS.set_active(PS.STUDIO)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()

        def explode(_keys, **_kw):
            raise RuntimeError("boom")

        mixer = SimpleNamespace(missing_keys=lambda _keys: (24,), warm_keys_async=explode)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="",
                                     set_volume=lambda _v: None)
        win._switch = SimpleNamespace(use_preview=True)
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        win.editor.setPlainText("c d e")
        win._play_now()
        self.assertIsNone(win._pending_start)
        self.assertFalse(win._pending_start_timer.isActive())
        self.assertEqual(self.engine.state, eng.STOPPED)
        self.assertIn("Could not prepare", win._diag_text)

    def test_switch_to_retro_warms_its_test_chord_and_open_sheet(self) -> None:
        from types import SimpleNamespace
        import piano_sound as PS
        PS.set_active(PS.STUDIO)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        mixer = audio.Mixer(rate=8000)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="",
                                     set_volume=lambda _v: None)
        win._switch = SimpleNamespace(use_preview=True)
        self.addCleanup(setattr, win, "_audio", None)
        self.addCleanup(setattr, win, "_switch", None)
        win.editor.setPlainText("c d e")
        win.warm_retro_soon()
        self.assertTrue(win._retro_warm_timer.isActive())
        win._warm_retro_now()                           # skip the 40 ms timer in this test
        wanted = "".join(audio.CHROMATIC[i] for i in audio.TEST_KEYS) + "cde"
        self._wait(lambda: not mixer.missing_keys(wanted), 5.0)

    def test_play_warms_every_key_before_starting_the_engine(self) -> None:
        from types import SimpleNamespace

        class FakeAudio:
            running = True

            def __init__(self) -> None:
                self.keys = ""

            def warm_keys(self, keys: str) -> None:
                self.keys = keys

        class FakeEngine:
            state = eng.STOPPED

            def __init__(self) -> None:
                self.jobs = []

            def start(self, jobs, repeat) -> None:
                self.jobs = jobs

        win = self.make()
        original_audio, original_switch, original_engine = win._audio, win._switch, win._engine
        fake_audio, fake_engine = FakeAudio(), FakeEngine()
        win._audio = fake_audio
        win._switch = SimpleNamespace(use_preview=True)
        win._engine = fake_engine
        win.editor.setPlainText("a b c d")
        try:
            win._play_now()
        finally:
            win._audio, win._switch, win._engine = original_audio, original_switch, original_engine
        self.assertTrue(set("abcd") <= set(fake_audio.keys))   # not just the first chord
        self.assertTrue(fake_engine.jobs)

    def test_plan_warming_uses_the_transposed_keys_not_the_raw_sheet(self) -> None:
        from types import SimpleNamespace

        class FakeAudio:
            def __init__(self) -> None:
                self.keys = ""

            def warm_keys(self, keys: str) -> None:
                self.keys = keys

        win = self.make()
        st = eng.PlaySettings(transpose_octaves=1, invert_case=True, humanize_on=False,
                              strum_on=False)
        plan = eng.build_plan(eng.parse_sheet("abc", st.dash_is_rest, st.space_is_separator), st)
        expected = "".join(step.keys for step in plan.steps)
        self.assertNotEqual(expected, "abc")                    # the transform really changed keys
        original_audio, original_switch = win._audio, win._switch
        fake_audio = FakeAudio()
        win._audio = fake_audio
        win._switch = SimpleNamespace(use_preview=True)
        try:
            win._warm_plan(plan)
        finally:
            win._audio, win._switch = original_audio, original_switch
        self.assertEqual(fake_audio.keys, expected)

    def test_preview_playback_settings_remove_the_keyboard_hold(self) -> None:
        win = self.make()
        self.assertEqual(win._settings_from_ui().key_hold_ms, eng.KEY_HOLD_MS)
        win.preview_check.blockSignals(True)
        win.preview_check.setChecked(True)
        win.preview_check.blockSignals(False)
        try:
            self.assertEqual(win._playback_settings().key_hold_ms, 0)
            # The sheet statistics and length still describe the real typed run.
            self.assertEqual(win._settings_from_ui().key_hold_ms, eng.KEY_HOLD_MS)
        finally:
            win.preview_check.blockSignals(True)
            win.preview_check.setChecked(False)
            win.preview_check.blockSignals(False)

    def test_preview_and_metronome_need_the_audio_output(self) -> None:
        win = self.make()                                          # built without audio (offscreen)
        win.preview_check.setChecked(True)
        self.assertFalse(win.preview_check.isChecked())
        self.assertIn("audio", win._diag_text)
        win.metro_check.setChecked(True)
        self.assertFalse(win.metro_check.isChecked())
        self.assertIn("metronome", win._diag_text.lower())

    def test_the_guard_pauses_before_a_step_is_typed_elsewhere(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b c d e f g a b")
        win.focus_target.setText("Roblox")
        win.focus_check.setChecked(True)
        win._focus._get_foreground = lambda: "Notepad"
        win.play()
        self._wait(lambda: self.engine.state == eng.PAUSED, 6.0)
        self.assertEqual([e for e in self.backend.log if e[1] == "down"], [])   # never typed there
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.check_focus()
        self.assertEqual(self.engine.state, eng.PLAYING)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_the_switch_alone_pauses_until_a_window_is_picked(self) -> None:
        win = self.make()
        win.focus_check.setChecked(True)
        self.assertIn("Pick the game window", win.focus_row.hint.text())
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.play()
        self._wait(lambda: self.engine.state == eng.PAUSED, 6.0)
        self._wait(lambda: "pick the game window" in win._diag_text.lower(), 2.0)
        win.focus_target.setText("Roblox")
        win.on_focus_settings()
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.check_focus()
        self.assertEqual(self.engine.state, eng.PLAYING)
        self.assertIn("Keys stop", win.focus_row.hint.text())
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_the_guard_card_explains_when_it_is_off(self) -> None:
        win = self.make()
        self.assertIn("whichever window", win.focus_row.hint.text())

    def test_preview_keeps_playing_with_the_guard_on(self) -> None:
        from types import SimpleNamespace
        win = self.make()
        win._audio = _FakeAudio()
        win._switch = SimpleNamespace(use_preview=True)
        win.focus_target.setText("Roblox")
        win.focus_check.setChecked(True)
        win._focus._get_foreground = lambda: "Notepad"
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        for _ in range(4):
            self.pump()
            time.sleep(0.05)
        self.assertEqual(self.engine.state, eng.PLAYING)      # Preview is keys-only
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)
        win._audio = None
        win._switch = None

    def test_a_mid_chord_flip_drops_the_rest_of_the_chord(self) -> None:
        win = self.make()
        win.editor.setPlainText("[ceg] [dfa] c d e f g a b c d e f g a b")
        win.focus_target.setText("Roblox")
        win.focus_check.setChecked(True)
        win._focus._get_foreground = lambda: "Roblox Piano"
        win._focus_timer.stop()                              # only the engine's per-key guard is left
        win.play()
        self._wait(lambda: any(e[1] == "down" for e in self.backend.log), 5.0)
        win._focus._get_foreground = lambda: "Notepad"
        downs = [e[2] for e in self.backend.log if e[1] == "down"]
        self._wait(lambda: self.engine.state == eng.PAUSED, 6.0)
        after = [e[2] for e in self.backend.log if e[1] == "down"]
        self.assertEqual(after, downs)                       # not even the next chord note
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.check_focus()
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_a_chord_clicked_away_sends_no_key(self) -> None:
        win = self.make()
        win.editor.setPlainText("[ceg] [dfa] [egb] c d e f g a b")
        win.focus_target.setText("Roblox")
        win.focus_check.setChecked(True)
        win._focus._get_foreground = lambda: "Notepad"
        win.play()
        self._wait(lambda: self.engine.state == eng.PAUSED, 6.0)
        self.assertEqual([e for e in self.backend.log if e[1] == "down"], [])   # not even one note
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.check_focus()
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_pausing_twice_never_resumes(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        self.assertTrue(win._engine.set_paused(True))
        self.assertFalse(win._engine.set_paused(True))          # idempotent under the lock
        self.assertEqual(self.engine.state, eng.PAUSED)
        self.assertTrue(win._engine.set_paused(False))
        self.assertFalse(win._engine.set_paused(False))
        self.assertEqual(self.engine.state, eng.PLAYING)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_the_guard_never_resumes_a_pause_you_pressed(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.focus_target.setText("Roblox")
        win.focus_check.setChecked(True)
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        win._engine.set_paused(True)
        win.check_focus()
        self.assertEqual(self.engine.state, eng.PAUSED)          # F3 pause is never undone
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_the_timer_explains_the_guard_pause(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.focus_target.setText("Roblox")
        win.focus_check.setChecked(True)
        win._focus._get_foreground = lambda: "Notepad"
        win.play()
        self._wait(lambda: self.engine.state == eng.PAUSED, 6.0)
        win.check_focus()                                        # the 100 ms path, no NameError
        self.assertIn("not the focused window", win._diag_text)
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.check_focus()
        self.assertEqual(self.engine.state, eng.PLAYING)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_stop_while_paused_ends_the_run(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f g a b c d e f g a b")
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        win._engine.set_paused(True)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)
        self.assertFalse(win._engine.set_paused(True))

    def test_focus_guard_pauses_and_resumes(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e f")
        win.play()
        self._wait(lambda: self.engine.state == eng.PLAYING)
        win.focus_check.setChecked(True)
        win.focus_target.setText("Roblox")
        win._focus._get_foreground = lambda: "Notepad"
        win.check_focus()
        self.assertEqual(self.engine.state, eng.PAUSED)
        self.assertIn("not the focused window", win._diag_text)
        win._focus._get_foreground = lambda: "Roblox Piano"
        win.check_focus()
        self.assertEqual(self.engine.state, eng.PLAYING)
        win.stop()
        self._wait(lambda: self.engine.state == eng.STOPPED)

    def test_the_guard_does_nothing_while_stopped(self) -> None:
        win = self.make()
        win.focus_check.setChecked(True)
        win.focus_target.setText("Roblox")
        win._focus._get_foreground = lambda: "Notepad"
        win.check_focus()                                           # no run to pause
        self.assertEqual(self.engine.state, eng.STOPPED)

    def test_song_analysis_shows_up_on_the_card(self) -> None:
        win = self.make()
        win.editor.setPlainText("[ceg] d f [ab] g")
        win._recalc_stats()
        self.assertNotEqual(win.stat_notes.value_text(), "0")
        self.assertIn("(", win.stat_difficulty.text())
        self.assertIn("/100", win.stat_difficulty.text())
        self.assertTrue(win.stat_range.text())
        self.assertTrue(win.stat_key.text())
        self.assertIn("notes/s", win.stat_peak.text())
        self.assertGreater(win.stat_chords.value_text(), "0")

    def test_custom_profiles_save_load_and_apply(self) -> None:
        win = self.make()
        win._custom_profiles = [PR.Profile("Mine", 23, 17, (True, False, True))]
        PR.save(win._folder, win._custom_profiles)
        self.assertEqual([p.name for p in PR.load(win._folder)], ["Mine"])
        win._refresh_profiles("Mine")
        self.assertEqual(win.profile_combo.currentText(), "Mine")
        win.apply_profile(win.profile_combo.currentIndex())
        self.assertEqual((win.human_spin.value(), win.strum_spin.value()), (23, 17))
        self.assertFalse(win.chord_check.isChecked())
        self.assertIn("Mine", win.profile_combo.itemText(win.profile_combo.count() - 2))


# --------------------------------------------------------------------------
# HUD count-in, the tray and MIDI import
# --------------------------------------------------------------------------


class HudCountInTests(unittest.TestCase):
    def test_the_count_in_is_shown_and_cleared(self) -> None:
        hud = HudOverlay()
        self.addCleanup(hud.deleteLater)
        hud.resize(920, 380)
        self.assertEqual(hud._count_in, 0)
        hud.set_count_in(3)
        self.assertEqual(hud._count_in, 3)
        self.assertFalse(hud.grab().isNull())          # it paints without an error
        hud.set_count_in(0)
        self.assertEqual(hud._count_in, 0)


class SynthTests(unittest.TestCase):
    """The preview piano itself: renderable notes, a safe ceiling and a soft voice steal."""

    def test_a_stopped_sink_is_not_running(self) -> None:
        """A sink Windows stopped is not None, but it cannot make sound."""
        if not audio._HAVE_QT_AUDIO:
            self.skipTest("QtMultimedia is not available")
        from types import SimpleNamespace
        from PySide6.QtMultimedia import QAudio

        out = audio.AudioOutput()
        for state, expected in ((QAudio.State.ActiveState, True),
                                (QAudio.State.IdleState, True),
                                (QAudio.State.SuspendedState, False),
                                (QAudio.State.StoppedState, False)):
            out._sink = SimpleNamespace(state=lambda s=state: s)
            self.assertEqual(out.running, expected, state)
        class Deleted:
            def state(self):
                raise RuntimeError("Internal C++ object already deleted")

        out._sink = Deleted()
        self.assertFalse(out.running)               # never raises out of a Qt slot
        out._sink = None
        self.assertFalse(out.running)

    def test_every_register_renders_a_note_with_headroom_and_a_clean_tail(self) -> None:
        for index in (0, 24, 36, 60):
            buf = audio.render_note(index, rate=8000)
            peak = max(abs(s) for s in buf)
            self.assertGreater(len(buf), 0)
            self.assertGreater(peak, 1000)
            self.assertLess(peak, 32767)
            self.assertEqual(buf[-1], 0)                 # the end fade never clicks

    def test_loud_chords_are_limited_instead_of_clipping(self) -> None:
        mixer = audio.Mixer(rate=8000)
        mixer.volume = 1.0
        for ch in audio.CHROMATIC[:16]:
            mixer.note_on(ch)
        pcm = mixer.read(2000)
        peak = max(abs(s) for s in array("h", pcm))
        self.assertGreaterEqual(peak, 30000)             # it did reach the ceiling
        self.assertLessEqual(peak, 32767)                # ...without wrapping to a click
        self.assertLess(audio._soft_clip(1_000_000.0), 32767)   # no flat top, however loud
        self.assertGreater(audio._soft_clip(1_000_000.0), 30000)

    def test_missing_keys_lists_only_notes_not_ready(self) -> None:
        mixer = audio.Mixer(rate=8000)
        a, b = audio.CHROMATIC.index("a"), audio.CHROMATIC.index("b")
        mixer.warm_keys("a")
        self.assertEqual(mixer.missing_keys("ab"), (b,))
        mixer.set_sample(b, array("h", [1] * 20))
        self.assertEqual(mixer.missing_keys("ab"), ())

    def test_the_gentle_key_warmer_builds_notes_in_the_background(self) -> None:
        mixer = audio.Mixer(rate=8000)
        self.assertEqual(mixer.missing_keys("ab"),
                         (audio.CHROMATIC.index("a"), audio.CHROMATIC.index("b")))
        mixer.warm_keys_async("ab", pause=0.0)
        deadline = time.time() + 5.0
        while mixer.missing_keys("ab") and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(mixer.missing_keys("ab"), ())
        self.assertIn(audio.CHROMATIC.index("a"), mixer._bank)
        self.assertIn(audio.CHROMATIC.index("b"), mixer._bank)

    def test_stealing_old_voices_fades_them_out_instead_of_cutting_them(self) -> None:
        mixer = audio.Mixer(rate=8000)
        for ch in audio.CHROMATIC[:audio.MAX_VOICES]:
            mixer.note_on(ch)
        mixer.note_on(audio.CHROMATIC[audio.MAX_VOICES])  # one more than MAX_VOICES
        self.assertGreater(mixer.voice_count(), audio.MAX_VOICES)   # the old one fades, not stops
        mixer.read(200)                                  # the 12 ms fade has finished
        self.assertLessEqual(mixer.voice_count(), audio.MAX_VOICES)

    def test_the_audio_pull_is_small_enough_to_keep_onsets_on_their_step(self) -> None:
        self.assertEqual(audio.pull_frames(16384), audio.MAX_PULL_FRAMES)
        self.assertEqual(audio.pull_frames(2), 1)               # never returns zero frames
        self.assertLessEqual(audio.MAX_PULL_FRAMES, 256)       # < 6 ms at 48 kHz

    def test_a_steps_notes_are_silent_when_the_next_step_begins(self) -> None:
        mixer = audio.Mixer(rate=8000)
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.20)
        backend.key_down("a")
        voice = mixer._voices[-1]
        end = (voice.release_start + voice.release_len) / 8000.0
        self.assertAlmostEqual(end, 0.20, places=2)

    def test_every_note_of_a_strummed_chord_ends_at_the_same_step_deadline(self) -> None:
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("ab")
        backend = audio.SynthBackend(mixer)
        deadline = _time.perf_counter() + 0.30
        backend.set_note_seconds(0.30, deadline)
        t0 = _time.perf_counter()
        backend.key_down("a")
        first = mixer._voices[-1]
        _time.sleep(0.05)
        t1 = _time.perf_counter()
        backend.key_down("b")
        second = mixer._voices[-1]
        end0 = t0 + (first.release_start + first.release_len) / 8000.0
        end1 = t1 + (second.release_start + second.release_len) / 8000.0
        self.assertAlmostEqual(end0, deadline, delta=0.02)
        self.assertAlmostEqual(end1, deadline, delta=0.02)   # strum offset does not bleed

    def test_a_very_long_step_rings_for_the_step_instead_of_being_cut_short(self) -> None:
        mixer = audio.Mixer(rate=8000)
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(2.0)
        backend.key_down("a")
        voice = mixer._voices[-1]
        end = (voice.release_start + voice.release_len) / 8000.0
        self.assertAlmostEqual(end, 2.0, places=2)
        self.assertGreater(end, 1.5)             # it is not chopped at an arbitrary 1.25 s

    def test_a_long_step_deadline_finishes_at_the_next_step_without_cutting_the_note(self) -> None:
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("a")
        backend = audio.SynthBackend(mixer)
        deadline = _time.perf_counter() + 2.0
        backend.set_note_seconds(2.0, deadline)
        t0 = _time.perf_counter()
        backend.key_down("a")
        voice = mixer._voices[-1]
        end = t0 + (voice.release_start + voice.release_len) / 8000.0
        self.assertAlmostEqual(end, deadline, delta=0.02)
        self.assertGreater(end - t0, 1.5)

    def test_a_long_note_is_still_audible_past_the_removed_cap(self) -> None:
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("1")
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(2.0, _time.perf_counter() + 2.0)
        backend.key_down("1")
        mixer.read(12000)                       # 1.5 s: past the old 1.25 s cutoff
        later = array("h", mixer.read(3000))
        self.assertGreater(max(abs(s) for s in later), 200)

    def test_a_high_key_has_sample_left_when_a_two_second_step_needs_it(self) -> None:
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("a")
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(2.0, _time.perf_counter() + 2.0)
        backend.key_down("a")
        mixer.read(12000)                       # 1.5 s into the step
        later = array("h", mixer.read(3000))
        self.assertGreater(max(abs(s) for s in later), 100)
        mixer.read(16000)                       # past the 2 s deadline and damper
        self.assertEqual(mixer.voice_count(), 0)

    def test_a_three_second_step_extends_the_note_instead_of_cutting_at_the_cache(self) -> None:
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("1")
        default_len = len(mixer._bank[0]) / 8000.0
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(3.0, _time.perf_counter() + 3.0)
        backend.key_down("1")
        self.assertGreaterEqual(len(mixer._bank[0]) / 8000.0, 3.0)
        self.assertGreater(len(mixer._bank[0]) / 8000.0, default_len)
        mixer.read(21600)                       # 2.7 s into the step
        tail = array("h", mixer.read(800))
        self.assertGreater(max(abs(s) for s in tail), 20)

    def test_a_note_that_arrives_after_its_step_is_dropped(self) -> None:
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("a")
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.2, _time.perf_counter() - 0.01)
        backend.key_down("a")
        self.assertEqual(mixer.voice_count(), 0)

    def test_chord_notes_sit_slightly_back_from_the_leading_note(self) -> None:
        mixer = audio.Mixer(rate=8000)
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.20)
        backend.key_down("a")
        lead = mixer._voices[-1].gain
        backend.key_down("b")
        chord = mixer._voices[-1].gain
        self.assertEqual(lead, 1.0)
        self.assertLess(chord, lead)                      # the melody note leads the chord
        self.assertGreater(chord, 0.8)                    # subtle, not a different instrument

    def test_a_note_is_gated_to_the_step_and_released_cleanly(self) -> None:
        mixer = audio.Mixer(rate=8000)
        mixer.note_on("a", hold_seconds=0.10)
        start = array("h", mixer.read(400))               # 50 ms: still sounding
        self.assertGreater(max(abs(s) for s in start), 1000)
        mixer.read(1200)                                  # 200 ms total: gate + release are over
        self.assertEqual(mixer.voice_count(), 0)

    def test_the_damper_fade_reaches_silence_without_a_last_sample_step(self) -> None:
        self.assertEqual(audio.release_gain(99, 100, 160), 1.0)     # before the gate
        self.assertEqual(audio.release_gain(100, 100, 160), 1.0)    # first damper sample
        self.assertEqual(audio.release_gain(259, 100, 160), 0.0)    # last sample is silent


    def test_repeated_note_damps_the_old_string(self) -> None:
        mixer = audio.Mixer(rate=8000)
        mixer.note_on("a", hold_seconds=1.0)
        old = mixer._voices[0]
        mixer.note_on("a", hold_seconds=1.0)
        self.assertEqual(old.release_start, old.pos)      # the first string is damped now
        self.assertEqual(mixer.voice_count(), 2)          # both fade; no hard cut

    def test_warming_a_sheet_leaves_no_note_to_render_during_play(self) -> None:
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("abc")
        before = dict(mixer._bank)
        for ch in "abc":
            mixer.note_on(ch, 0.2)
        self.assertEqual(set(mixer._bank), set(before))    # all three were already cached

    def test_the_demo_warms_only_the_keys_it_uses(self) -> None:
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys("t t o o p p o")
        self.assertEqual(len(mixer._bank), 3)

    def test_the_rendered_pitch_is_the_key_not_an_octave_off(self) -> None:
        rate = 8000

        def power(buf, target: float, count: int) -> float:
            """Goertzel power of ``target`` Hz over the start of ``buf``."""
            coeff = 2.0 * math.cos(2.0 * math.pi * target / rate)
            s1 = s2 = 0.0
            for i in range(count):
                s0 = buf[i] + coeff * s1 - s2
                s2, s1 = s1, s0
            return s1 * s1 + s2 * s2 - coeff * s1 * s2

        for index in (0, 24, 60):
            buf = audio.render_note(index, rate=rate)
            count = min(len(buf), rate // 2)
            freq = audio.note_hz(index)
            fundamental = power(buf, freq, count)
            self.assertGreater(fundamental, power(buf, freq * 2, count) * 2, index)
            self.assertGreater(fundamental, power(buf, freq / 2, count) * 2, index)


class _FakeMixer:
    def __init__(self) -> None:
        self.calls: list[tuple[bool, float, int]] = []
        self.restarts = 0

    def set_metronome(self, on: bool, bpm: float, beats: int) -> None:
        self.calls.append((on, round(float(bpm), 2), beats))

    def restart_metronome(self) -> None:
        self.restarts += 1

    def all_off(self) -> None:
        pass


class _FakeAudio:
    """Just enough of AudioOutput for the metronome tests."""

    def __init__(self) -> None:
        self.mixer = _FakeMixer()
        self.running = True

    def start(self) -> bool:
        return True

    def stop(self) -> None:
        pass

    def set_volume(self, volume: float) -> None:
        pass


class TrayTests(unittest.TestCase):
    def test_building_a_tray_never_raises(self) -> None:
        icon = TRAY.build(None, "#5aa0ff", {"Quit": lambda: None})
        if TRAY.available():
            self.assertIsNotNone(icon)
        else:
            self.assertIsNone(icon)                    # offscreen: no tray, no crash


class MidiImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_tiny_midi_becomes_a_playable_sheet_through_the_dialog(self) -> None:
        path = self.tmp / "tiny.mid"
        path.write_bytes(_midi_file(notes=(60, 64, 67), gap=96, ppq=96))
        dialog = MIDIUI.MidiDialog(None, self.tmp)
        self.addCleanup(dialog.deleteLater)
        dialog.load_path(path)
        result = dialog.result_data()
        self.assertIsNotNone(result)
        self.assertGreater(result.notes, 0)
        self.assertGreater(result.steps, 0)
        self.assertTrue(result.sheet.strip())
        self.assertIn(result.beat_div, (4, 8, 16))
        self.assertGreater(result.bpm, 0)
        self.assertEqual(result.title, "tiny")         # the file name, without ".mid"
        self.assertIn("notes", MIDIUI.summary(result))
        dialog._insert()                               # Insert hands the conversion over

    def test_a_file_without_notes_is_reported(self) -> None:
        path = self.tmp / "empty.mid"
        path.write_bytes(_midi_file(notes=(), gap=96, ppq=96))
        dialog = MIDIUI.MidiDialog(None, self.tmp)
        self.addCleanup(dialog.deleteLater)
        dialog.load_path(path)
        self.assertIsNone(dialog.result_data())


def _vlq(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out)


def _midi_file(notes: tuple[int, ...] = (60, 64, 67), gap: int = 96, ppq: int = 96) -> bytes:
    """A one-track MIDI file: a 120 BPM tempo, then ``notes`` on the beat.."""
    events: list[tuple[int, bytes]] = [(0, b"\xff\x51\x03\x07\xa1\x20")]
    step = 0
    for pitch in notes:
        events.append((step, bytes([0x90, pitch, 0x64])))
        events.append((step + gap // 2, bytes([0x80, pitch, 0x00])))
        step += gap
    events.append((step, b"\xff\x2f\x00"))
    track = bytearray()
    last = 0
    for at, data in sorted(events, key=lambda e: e[0]):
        track += _vlq(at - last) + data
        last = at
    header = (b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big")
              + (1).to_bytes(2, "big") + ppq.to_bytes(2, "big"))
    return header + b"MTrk" + len(track).to_bytes(4, "big") + bytes(track)
