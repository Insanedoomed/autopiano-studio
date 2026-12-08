"""Tests for the pure feel helpers: tap tempo and swing values."""

from __future__ import annotations

import unittest

import feel


class TapTempoTests(unittest.TestCase):
    def test_two_taps_set_the_bpm(self) -> None:
        self.assertAlmostEqual(feel.tap_tempo([10.0, 10.5]), 120.0)

    def test_one_tap_is_not_enough(self) -> None:
        self.assertIsNone(feel.tap_tempo([]))
        self.assertIsNone(feel.tap_tempo([10.0]))

    def test_the_median_ignores_one_early_or_late_tap(self) -> None:
        # Intervals: 0.5, 0.5, 0.6 -> median 0.5 = 120 BPM.
        self.assertAlmostEqual(feel.tap_tempo([0.0, 0.5, 1.0, 1.6]), 120.0)

    def test_a_pause_longer_than_two_seconds_is_ignored(self) -> None:
        # Intervals: 0.5, 2.5 (pause), 0.5 -> median 0.5, not the pause.
        self.assertAlmostEqual(feel.tap_tempo([0.0, 0.5, 3.0, 3.5]), 120.0)

    def test_only_the_last_eight_taps_count(self) -> None:
        taps = [0.0, 0.1, 1.0, 1.6, 2.2, 2.8, 3.4, 4.0, 4.6, 5.2]
        # The last eight taps leave 0.6 s intervals: 100 BPM.
        self.assertAlmostEqual(feel.tap_tempo(taps), 100.0)

    def test_a_zero_interval_is_skipped(self) -> None:
        self.assertAlmostEqual(feel.tap_tempo([0.0, 0.5, 0.5]), 120.0)


class SwingPercentTests(unittest.TestCase):
    def test_values_are_clamped_and_garbage_is_zero(self) -> None:
        self.assertEqual(feel.swing_percent("25"), 25.0)
        self.assertEqual(feel.swing_percent(-5), 0.0)
        self.assertEqual(feel.swing_percent(99), 60.0)
        self.assertEqual(feel.swing_percent("no"), 0.0)
        self.assertEqual(feel.swing_percent(float("nan")), 0.0)


if __name__ == "__main__":
    unittest.main()
