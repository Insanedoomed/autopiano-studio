"""Unit tests: parser, BPM/ms math, legacy loading, new-format round trip, scheduler.

Run:  python -m unittest discover -v

Every song test reads the six committed fixtures in ``tests/songs`` so a public
checkout with no user songs is green. Set ``AUTOPIANO_SONG_DIR`` to your own song
folder to also run the real-library tests.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

import engine as E
import storage as S
from tests import fixtures


def _song_dir() -> Path:
    """The opt-in real library, else the committed fixtures (never ``storage.app_dir``)."""
    return fixtures.real_library() or fixtures.SONGS_DIR


def _legacy(delay="205", cat="General", line3="None", sheet="[ab] c d", eol="\r\n", bom=False) -> bytes:
    text = eol.join([delay, cat, line3, S.MARKER, sheet])
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


class TempoTests(unittest.TestCase):
    def test_bpm_to_ms(self) -> None:
        self.assertEqual(E.bpm_to_ms(120, 4), 500)
        self.assertEqual(E.bpm_to_ms(120, 8), 250)
        self.assertEqual(E.bpm_to_ms(120, 16), 125)
        self.assertEqual(E.bpm_to_ms(133, 4), 451)          # 451.127...

    def test_round_half_up_matches_ahk(self) -> None:
        self.assertEqual(E.bpm_to_ms(160, 8), 188)          # 187.5 -> 188
        self.assertEqual(E.round_half_up(62.5), 63)         # Python's round() would give 62
        self.assertEqual(E.round_half_up(2.4999), 2)

    def test_ms_bpm_round_trip(self) -> None:
        for ms in (90, 111, 169, 205, 250):
            for div in (4, 8, 16):
                bpm = round(E.ms_to_bpm(ms, div), 2)
                self.assertEqual(E.bpm_to_ms(bpm, div), ms, (ms, div))

    def test_musical_division_repairs_a_step_rate_read_as_a_tempo(self) -> None:
        self.assertEqual(E.musical_division(95, 4), 16)     # 632 BPM at 1/4 -> 158 at 1/16
        self.assertEqual(E.musical_division(107, 4), 16)    # 561 BPM -> 140
        self.assertEqual(E.musical_division(250, 4), 4)     # 60 BPM is already a real tempo
        self.assertEqual(E.musical_division(1000, 8), 8)    # 30 BPM stays
        self.assertEqual(E.musical_division(220, 4, keep_if_musical=False), 8)   # 273 -> 136
        self.assertEqual(E.musical_division(0, 8), 8)       # nothing to read

    def test_effective_delay(self) -> None:
        self.assertEqual(E.effective_delay_ms(205, 1.0, False), 205)
        self.assertEqual(E.effective_delay_ms(205, 1.3, False), 158)
        self.assertEqual(E.effective_delay_ms(200, 1.0, True), 250)      # x1.25
        self.assertEqual(E.effective_delay_ms(100, 3.0, False), 33)

    def test_step_period_puts_the_key_hold_inside_the_delay_in_bpm_mode(self) -> None:
        self.assertAlmostEqual(E.step_period_s(0.100, 0.035), 0.135, places=9)       # AHK
        self.assertAlmostEqual(E.step_period_s(0.100, 0.035, exact=True), 0.100, places=9)
        # a chord faster than one can type it still gets its key work plus the minimum gap
        self.assertAlmostEqual(E.step_period_s(0.010, 0.105, exact=True),
                               0.105 + E.MIN_DELAY_S, places=9)

    def test_bpm_mode_duration_is_the_exact_bpm_grid(self) -> None:
        parsed = E.parse_sheet("abc")
        exact = E.PlaySettings(delay_ms=100, tempo_exact=True, strum_on=False, humanize_on=False)
        self.assertAlmostEqual(E.build_plan(parsed, exact).duration_s(exact), 0.300, places=6)
        ahk = E.PlaySettings(delay_ms=100, strum_on=False, humanize_on=False)
        self.assertAlmostEqual(E.build_plan(parsed, ahk).duration_s(ahk), 0.405, places=6)

    def test_a_sheet_sites_bpm_plays_at_that_tempo(self) -> None:
        parsed = E.parse_sheet("abcdefgh")
        st = E.PlaySettings(delay_ms=E.bpm_to_ms(150, 4), tempo_exact=True, strum_on=False,
                            humanize_on=False).normalized()
        plan = E.build_plan(parsed, st)
        self.assertAlmostEqual(plan.exact_period_s(0, st), 0.400, places=6)   # 150 BPM, a step per beat
        self.assertAlmostEqual(plan.duration_s(st), 3.200, places=6)

    def test_swing_delays_every_second_step_and_keeps_the_pair_length(self) -> None:
        st = E.PlaySettings(delay_ms=120, swing=0.25, strum_on=False, humanize_on=False,
                            fatigue_on=False)
        plan = E.build_plan(E.parse_sheet("cdef"), st)
        self.assertEqual(plan.step_delay_ms, (150, 90, 150, 90))
        self.assertAlmostEqual(plan.duration_s(st), 0.620, places=6)   # 0.48 + four 35 ms holds

    def test_zero_swing_is_the_unchanged_plan(self) -> None:
        st = E.PlaySettings(delay_ms=120, swing=0.0, strum_on=False, humanize_on=False,
                            fatigue_on=False)
        plan = E.build_plan(E.parse_sheet("cdef"), st)
        self.assertEqual(plan.step_delay_ms, ())

    def test_bpm_mode_keeps_the_exact_grid_even_with_swing(self) -> None:
        st = E.PlaySettings(delay_ms=120, swing=0.25, tempo_exact=True, strum_on=False,
                            humanize_on=False, fatigue_on=False)
        plan = E.build_plan(E.parse_sheet("cdef"), st)
        self.assertEqual(plan.step_delay_ms, (120, 120, 120, 120))

    def test_swing_never_goes_below_the_engine_minimum_delay(self) -> None:
        st = E.PlaySettings(delay_ms=50, swing=0.6, strum_on=False, humanize_on=False,
                            fatigue_on=False)
        plan = E.build_plan(E.parse_sheet("cdef"), st)
        self.assertEqual(plan.step_delay_ms, (80, 25, 80, 25))   # 20 ms would be raised by the player
        self.assertAlmostEqual(plan.duration_s(st), 0.350, places=6)

    def test_exact_bpm_duration_counts_the_effective_delay_at_speed(self) -> None:
        st = E.PlaySettings(delay_ms=100, tempo_exact=True, speed=3.0, strum_on=False,
                            humanize_on=False, fatigue_on=False)
        plan = E.build_plan(E.parse_sheet("[cde]"), st)
        self.assertAlmostEqual(plan.exact_period_s(0, st), 0.130, places=6)   # 105 ms chord + 25 ms floor
        self.assertAlmostEqual(plan.duration_s(st), plan.exact_period_s(0, st), places=6)

    def test_duration_counts_the_floor_at_speed_and_swing(self) -> None:
        st = E.PlaySettings(delay_ms=50, swing=0.6, speed=3.0, strum_on=False,
                            humanize_on=False, fatigue_on=False)
        plan = E.build_plan(E.parse_sheet("cdef"), st)
        self.assertEqual([round(plan.delay_at(i, st) * 1000) for i in range(4)],
                         [27, 25, 27, 25])
        self.assertAlmostEqual(plan.duration_s(st), 0.244, places=6)   # 104 ms delays + 140 ms holds


class LayoutTests(unittest.TestCase):
    def test_layout(self) -> None:
        self.assertEqual(len(E.CHROMATIC), 61)
        self.assertEqual(E.SHARP_KEYS, "!@$%^*(QWETYIOPSDGHJLZCVB")

    def test_transpose_follows_note_order_not_ascii(self) -> None:
        self.assertEqual(E.transpose_text("1", 12), "8")
        self.assertEqual(E.transpose_text("!", 12), "*")           # C# -> C# one octave up
        i = E.CHROMATIC.index("2")                                  # D, 12 chromatic keys up
        self.assertEqual(E.transpose_char("2", 12), E.CHROMATIC[i + 12])
        self.assertEqual(E.transpose_char("2", 12), "9")            # D2 -> D3 on the layout

    def test_transpose_edges_wrap_by_octave(self) -> None:
        top = E.CHROMATIC[-1]
        self.assertEqual(E.transpose_char(top, 12), top)            # top key wraps to itself
        self.assertEqual(E.transpose_char("1", -12), "1")           # bottom key wraps to itself
        low = E.CHROMATIC.index("2")
        self.assertEqual(E.CHROMATIC.index(E.transpose_char("2", -12)) % 12, low % 12)

    def test_non_piano_chars_untouched(self) -> None:
        self.assertEqual(E.transpose_text("-|_ ?", 12), "-|_ ?")

    def test_invert_case(self) -> None:
        self.assertEqual(E.invert_case("aBc1!"), "abC1!")
        # no black key above them: their uppercase would be a dead key (U, A, F ...),
        # so Mirror Case keeps the note unchanged instead of silencing it.
        self.assertEqual(E.invert_case("uafkmnrx"), "uafkmnrx")
        self.assertEqual(E.invert_case("q e d"), "Q E D")
        for semitones in range(-12, 13):
            table = E.build_key_map(True, semitones)
            for ch in E.CHROMATIC:                          # every mirrored key stays playable
                if ord(ch) in table:
                    self.assertIn(table[ord(ch)], E.CHROMATIC, (ch, semitones))


class ParserTests(unittest.TestCase):
    def keys(self, text: str, **kw) -> list[str]:
        return [ev.keys for ev in E.parse_sheet(text, **kw).events]

    def test_tokens(self) -> None:
        self.assertEqual(self.keys("[abc] d e"), ["abc", "", "d", "", "e"])

    def test_strips_newlines_slash_and_dots(self) -> None:
        self.assertEqual(self.keys("a\r\nb/c.d"), ["a", "b", "c", "d"])

    def test_dot_separator_costs_no_step(self) -> None:
        """sheetmusicgo.com writes a group as ``3.0.W.r.``: its dots are not silent steps."""
        self.assertEqual(self.keys("3.0.W.r."), ["3", "0", "W", "r"])
        self.assertEqual(len(E.parse_sheet("3.0.W.r.").events), 4)
        self.assertEqual([e.is_rest for e in E.parse_sheet("a.b").events], [False, False])

    def test_spaces_can_be_separators_for_site_copies(self) -> None:
        """A rendered sheetmusicgo page copies ``3.0.W.r.`` as ``3 0 W r``."""
        self.assertEqual(self.keys("3 0 W r"), ["3", "", "0", "", "W", "", "r"])          # AHK rest
        self.assertEqual(self.keys("3 0 W r", space_is_separator=True), ["3", "0", "W", "r"])
        self.assertEqual(len(E.parse_sheet("[ wx ] 0 W", space_is_separator=True).events), 3)

    def test_space_is_timed_rest(self) -> None:
        events = E.parse_sheet("a b").events
        self.assertEqual([e.is_rest for e in events], [False, True, False])

    def test_stray_brackets_are_silent_steps(self) -> None:
        self.assertEqual(self.keys("a]b"), ["a", "", "b"])
        self.assertEqual(self.keys("[ab"), ["", "a", "b"])         # lone '[' is a silent step
        self.assertEqual(self.keys("[]"), [""])

    def test_chord_ends_at_first_bracket(self) -> None:
        self.assertEqual(self.keys("[a[b]c]"), ["a[b", "c", ""])

    def test_single_note_chord_is_a_note(self) -> None:
        stats = E.sheet_stats(E.parse_sheet("[a] b").events)
        self.assertEqual((stats.notes, stats.chords), (2, 0))

    def test_stats(self) -> None:
        stats = E.sheet_stats(E.parse_sheet("[abc] d [ef] -").events)
        self.assertEqual((stats.notes, stats.chords), (3 + 1 + 2 + 1, 2))

    def test_dash_is_a_key_by_default_and_a_rest_on_request(self) -> None:
        self.assertEqual(self.keys("a-b"), ["a", "-", "b"])
        self.assertEqual(self.keys("a-b", dash_is_rest=True), ["a", "", "b"])
        self.assertEqual(self.keys("[a-]", dash_is_rest=True), ["a"])

    def test_shifted_symbols_and_uppercase_are_playable(self) -> None:
        for ch in "!@$%^*(QWETYIOPSDGHJLZCVB|_?{}":
            self.assertTrue(E.is_playable(ch), ch)
        self.assertFalse(E.is_playable("\u2013"))                  # en dash in 'Never Been Alone'

    def test_source_positions_point_into_the_editor_text(self) -> None:
        text = "ab\r\n[cd] e"
        parsed = E.parse_sheet(text)
        ev = parsed.events[2]
        self.assertEqual(text[ev.src_start:ev.src_end], "[cd]")

    def test_loop_range_and_plan(self) -> None:
        parsed = E.parse_sheet("abcdefghij")
        st = E.PlaySettings(loop_start_pct=20, loop_end_pct=60)
        plan = E.build_plan(parsed, st)
        self.assertEqual("".join(s.keys for s in plan.steps), "cdef")
        self.assertEqual(E.build_plan(parsed, E.PlaySettings(loop_start_pct=70, loop_end_pct=70)).steps, ())
        first = E.build_plan(E.parse_sheet("abc"), E.PlaySettings(loop_end_pct=50))
        second = E.build_plan(E.parse_sheet("abc"), E.PlaySettings(loop_start_pct=50))
        self.assertEqual("".join(x.keys for x in first.steps + second.steps), "abc")   # clean partition

    def test_plan_applies_mirror_then_transpose_and_polyphony(self) -> None:
        st = E.PlaySettings(invert_case=True, polyphony=2)
        plan = E.build_plan(E.parse_sheet("[abcd]"), st)
        self.assertEqual(plan.cleaned, "[aBCD]")            # a has no black key above it
        self.assertEqual(len(E._limited_keys(plan.steps[0].keys, st)), 2)

    def test_duration_counts_rests_chords_strum_and_speed(self) -> None:
        parsed = E.parse_sheet("a b [cde]")
        st = E.PlaySettings(delay_ms=100, speed=1.0, strum_on=False, humanize_on=False)
        d = E.build_plan(parsed, st).duration_s(st)
        # a, rest, b, rest: .135 + .1 + .135 + .1 ; [cde] without strum: 3*.035 + .1
        self.assertAlmostEqual(d, 0.135 + 0.1 + 0.135 + 0.1 + 0.205, places=6)
        fast = E.PlaySettings(delay_ms=100, speed=2.0, strum_on=False, humanize_on=False)
        self.assertLess(E.build_plan(parsed, fast).duration_s(fast), d)

    def test_quantizer_keeps_sharps_by_default(self) -> None:
        self.assertEqual(E.quantize_sheet("[a!]  b |"), "[a!] b |")
        self.assertEqual(E.quantize_sheet("[a!]  b |", strip_symbols=True), "[a] b ")


class LegacyLoadingTests(unittest.TestCase):
    def test_standard_legacy(self) -> None:
        song = S.parse_song_text(S.decode_bytes(_legacy()))
        self.assertTrue(song.legacy)
        self.assertEqual((song.delay_ms, song.category, song.sheet), (205, "General", "[ab] c d"))

    def test_blank_line_3_and_blank_lines_2_and_3(self) -> None:
        a = S.parse_song_text(S.decode_bytes(_legacy("160", "General", "")))
        self.assertEqual((a.delay_ms, a.category, a.sheet), (160, "General", "[ab] c d"))
        b = S.parse_song_text(S.decode_bytes(_legacy("220", "", "")))
        self.assertEqual((b.delay_ms, b.category, b.sheet), (220, "", "[ab] c d"))

    def test_bom_lf_and_missing_header_lines(self) -> None:
        self.assertEqual(S.parse_song_text(S.decode_bytes(_legacy(bom=True))).delay_ms, 205)
        self.assertEqual(S.parse_song_text(S.decode_bytes(_legacy(eol="\n"))).sheet, "[ab] c d")
        bare = f"150\r\n{S.MARKER}\r\nabc".encode()
        song = S.parse_song_text(S.decode_bytes(bare))
        self.assertEqual((song.delay_ms, song.sheet), (150, "abc"))

    def test_cp1252_bytes_do_not_break_loading(self) -> None:
        data = b"160\r\nFnaf\r\n\r\n---MUSIC---\r\n3\x96\r\n[6t]"
        song = S.parse_song_text(S.decode_bytes(data))
        self.assertEqual(song.sheet, "3\u2013\n[6t]")

    def test_category_with_colon_is_still_legacy(self) -> None:
        song = S.parse_song_text("100\r\nFnaf: Five Nights\r\nNone\r\n---MUSIC---\r\nabc")
        self.assertTrue(song.legacy)
        self.assertEqual(song.category, "Fnaf: Five Nights")

    def test_missing_marker_gives_empty_sheet_with_warning(self) -> None:
        song = S.parse_song_text("120\r\nGeneral\r\nNone\r\nabc")
        self.assertEqual(song.sheet, "")
        self.assertTrue(song.warnings)

    def test_reading_never_modifies_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Old.txt"
            path.write_bytes(_legacy())
            before = (path.read_bytes(), path.stat().st_mtime_ns)
            S.read_song(path)
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)


class NewFormatTests(unittest.TestCase):
    def test_spaces_flag_survives_a_save(self) -> None:
        song = S.SongData(sheet="3 0 W r", delay_ms=500, mode="bpm", bpm=120, beat_div=8,
                          space_is_separator=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.txt"
            S.write_song(path, song)
            back = S.read_song(path)
            text = path.read_text(encoding="utf-8")
        self.assertIn("spaces: 1", text)
        self.assertIs(back.space_is_separator, True)
        plain = S.parse_song_text("100\nformat: 2\n---MUSIC---\na b")
        self.assertIsNone(plain.space_is_separator)      # absent file: leave the toggle alone

    def test_round_trip_keeps_everything(self) -> None:
        song = S.SongData(sheet="[ab] c\r\nd", delay_ms=205, category="Fnaf", bpm=120.5,
                          beat_div=8, mode="bpm", speed=1.3, transpose=-1, humanize=22, strum=7)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.txt"
            S.write_song(path, song)
            raw = path.read_bytes()
            self.assertIn(b"\r\n", raw)
            self.assertNotIn(b"\r\r", raw)
            back = S.read_song(path)
        self.assertFalse(back.legacy)
        self.assertTrue(back.exact_tempo)
        self.assertEqual((back.mode, back.bpm, back.beat_div), ("bpm", 120.5, 8))
        self.assertEqual((back.speed, back.transpose, back.humanize, back.strum), (1.3, -1, 22, 7))
        self.assertEqual(back.category, "Fnaf")
        self.assertEqual(back.sheet, "[ab] c\nd")
        self.assertEqual(back.delay_ms, E.bpm_to_ms(120.5, 8))      # line 1 derived from BPM

    def test_line_1_stays_a_legacy_readable_integer(self) -> None:
        text = S.to_crlf(S.format_song(S.SongData(sheet="abc", delay_ms=169, mode="ms")))
        first, second = text.split("\r\n")[:2]
        self.assertEqual(first, "169")
        self.assertTrue(second.startswith("format:"))
        self.assertEqual(text.split("\r\n")[text.split("\r\n").index(S.MARKER) + 1], "abc")

    def test_a_wrong_division_is_repaired_only_for_an_impossible_bpm(self) -> None:
        song = S.parse_song_text("95\r\nformat: 2\r\nbpm: 631.58\r\nbeat_div: 4\r\nmode: ms\r\n"
                                 f"{S.MARKER}\r\nu u")
        self.assertEqual(song.display_division(), 16)
        self.assertIn("1/16", song.tempo_note())
        slow = S.SongData(sheet="u", delay_ms=250, beat_div=4, mode="ms")
        self.assertEqual((slow.display_division(), slow.tempo_note()), (4, ""))
        legacy = S.SongData(sheet="u", delay_ms=220)        # no division was ever saved
        self.assertEqual(legacy.display_division(), 8)       # 273 BPM reads as 136 at 1/8
        self.assertIn("1/8", legacy.tempo_note())
        marked = S.SongData(sheet="u", delay_ms=95, beat_div=4, mode="ms",
                            extras={"marks": "t@0=155"})
        self.assertEqual(marked.display_division(), 16)     # a tempo change moves with the song
        self.assertIn("1/16", marked.tempo_note())
        scaled = marked.display_marks()[0]
        self.assertAlmostEqual(scaled.bpm, 38.75, places=2)
        self.assertEqual(S.bpm_to_ms(scaled.bpm, 16), S.bpm_to_ms(155, 4))   # same step
        steady = S.SongData(sheet="u", delay_ms=387, beat_div=4, mode="ms",
                            extras={"marks": "t@0=155"})
        self.assertEqual(steady.display_division(), 4)       # already a real tempo
        self.assertEqual(steady.display_marks()[0].bpm, 155.0)
        extreme = S.SongData(sheet="u", delay_ms=95, beat_div=4, mode="ms",
                             extras={"marks": "t@0=15"})
        self.assertEqual(extreme.display_division(), 4)      # 15/4 would leave the BPM floor
        self.assertEqual(extreme.display_marks()[0].bpm, 15.0)   # so nothing is retimed
        exact = S.SongData(sheet="u", delay_ms=115, bpm=519.5, beat_div=4, mode="bpm")
        shown_bpm, shown_div = exact.display_tempo()
        self.assertEqual(shown_div, 16)                     # 519.5 at 1/4 is a step rate
        self.assertAlmostEqual(shown_bpm, S.ms_to_bpm(S.bpm_to_ms(519.5, 4), 16), places=2)
        self.assertEqual(S.bpm_to_ms(shown_bpm, shown_div), S.bpm_to_ms(519.5, 4))  # same step
        self.assertIn("1/16", exact.tempo_note())

    def test_ms_mode_tempo_survives_a_round_trip(self) -> None:
        for ms in (90, 111, 169, 205, 250):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "t.txt"
                S.write_song(path, S.SongData(sheet="a", delay_ms=ms, mode="ms", beat_div=16))
                song = S.read_song(path)
                self.assertEqual(song.resolved_delay(), ms)
                S.write_song(path, song)                             # second save: still stable
                self.assertEqual(S.read_song(path).resolved_delay(), ms)

    def test_unknown_keys_survive_and_bad_values_are_ignored(self) -> None:
        text = "100\r\nformat: 2\r\nfoo: bar\r\nspeed: nope\r\nbeat_div: 5\r\n---MUSIC---\r\nabc"
        song = S.parse_song_text(text)
        self.assertEqual(song.extras, {"foo": "bar"})
        self.assertIsNone(song.speed)
        self.assertIsNone(song.beat_div)
        self.assertIn("foo: bar", S.format_song(song))

    def test_atomic_save_leaves_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            S.write_song(Path(tmp) / "a.txt", S.SongData(sheet="a", delay_ms=100))
            S.write_song(Path(tmp) / "a.txt", S.SongData(sheet="b", delay_ms=100))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["a.txt"])

    def test_library_listing_backup_and_sanitizing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for n in ("b", "A", "requirements"):
                (folder / f"{n}.txt").write_bytes(_legacy())
            (folder / S.RECOVERY_NAME).write_text("x")
            self.assertEqual(S.list_songs(folder), ["A", "b"])
            self.assertEqual(S.backup_library(folder), 2)
            self.assertTrue((folder / S.BACKUP_DIR / "A.txt").exists())
        self.assertEqual(S.sanitize_filename('a/b:c*?'), "a_b_c__")
        self.assertEqual(S.sanitize_filename("CON"), "_CON")
        self.assertEqual(S.sanitize_filename("  . "), "")


@fixtures.real_library_only
class RealLibraryTests(unittest.TestCase):
    """The four files called out in the brief (set AUTOPIANO_SONG_DIR to your folder)."""

    def load(self, name: str) -> S.SongData:
        return S.read_song(_song_dir() / f"{name}.txt")

    def test_clair_de_lune(self) -> None:
        song = self.load("Clair De Lune")
        self.assertEqual((song.legacy, song.delay_ms, song.category), (True, 205, ""))
        self.assertTrue(song.sheet.startswith("[uo] [fh]"))

    def test_faded(self) -> None:
        song = self.load("Faded")
        self.assertEqual((song.delay_ms, song.category), (169, "General"))
        self.assertTrue(song.sheet.startswith("[0o] r [wo]"))

    def test_gravity_falls_blank_line_3(self) -> None:
        song = self.load("Gravity Falls")
        self.assertEqual((song.delay_ms, song.category), (160, "General"))
        self.assertTrue(song.sheet.startswith("g d p d g d p d"))

    def test_a_thousand_years_blank_lines_2_and_3(self) -> None:
        song = self.load("A Thousand Years")
        self.assertEqual((song.delay_ms, song.category), (220, ""))
        self.assertTrue(song.sheet.startswith("[tof] [of]"))

    def test_every_song_loads_parses_and_keeps_its_delay(self) -> None:
        names = S.list_songs(_song_dir())
        self.assertGreater(len(names), 4)
        for name in names:
            song = self.load(name)
            # a folder can hold legacy (V1) and format 2 songs side by side
            self.assertIsNotNone(song.delay_ms, name)
            self.assertIsNotNone(song.resolved_delay(), name)
            self.assertTrue(song.legacy or song.mode in ("ms", "bpm"), name)
            self.assertTrue(song.sheet, name)
            parsed = E.parse_sheet(song.sheet)
            self.assertTrue(any(not ev.is_rest for ev in parsed.events), name)

    def test_save_as_new_format_keeps_tempo_and_sheet_for_every_song(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name in S.list_songs(_song_dir()):
                old = self.load(name)
                path = Path(tmp) / f"{name}.txt"
                S.write_song(path, S.SongData(sheet=old.sheet, delay_ms=old.delay_ms,
                                              category=old.category, mode="ms"))
                new = S.read_song(path)
                self.assertEqual(new.resolved_delay(), old.delay_ms, name)
                self.assertEqual(new.sheet, old.sheet, name)


class FixtureLibraryTests(unittest.TestCase):
    """The committed fixtures: six tiny original songs, four legacy and two format 2."""

    def test_exactly_six_fixtures_with_the_expected_names_and_categories(self) -> None:
        names = S.list_songs(fixtures.SONGS_DIR)
        self.assertEqual(len(names), fixtures.COUNT, names)
        self.assertEqual(names, fixtures.names())
        categories = {S.read_song(p).category for p in fixtures.song_files()}
        self.assertTrue(categories.issubset(set(fixtures.CATEGORIES)), categories)
        self.assertNotIn("Rock", categories)
        self.assertNotIn("Pop", categories)

    def test_four_legacy_and_two_format_two(self) -> None:
        songs = {p.stem: S.read_song(p) for p in fixtures.song_files()}
        legacy = [n for n, s in songs.items() if s.legacy]
        modern = [n for n, s in songs.items() if not s.legacy]
        self.assertEqual(sorted(legacy), sorted(fixtures.LEGACY_NAMES))
        self.assertEqual(sorted(modern), sorted(fixtures.FORMAT2_NAMES))
        for name, song in songs.items():
            self.assertIsNotNone(song.delay_ms, name)
            self.assertIsNotNone(song.resolved_delay(), name)
            self.assertTrue(song.sheet.strip(), name)

    def test_every_fixture_parses_to_playable_steps(self) -> None:
        for path in fixtures.song_files():
            song = S.read_song(path)
            parsed = E.parse_sheet(song.sheet, space_is_separator=bool(song.space_is_separator))
            self.assertTrue(any(not ev.is_rest for ev in parsed.events), path.name)


class ModeExportTests(unittest.TestCase):
    """The V1 text export of an untouched legacy fixture is byte-identical."""

    def test_legacy_fixture_round_trips_byte_for_byte(self) -> None:
        import song_export
        for path in fixtures.song_files():
            if path.stem not in fixtures.LEGACY_NAMES:
                continue
            before = path.read_bytes()
            self.assertEqual(song_export.v1_text(S.read_song(path)).encode("utf-8"), before, path.name)


class SchedulerTests(unittest.TestCase):
    def run_engine(self, sheet: str, st: E.PlaySettings, repeat: bool = False, stop_after: float | None = None):
        backend = E.RecordingInput()
        engine = E.Engine(backend)
        self.assertTrue(engine.start([E.Job("t", sheet, st)], repeat))
        if stop_after is not None:
            time.sleep(stop_after)
            engine.stop()
        engine.join(15)
        self.assertEqual(engine.state, E.STOPPED)
        return backend, engine

    def test_no_drift_over_many_steps(self) -> None:
        st = E.PlaySettings(delay_ms=30, humanize_on=False, fatigue_on=False, strum_on=False)
        backend, _ = self.run_engine("a" * 40, st)
        downs = [t for t, kind, _ in backend.log if kind == "down"]
        self.assertEqual(len(downs), 40)
        period = (E.KEY_HOLD_MS + 30) / 1000                              # hold + delay (AHK model)
        worst = max(abs((downs[i] - downs[0]) - i * period) for i in range(len(downs)))
        self.assertLess(worst, 0.006, f"worst deviation {worst * 1000:.2f} ms")   # absolute, not cumulative

    def test_exact_tempo_does_not_add_the_key_hold_to_the_step(self) -> None:
        st = E.PlaySettings(delay_ms=100, tempo_exact=True, humanize_on=False, fatigue_on=False,
                            strum_on=False)
        backend, _ = self.run_engine("a" * 20, st)
        downs = [t for t, kind, _ in backend.log if kind == "down"]
        self.assertEqual(len(downs), 20)
        worst = max(abs((downs[i] - downs[0]) - i * 0.100) for i in range(len(downs)))
        self.assertLess(worst, 0.006, f"worst deviation {worst * 1000:.2f} ms")

    def test_preview_key_hold_zero_puts_onsets_on_the_delay_grid(self) -> None:
        st = E.PlaySettings(delay_ms=60, key_hold_ms=0, humanize_on=False, fatigue_on=False,
                            strum_on=False)
        backend, _ = self.run_engine("a" * 20, st)
        downs = [t for t, kind, _ in backend.log if kind == "down"]
        worst = max(abs((downs[i] - downs[0]) - i * 0.060) for i in range(len(downs)))
        self.assertLess(worst, 0.006, f"worst deviation {worst * 1000:.2f} ms")

    def test_the_engine_sets_the_gate_before_the_first_key_of_a_step(self) -> None:
        st = E.PlaySettings(delay_ms=60, key_hold_ms=0, humanize_on=False, fatigue_on=False,
                            strum_on=False)
        backend, _ = self.run_engine("ab", st)
        self.assertGreaterEqual(len(backend.gates), 2)
        self.assertAlmostEqual(backend.gates[0][1], 0.060)
        first_down = next(t for t, kind, _ in backend.log if kind == "down")
        self.assertLessEqual(backend.gates[0][0], first_down)

    def test_the_engine_passes_the_absolute_step_deadline_to_the_synth(self) -> None:
        st = E.PlaySettings(delay_ms=60, key_hold_ms=0, humanize_on=False, fatigue_on=False,
                            strum_on=False)
        backend, _ = self.run_engine("ab", st)
        self.assertGreaterEqual(len(backend.deadlines), 2)
        self.assertTrue(all(d is not None for d in backend.deadlines))
        self.assertAlmostEqual(backend.deadlines[1] - backend.deadlines[0], 0.060, delta=0.015)

    def test_exact_tempo_is_metronomic_no_human_jitter(self) -> None:
        st = E.PlaySettings(delay_ms=100, tempo_exact=True, humanize_on=True, humanize_ms=15,
                            fatigue_on=True, strum_on=False)
        backend, _ = self.run_engine("a" * 20, st)
        downs = [t for t, kind, _ in backend.log if kind == "down"]
        worst = max(abs((downs[i] - downs[0]) - i * 0.100) for i in range(len(downs)))
        self.assertLess(worst, 0.006, f"worst deviation {worst * 1000:.2f} ms")

    def test_notes_chords_rests_and_hold(self) -> None:
        st = E.PlaySettings(delay_ms=30, humanize_on=False, fatigue_on=False, strum_on=False)
        backend, _ = self.run_engine("a [bc] d", st)
        seq = [(k, c) for _, k, c in backend.log]
        self.assertEqual(seq, [("down", "a"), ("up", "a"), ("down", "b"), ("up", "b"),
                               ("down", "c"), ("up", "c"), ("down", "d"), ("up", "d")])
        holds = [backend.log[i + 1][0] - backend.log[i][0]
                 for i in range(0, len(backend.log) - 1, 2)]
        for h in holds:
            self.assertGreaterEqual(h, 0.034)
            self.assertLess(h, 0.050)

    def test_shift_is_released_and_uppercase_is_a_key(self) -> None:
        st = E.PlaySettings(delay_ms=30, humanize_on=False, fatigue_on=False)
        backend, _ = self.run_engine("Q", st)
        self.assertEqual([(k, c) for _, k, c in backend.log], [("down", "Q"), ("up", "Q")])

    def test_stop_releases_keys_and_is_fast(self) -> None:
        st = E.PlaySettings(delay_ms=500)
        t0 = time.perf_counter()
        backend, engine = self.run_engine("abcdefgh", st, stop_after=0.2)
        self.assertLess(time.perf_counter() - t0, 0.5)
        downs = sum(1 for _, k, _ in backend.log if k == "down")
        ups = sum(1 for _, k, _ in backend.log if k == "up")
        self.assertEqual(downs, ups)

    def test_pause_shifts_the_timeline_instead_of_bursting(self) -> None:
        st = E.PlaySettings(delay_ms=100, humanize_on=False, fatigue_on=False, strum_on=False)
        backend = E.RecordingInput()
        engine = E.Engine(backend)
        engine.start([E.Job("t", "abcdef", st)])
        time.sleep(0.25)
        engine.toggle_pause()
        time.sleep(0.5)
        engine.toggle_pause()
        engine.join(10)
        downs = [t for t, k, _ in backend.log if k == "down"]
        self.assertEqual(len(downs), 6)
        gaps = [b - a for a, b in zip(downs, downs[1:])]
        self.assertGreater(min(gaps), 0.12, gaps)        # no catch-up burst after resume

    def test_repeat_and_stop(self) -> None:
        st = E.PlaySettings(delay_ms=30, humanize_on=False, fatigue_on=False)
        backend, _ = self.run_engine("ab", st, repeat=True, stop_after=0.6)
        self.assertGreater(sum(1 for _, k, _ in backend.log if k == "down"), 4)

    def test_queue_plays_tracks_in_order_with_their_own_tempo(self) -> None:
        backend = E.RecordingInput()
        engine = E.Engine(backend)
        fast = E.PlaySettings(delay_ms=30, humanize_on=False, fatigue_on=False)
        engine.start([E.Job("one", "ab", fast), E.Job("two", "cd", fast)])
        engine.join(15)
        self.assertEqual([c for _, k, c in backend.log if k == "down"], list("abcd"))

    def test_humanize_and_fatigue_stay_bounded(self) -> None:
        st = E.PlaySettings(delay_ms=60, humanize_on=True, humanize_ms=15, fatigue_on=True,
                            strum_on=False)
        backend, _ = self.run_engine("a" * 30, st)
        downs = [t for t, k, _ in backend.log if k == "down"]
        period = (E.KEY_HOLD_MS + 60) / 1000
        worst = max(abs((downs[i] - downs[0]) - i * period) for i in range(len(downs)))
        self.assertLess(worst, 0.015 + 0.012 + 0.006)    # humanize + fatigue + scheduler slop; no random walk

    def test_empty_range_is_reported_not_played(self) -> None:
        backend, _ = self.run_engine("abc", E.PlaySettings(loop_start_pct=50, loop_end_pct=50))
        self.assertEqual(backend.log, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
