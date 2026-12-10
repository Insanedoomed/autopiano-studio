"""Phase 2 tests: sheet tools, version history, the library model and page, the queue and
setlists, the editor tools, and the HUD hotkey.

Everything that touches files works on a throw-away copy of a few of your songs, never
on the real library. Run with::

    py -3.13 -m unittest discover -v
"""

from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QModelIndex, QPointF, QSettings, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import engine as eng
import history as H
import library as L
import sheet_tools as ST
import storage
from editor_tools import FindBar, SheetEditor, SyntaxLegend, follow_scroll_target, kind_formats
from hud import HudOverlay
from library_ui import HistoryDialog, QueueList, SongItem
from prefs import Prefs
from style import manager
import themes as T

_app = QApplication.instance() or QApplication([])
_app.setStyle("Fusion")

from tests import fixtures  # noqa: E402  (committed fixtures: a public checkout has no user songs)

LIB = fixtures.SONGS_DIR
REAL_SONGS = fixtures.song_files()


def real_sheets() -> list[tuple[str, str]]:
    return [(p.stem, storage.read_song(p).sheet) for p in REAL_SONGS]


def spans_cover_exactly(text: str, dash_rest: bool = False, **kw) -> bool:
    """Every character except line breaks is inside exactly one span."""
    covered = [0] * len(text)
    for s in ST.classify_sheet(text, dash_rest, **kw):
        for i in range(s.start, s.end):
            covered[i] += 1
    return all(c == (0 if ch in "\r\n" else 1) for ch, c in zip(text, covered))


# --------------------------------------------------------------------------
# Sheet tools
# --------------------------------------------------------------------------


class ClassifyTests(unittest.TestCase):
    def kinds(self, text: str, dash_rest: bool = False, **kw) -> list[tuple[str, str, bool]]:
        return [(text[s.start:s.end], s.kind, s.in_chord)
                for s in ST.classify_sheet(text, dash_rest, **kw)]

    def test_basic_kinds(self) -> None:
        got = self.kinds("c C [e g] -")
        self.assertIn(("c", ST.NOTE, False), got)
        self.assertIn(("C", ST.SHARP, False), got)
        self.assertIn(("[", ST.BRACKET, False), got)
        self.assertIn(("e", ST.NOTE, True), got)
        self.assertIn(("]", ST.BRACKET, False), got)
        self.assertIn(("-", ST.DASH, False), got)

    def test_space_is_a_rest_outside_a_chord_but_a_key_inside(self) -> None:
        got = self.kinds("a b[c d]")
        self.assertIn((" ", ST.REST, False), got)
        self.assertIn((" ", ST.AUX, True), got)                 # the space bar is played inside a chord

    def test_dash_follows_the_dash_as_rest_option(self) -> None:
        self.assertEqual(self.kinds("-")[0][1], ST.DASH)
        self.assertEqual(self.kinds("-", dash_rest=True)[0][1], ST.DASH_REST)

    def test_spaces_can_be_separators_in_the_editor(self) -> None:
        self.assertIn((" ", ST.REST, False), self.kinds("a b"))
        self.assertIn((" ", ST.SEPARATOR, False), self.kinds("a b", space_is_separator=True))
        self.assertTrue(spans_cover_exactly("a b [ wx ] 0", space_is_separator=True))

    def test_dots_and_slashes_are_separators_not_steps(self) -> None:
        self.assertIn((".", ST.SEPARATOR, False), self.kinds("a.b"))
        self.assertIn(("/", ST.SEPARATOR, False), self.kinds("a/b"))
        self.assertTrue(spans_cover_exactly("3.0.W.r. [Wx].0"))

    def test_unplayable_and_stray_brackets_are_marked(self) -> None:
        got = self.kinds("a\u00e9b ]c")
        self.assertIn(("\u00e9", ST.BAD, False), got)
        self.assertIn(("]", ST.STRAY, False), got)
        self.assertEqual(self.kinds("[")[0][1], ST.STRAY)

    def test_slash_is_a_separator_and_newlines_are_ignored(self) -> None:
        got = self.kinds("a/b\nc")
        self.assertIn(("/", ST.SEPARATOR, False), got)
        self.assertFalse(any(c == "\n" for c, _k, _i in got))

    def test_a_chord_can_span_lines(self) -> None:
        got = self.kinds("[ab\ncd]")
        inner = [c for c, k, i in got if i]
        self.assertEqual("".join(inner), "abcd")

    def test_aux_keys(self) -> None:
        self.assertEqual(self.kinds("|")[0][1], ST.AUX)
        self.assertEqual(self.kinds("_")[0][1], ST.AUX)

    def test_spans_never_overlap_and_cover_every_kept_character(self) -> None:
        for text in ("", "c d e", "[ab\ncd] x/y z", "\r\n[a", "a]]b", "=== Track ===\n[ceg]"):
            self.assertTrue(spans_cover_exactly(text), repr(text))
        for name, sheet in real_sheets():
            self.assertTrue(spans_cover_exactly(sheet), name)

    def test_classification_agrees_with_the_parser_on_every_real_song(self) -> None:
        """Each chord the parser sees is bracketed in the spans, each rest step is a rest span."""
        for name, sheet in real_sheets()[:20]:
            spans = ST.classify_sheet(sheet)
            bracket_chars = sum(s.end - s.start for s in spans if s.kind == ST.BRACKET)
            chord_tokens = [t for t in eng.tokenize(eng.clean_with_map(sheet)[0]) if t[1] - t[0] >= 2]
            self.assertEqual(bracket_chars, 2 * len(chord_tokens), name)         # a [ and a ] per chord
            rests = sum(s.end - s.start for s in spans if s.kind == ST.REST)
            cleaned = eng.clean_with_map(sheet)[0]
            spaces = sum(1 for a, b in eng.tokenize(cleaned) if b - a == 1 and cleaned[a] == " ")
            self.assertEqual(rests, spaces, name)                                # every rest step is a rest span

    def test_every_kind_is_listed(self) -> None:
        self.assertEqual(len(set(ST.KINDS)), len(ST.KINDS))
        self.assertTrue({ST.NOTE, ST.SHARP, ST.BRACKET, ST.REST, ST.BAD}.issubset(ST.KINDS))


class FormatStepsTests(unittest.TestCase):
    def test_groups_steps_and_keeps_every_character(self) -> None:
        out = ST.format_steps("abcdefgh", 3)
        self.assertEqual(out, "abc\ndef\ngh")
        self.assertEqual(ST.format_steps("[ab] c d e", 2), "[ab] \nc \nd \ne")

    def test_spaces_are_steps_and_are_never_dropped(self) -> None:
        text = "a  b   c"
        out = ST.format_steps(text, 4)
        self.assertEqual(out.replace("\n", ""), text)

    def test_playback_cannot_change_on_the_real_library(self) -> None:
        for name, sheet in real_sheets():
            base_clean = eng.clean_with_map(sheet)[0]
            base_keys = [e.keys for e in eng.parse_sheet(sheet).events]
            for n in (1, 4, 8, 16, 64):
                out = ST.format_steps(sheet, n)
                self.assertEqual(eng.clean_with_map(out)[0], base_clean, (name, n))
                self.assertEqual([e.keys for e in eng.parse_sheet(out).events], base_keys, (name, n))

    def test_lines_hold_exactly_n_steps_except_the_last(self) -> None:
        sheet = real_sheets()[0][1]
        for n in (3, 7):
            lines = ST.format_steps(sheet, n).split("\n")
            counts = [ST.step_count(line) for line in lines]
            self.assertTrue(all(c == n for c in counts[:-1]), n)
            self.assertLessEqual(counts[-1], n)

    def test_is_idempotent_and_replaces_old_line_breaks(self) -> None:
        text = "a b\nc d e\n\nf"
        once = ST.format_steps(text, 4)
        self.assertEqual(ST.format_steps(once, 4), once)
        self.assertEqual(ST.format_steps(text, 4).replace("\n", ""), text.replace("\n", ""))

    def test_slash_separators_stay_where_they_were(self) -> None:
        out = ST.format_steps("/ab/cd/", 2)
        self.assertEqual(out.replace("\n", ""), "/ab/cd/")

    def test_edge_cases(self) -> None:
        self.assertEqual(ST.format_steps("", 4), "")
        self.assertEqual(ST.format_steps("\n\n", 4), "")
        self.assertEqual(ST.format_steps("abc", 0), "a\nb\nc")      # clamps to 1
        self.assertEqual(ST.format_steps("abc", 99), "abc")
        self.assertEqual(ST.format_steps("a\r\nb", 5), "ab")
        self.assertEqual(ST.step_count("[abc] d  e"), 6)            # every space is a step too


class TransposeAndFindTests(unittest.TestCase):
    def test_count_wrapped_only_counts_notes_that_leave_the_range(self) -> None:
        low, high = eng.CHROMATIC[0], eng.CHROMATIC[-1]
        self.assertEqual(ST.count_wrapped(low + high, 1), 1)
        self.assertEqual(ST.count_wrapped(low + high, -1), 1)
        self.assertEqual(ST.count_wrapped(eng.CHROMATIC[30], 1), 0)
        self.assertEqual(ST.count_wrapped("zzz", 0), 0)
        self.assertEqual(ST.count_wrapped("!? [", 5), 0)             # non-piano characters never count

    def test_find_all_and_replace_all(self) -> None:
        self.assertEqual(ST.find_all("aAa", "a"), [(0, 1), (1, 2), (2, 3)])
        self.assertEqual(ST.find_all("aAa", "a", True), [(0, 1), (2, 3)])
        self.assertEqual(ST.find_all("abc", ""), [])
        self.assertEqual(ST.find_all("[a][a]", "[a]"), [(0, 3), (3, 6)])       # regex characters are literal
        self.assertEqual(ST.replace_all("aAa", "a", "x"), ("xxx", 3))
        self.assertEqual(ST.replace_all("aAa", "a", "x", True), ("xAx", 2))
        self.assertEqual(ST.replace_all("abc", "", "x"), ("abc", 0))
        self.assertEqual(ST.replace_all("a.b", ".", "\\1"), ("a\\1b", 1))      # replacement is literal


# --------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------


class HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.song = self.tmp / "Song.txt"
        self.song.write_bytes(b"delay: 150\r\n---MUSIC---\r\n[ceg] d \xe9\r\n")      # CRLF and a stray byte

    def test_snapshot_copies_bytes_exactly_and_never_touches_the_song(self) -> None:
        before = self.song.read_bytes()
        copy = H.snapshot(self.tmp, self.song)
        self.assertIsNotNone(copy)
        self.assertEqual(copy.read_bytes(), before)
        self.assertEqual(self.song.read_bytes(), before)
        self.assertEqual(copy.parent.parent.name, H.HISTORY_DIR)
        self.assertEqual(copy.parent.name, "Song")

    def test_identical_content_is_not_stored_twice(self) -> None:
        self.assertIsNotNone(H.snapshot(self.tmp, self.song))
        self.assertIsNone(H.snapshot(self.tmp, self.song))
        self.song.write_bytes(b"changed")
        self.assertIsNotNone(H.snapshot(self.tmp, self.song))
        self.assertEqual(len(H.list_versions(self.tmp, "Song")), 2)

    def test_keeps_only_the_newest_n(self) -> None:
        t0 = datetime(2026, 1, 1, 12, 0, 0)
        for i in range(8):
            self.song.write_bytes(f"v{i}".encode())
            H.snapshot(self.tmp, self.song, keep=3, now=t0 + timedelta(minutes=i))
        versions = H.list_versions(self.tmp, "Song")
        self.assertEqual(len(versions), 3)
        self.assertEqual([v.path.read_bytes() for v in versions], [b"v7", b"v6", b"v5"])     # newest first

    def test_same_second_snapshots_do_not_collide(self) -> None:
        now = datetime(2026, 5, 5, 5, 5, 5)
        for i in range(4):
            self.song.write_bytes(f"x{i}".encode())
            H.snapshot(self.tmp, self.song, keep=10, now=now)
        self.assertEqual(len(H.list_versions(self.tmp, "Song")), 4)
        self.assertEqual(H.list_versions(self.tmp, "Song")[0].path.read_bytes(), b"x3")

    def test_read_version_parses_like_a_song_file(self) -> None:
        real = REAL_SONGS[0]
        shutil.copy2(real, self.tmp / real.name)
        H.snapshot(self.tmp, self.tmp / real.name)
        song = H.read_version(H.list_versions(self.tmp, real.stem)[0])
        self.assertEqual(song.sheet, storage.read_song(real).sheet)
        self.assertEqual(song.resolved_delay(), storage.read_song(real).resolved_delay())

    def test_missing_file_and_missing_history_are_fine(self) -> None:
        self.assertIsNone(H.snapshot(self.tmp, self.tmp / "nope.txt"))
        self.assertEqual(H.list_versions(self.tmp, "nope"), [])

    def test_history_is_hidden_from_the_song_list(self) -> None:
        H.snapshot(self.tmp, self.song)
        self.assertTrue(H.HISTORY_DIR.startswith("."))
        self.assertEqual(storage.list_songs(self.tmp), ["Song"])

    def test_rename_and_delete_history(self) -> None:
        H.snapshot(self.tmp, self.song)
        H.rename_history(self.tmp, "Song", "Renamed")
        self.assertEqual(len(H.list_versions(self.tmp, "Renamed")), 1)
        self.assertEqual(H.list_versions(self.tmp, "Song"), [])
        H.delete_history(self.tmp, "Renamed")
        self.assertEqual(H.list_versions(self.tmp, "Renamed"), [])

    def test_stray_files_in_the_history_folder_are_ignored(self) -> None:
        H.snapshot(self.tmp, self.song)
        (H.song_dir(self.tmp, "Song") / "notes.txt").write_text("hi")
        (H.song_dir(self.tmp, "Song") / "20260101-120000.bak").write_text("hi")
        self.assertEqual(len(H.list_versions(self.tmp, "Song")), 1)

    def test_clamp_keep(self) -> None:
        self.assertEqual((H.clamp_keep(0), H.clamp_keep(999), H.clamp_keep("x"), H.clamp_keep(5)),
                         (1, 100, H.DEFAULT_KEEP, 5))

    def test_weird_song_names_stay_inside_the_history_folder(self) -> None:
        d = H.song_dir(self.tmp, "../../evil")
        self.assertTrue(str(d.resolve()).startswith(str((self.tmp / H.HISTORY_DIR).resolve())))


# --------------------------------------------------------------------------
# Library model
# --------------------------------------------------------------------------


def make_song(folder: Path, name: str, sheet: str, delay: int = 150, category: str = "General") -> Path:
    path = folder / f"{name}.txt"
    storage.write_song(path, storage.SongData(sheet=sheet, delay_ms=delay, category=category))
    return path


class VariantTests(unittest.TestCase):
    def test_name_rules(self) -> None:
        yes = [("Faded", "Faded-InsaneDoomed"), ("Song", "Song (2)"), ("Song", "Song copy"),
               ("Song", "Song_v2"), ("a b", "A  B"), ("Song", "Song - Easy"),
               ("Erika-German", "Erika-German-InsaneDoomed")]
        no = [("Alone", "Alone Again"), ("Hey", "Hey Kids"), ("Faded", "Fade"), ("A", "B"), ("Blue", "Blueberry")]
        for a, b in yes:
            self.assertTrue(L.is_name_variant(a, b), (a, b))
            self.assertTrue(L.is_name_variant(b, a), (b, a))
        for a, b in no:
            self.assertFalse(L.is_name_variant(a, b), (a, b))

    def test_content_similarity_finds_renamed_copies(self) -> None:
        rng = random.Random(5)
        keys = eng.WHITE_KEYS
        base = "".join(rng.choice(keys) for _ in range(400))
        edited = "".join(rng.choice(keys) if rng.random() < 0.04 else c for c in base)
        other = "".join(random.Random(9).choice(keys) for _ in range(400))
        songs = {"Original": L.shingle_set(base), "Totally different name": L.shingle_set(edited),
                 "Unrelated": L.shingle_set(other)}
        groups = L.variant_groups(songs, songs)
        self.assertEqual([sorted(g) for g in groups], [["Original", "Totally different name"]])

    def test_unrelated_songs_are_not_grouped(self) -> None:
        a = L.shingle_set("qwertyuiop" * 10)
        b = L.shingle_set("asdfghjkl;" * 10)
        self.assertEqual(L.variant_groups(["One", "Two"], {"One": a, "Two": b}), [])
        self.assertEqual(L.variant_groups([], {}), [])
        self.assertEqual(L.jaccard(frozenset(), frozenset({1})), 0.0)

    def test_groups_are_sorted_shortest_name_first(self) -> None:
        g = L.variant_groups(["Faded-X", "Faded", "Faded-Y"], {})
        self.assertEqual(g, [["Faded", "Faded-X", "Faded-Y"]])

    @fixtures.real_library_only
    def test_real_library_groups_are_sensible(self) -> None:
        idx = L.LibraryIndex(fixtures.real_library() or LIB)
        idx.refresh()
        v = idx.variants()
        self.assertIn("7 years old", v)
        self.assertIn("7 years old-InsaneDoomed", v["7 years old"])
        for name, others in v.items():                     # every group member is explained by name or by notes
            for other in others:
                related = L.is_name_variant(name, other) or L.jaccard(idx._shingles[name], idx._shingles[other]) >= 0.55
                chained = any(L.is_name_variant(name, o) or L.is_name_variant(other, o) for o in others)
                self.assertTrue(related or chained, (name, other))
        self.assertGreaterEqual(len({frozenset((n,) + o) for n, o in v.items()}), 5)


class LibraryIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in REAL_SONGS[:6]:
            shutil.copy2(p, self.tmp / p.name)
        self.idx = L.LibraryIndex(self.tmp)

    def test_first_refresh_reads_everything_and_the_second_reads_nothing(self) -> None:
        first = self.idx.refresh()
        self.assertEqual(len(first), 6)
        self.assertEqual(self.idx.refresh(), [])

    def test_info_fields_are_plausible(self) -> None:
        self.idx.refresh()
        for info in self.idx.all():
            self.assertGreater(info.notes, 0)
            self.assertGreater(info.duration_s, 1)
            self.assertGreater(info.bpm, 10)
            self.assertGreaterEqual(info.delay_ms, 1)
            self.assertTrue(info.category)
            self.assertTrue(info.filename.endswith(".txt"))

    def test_refresh_detects_change_add_and_remove(self) -> None:
        self.idx.refresh()
        name = self.idx.names()[0]
        path = self.tmp / f"{name}.txt"
        data = path.read_bytes()
        path.write_bytes(data + b"\r\nq w e")
        extra = make_song(self.tmp, "Brand New", "c d e f g")
        changed = self.idx.refresh()
        self.assertIn(name, changed)
        self.assertIn("Brand New", changed)
        extra.unlink()
        self.assertIn("Brand New", self.idx.refresh())
        self.assertIsNone(self.idx.get("Brand New"))

    def test_scanning_never_modifies_song_files(self) -> None:
        before = {p.name: p.read_bytes() for p in self.tmp.glob("*.txt")}
        self.idx.refresh()
        self.idx.variants()
        self.assertEqual({p.name: p.read_bytes() for p in self.tmp.glob("*.txt")}, before)

    def test_bpm_comes_from_the_header_in_bpm_mode_otherwise_from_the_delay(self) -> None:
        storage.write_song(self.tmp / "Bpm Song.txt", storage.SongData(
            sheet="c d e f", delay_ms=100, bpm=300.0, beat_div=4, mode="bpm"))
        make_song(self.tmp, "Ms Song", "c d e f", delay=250)
        self.idx.refresh()
        self.assertEqual(round(self.idx.get("Bpm Song").bpm), 300)
        self.assertEqual(round(self.idx.get("Ms Song").bpm), round(eng.ms_to_bpm(250, 4)))

    def test_a_legacy_song_is_read_at_a_musical_division(self) -> None:
        (self.tmp / "Old Tune.txt").write_bytes(
            b"220\r\nGeneral\r\nNone\r\n---MUSIC---\r\nu u u u")
        self.idx.refresh()
        self.assertAlmostEqual(self.idx.get("Old Tune").bpm, eng.ms_to_bpm(220, 8), places=2)
        self.assertEqual(self.idx.get("Old Tune").beat_div, 8)

    def test_a_fast_song_saved_at_the_wrong_division_shows_its_real_bpm(self) -> None:
        storage.write_song(self.tmp / "Rush Like.txt", storage.SongData(
            sheet="u u u u", delay_ms=95, bpm=631.58, beat_div=4, mode="ms"))
        self.idx.refresh()
        self.assertAlmostEqual(self.idx.get("Rush Like").bpm, eng.ms_to_bpm(95, 16), places=2)

    def test_a_bpm_song_whose_bpm_is_a_step_rate_is_relabelled(self) -> None:
        storage.write_song(self.tmp / "Fast Exact.txt", storage.SongData(
            sheet="u u u u", delay_ms=115, bpm=519.5, beat_div=4, mode="bpm"))
        self.idx.refresh()
        info = self.idx.get("Fast Exact")
        self.assertAlmostEqual(info.bpm, eng.ms_to_bpm(115, 16), places=2)
        self.assertEqual(info.beat_div, 16)

    def test_a_tempo_change_at_the_start_sets_the_library_bpm_and_length(self) -> None:
        storage.write_song(self.tmp / "Marked Start.txt", storage.SongData(
            sheet="a b c d", delay_ms=141, bpm=212.0, beat_div=8, mode="ms",
            extras={"marks": "t@0=106"}))
        self.idx.refresh()
        info = self.idx.get("Marked Start")
        self.assertAlmostEqual(info.bpm, 106.0, places=2)
        st = eng.PlaySettings(delay_ms=141, humanize_on=False, strum_on=False, fatigue_on=False,
                              tempo_changes=((0, eng.bpm_to_ms(106, 8)),))
        expected = eng.estimate_duration_s(eng.parse_sheet("a b c d"), st)
        self.assertAlmostEqual(info.duration_s, expected, places=1)

    def test_unreadable_file_is_reported_not_fatal(self) -> None:
        self.idx.refresh()
        with mock.patch("library.read_info", side_effect=OSError("denied")):
            (self.tmp / "Another.txt").write_text("a b c")
            self.idx.refresh()
        self.assertTrue(self.idx.problems)
        self.assertEqual(len(self.idx.all()), 6)

    def test_legacy_flag(self) -> None:
        self.idx.refresh()
        self.assertTrue(any(i.legacy for i in self.idx.all()))
        make_song(self.tmp, "Newer", "a b c")
        self.idx.refresh()
        self.assertFalse(self.idx.get("Newer").legacy)


class LibraryStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_favorites_toggle_case_insensitively(self) -> None:
        s = L.LibraryState(self.tmp / L.STATE_FILE)
        self.assertTrue(s.toggle_favorite("Faded"))
        self.assertTrue(s.is_favorite("faded"))
        self.assertFalse(s.toggle_favorite("FADED"))
        self.assertEqual(s.favorites, [])
        s.set_favorite("A", True)
        s.set_favorite("a", True)
        self.assertEqual(len(s.favorites), 1)

    def test_recents_are_newest_first_unique_and_capped(self) -> None:
        s = L.LibraryState(self.tmp / L.STATE_FILE)
        for i in range(L.RECENT_MAX + 5):
            s.touch_recent(f"Song {i}", now=1000.0 + i)
        self.assertEqual(len(s.recents), L.RECENT_MAX)
        self.assertEqual(s.recents[0][0], f"Song {L.RECENT_MAX + 4}")
        s.touch_recent("song 10", now=5000.0)
        self.assertEqual(s.recents[0], ("song 10", 5000.0))
        self.assertEqual(sum(1 for n, _t in s.recents if n.casefold() == "song 10"), 1)
        self.assertEqual(s.last_played("SONG 10"), 5000.0)
        self.assertIsNone(s.last_played("never"))

    def test_round_trip_through_the_file(self) -> None:
        s = L.LibraryState(self.tmp / L.STATE_FILE)
        s.set_favorite("Faded", True)
        s.touch_recent("Creep", now=123.0)
        s.save()
        again = L.LibraryState.load(self.tmp)
        self.assertEqual(again.favorites, ["Faded"])
        self.assertEqual(again.recents, [("Creep", 123.0)])
        self.assertEqual(json.loads((self.tmp / L.STATE_FILE).read_text())["format"], "autopiano-library")

    def test_corrupt_or_odd_files_give_an_empty_state(self) -> None:
        path = self.tmp / L.STATE_FILE
        for text in ("{nope", "[]", '{"favorites": 5, "recents": "x"}', '{"favorites": [1, "ok"], "recents": [{"x": 1}, 5]}'):
            path.write_text(text, encoding="utf-8")
            s = L.LibraryState.load(self.tmp)
            self.assertIsInstance(s.favorites, list)
            self.assertLessEqual(len(s.recents), 0)
        self.assertEqual(L.LibraryState.load(self.tmp).favorites, ["ok"])
        self.assertEqual(L.LibraryState.load(self.tmp / "missing").favorites, [])

    def test_rename_and_remove_update_both_lists(self) -> None:
        s = L.LibraryState(self.tmp / L.STATE_FILE)
        s.set_favorite("Old", True)
        s.touch_recent("Old", now=1.0)
        s.rename("old", "New")
        self.assertEqual((s.favorites, [n for n, _t in s.recents]), (["New"], ["New"]))
        s.remove("NEW")
        self.assertEqual((s.favorites, s.recents), ([], []))

    def test_an_empty_state_writes_no_file(self) -> None:
        s = L.LibraryState(self.tmp / L.STATE_FILE)
        s.save()
        self.assertFalse((self.tmp / L.STATE_FILE).exists())
        s.set_favorite("x", True)
        s.save()
        self.assertTrue((self.tmp / L.STATE_FILE).exists())
        s.set_favorite("x", False)
        s.save()                                             # an existing file is still updated (now empty)
        self.assertEqual(L.LibraryState.load(self.tmp).favorites, [])

    def test_save_failure_is_silent(self) -> None:
        s = L.LibraryState(self.tmp / "no" / "such" / L.STATE_FILE)
        s.set_favorite("x", True)
        s.save()                                             # best effort, must not raise


class SetlistTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_save_load_list_delete(self) -> None:
        L.save_setlist(self.tmp, "Friday Night", ["B", "A", "C"])
        L.save_setlist(self.tmp, "alpha", ["X"])
        self.assertEqual(L.list_setlists(self.tmp), ["alpha", "Friday Night"])
        self.assertEqual(L.load_setlist(self.tmp, "Friday Night"), ["B", "A", "C"])          # order kept
        self.assertTrue(L.delete_setlist(self.tmp, "alpha"))
        self.assertFalse(L.delete_setlist(self.tmp, "alpha"))
        self.assertEqual(L.list_setlists(self.tmp), ["Friday Night"])

    def test_bad_files_raise_clear_errors(self) -> None:
        folder = self.tmp / L.SETLIST_DIR
        folder.mkdir()
        (folder / "bad.json").write_text("{x", encoding="utf-8")
        (folder / "nolist.json").write_text('{"songs": 5}', encoding="utf-8")
        for name, needle in (("bad", "JSON"), ("nolist", "songs"), ("missing", "read")):
            with self.assertRaises(ValueError, msg=name) as ctx:
                L.load_setlist(self.tmp, name)
            self.assertIn(needle, str(ctx.exception))

    def test_non_string_entries_are_dropped(self) -> None:
        folder = self.tmp / L.SETLIST_DIR
        folder.mkdir()
        (folder / "mixed.json").write_text('{"songs": ["a", 5, "", null, "b"]}', encoding="utf-8")
        self.assertEqual(L.load_setlist(self.tmp, "mixed"), ["a", "b"])

    def test_names_are_made_file_safe(self) -> None:
        path = L.save_setlist(self.tmp, 'a/b:c?', ["x"])
        self.assertEqual(path.parent.name, L.SETLIST_DIR)
        self.assertNotIn("/", path.name)
        self.assertEqual(L.load_setlist(self.tmp, 'a/b:c?'), ["x"])


class FilterSortTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        make_song(self.tmp, "Alpha", "c d e f g a b", delay=100, category="Pop")
        make_song(self.tmp, "Beta", "c d e f g a b c d e f g", delay=300, category="Rock")
        make_song(self.tmp, "Beta-Remix", "c d e f g a b c d e f g", delay=200, category="Rock")
        make_song(self.tmp, "Gamma", "q w e r t y u i o p", delay=150, category="pop")
        self.idx = L.LibraryIndex(self.tmp)
        self.idx.refresh()
        self.state = L.LibraryState(self.tmp / L.STATE_FILE)
        self.state.set_favorite("Gamma", True)
        self.state.touch_recent("Beta", now=time.time())
        self.v = self.idx.variants()

    def names(self, infos) -> list[str]:
        return [i.name for i in infos]

    def test_search_matches_every_word_in_name_or_category(self) -> None:
        f = lambda q, m="all": self.names(L.filter_infos(self.idx.all(), q, m, self.state, self.v))
        self.assertEqual(f("beta"), ["Beta", "Beta-Remix"])
        self.assertEqual(f("rock beta remix"), ["Beta-Remix"])
        self.assertEqual(f("POP"), ["Alpha", "Gamma"])                    # category match, case-insensitive
        self.assertEqual(f("zzz"), [])
        self.assertEqual(len(f("")), 4)

    def test_mode_filters(self) -> None:
        f = lambda m: self.names(L.filter_infos(self.idx.all(), "", m, self.state, self.v))
        self.assertEqual(f("favorites"), ["Gamma"])
        self.assertEqual(f("recent"), ["Beta"])
        self.assertEqual(f("variants"), ["Beta", "Beta-Remix"])

    def test_sorting_by_every_column(self) -> None:
        s = lambda col, desc=False: self.names(L.sort_infos(self.idx.all(), col, desc, self.state, self.v))
        self.assertEqual(s("name"), ["Alpha", "Beta", "Beta-Remix", "Gamma"])
        self.assertEqual(s("name", True), ["Gamma", "Beta-Remix", "Beta", "Alpha"])
        self.assertEqual(s("delay")[0], "Alpha")
        self.assertEqual(s("delay", True)[0], "Beta")
        self.assertEqual(s("notes", True)[-1], "Alpha")
        self.assertEqual(s("fav")[0], "Gamma")
        self.assertEqual(s("played", True)[0], "Beta")
        self.assertEqual(s("variants", True)[:2], ["Beta", "Beta-Remix"])
        self.assertEqual(len(s("time")), 4)
        self.assertEqual(len(s("category")), 4)
        self.assertEqual(len(s("bpm")), 4)

    def test_grouping_by_category_is_case_sensitive_but_alphabetical(self) -> None:
        groups = L.group_by_category(L.sort_infos(self.idx.all(), "name", False, self.state, self.v))
        self.assertEqual([g for g, _ in groups], ["Pop", "pop", "Rock"])
        self.assertEqual([[i.name for i in songs] for _g, songs in groups], [["Alpha"], ["Gamma"], ["Beta", "Beta-Remix"]])

    def test_relative_time(self) -> None:
        now = time.time()                       # a real clock: Windows cannot format 1970 dates
        self.assertEqual(L.relative_time(None, now), "")
        self.assertEqual(L.relative_time(now - 10, now), "just now")
        self.assertEqual(L.relative_time(now - 600, now), "10 min ago")
        self.assertEqual(L.relative_time(now - 7200, now), "2 h ago")
        self.assertEqual(L.relative_time(now - 2 * 86400, now), "2 d ago")
        self.assertRegex(L.relative_time(now - 30 * 86400, now), r"^[A-Z][a-z]{2} \d\d$")

    def test_relative_time_survives_pre_1970_and_junk_timestamps(self) -> None:
        now = time.time()
        self.assertEqual(L.relative_time(0, now), "")
        self.assertEqual(L.relative_time(-1_592_000.0, now), "")     # 1970-01-12 minus 30 days
        self.assertEqual(L.relative_time("not a number", now), "")
        self.assertEqual(L.relative_time(now + 86400, now), "just now")  # clock jumped back
        self.assertEqual(L.relative_time(now - 30 * 86400, float("nan")), "")


class PrefsPhase2Tests(unittest.TestCase):
    def test_notation_spaces_preference_is_remembered(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "p.ini")
        p = Prefs(QSettings(path, QSettings.Format.IniFormat))
        self.assertFalse(p.notation_spaces)
        p.notation_spaces = True
        again = Prefs(QSettings(path, QSettings.Format.IniFormat))
        self.assertTrue(again.notation_spaces)                    # survives a restart

    def test_notation_dash_is_on_by_default_and_remembered(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "p.ini")
        p = Prefs(QSettings(path, QSettings.Format.IniFormat))
        self.assertTrue(p.notation_dash)
        p.notation_dash = False
        again = Prefs(QSettings(path, QSettings.Format.IniFormat))
        self.assertFalse(again.notation_dash)                     # survives a restart

    def test_new_preferences_validate(self) -> None:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s = QSettings(os.path.join(tmp, "p.ini"), QSettings.Format.IniFormat)
        p = Prefs(s)
        self.assertEqual((p.history_keep, p.library_group, p.library_filter, p.format_steps), (10, True, 0, 8))
        self.assertEqual(p.library_sort(), ("name", False))
        p.history_keep, p.library_group, p.library_filter, p.format_steps = 500, False, 9, 0
        p.set_library_sort("notes", True)
        self.assertEqual((p.history_keep, p.library_group, p.library_filter, p.format_steps), (100, False, 3, 1))
        self.assertEqual(p.library_sort(), ("notes", True))
        s.setValue("library/sort_key", "bogus")
        s.setValue("library/history_keep", "x")
        self.assertEqual((p.library_sort()[0], p.history_keep), ("name", 10))


# --------------------------------------------------------------------------
# Window: library page, queue, setlists, history, editor tools, hotkey
# --------------------------------------------------------------------------


class WindowCase(unittest.TestCase):
    def setUp(self) -> None:
        import ui as U
        self.U = U
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.songs = []
        for p in REAL_SONGS[:6]:
            shutil.copy2(p, self.tmp / p.name)
            self.songs.append(self.tmp / p.name)
        self.ini = str(self.tmp / "s.ini")
        self.wins: list = []
        patcher = mock.patch.object(U.MainWindow, "_screen_avail", lambda self: (2560, 1440))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._close_all)

    def _close_all(self) -> None:
        from PySide6.QtCore import QEvent
        for win in self.wins:
            win.close()
            for obj in (win.mini, win.hud, win):
                obj.deleteLater()
        self.wins.clear()
        _app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        manager.configure(T.THEMES[0], scale=1.0, density=1.0, radius=6, animations=False)

    def make(self):
        settings = QSettings(self.ini, QSettings.Format.IniFormat)
        settings.setValue("appearance/animations", False)
        self.backend = eng.RecordingInput()
        engine = eng.Engine(self.backend, eng.EngineSignals())
        win = self.U.MainWindow(engine, HudOverlay(), self.tmp, settings, None)
        self.wins.append(win)
        self.engine, self.settings = engine, settings
        return win

    @staticmethod
    def pump(n: int = 3) -> None:
        for _ in range(n):
            _app.processEvents()

    def wait_stopped(self, timeout: float = 8.0) -> None:
        end = time.time() + timeout
        while self.engine.state != eng.STOPPED and time.time() < end:
            self.pump()
            time.sleep(0.01)
        self.pump(3)

    def names_in_table(self, win) -> list[str]:
        out: list[str] = []
        def walk(parent):
            for k in range(parent.childCount()):
                c = parent.child(k)
                if isinstance(c, SongItem):
                    out.append(c.data(1, Qt.ItemDataRole.UserRole + 2))
                walk(c)
        walk(win.tree.invisibleRootItem())
        return out


class LibraryPageTests(WindowCase):
    def test_table_lists_every_song_with_columns(self) -> None:
        win = self.make()
        self.assertEqual(sorted(self.names_in_table(win)), sorted(p.stem for p in self.songs))
        self.assertEqual(win.library_panel.count_label.text(), "6 songs")
        self.assertEqual(win.tree.columnCount(), 9)
        item = next(i for i in self._song_items(win))
        self.assertTrue(item.text(3).isdigit())                      # delay
        self.assertRegex(item.text(6), r"^\d+:\d\d$")                # duration

    def _song_items(self, win):
        stack = [win.tree.invisibleRootItem()]
        while stack:
            node = stack.pop()
            for k in range(node.childCount()):
                c = node.child(k)
                if isinstance(c, SongItem):
                    yield c
                stack.append(c)

    def test_grouping_by_category_header(self) -> None:
        win = self.make()
        make_song(self.tmp, "Rocker", "c d e", category="Rock")
        make_song(self.tmp, "Rocker2", "c d e f", category="Rock")
        win._refresh_tree()
        top = [win.tree.topLevelItem(i).text(0) for i in range(win.tree.topLevelItemCount())]
        self.assertTrue(any(t.startswith("Rock  (2)") for t in top), top)
        self.assertEqual(top, sorted(top, key=str.casefold))
        win.library_panel.group_toggle.setChecked(False)
        self.assertTrue(all(isinstance(win.tree.topLevelItem(i), SongItem) for i in range(win.tree.topLevelItemCount())))
        self.assertTrue(win.tree.isColumnHidden(2) is False)         # category column returns when flat

    def test_search_box_filters_live(self) -> None:
        win = self.make()
        target = self.songs[2].stem
        win.library_panel.search.setText(target.lower()[:4])
        shown = self.names_in_table(win)
        self.assertIn(target, shown)
        self.assertLess(len(shown), 6 + 1)
        win.library_panel.search.setText("zzzzzzzz")
        self.assertEqual(self.names_in_table(win), [])
        self.assertIn("0 of 6", win.library_panel.count_label.text())
        win.library_panel.search.setText("")
        self.assertEqual(len(self.names_in_table(win)), 6)

    def test_filters_favorites_recent_and_variants(self) -> None:
        win = self.make()
        make_song(self.tmp, "Zed", "q w e r t y u")
        make_song(self.tmp, "Zed-Alt", "q w e r t y u i")
        win._refresh_tree()
        panel = win.library_panel
        win._lib_state.set_favorite(self.songs[0].stem, True)
        win._lib_state.touch_recent(self.songs[1].stem)
        panel.rebuild()
        pre_existing = sorted(win._library.variants())                  # the copied songs may contain variants too
        self.assertIn("Zed", pre_existing)
        for idx, expected in ((1, [self.songs[0].stem]), (2, [self.songs[1].stem]), (3, pre_existing)):
            panel.filter_seg.setCurrentIndex(idx)
            self.assertEqual(sorted(self.names_in_table(win)), sorted(expected), idx)
        panel.filter_seg.setCurrentIndex(0)
        self.assertFalse(win.tree.isColumnHidden(7))
        self.assertTrue(win.tree.isColumnHidden(8))                  # "Played" only shows for Recent
        panel.filter_seg.setCurrentIndex(2)
        self.assertFalse(win.tree.isColumnHidden(8))

    def test_sorting_by_a_column_header(self) -> None:
        win = self.make()
        win.library_panel.group_toggle.setChecked(False)
        win.library_panel.set_sort("notes", True)
        notes = [int(i.text(5)) for i in self._song_items(win)]
        self.assertEqual(notes, sorted(notes, reverse=True))
        win.library_panel.set_sort("delay", False)
        delays = [int(i.text(3)) for i in self._song_items(win)]
        self.assertEqual(delays, sorted(delays))
        self.assertEqual(win.library_panel.sort_state(), ("delay", False))

    def test_multi_select_and_actions(self) -> None:
        win = self.make()
        panel = win.library_panel
        win.tree.selectAll()
        names = panel.selected_names()
        self.assertEqual(sorted(names), sorted(p.stem for p in self.songs))
        self.assertEqual(panel.selected_label.text(), "6 selected")
        self.assertFalse(panel.load_btn.isEnabled())                  # load / rename / history need exactly one
        self.assertFalse(panel.rename_btn.isEnabled())
        self.assertTrue(panel.queue_btn.isEnabled() and panel.delete_btn.isEnabled())
        panel.queue_btn.click()
        self.assertEqual(win._queue, names)
        win.tree.clearSelection()
        self.assertEqual(panel.selected_label.text(), "")
        self.assertFalse(panel.queue_btn.isEnabled())

    def test_favorites_toggle_from_the_star_and_survive_restart(self) -> None:
        win = self.make()
        name = self.songs[0].stem
        item = next(i for i in self._song_items(win) if i.data(1, Qt.ItemDataRole.UserRole + 2) == name)
        win.tree.itemClicked.emit(item, 0)                            # click on the star column
        self.assertTrue(win._lib_state.is_favorite(name))
        self.assertTrue((self.tmp / L.STATE_FILE).exists())
        again = self.make()
        self.assertTrue(again._lib_state.is_favorite(name))
        again.library_panel.select_name(name)
        again.library_panel.fav_btn.click()                           # all selected are favorites -> unfavorite
        self.assertFalse(again._lib_state.is_favorite(name))

    def test_view_choices_are_remembered(self) -> None:
        win = self.make()
        win.library_panel.group_toggle.setChecked(False)
        win.library_panel.filter_seg.setCurrentIndex(3)
        win.library_panel.set_sort("time", True)
        self.settings.sync()
        again = self.make()
        self.assertFalse(again.library_panel.group_toggle.isChecked())
        self.assertEqual(again.library_panel.filter_seg.currentIndex(), 3)
        self.assertEqual(again.library_panel.sort_state(), ("time", True))

    def test_loading_updates_recents_and_never_touches_the_file(self) -> None:
        win = self.make()
        target = self.songs[0]
        before = target.read_bytes()
        win.library_panel.select_name(target.stem)
        win.library_panel.load_btn.click()
        self.assertEqual(win._lib_state.recents[0][0], target.stem)
        self.assertEqual(win.song_name.text(), target.stem)
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue((self.tmp / L.STATE_FILE).exists())
        self.assertEqual(sorted(p.name for p in self.tmp.glob("*.txt")), sorted(p.name for p in self.songs))

    def test_loading_a_bpm_song_restores_the_exact_bpm_mode(self) -> None:
        win = self.make()
        storage.write_song(self.tmp / "Exact Song.txt", storage.SongData(
            sheet="c d e", delay_ms=100, bpm=93.0, beat_div=8, mode="bpm"))
        win._refresh_tree()
        win.library_panel.select_name("Exact Song")
        win.library_panel.load_btn.click()
        self.pump()
        self.assertEqual((win._mode, win.div_combo.currentText()), ("bpm", "8"))
        st = win._settings_from_ui()
        self.assertTrue(st.tempo_exact)
        self.assertEqual(st.delay_ms, eng.bpm_to_ms(93.0, 8))

    def test_rename_keeps_bytes_and_updates_everything(self) -> None:
        win = self.make()
        old = self.songs[1]
        data = old.read_bytes()
        name = old.stem
        win.library_panel.select_name(name)
        win.library_panel.load_btn.click()
        win._lib_state.set_favorite(name, True)
        win.queue_panel.add([name])
        H.snapshot(self.tmp, old)
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Brand New Name", True)):
            win._rename_song(name)
        new = self.tmp / "Brand New Name.txt"
        self.assertTrue(new.exists() and not old.exists())
        self.assertEqual(new.read_bytes(), data)                       # only the name changed
        self.assertTrue(win._lib_state.is_favorite("Brand New Name"))
        self.assertEqual(win._queue, ["Brand New Name"])
        self.assertEqual(win._loaded_filename, "Brand New Name.txt")
        self.assertEqual(win.song_name.text(), "Brand New Name")
        self.assertEqual(len(H.list_versions(self.tmp, "Brand New Name")), 1)
        self.assertIn("Brand New Name", self.names_in_table(win))
        self.assertNotIn(name, self.names_in_table(win))

    def test_rename_refuses_collisions_and_bad_names(self) -> None:
        win = self.make()
        a, b = self.songs[0].stem, self.songs[1].stem
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=(b, True)), \
                mock.patch.object(self.U.QMessageBox, "warning") as warn:
            win._rename_song(a)
        warn.assert_called_once()
        self.assertTrue(self.songs[0].exists())
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("   ", True)), \
                mock.patch.object(self.U.QMessageBox, "warning") as warn:
            win._rename_song(a)
        self.assertTrue(self.songs[0].exists())
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("x", False)):
            win._rename_song(a)
        self.assertTrue(self.songs[0].exists())

    def test_delete_several_songs_at_once(self) -> None:
        win = self.make()
        doomed = [self.songs[0].stem, self.songs[1].stem]
        win.queue_panel.add(doomed)
        win._lib_state.set_favorite(doomed[0], True)
        with mock.patch.object(self.U.QMessageBox, "question", return_value=self.U.QMessageBox.StandardButton.Yes) as q:
            win._delete_songs(doomed)
        self.assertIn("2 songs", q.call_args.args[2])
        self.assertFalse(self.songs[0].exists() or self.songs[1].exists())
        self.assertTrue(self.songs[2].exists())
        self.assertEqual(win._queue, [])
        self.assertFalse(win._lib_state.is_favorite(doomed[0]))
        self.assertEqual(len(self.names_in_table(win)), 4)
        with mock.patch.object(self.U.QMessageBox, "question", return_value=self.U.QMessageBox.StandardButton.No):
            win._delete_songs([self.songs[2].stem])
        self.assertTrue(self.songs[2].exists())


H = H   # noqa: PLW0127 (history is used by the tests above)


class QueueTests(WindowCase):
    def test_queue_is_visible_and_numbered_with_total_time(self) -> None:
        win = self.make()
        names = [p.stem for p in self.songs[:3]]
        win.queue_panel.add(names)
        self.assertEqual(win._queue, names)
        self.assertEqual(win.queue_panel.list.count(), 3)
        self.assertTrue(win.queue_panel.list.item(0).text().startswith("1.  " + names[0]))
        self.assertIn("3 songs", win.queue_panel.summary.text())
        self.assertIn("about", win.queue_panel.summary.text())
        self.assertIn("Queue 3", win.diag.text())
        self.assertTrue(win.queue_panel.play_btn.isEnabled())

    def test_drag_reorder_changes_the_play_order(self) -> None:
        win = self.make()
        names = [p.stem for p in self.songs[:4]]
        win.queue_panel.add(names)
        win.queue_panel.list.model().moveRow(QModelIndex(), 0, QModelIndex(), 4)      # what a drag-and-drop does
        self.pump()
        self.assertEqual(win._queue, names[1:] + names[:1])
        self.assertTrue(win.queue_panel.list.item(3).text().startswith("4.  " + names[0]))   # renumbered

    def test_songs_can_be_dropped_in_from_the_library_table(self) -> None:
        win = self.make()
        win.queue_panel.add([self.songs[0].stem])
        win.library_panel.select_name(self.songs[3].stem)

        class Drop:
            def __init__(self, source): self._s, self.accepted = source, False
            def source(self): return self._s
            def position(self): return QPointF(2, 2)
            def acceptProposedAction(self): self.accepted = True

        ev = Drop(win.tree)
        win.queue_panel.list.dropEvent(ev)
        self.assertTrue(ev.accepted)
        self.assertEqual(win._queue, [self.songs[3].stem, self.songs[0].stem])       # dropped at the row under the cursor

    def test_remove_clear_and_shuffle(self) -> None:
        win = self.make()
        names = [p.stem for p in self.songs[:5]]
        win.queue_panel.add(names)
        win.queue_panel.list.item(1).setSelected(True)
        win.queue_panel.list.item(3).setSelected(True)
        win.queue_panel.remove_btn.click()
        self.assertEqual(win._queue, [names[0], names[2], names[4]])
        win.queue_panel.shuffle(random.Random(3))
        self.assertEqual(sorted(win._queue), sorted([names[0], names[2], names[4]]))
        win.queue_panel.shuffle(random.Random(3))
        again = win._queue
        win.queue_panel.clear_btn.click()
        self.assertEqual(win._queue, [])
        self.assertFalse(win.queue_panel.play_btn.isEnabled())
        self.assertIn("empty", win.queue_panel.summary.text())
        self.assertEqual(len(again), 3)

    def test_shuffle_is_a_permutation_that_can_change_the_order(self) -> None:
        win = self.make()
        names = [p.stem for p in self.songs[:6]]
        orders = set()
        for seed in range(12):
            win.queue_panel.set_names(names)
            win.queue_panel.shuffle(random.Random(seed))
            self.assertEqual(sorted(win._queue), sorted(names))
            orders.add(tuple(win._queue))
        self.assertGreater(len(orders), 3)

    def test_setlists_save_load_delete_through_the_window(self) -> None:
        win = self.make()
        names = [p.stem for p in self.songs[:3]]
        win.queue_panel.add(names)
        with mock.patch.object(self.U.QInputDialog, "getText", return_value=("Friday set", True)):
            win._setlist_save()
        self.assertEqual(L.list_setlists(self.tmp), ["Friday set"])
        self.assertEqual(win.queue_panel.setlist_combo.currentText(), "Friday set")
        win._queue_clear()
        self.assertEqual(win._queue, [])
        win.queue_panel.load_btn.click()
        self.assertEqual(win._queue, names)
        with mock.patch.object(self.U.QMessageBox, "question", return_value=self.U.QMessageBox.StandardButton.Yes):
            win.queue_panel.delete_btn.click()
        self.assertEqual(L.list_setlists(self.tmp), [])
        self.assertFalse(win.queue_panel.load_btn.isEnabled())

    def test_loading_a_setlist_skips_missing_songs(self) -> None:
        win = self.make()
        L.save_setlist(self.tmp, "Old", [self.songs[0].stem, "Gone Song", self.songs[1].stem])
        win._setlist_load("Old")
        self.assertEqual(win._queue, [self.songs[0].stem, self.songs[1].stem])
        self.assertIn("1 missing", win.diag.text())

    def test_saving_an_empty_queue_does_nothing(self) -> None:
        win = self.make()
        with mock.patch.object(self.U.QInputDialog, "getText") as ask:
            win._setlist_save()
        ask.assert_not_called()
        self.assertEqual(L.list_setlists(self.tmp), [])

    def test_playing_the_queue_marks_the_current_row(self) -> None:
        win = self.make()
        names = [p.stem for p in self.songs[:3]]
        win.queue_panel.add(names)
        st = win._settings_from_ui()
        plan = eng.build_plan(eng.parse_sheet("c d"), st, "x")
        win._on_started(eng.PlayInfo(names[1], plan, st, 1, 3, False))
        self.assertEqual(win.queue_panel._playing, 1)
        self.assertTrue(win.queue_panel.list.item(1).font().bold())
        self.assertFalse(win.queue_panel.list.item(0).font().bold())
        self.assertEqual(win._lib_state.recents[0][0], names[1])       # queue tracks count as recently played
        win._reset_play_ui()
        self.assertEqual(win.queue_panel._playing, -1)

    def test_play_queue_sends_keys_for_each_song_in_order(self) -> None:
        win = self.make()
        make_song(self.tmp, "Q One", "c", delay=20)
        make_song(self.tmp, "Q Two", "d", delay=20)
        win._refresh_tree()
        win.queue_panel.set_names(["Q One", "Q Two"])
        win.play_queue()
        self.wait_stopped()
        downs = [ch for _t, kind, ch in self.backend.log if kind == "down"]
        self.assertEqual(downs[:2], ["c", "d"])

    def test_queue_tracks_keep_their_own_timing_mode(self) -> None:
        win = self.make()
        storage.write_song(self.tmp / "Q Exact.txt", storage.SongData(
            sheet="c", delay_ms=100, bpm=150.0, beat_div=4, mode="bpm"))
        make_song(self.tmp, "Q Loose", "d", delay=100)
        win._refresh_tree()
        win.queue_panel.set_names(["Q Exact", "Q Loose"])
        started: list[eng.Job] = []
        with mock.patch.object(win._engine, "start",
                               side_effect=lambda jobs, repeat=False: started.extend(jobs) or True):
            win.play_queue()
        self.assertEqual([job.settings.tempo_exact for job in started], [True, False])


# --------------------------------------------------------------------------
# Version history through the window
# --------------------------------------------------------------------------


class WindowHistoryTests(WindowCase):
    def test_update_current_keeps_the_original_legacy_file_in_history(self) -> None:
        win = self.make()
        target = self.songs[0]
        original = target.read_bytes()
        win.library_panel.select_name(target.stem)
        win._load_selected()
        win.editor.replace_text(win.editor.toPlainText() + " q w")
        win._update_current()
        versions = H.list_versions(self.tmp, target.stem)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0].path.read_bytes(), original)       # the AHK file is recoverable, byte for byte
        self.assertNotEqual(target.read_bytes(), original)
        self.assertTrue((self.tmp / H.HISTORY_DIR).is_dir())

    def test_save_new_over_an_existing_file_snapshots_it_first(self) -> None:
        win = self.make()
        name = self.songs[1].stem
        before = self.songs[1].read_bytes()
        win.song_name.setText(name)
        win.editor.setPlainText("c d e")
        with mock.patch.object(self.U.QMessageBox, "question", return_value=self.U.QMessageBox.StandardButton.Yes):
            win._save_new()
        self.assertEqual(H.list_versions(self.tmp, name)[0].path.read_bytes(), before)
        win.song_name.setText("A Brand New Song")
        win._save_new()                                                  # a new file has no earlier version
        self.assertEqual(H.list_versions(self.tmp, "A Brand New Song"), [])

    def test_only_the_configured_number_of_versions_is_kept(self) -> None:
        win = self.make()
        win.history_spin.setValue(2)
        self.assertEqual(Prefs(self.settings).history_keep, 2)
        target = self.songs[0]
        win.library_panel.select_name(target.stem)
        win._load_selected()
        for i in range(5):
            win.editor.replace_text(f"c d e f g {'a' * (i + 1)}")
            win._update_current()
            time.sleep(0.02)
        self.assertEqual(len(H.list_versions(self.tmp, target.stem)), 2)

    def test_restore_loads_the_old_version_into_the_editor_without_writing(self) -> None:
        win = self.make()
        target = self.songs[0]
        win.library_panel.select_name(target.stem)
        win._load_selected()
        original_sheet = win.editor.toPlainText()
        win.editor.replace_text("q w e r")
        win._update_current()
        after_update = target.read_bytes()
        dlg = HistoryDialog(self.tmp, target.stem)
        self.assertEqual(dlg.list.count(), 1)
        self.assertIn(original_sheet[:20], dlg.preview.toPlainText())
        got = []
        dlg.restored.connect(got.append)
        dlg.restore_btn.click()
        self.assertEqual(len(got), 1)
        win._restore_version(got[0], target.stem)
        self.assertEqual(win.editor.toPlainText(), original_sheet)
        self.assertEqual(target.read_bytes(), after_update)             # nothing written until Update current
        self.assertIn("Update current", win.diag.text())

    def test_history_dialog_with_no_versions(self) -> None:
        dlg = HistoryDialog(self.tmp, "Nothing Here")
        self.assertEqual(dlg.list.count(), 0)
        self.assertFalse(dlg.restore_btn.isEnabled())

    def test_history_button_needs_a_loaded_song(self) -> None:
        win = self.make()
        with mock.patch.object(self.U.HistoryDialog, "exec") as run:
            win._show_history(None)
            run.assert_not_called()
            self.assertIn("Load or save", win.diag.text())
            win.library_panel.select_name(self.songs[0].stem)
            win._load_selected()
            win.history_btn.click()
            run.assert_called_once()

    def test_restoring_for_another_song_retargets_update_current(self) -> None:
        win = self.make()
        a, b = self.songs[0], self.songs[1]
        win.library_panel.select_name(a.stem)
        win._load_selected()
        song_b = storage.read_song(b)
        win._restore_version(song_b, b.stem)
        self.assertEqual(win._loaded_filename, b.name)                   # Update would never overwrite the wrong file
        self.assertEqual(win.song_name.text(), b.stem)


# --------------------------------------------------------------------------
# Editor tools
# --------------------------------------------------------------------------


class FollowScrollTests(unittest.TestCase):
    """The playing line's scroll: one line at a time, never a jump backwards."""

    def test_a_comfortable_line_does_not_move_the_sheet(self) -> None:
        self.assertIsNone(follow_scroll_target(100, top=100, bottom=114, view=260, maximum=400, margin=8))

    def test_a_line_at_the_bottom_scrolls_by_one_line(self) -> None:
        # The scrollbar counts lines (pageStep 15 in a 260 px viewport): one line, not 14.
        self.assertEqual(follow_scroll_target(100, top=252, bottom=266, view=260, maximum=400, margin=8,
                                              page=15), 101)
        # A pixel-unit scrollbar takes the pixel delta unchanged.
        self.assertEqual(follow_scroll_target(100, top=252, bottom=266, view=260, maximum=400, margin=8),
                         114)

    def test_a_line_above_the_top_comes_back_without_overshooting(self) -> None:
        self.assertEqual(follow_scroll_target(300, top=-30, bottom=-16, view=260, maximum=900, margin=8,
                                              page=15), 297)
        self.assertEqual(follow_scroll_target(300, top=-30, bottom=-16, view=260, maximum=900, margin=8),
                         262)

    def test_stale_geometry_is_never_chased(self) -> None:
        self.assertIsNone(follow_scroll_target(100, top=-900, bottom=-886, view=260, maximum=400, margin=8))

    def test_a_far_line_is_caught_up_in_one_move(self) -> None:
        # Back from another page: the playing line is many screens below the view.
        target = follow_scroll_target(4, top=594, bottom=608, view=253, maximum=167, margin=8, page=15)
        self.assertEqual(target, 26)                   # 22 lines down, in one jump
        self.assertGreater(target, 4)

    def test_the_target_never_leaves_the_real_range(self) -> None:
        self.assertEqual(follow_scroll_target(395, top=252, bottom=266, view=260, maximum=400, margin=8,
                                              page=15), 396)
        self.assertEqual(follow_scroll_target(400, top=252, bottom=266, view=260, maximum=400, margin=8,
                                              page=15), None)          # already at the end
        self.assertEqual(follow_scroll_target(2, top=-30, bottom=-16, view=260, maximum=400, margin=8,
                                              page=15), 0)
        self.assertIsNone(follow_scroll_target(10, top=252, bottom=266, view=260, maximum=0, margin=8,
                                               page=15))

    def test_a_hidden_editor_never_touches_its_geometry(self) -> None:
        ed = SheetEditor("c d e f g a b c")
        ed.resize(400, 120)

        def broken(*_args):
            raise AssertionError("a hidden editor must not read cursor geometry")

        ed.cursorRect = broken
        ed.highlight(0, 1)                             # must not raise
        self.assertFalse(ed.isVisible())
        self.assertEqual(len(ed._sel_play), 2)          # the highlight itself is still set


class EditorToolTests(WindowCase):
    def test_syntax_colours_follow_the_classification(self) -> None:
        ed = SheetEditor("a C [e g] \u00e9 -")
        ed.show()
        QTest.qWait(250)                                            # the editor recolours shortly after an edit
        fmts = ed.document().firstBlock().layout().formats()
        by_pos = {}
        for fr in fmts:
            for i in range(fr.start, fr.start + fr.length):
                by_pos[i] = fr.format
        text = ed.toPlainText()
        pal = manager.palette
        self.assertEqual(by_pos[text.index("C")].foreground().color().name(), pal.accent)       # sharp
        bad = by_pos[text.index("\u00e9")]
        self.assertEqual(bad.foreground().color().name(), pal.danger)                           # unplayable
        self.assertNotEqual(bad.underlineStyle(), bad.UnderlineStyle.NoUnderline)
        self.assertEqual(by_pos[text.index("-")].foreground().color().name(), pal.warn)         # dash key
        self.assertTrue(by_pos[text.index("e")].background().color().isValid())                 # inside a chord
        ed.set_dash_is_rest(True)
        QTest.qWait(250)
        fmts = ed.document().firstBlock().layout().formats()
        i = text.index("-")
        dash = next(fr for fr in fmts if fr.start <= i < fr.start + fr.length)
        self.assertEqual(dash.format.foreground().color().name(), pal.dim)

    def test_highlight_follows_the_theme(self) -> None:
        ed = SheetEditor("C")
        manager.configure(next(t for t in T.THEMES if t.name == "Daylight"))
        ed.set_colors(manager.palette.accent, manager.palette.on_accent)
        QTest.qWait(250)
        fr = ed.document().firstBlock().layout().formats()[0]
        self.assertEqual(fr.format.foreground().color().name(), manager.palette.accent)

    def test_kind_formats_cover_every_kind_in_every_theme(self) -> None:
        for theme in T.THEMES:
            fm = kind_formats(T.derive_palette(theme))
            for kind in ST.KINDS:
                self.assertIn((kind, False), fm, theme.name)
                self.assertIn((kind, True), fm, theme.name)

    def test_legend_lists_the_colour_meanings(self) -> None:
        legend = SyntaxLegend()
        for word in ("note", "sharp", "chord", "rest", "unplayable"):
            self.assertIn(word, legend.text())

    def test_find_steps_through_matches_and_wraps(self) -> None:
        ed = SheetEditor("abc abc ABC")
        self.assertEqual(ed.set_find_term("abc"), 3)
        picks = []
        for _ in range(4):
            self.assertTrue(ed.find_step(True))
            picks.append(ed.selection_range())
        self.assertEqual(picks, [(0, 3), (4, 7), (8, 11), (0, 3)])          # wraps around
        self.assertTrue(ed.find_step(False))
        self.assertEqual(ed.selection_range(), (8, 11))
        self.assertEqual(ed.set_find_term("abc", True), 2)
        self.assertEqual(ed.set_find_term("zzz"), 0)
        self.assertFalse(ed.find_step(True))
        self.assertEqual(ed.set_find_term(""), 0)

    def test_replace_one_and_all_are_undoable(self) -> None:
        ed = SheetEditor("a b a b a")
        ed.set_find_term("a")
        ed.find_step(True)
        ed.replace_current("x")
        self.assertEqual(ed.toPlainText(), "x b a b a")
        self.assertEqual(ed.selection_range(), (4, 5))                         # jumped to the next match
        n = ed.replace_all_matches("z")
        self.assertEqual((n, ed.toPlainText()), (2, "x b z b z"))
        ed.undo()
        self.assertEqual(ed.toPlainText(), "x b a b a")                        # one undo step for replace all
        ed.undo()
        self.assertEqual(ed.toPlainText(), "a b a b a")
        ed.set_find_term("nothing here")
        self.assertEqual(ed.replace_all_matches("q"), 0)

    def test_find_bar_flow_through_the_window(self) -> None:
        win = self.make()
        win.show_initial()
        win.editor.setPlainText("c d c d c")
        win._open_find()
        self.assertFalse(win.find_bar.isHidden())
        self.assertEqual(win.stack.currentIndex(), 0)
        win.find_bar.find_edit.setText("c")
        self.assertEqual(win.find_bar.count.text(), "3 matches")
        win.find_bar.next_btn.click()
        self.assertEqual(win.editor.selected_text(), "c")
        win.find_bar.replace_edit.setText("q")
        win.find_bar.replace_all_btn.click()
        self.assertEqual(win.editor.toPlainText(), "q d q d q")
        self.assertIn("Replaced 3", win.diag.text())
        win.find_bar.find_edit.setText("nothing")
        self.assertEqual(win.find_bar.count.text(), "no matches")
        win.find_bar.close_btn.click()
        self.assertTrue(win.find_bar.isHidden())
        self.assertEqual(win.editor._find_term, "")                               # highlights are cleared

    def test_find_is_per_tab(self) -> None:
        win = self.make()
        win.show_initial()
        win.editors[0].setPlainText("aaa")
        win.editors[1].setPlainText("aaa aaa")
        win._open_find()
        win.find_bar.find_edit.setText("aaa")
        self.assertEqual(win.find_bar.count.text(), "1 match")
        win.tabs.setCurrentIndex(1)
        self.assertEqual(win.find_bar.count.text(), "2 matches")
        self.assertEqual(win.editors[0]._find_term, "")

    def test_transpose_selection_only_changes_the_selection(self) -> None:
        win = self.make()
        ed = win.editor
        ed.setPlainText("c d e [cegv] x")
        cur = ed.textCursor()
        cur.setPosition(6)
        cur.setPosition(12, QTextCursor.MoveMode.KeepAnchor)
        ed.setTextCursor(cur)
        self.assertEqual(ed.selected_text(), "[cegv]")
        win._transpose(1)
        expected = "c d e " + eng.transpose_text("[cegv]", 1) + " x"
        self.assertEqual(ed.toPlainText(), expected)
        self.assertEqual(ed.selected_text(), eng.transpose_text("[cegv]", 1))     # the selection follows the text
        win._transpose(-1)
        self.assertEqual(ed.toPlainText(), "c d e [cegv] x")
        self.assertIn("selection", win.diag.text())

    def test_transpose_without_selection_uses_the_whole_sheet_and_is_undoable(self) -> None:
        win = self.make()
        win.editor.setPlainText("c d e")
        win._transpose(12)
        self.assertEqual(win.editor.toPlainText(), eng.transpose_text("c d e", 12))
        self.assertIn("whole sheet", win.diag.text())
        win.editor.undo()
        self.assertEqual(win.editor.toPlainText(), "c d e")

    def test_transpose_reports_wrapped_notes(self) -> None:
        win = self.make()
        win.editor.setPlainText(eng.CHROMATIC[-1] + " " + eng.CHROMATIC[0])
        win._transpose(1)
        self.assertIn("left the 61-key range", win.diag.text())
        win.editor.setPlainText("   ")
        win._transpose(1)
        self.assertEqual(win.diag.text().split("  \u00b7")[0], "Nothing to transpose.")

    def test_format_steps_button_keeps_timing_and_remembers_n(self) -> None:
        win = self.make()
        sheet = storage.read_song(self.songs[0]).sheet
        win.editor.setPlainText(sheet)
        before = eng.clean_with_map(sheet)[0]
        with mock.patch.object(self.U.QInputDialog, "getInt", return_value=(6, True)):
            win._format_steps()
        self.assertEqual(eng.clean_with_map(win.editor.toPlainText())[0], before)
        self.assertEqual(Prefs(self.settings).format_steps, 6)
        self.assertTrue(all(ST.step_count(l) <= 6 for l in win.editor.toPlainText().split("\n")))
        win.editor.undo()
        self.assertEqual(win.editor.toPlainText(), sheet)
        with mock.patch.object(self.U.QInputDialog, "getInt", return_value=(3, False)):
            win._format_steps()                                               # cancelled: nothing changes
        self.assertEqual(win.editor.toPlainText(), sheet)

    def test_dash_as_rest_is_on_by_default_and_recolours_every_editor(self) -> None:
        win = self.make()
        self.assertTrue(win.dash_check.isChecked())
        self.assertTrue(win._prefs.notation_dash)
        self.assertTrue(all(ed.highlighter._dash_rest for ed in win.editors))
        self.assertTrue(win._settings_from_ui().dash_is_rest)
        win.dash_check.setChecked(False)
        self.assertFalse(win._prefs.notation_dash)
        self.assertFalse(any(ed.highlighter._dash_rest for ed in win.editors))
        self.assertFalse(win._settings_from_ui().dash_is_rest)
        self.assertFalse(Prefs(self.settings).notation_dash)         # saved for the next launch
        second = self.make()
        self.assertFalse(second.dash_check.isChecked())
        self.assertFalse(any(ed.highlighter._dash_rest for ed in second.editors))
        win.dash_check.setChecked(True)
        self.assertTrue(all(ed.highlighter._dash_rest for ed in win.editors))


class PlayFromTests(WindowCase):
    def run_play(self, win, mode: str) -> list[str]:
        self.backend.log.clear()
        win._play_from(mode)
        self.wait_stopped()
        return [ch for _t, kind, ch in self.backend.log if kind == "down"]

    def setup_editor(self, win, text: str = "c d e f g") -> None:
        win.editor.setPlainText(text)
        win.delay_spin.setValue(20)
        win.human_check.setChecked(False)
        win.chord_check.setChecked(False)
        win.fatigue_check.setChecked(False)

    def test_play_from_cursor_skips_what_is_before_it(self) -> None:
        win = self.make()
        self.setup_editor(win)
        cur = win.editor.textCursor()
        cur.setPosition(4)                                        # in front of "e"
        win.editor.setTextCursor(cur)
        self.assertEqual(self.run_play(win, "cursor"), ["e", "f", "g"])

    def test_play_selection_plays_only_the_selection(self) -> None:
        win = self.make()
        self.setup_editor(win)
        cur = win.editor.textCursor()
        cur.setPosition(2)
        cur.setPosition(5, QTextCursor.MoveMode.KeepAnchor)       # "d e"
        win.editor.setTextCursor(cur)
        self.assertEqual(self.run_play(win, "selection"), ["d", "e"])

    def test_loop_selection_repeats_until_stop(self) -> None:
        win = self.make()
        self.setup_editor(win)
        cur = win.editor.textCursor()
        cur.setPosition(0)
        cur.setPosition(3, QTextCursor.MoveMode.KeepAnchor)       # "c d"
        win.editor.setTextCursor(cur)
        self.backend.log.clear()
        win._play_from("loop")
        end = time.time() + 5
        while sum(1 for _t, k, ch in self.backend.log if k == "down") < 6 and time.time() < end:
            self.pump()
            time.sleep(0.01)
        win.stop()
        self.wait_stopped()
        downs = [ch for _t, kind, ch in self.backend.log if kind == "down"]
        self.assertGreaterEqual(len(downs), 6)
        self.assertEqual(downs[:4], ["c", "d", "c", "d"])         # it really looped
        self.assertTrue(set(downs) <= {"c", "d"})

    def test_selection_modes_need_a_selection(self) -> None:
        win = self.make()
        self.setup_editor(win)
        for mode in ("selection", "loop"):
            win._play_from(mode)
            self.assertIn("Select the part", win.diag.text())
            self.assertEqual(self.engine.state, eng.STOPPED)
        self.assertEqual(self.backend.log, [])

    def test_playing_from_the_editor_is_ignored_while_something_plays(self) -> None:
        win = self.make()
        self.setup_editor(win, "c " * 50)
        win.delay_spin.setValue(60)
        win.play()
        self.assertNotEqual(self.engine.state, eng.STOPPED)
        win._play_from("cursor")                                  # no second run, no crash
        win.stop()
        self.wait_stopped()

    def test_highlight_is_offset_to_the_real_position(self) -> None:
        win = self.make()
        self.setup_editor(win, "c d e f g")
        text = win.editor.toPlainText()
        st = win._settings_from_ui()
        part = text[4:]
        plan = eng.build_plan(eng.parse_sheet(part), st, "x")
        win._plan = plan
        win._play_info = eng.PlayInfo("x", plan, st, 0, 1, True)
        win._play_editor, win._play_offset = win.editor, 4
        ev = plan.steps[0]
        win._pending_step = eng.StepInfo(index=0, total=len(plan.steps), t_fire=time.perf_counter(),
                                         t_next=time.perf_counter() + 0.1, elapsed_s=0, remaining_s=1,
                                         notes_played=0, nps=0, delay_ms=20, speed=1.0, keys=ev.keys,
                                         avg_late_ms=0, max_late_ms=0)
        win._flush_step()
        mark = win.editor._sel_play[1].cursor
        self.assertEqual(text[mark.selectionStart():mark.selectionEnd()], "e")
        self.assertEqual(mark.selectionStart(), 4 + ev.src_start)

    def test_empty_ranges_are_refused(self) -> None:
        win = self.make()
        self.setup_editor(win, "c d")
        cur = win.editor.textCursor()
        cur.setPosition(3)                                        # at the very end
        win.editor.setTextCursor(cur)
        win._play_from("cursor")
        self.assertIn("Nothing to play", win.diag.text())
        self.assertEqual(self.engine.state, eng.STOPPED)


# --------------------------------------------------------------------------
# HUD hotkey (F7) and the shipped startup file
# --------------------------------------------------------------------------


class HudHotkeyTests(WindowCase):
    def test_f7_toggles_the_hud_and_keeps_every_switch_in_sync(self) -> None:
        win = self.make()
        self.assertFalse(win.hud.isVisible())
        win.on_hotkey("hud")
        self.assertTrue(win.hud.isVisible())
        self.assertTrue(win.hud_btn.isChecked() and win.hud_nav.isChecked())
        self.assertEqual(win._diag_text, "HUD on")
        win.on_hotkey("hud")
        self.assertFalse(win.hud.isVisible())
        self.assertFalse(win.hud_btn.isChecked() or win.hud_nav.isChecked())
        self.assertEqual(win._diag_text, "HUD off")

    def test_hud_hotkey_works_while_the_window_is_hidden_in_mini_mode(self) -> None:
        win = self.make()
        win.show_initial()
        win.set_layout_mode("mini")
        win.on_hotkey("hud")
        self.assertTrue(win.hud.isVisible())
        win.on_hotkey("hud")
        self.assertFalse(win.hud.isVisible())

    def test_hotkey_table_has_f7_and_no_clashes(self) -> None:
        import main as M
        self.assertEqual(M.HOTKEYS["hud"], 0x76)                       # VK_F7
        self.assertEqual(sorted(M.HOTKEYS), ["hud", "hud_edit", "panic", "pause", "play", "preview",
                                           "stop", "suspend", "theme"])
        self.assertEqual(M.HOTKEYS["preview"], 0x71)                   # VK_F2
        self.assertEqual(len(set(M.HOTKEYS.values())), len(M.HOTKEYS))
        self.assertEqual(M.HOTKEYS["pause"], 0x72)                     # the V1 keys did not move
        self.assertEqual((M.HOTKEYS["play"], M.HOTKEYS["stop"], M.HOTKEYS["suspend"], M.HOTKEYS["theme"]),
                         (0x73, 0x74, 0x77, 0x78))
        self.assertEqual((M.HOTKEYS["panic"], M.HOTKEYS["hud_edit"]), (0x75, 0x79))  # V2: F6 / F10

    def test_f7_is_listed_in_the_header_and_on_the_hotkeys_page(self) -> None:
        import hotkey_ui
        self.assertIn(("F7", "HUD"), self.U.HEADER_KEYS)
        self.assertIn(("F2", "Preview"), self.U.HEADER_KEYS)
        for (cap, _label), action in zip(self.U.HEADER_KEYS, self.U.HEADER_ACTIONS):
            if action == "fullscreen":
                self.assertEqual(cap, "F11")                        # local, never a global hotkey
                continue
            self.assertEqual(cap, hotkey_ui.DEFAULTS[action])       # one key list, no drift
        self.assertEqual(hotkey_ui.DEFAULTS["hud"], "F7")            # the editable rows show it
        self.assertIn("F7", hotkey_ui.ACTION_HINTS["suspend"])        # still named in the range
        self.assertEqual(hotkey_ui.DEFAULTS["preview"], "F2")

    def test_startup_file_is_shipped_and_launches_main(self) -> None:
        bat = Path(__file__).resolve().parent / "Start AutoPiano.bat"
        if not bat.exists():
            self.skipTest("Start AutoPiano.bat not present in this checkout")
        text = bat.read_text(encoding="utf-8", errors="replace")
        self.assertIn("main.py", text)
        self.assertIn("for %%V in (3.13 3.12 3.11)", text)      # 3.13 first, older ones as fallback
        self.assertIn("import PySide6", text)               # installs only when it is missing


if __name__ == "__main__":
    unittest.main()
