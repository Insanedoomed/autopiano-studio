"""Tests for song categories: naming rules, the byte-preserving category edit, and the
Save New / Update Current / Library flows that use it.

Window tests use throw-away copies of a few of your songs, never the real library.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import categories as C
import history as H
import storage
from library_ui import GroupItem
from test_library import REAL_SONGS, WindowCase, make_song  # noqa: F401  (shared fixtures)


def legacy_bytes(delay: int = 200, category: str = "General", sheet: str = "c d e", eol: str = "\r\n") -> bytes:
    return eol.join([str(delay), category, "None", storage.MARKER, sheet]).encode("utf-8")


# --------------------------------------------------------------------------
# Naming rules
# --------------------------------------------------------------------------


class NamingTests(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(C.normalize_category("  rock \n 'n'\troll  "), "rock 'n' roll")
        self.assertEqual(C.normalize_category(""), "General")
        self.assertEqual(C.normalize_category(None), "General")
        self.assertEqual(C.normalize_category(" \t\n "), "General")
        self.assertEqual(len(C.normalize_category("x" * 200)), C.MAX_LENGTH)
        self.assertEqual(C.normalize_category("a\x00b\x07c"), "a b c")
        self.assertEqual(C.normalize_category("Caf\u00e9 \u65e5\u672c"), "Caf\u00e9 \u65e5\u672c")

    def test_canonical_reuses_existing_spelling(self) -> None:
        self.assertEqual(C.canonical_category("jazz", ["Pop", "Jazz"]), "Jazz")
        self.assertEqual(C.canonical_category("  JAZZ  ", ["Jazz"]), "Jazz")
        self.assertEqual(C.canonical_category("Blues", ["Jazz"]), "Blues")
        self.assertEqual(C.canonical_category("", ["Jazz"]), "General")

    def test_reserved_names_are_rejected(self) -> None:
        for bad in ("bpm: 120", "Format: 2", "strum:5", "  speed : 1.0", "category: x", "---MUSIC---", "a ---MUSIC--- b"):
            self.assertIsNotNone(C.category_error(bad), bad)
        for good in ("Rock: Hard", "Fnaf", "Sad songs", "2000s", "A: B", "bpm", "delay: 5", "General"):
            self.assertIsNone(C.category_error(good), good)


# --------------------------------------------------------------------------
# Text and byte level edits
# --------------------------------------------------------------------------


class EditTextTests(unittest.TestCase):
    def test_legacy_only_line_two_changes(self) -> None:
        text = legacy_bytes(eol="\r\n").decode()
        out = C.set_category_text(text, "Rock")
        self.assertEqual(out.split("\r\n"), ["200", "Rock", "None", storage.MARKER, "c d e"])
        self.assertTrue(storage.parse_song_text(out).legacy)

    def test_line_endings_are_preserved(self) -> None:
        for eol in ("\r\n", "\n"):
            text = legacy_bytes(eol=eol).decode()
            out = C.set_category_text(text, "Rock")
            self.assertEqual(out.count(eol), text.count(eol), repr(eol))
            self.assertEqual(out.replace("Rock", "General"), text)

    def test_mixed_line_endings_and_trailing_newline_are_preserved(self) -> None:
        text = "200\r\nGeneral\nNone\r\n---MUSIC---\nc d e\r\n"
        out = C.set_category_text(text, "Rock")
        self.assertEqual(out, "200\r\nRock\nNone\r\n---MUSIC---\nc d e\r\n")

    def test_blank_or_missing_legacy_category_line(self) -> None:
        self.assertEqual(C.set_category_text("200\n\nNone\n---MUSIC---\nc", "Rock").split("\n")[1], "Rock")
        out = C.set_category_text("200\n---MUSIC---\nc d", "Rock")
        self.assertEqual(out.split("\n"), ["200", "Rock", "---MUSIC---", "c d"])
        self.assertEqual(storage.parse_song_text(out).category, "Rock")

    def test_sheet_with_dashes_and_marker_lookalikes_is_untouched(self) -> None:
        sheet = "c - d ---MUSIC--- e\n---MUSIC---\nlast"
        text = f"200\nGeneral\nNone\n{storage.MARKER}\n{sheet}"
        out = C.set_category_text(text, "Rock")
        self.assertTrue(out.endswith(sheet))
        self.assertEqual(storage.parse_song_text(out).sheet, storage.parse_song_text(text).sheet)

    def test_new_format_value_is_replaced_and_everything_else_kept(self) -> None:
        text = ("format: 2\r\ncategory:   Pop\r\nbpm: 292.68\r\nbeat_div: 4\r\nmode: ms\r\nspeed: 1.0\r\n"
                "mystery: keep me\r\n---MUSIC---\r\n[ceg] d")
        out = C.set_category_text(text, "Jazz")
        self.assertEqual(out, text.replace("Pop", "Jazz"))                    # spacing after the colon kept
        song = storage.parse_song_text(out)
        self.assertEqual((song.category, song.legacy, song.bpm), ("Jazz", False, 292.68))
        self.assertIn("mystery", song.extras)

    def test_new_format_without_category_line_gets_one_after_format(self) -> None:
        text = "format: 2\nbpm: 100\n---MUSIC---\nc"
        out = C.set_category_text(text, "Jazz")
        self.assertEqual(out.split("\n"), ["format: 2", "category: Jazz", "bpm: 100", "---MUSIC---", "c"])
        self.assertEqual(storage.parse_song_text(out).category, "Jazz")

    def test_header_keys_are_matched_ignoring_case(self) -> None:
        out = C.set_category_text("FORMAT: 2\nCategory: Pop\n---MUSIC---\nc", "Jazz")
        self.assertEqual(out.split("\n")[1], "Category: Jazz")

    def test_malformed_files_are_refused(self) -> None:
        for text in ("", "200\nGeneral\nno marker here", "just one line"):
            with self.assertRaises(ValueError, msg=repr(text)):
                C.set_category_text(text, "Rock")

    def test_unusable_names_are_refused(self) -> None:
        for bad in ("bpm: 5", "x ---MUSIC--- y"):
            with self.assertRaises(ValueError):
                C.set_category_text(legacy_bytes().decode(), bad)

    def test_empty_name_means_general(self) -> None:
        out = C.set_category_text(legacy_bytes(category="Rock").decode(), "   ")
        self.assertEqual(storage.parse_song_text(out).category, "General")

    def test_read_category_text(self) -> None:
        self.assertEqual(C.read_category_text(legacy_bytes(category="Sad").decode()), "Sad")
        self.assertEqual(C.read_category_text("200\n\nNone\n---MUSIC---\nc"), "General")


class EditBytesTests(unittest.TestCase):
    def test_cp1252_file_keeps_its_bytes_and_encoding(self) -> None:
        data = "200\r\nCaf\u00e9\r\nNone\r\n---MUSIC---\r\nc d \u00e9 e".encode("cp1252")
        out = C.edit_category_bytes(data, "Rock")
        self.assertEqual(out, data.replace("Caf\u00e9".encode("cp1252"), b"Rock"))      # the \xe9 in the sheet is intact
        self.assertEqual(C.edit_category_bytes(out, "Caf\u00e9"), data)                 # and back again, exactly

    def test_new_name_outside_cp1252_falls_back_to_utf8(self) -> None:
        data = "200\nCaf\u00e9\nNone\n---MUSIC---\nc d \u00e9".encode("cp1252")
        out = C.edit_category_bytes(data, "\u65e5\u672c")
        song = storage.parse_song_text(storage.decode_bytes(out))
        self.assertEqual((song.category, song.sheet), ("\u65e5\u672c", "c d \u00e9"))

    def test_utf8_bom_is_kept(self) -> None:
        data = b"\xef\xbb\xbf" + legacy_bytes(category="Caf\u00e9")
        out = C.edit_category_bytes(data, "Rock")
        self.assertTrue(out.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(storage.parse_song_text(storage.decode_bytes(out)).category, "Rock")

    def test_utf16_files_keep_their_byte_order(self) -> None:
        text = legacy_bytes(category="Pop", sheet="c d \u00e9").decode()
        for bom, enc in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
            data = bom + text.encode(enc)
            out = C.edit_category_bytes(data, "Rock")
            self.assertTrue(out.startswith(bom), enc)
            song = storage.parse_song_text(storage.decode_bytes(out))
            self.assertEqual((song.category, song.sheet), ("Rock", "c d \u00e9"))

    def test_undecodable_bytes_make_it_refuse_instead_of_damaging_the_file(self) -> None:
        data = b"200\nPop\nNone\n---MUSIC---\nc \x81 d"                  # 0x81 is undefined in Windows-1252
        with self.assertRaises(ValueError):
            C.edit_category_bytes(data, "Rock")

    def test_all_real_songs_round_trip_byte_for_byte(self) -> None:
        for path in REAL_SONGS:
            data = path.read_bytes()
            song = storage.read_song(path)
            changed = C.edit_category_bytes(data, "Zed Category")
            again = storage.parse_song_text(storage.decode_bytes(changed))
            self.assertEqual((again.category, again.sheet, again.delay_ms, again.legacy, again.bpm, again.mode),
                             ("Zed Category", song.sheet, song.delay_ms, song.legacy, song.bpm, song.mode), path.name)
            if song.legacy:                                                       # nothing but line 2 moved
                a, b = data.split(b"\n"), changed.split(b"\n")
                self.assertEqual(len(a), len(b), path.name)
                self.assertTrue(all(x == y for i, (x, y) in enumerate(zip(a, b)) if i != 1), path.name)
            if song.category.strip():
                self.assertEqual(C.edit_category_bytes(changed, song.category), data, path.name)

    def test_same_category_is_a_no_op(self) -> None:
        for path in REAL_SONGS[:10]:
            data = path.read_bytes()
            current = storage.read_song(path).category
            if current.strip() and current == C.normalize_category(current):
                self.assertEqual(C.edit_category_bytes(data, current), data, path.name)


class EditFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "Song.txt"
        self.path.write_bytes(legacy_bytes(category="Pop"))

    def test_edit_writes_once_and_leaves_no_temp_files(self) -> None:
        self.assertTrue(C.edit_category(self.path, "Rock"))
        self.assertEqual(storage.read_song(self.path).category, "Rock")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["Song.txt"])

    def test_unchanged_category_does_not_touch_the_file(self) -> None:
        before = self.path.stat().st_mtime_ns
        self.assertFalse(C.edit_category(self.path, "Pop"))
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_failed_edit_keeps_the_original_file(self) -> None:
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            C.edit_category(self.path, "bpm: 5")
        self.path.write_bytes(b"no marker at all")
        with self.assertRaises(ValueError):
            C.edit_category(self.path, "Rock")
        self.assertEqual(self.path.read_bytes(), b"no marker at all")
        self.assertNotEqual(original, b"")

    def test_write_error_leaves_the_song_and_no_stray_temp_file(self) -> None:
        original = self.path.read_bytes()
        with mock.patch("categories.os.replace", side_effect=PermissionError("locked")), \
                mock.patch("categories.time.sleep"):
            with self.assertRaises(PermissionError):
                C.edit_category(self.path, "Rock")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["Song.txt"])

    def test_new_format_files_made_by_the_app_round_trip(self) -> None:
        path = self.tmp / "New.txt"
        storage.write_song(path, storage.SongData(sheet="[ceg] d e", delay_ms=210, category="Pop", bpm=285.7,
                                                  beat_div=4, mode="bpm", speed=1.2, transpose=1, humanize=7, strum=9))
        before = storage.read_song(path)
        C.edit_category(path, "Jazz")
        after = storage.read_song(path)
        self.assertEqual((after.category, after.sheet, after.delay_ms, after.bpm, after.mode, after.speed,
                          after.transpose, after.humanize, after.strum, after.legacy),
                         ("Jazz", before.sheet, before.delay_ms, before.bpm, before.mode, before.speed,
                          before.transpose, before.humanize, before.strum, False))


# --------------------------------------------------------------------------
# Window flows
# --------------------------------------------------------------------------


class CategoryWindowTests(WindowCase):
    def info(self, win, name: str):
        return win._library.get(name)

    def yes(self):
        return mock.patch.object(self.U.QMessageBox, "question", return_value=self.U.QMessageBox.StandardButton.Yes)

    def pick(self, text: str, ok: bool = True):
        return mock.patch.object(self.U, "ask_category", return_value=(text, ok))

    def test_loading_a_song_shows_its_category_and_the_choices(self) -> None:
        win = self.make()
        make_song(self.tmp, "Cat Song", "c d e", category="Jazz")
        win._refresh_tree()
        win.library_panel.select_name("Cat Song")
        win._load_selected()
        self.assertEqual(win.category_combo.currentText(), "Jazz")
        items = [win.category_combo.itemText(i) for i in range(win.category_combo.count())]
        self.assertIn("Jazz", items)
        self.assertIn("General", items)
        self.assertEqual(items, sorted(items, key=str.casefold))

    def test_a_new_song_saves_with_the_typed_category_and_is_grouped(self) -> None:
        win = self.make()
        win.song_name.setText("Brand New")
        win.editor.setPlainText("c d e f")
        self.assertEqual(win.category_combo.currentText(), "General")             # the default
        win.category_combo.setEditText("Rock")
        win._save_new()
        song = storage.read_song(self.tmp / "Brand New.txt")
        self.assertEqual(song.category, "Rock")
        self.assertEqual(win._library.get("Brand New").category, "Rock")
        top = [win.tree.topLevelItem(i).text(0) for i in range(win.tree.topLevelItemCount())]
        self.assertIn("Rock  (1)", top)
        self.assertIn("Rock", [win.category_combo.itemText(i) for i in range(win.category_combo.count())])

    def test_default_category_is_general(self) -> None:
        win = self.make()
        win.song_name.setText("Plain")
        win.editor.setPlainText("c d")
        win._save_new()
        self.assertEqual(storage.read_song(self.tmp / "Plain.txt").category, "General")

    def test_typed_category_reuses_the_existing_spelling(self) -> None:
        win = self.make()
        make_song(self.tmp, "Cat Song", "c d e", category="Jazz")
        win._refresh_tree()
        win.song_name.setText("Another")
        win.editor.setPlainText("c d")
        win.category_combo.setEditText("jazz")
        win._save_new()
        self.assertEqual(storage.read_song(self.tmp / "Another.txt").category, "Jazz")

    def test_update_current_writes_the_edited_category(self) -> None:
        win = self.make()
        target = self.songs[0]
        win.library_panel.select_name(target.stem)
        win._load_selected()
        win.category_combo.setEditText("My Favourites")
        win._update_current()
        self.assertEqual(storage.read_song(target).category, "My Favourites")
        self.assertEqual(win._loaded_category, "My Favourites")
        self.assertEqual(H.list_versions(self.tmp, target.stem)[0].path.read_bytes() != target.read_bytes(), True)

    def test_bad_category_names_block_saving(self) -> None:
        win = self.make()
        win.song_name.setText("Nope")
        win.editor.setPlainText("c d")
        win.category_combo.setEditText("bpm: 5")
        with mock.patch.object(self.U.QMessageBox, "warning") as warn:
            win._save_new()
        warn.assert_called_once()
        self.assertFalse((self.tmp / "Nope.txt").exists())

    def test_set_category_on_existing_songs_changes_only_that_line(self) -> None:
        win = self.make()
        legacy = [p for p in self.songs if storage.read_song(p).legacy]
        self.assertGreaterEqual(len(legacy), 2)
        names = [legacy[0].stem, legacy[1].stem]
        before = {n: (self.tmp / f"{n}.txt").read_bytes() for n in names}
        sheets = {n: storage.read_song(self.tmp / f"{n}.txt").sheet for n in names}
        with self.pick("Jazz"), self.yes() as q:
            win._set_category_for(names)
        self.assertIn("2 song", q.call_args.args[2])
        for n in names:
            path = self.tmp / f"{n}.txt"
            song = storage.read_song(path)
            self.assertEqual((song.category, song.sheet, song.legacy), ("Jazz", sheets[n], True))
            a, b = before[n].split(b"\n"), path.read_bytes().split(b"\n")
            self.assertEqual([i for i, (x, y) in enumerate(zip(a, b)) if x != y], [1])        # only line 2
            versions = H.list_versions(self.tmp, n)
            self.assertEqual(versions[0].path.read_bytes(), before[n])                        # original kept in history
        self.assertEqual(win._library.get(names[0]).category, "Jazz")
        top = [win.tree.topLevelItem(i).text(0) for i in range(win.tree.topLevelItemCount())]
        self.assertIn("Jazz  (2)", top)
        self.assertIn("Moved 2", win.diag.text())

    def test_cancelling_never_touches_a_file(self) -> None:
        win = self.make()
        name = self.songs[0].stem
        before = self.songs[0].read_bytes()
        with self.pick("Jazz", ok=False):
            win._set_category_for([name])
        with self.pick("Jazz"), mock.patch.object(self.U.QMessageBox, "question",
                                                  return_value=self.U.QMessageBox.StandardButton.No):
            win._set_category_for([name])
        self.assertEqual(self.songs[0].read_bytes(), before)
        self.assertEqual(H.list_versions(self.tmp, name), [])

    def test_choosing_the_current_category_changes_nothing(self) -> None:
        win = self.make()
        name = self.songs[0].stem
        current = win._library.get(name).category
        before = self.songs[0].read_bytes()
        with self.pick(current), mock.patch.object(self.U.QMessageBox, "question") as q:
            win._set_category_for([name])
        q.assert_not_called()
        self.assertEqual(self.songs[0].read_bytes(), before)
        self.assertIn("Already in", win.diag.text())

    def test_reserved_names_are_refused_when_setting_a_category(self) -> None:
        win = self.make()
        before = self.songs[0].read_bytes()
        with self.pick("format: 9"), mock.patch.object(self.U.QMessageBox, "warning") as warn:
            win._set_category_for([self.songs[0].stem])
        warn.assert_called_once()
        self.assertEqual(self.songs[0].read_bytes(), before)

    def test_new_category_matching_case_insensitively_joins_the_existing_one(self) -> None:
        win = self.make()
        make_song(self.tmp, "Seed", "c d", category="Jazz")
        win._refresh_tree()
        with self.pick("JAZZ"), self.yes():
            win._set_category_for([self.songs[0].stem])
        self.assertEqual(storage.read_song(self.songs[0]).category, "Jazz")

    def test_rename_category_moves_every_song_in_it(self) -> None:
        win = self.make()
        for n in ("A1", "A2", "A3"):
            make_song(self.tmp, n, "c d e f", category="Old Name")
        make_song(self.tmp, "Other", "c d", category="Keep")
        win._refresh_tree()
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("New Name", True)), self.yes() as q:
            win._rename_category("Old Name")
        self.assertIn("3 song", q.call_args.args[2])
        for n in ("A1", "A2", "A3"):
            self.assertEqual(storage.read_song(self.tmp / f"{n}.txt").category, "New Name")
            self.assertEqual(len(H.list_versions(self.tmp, n)), 1)
        self.assertEqual(storage.read_song(self.tmp / "Other.txt").category, "Keep")
        self.assertNotIn("Old Name", win._category_choices())
        self.assertIn("New Name", win._category_choices())

    def test_rename_into_an_existing_category_merges_and_says_so(self) -> None:
        win = self.make()
        make_song(self.tmp, "M1", "c d", category="Small")
        make_song(self.tmp, "M2", "c d e", category="Big")
        win._refresh_tree()
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("big", True)), self.yes() as q:
            win._rename_category("Small")
        self.assertIn("already exists", q.call_args.args[2])
        self.assertEqual(storage.read_song(self.tmp / "M1.txt").category, "Big")           # existing spelling reused
        self.assertEqual(sorted({win._library.get("M1").category, win._library.get("M2").category}), ["Big"])

    def test_rename_category_can_change_only_the_case(self) -> None:
        win = self.make()
        make_song(self.tmp, "C1", "c d", category="pop")
        win._refresh_tree()
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Pop", True)), self.yes():
            win._rename_category("pop")
        self.assertEqual(storage.read_song(self.tmp / "C1.txt").category, "Pop")

    def test_rename_cancel_or_same_name_does_nothing(self) -> None:
        win = self.make()
        make_song(self.tmp, "C1", "c d", category="Pop")
        win._refresh_tree()
        before = (self.tmp / "C1.txt").read_bytes()
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Pop", True)), \
                mock.patch.object(self.U.QMessageBox, "question") as q:
            win._rename_category("Pop")
        q.assert_not_called()
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Other", False)):
            win._rename_category("Pop")
        self.assertEqual((self.tmp / "C1.txt").read_bytes(), before)
        win._rename_category("A category nobody uses")                                      # no songs: nothing to do

    def test_loaded_song_follows_a_library_category_change(self) -> None:
        win = self.make()
        name = self.songs[0].stem
        win.library_panel.select_name(name)
        win._load_selected()
        with self.pick("Moved Here"), self.yes():
            win._set_category_for([name])
        self.assertEqual(win.category_combo.currentText(), "Moved Here")
        self.assertEqual(win._loaded_category, "Moved Here")

    def test_a_broken_file_is_reported_and_left_alone(self) -> None:
        win = self.make()
        bad = self.tmp / "Broken.txt"
        bad.write_bytes(b"no marker line here")
        win._refresh_tree()
        with self.pick("Jazz"), self.yes(), mock.patch.object(self.U.QMessageBox, "warning") as warn:
            win._set_category_for(["Broken"])
        warn.assert_called_once()
        self.assertEqual(bad.read_bytes(), b"no marker line here")

    def test_original_category_can_be_restored_from_history(self) -> None:
        win = self.make()
        name = self.songs[0].stem
        original = storage.read_song(self.songs[0])
        with self.pick("Temporary"), self.yes():
            win._set_category_for([name])
        version = H.list_versions(self.tmp, name)[0]
        old = H.read_version(version)
        self.assertEqual(old.category, original.category)
        win._restore_version(old, name)
        self.assertEqual(win.category_combo.currentText(), C.normalize_category(original.category))

    def test_category_dialog_lists_existing_categories_and_accepts_new_ones(self) -> None:
        from library_ui import CategoryDialog
        dlg = CategoryDialog(None, "Set category", "Pick", ["Fnaf", "General", "Sad"], "General")
        self.assertEqual([dlg.combo.itemText(i) for i in range(dlg.combo.count())], ["Fnaf", "General", "Sad"])
        self.assertEqual(dlg.text(), "General")
        dlg.combo.setEditText("Brand new")
        self.assertEqual(dlg.text(), "Brand new")
        dlg.ok_btn.click()
        self.assertEqual(dlg.result(), dlg.DialogCode.Accepted)
        dlg2 = CategoryDialog(None, "Set category", "Pick", ["A"], "A")
        dlg2.cancel_btn.click()
        self.assertEqual(dlg2.result(), dlg2.DialogCode.Rejected)

    def test_library_buttons_and_menus_know_about_categories(self) -> None:
        win = self.make()
        panel = win.library_panel
        self.assertFalse(panel.category_btn.isEnabled())
        panel.select_name(self.songs[0].stem)
        self.assertTrue(panel.category_btn.isEnabled())
        seen = []
        panel.action.connect(lambda a, n: seen.append((a, n)))
        with self.pick("x", ok=False):                          # the window opens its dialog; cancel it
            panel.category_btn.click()
        self.assertEqual(seen, [("category", [self.songs[0].stem])])
        headers = [panel.tree.topLevelItem(i) for i in range(panel.tree.topLevelItemCount())]
        self.assertTrue(all(isinstance(h, GroupItem) for h in headers))
        group = headers[0]
        got = []
        panel.categoryAction.connect(lambda k, c: got.append((k, c)))
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("x", False)):
            panel.categoryAction.emit("rename", group.data(0, self.U.Qt.ItemDataRole.UserRole + 2))
        self.assertEqual(got[0][0], "rename")
        panel._select_children(group)
        self.assertEqual(len(panel.selected_names()), group.childCount())


if __name__ == "__main__":
    unittest.main()
