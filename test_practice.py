"""Tests for Practice mode: the pure lesson model and the on-screen keyboard."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from practice import PracticeSession, is_piano_key, key_name, note_name

_app = QApplication.instance() or QApplication([])


class GlobalKeyWatcherTests(unittest.TestCase):
    """The game overlay reads the physical keys; it must see one press per key."""

    TABLE = {0x10: ("", ""), 0x43: ("c", "C"), 0x44: ("d", "D")}

    def watcher(self, down: set[int]) -> "GlobalKeyWatcher":
        from practice_global import GlobalKeyWatcher
        return GlobalKeyWatcher(lambda vk: 0x8000 if vk in down else 0, self.TABLE)

    def test_a_press_is_one_event_and_holding_does_not_repeat(self) -> None:
        down = {0x43}
        watcher = self.watcher(down)
        self.assertEqual(watcher.poll(), ["c"])
        self.assertEqual(watcher.poll(), [])
        down.clear()
        self.assertEqual(watcher.poll(), [])
        down.add(0x43)
        self.assertEqual(watcher.poll(), ["c"])

    def test_shift_selects_the_black_key(self) -> None:
        down = {0x10, 0x43}
        watcher = self.watcher(down)
        self.assertEqual(watcher.poll(), ["C"])

    def test_two_keys_are_read_in_press_order_and_reset_starts_over(self) -> None:
        down = {0x43, 0x44}
        watcher = self.watcher(down)
        self.assertEqual(watcher.poll(), ["c", "d"])
        watcher.reset()
        self.assertEqual(watcher.poll(), ["c", "d"])   # a new pass hears a held key once


class PracticeSessionTests(unittest.TestCase):
    def test_rests_are_not_steps(self) -> None:
        session = PracticeSession("c  d   [ef]")
        self.assertEqual(session.total, 3)
        self.assertEqual([step.keys for step in session.steps], [("c",), ("d",), ("e", "f")])

    def test_site_punctuation_without_a_piano_key_is_not_a_step(self) -> None:
        # Sites copy their dots as spaces; a pasted bar line must not become a note.
        session = PracticeSession("3 0 W r | 5")
        self.assertEqual([step.keys for step in session.steps], [("3",), ("0",), ("W",), ("r",),
                                                                 ("5",)])

    def test_a_chord_accepts_its_keys_in_any_order(self) -> None:
        session = PracticeSession("[ceg]")
        self.assertEqual(session.current.keys, ("c", "e", "g"))
        first = session.press("g")
        self.assertTrue(first.correct)
        self.assertFalse(first.completed)
        self.assertEqual(session.remaining_keys, ("c", "e"))
        session.press("c")
        last = session.press("e")
        self.assertTrue(last.completed)
        self.assertTrue(session.finished)
        self.assertEqual(session.completed_steps, 1)

    def test_a_wrong_key_is_counted_but_the_step_waits(self) -> None:
        session = PracticeSession("c d")
        result = session.press("x")
        self.assertTrue(result.wrong)
        self.assertEqual((session.wrong_keys, session.position), (1, 0))
        self.assertEqual(session.streak, 0)
        done = session.press("c")
        self.assertTrue(done.completed)
        self.assertEqual(session.position, 1)

    def test_a_repeated_key_does_not_count_twice(self) -> None:
        session = PracticeSession("[ce]")
        session.press("c")
        result = session.press("c")
        self.assertTrue(result.repeated)
        self.assertEqual(session.correct_keys, 1)
        self.assertEqual(session.attempted, 1)

    def test_skip_moves_on_without_a_mistake(self) -> None:
        session = PracticeSession("c d e")
        skipped = session.skip()
        self.assertEqual(skipped.keys, ("c",))
        self.assertEqual((session.skipped_steps, session.wrong_keys, session.position), (1, 0, 1))
        session.skip()
        session.skip()
        self.assertTrue(session.finished)
        self.assertIsNone(session.skip())

    def test_accuracy_and_streaks(self) -> None:
        session = PracticeSession("c d e")
        session.press("c")
        session.press("d")
        session.press("x")
        self.assertEqual(session.best_streak, 2)
        self.assertEqual(session.streak, 0)
        session.press("e")
        self.assertEqual(session.accuracy_text, "75%")
        self.assertEqual(session.best_streak, 2)

    def test_restart_clears_the_pass(self) -> None:
        session = PracticeSession("c d")
        session.press("c")
        session.press("x")
        session.skip()
        session.restart()
        self.assertEqual((session.position, session.correct_keys, session.wrong_keys,
                          session.completed_steps, session.skipped_steps, session.streak),
                         (0, 0, 0, 0, 0, 0))
        self.assertFalse(session.finished)

    def test_a_range_keeps_the_step_numbers_of_the_song(self) -> None:
        session = PracticeSession("c d e f", first=2, last=3)
        self.assertEqual(session.total, 2)
        self.assertEqual(session.current.keys, ("d",))
        self.assertEqual(session.range_text(), "Song steps 2-3 of 4")
        self.assertTrue(session.press("c").wrong)
        self.assertTrue(session.press("d").completed)

    def test_a_short_range_is_clamped_to_the_sheet(self) -> None:
        session = PracticeSession("c d", first=9, last=0)
        self.assertEqual(session.total, 1)
        self.assertEqual(session.current.keys, ("d",))

    def test_note_names_and_key_labels(self) -> None:
        self.assertEqual(note_name("1"), "C2")
        self.assertEqual(note_name("!"), "C#2")
        self.assertEqual(note_name("c"), "F6")
        self.assertEqual(key_name(" "), "Space")     # a readable fallback, not a drawn key
        self.assertEqual(key_name("c"), "c")
        self.assertEqual(key_name("C"), "Shift+c")
        self.assertEqual(key_name("1"), "1")
        self.assertEqual(key_name("!"), "Shift+1")
        self.assertFalse(is_piano_key(" "))
        self.assertTrue(is_piano_key("C"))
        self.assertFalse(is_piano_key("Enter"))
        self.assertFalse(is_piano_key("\u20ac"))
        for char in "|;-=#?":
            self.assertFalse(is_piano_key(char), char)

    def test_empty_sheet_has_nothing_to_practice(self) -> None:
        session = PracticeSession("")
        self.assertEqual(session.total, 0)
        self.assertTrue(session.finished)
        self.assertIsNone(session.current)
        result = session.press("c")
        self.assertTrue(result.ignored)

    def test_unplayable_text_is_not_a_step(self) -> None:
        session = PracticeSession("c \u20ac d")
        self.assertEqual([step.keys for step in session.steps], [("c",), ("d",)])

    def test_a_chord_keeps_only_the_keys_the_piano_draws(self) -> None:
        session = PracticeSession("[c|e-] d ;")
        self.assertEqual([step.keys for step in session.steps], [("c", "e"), ("d",)])
        self.assertEqual([step.note_text for step in session.steps], ["F6 + A3", "D5"])

    def test_finished_session_counts_the_summary(self) -> None:
        session = PracticeSession("c [de]")
        session.press("c")
        session.press("d")
        session.press("e")
        self.assertIn("Finished: 2 steps", session.summary())
        self.assertIn("100% accuracy", session.summary())


class KeyboardTests(unittest.TestCase):
    def make_keyboard(self):
        from practice_ui import PianoKeyboard
        keyboard = PianoKeyboard()
        keyboard.resize(900, 170)
        seen: list[str] = []
        keyboard.keyPressed.connect(seen.append)
        return keyboard, seen

    def test_a_clicked_key_emits_its_note(self) -> None:
        keyboard, seen = self.make_keyboard()
        keyboard.set_step(("c",))
        rect = keyboard._key_rects()["c"]
        QTest.mouseClick(keyboard, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())
        self.assertEqual(seen, ["c"])

    def test_a_clicked_black_key_emits_its_note(self) -> None:
        keyboard, seen = self.make_keyboard()
        keyboard.set_step(("C",))
        rect = keyboard._key_rects()["C"]
        QTest.mouseClick(keyboard, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())
        self.assertEqual(seen, ["C"])

    def test_letters_are_notes_and_space_is_not_a_drawn_key(self) -> None:
        keyboard, seen = self.make_keyboard()
        keyboard.set_step(("c", "e", "g"), {"c"})
        QTest.keyClick(keyboard, Qt.Key.Key_C)
        QTest.keyClick(keyboard, Qt.Key.Key_Space)
        self.assertEqual(seen, ["c"])

    def test_control_combinations_are_not_notes(self) -> None:
        keyboard, seen = self.make_keyboard()
        QTest.keyClick(keyboard, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(seen, [])

    def test_caps_lock_still_plays_the_white_key(self) -> None:
        keyboard, seen = self.make_keyboard()
        QApplication.sendEvent(keyboard, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C,
                                                   Qt.KeyboardModifier.NoModifier, "C"))
        self.assertEqual(seen, ["c"])
        QApplication.sendEvent(keyboard, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C,
                                                   Qt.KeyboardModifier.ShiftModifier, "C"))
        self.assertEqual(seen, ["c", "C"])

    def test_every_piano_key_has_a_rectangle(self) -> None:
        keyboard, _seen = self.make_keyboard()
        rects = keyboard._key_rects()
        self.assertEqual(len(rects), 61)
        self.assertTrue(all(rect.width() > 0 for rect in rects.values()))


if __name__ == "__main__":
    unittest.main()
