"""Tests for the V2 design system, themes, HUD 2.0, layout modes and the main window.

Run everything (V1 + V2) with::

    py -3.13 -m unittest discover -v

The Qt tests run on the ``offscreen`` platform, so no window ever appears and no
keys are ever sent (the window is built with ``RecordingInput``).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QFontDatabase, QKeyEvent, QPalette, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

import engine as eng
import hud_layout as HL
import layout_modes as LM
import hotkey_ui
import storage
import themes as T
import tokens as K
import win_chrome
from containers import (Card, FlowLayout, PageStack, Ruler, Sidebar, TabHost, ThemeGrid,
                        crossfade, ruler_position)
from hud import HudOverlay, resolve_skin
from icons import ICON_NAMES, icon_pixmap
from pages import SCALE_CHOICES, _TransportRow, scale_choice_index, scale_choice_value
from prefs import Prefs, as_bool, parse_pair, parse_scale
from style import manager
from widgets import AccentSlider, Button, Combo, DSpin, Segmented, SettingRow, Spin, Toggle

_app = QApplication.instance() or QApplication([])
_app.setStyle("Fusion")

# The nine original skins, copied from V1 / the AHK script. They must never change.
ORIGINAL_NINE = (
    ("Cosmic", "#101216", "#1c1f26", "#81a1c1", "#a3be8c", "#d08770"),
    ("Cyber", "#0b0813", "#140f24", "#f3e600", "#00f0ff", "#ff0055"),
    ("Crimson", "#140505", "#240a0a", "#ff3333", "#ff8888", "#ffaa00"),
    ("Forest", "#0f1410", "#1a241c", "#528b5b", "#8cb894", "#d2b48c"),
    ("Vapor", "#120a21", "#22143b", "#bd93f9", "#ff79c6", "#8be9fd"),
    ("Stealth", "#121212", "#1e1e1e", "#ffffff", "#aaaaaa", "#666666"),
    ("Amber", "#100b00", "#221700", "#ffb000", "#ffcc55", "#996600"),
    ("Frost", "#2e3440", "#3b4252", "#88c0d0", "#e5e9f0", "#bf616a"),
    ("Amethyst", "#1a0f2e", "#2b1b47", "#d4af37", "#ba9ee2", "#ffdf00"),
)


def overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[0] + b[2] - 0.01 and b[0] < a[0] + a[2] - 0.01 \
        and a[1] < b[1] + b[3] - 0.01 and b[1] < a[1] + a[3] - 0.01


# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------


class TokenTests(unittest.TestCase):
    def test_spacing_is_on_the_8px_grid_with_a_4px_half_step(self) -> None:
        m = K.Metrics()
        self.assertEqual([m.sp(n) for n in (0.5, 1, 2, 3, 4)], [4, 8, 16, 24, 32])
        for n in (0.5, 1, 1.5, 2, 2.5, 3, 4, 6):
            self.assertEqual(m.sp(n) % 4, 0)

    def test_scale_multiplies_everything(self) -> None:
        m = K.Metrics(scale=2.0)
        self.assertEqual(m.sp(1), 16)
        self.assertEqual(m.px(10), 20)
        self.assertEqual(m.fs("body"), 26)
        self.assertEqual(m.h("md"), 64)

    def test_compact_density_tightens_spacing_and_control_height(self) -> None:
        reg, tight = K.Metrics(), K.Metrics(density=K.COMPACT_DENSITY)
        self.assertLess(tight.sp(2), reg.sp(2))
        self.assertEqual(tight.h("md"), reg.h("md") - 4)
        self.assertEqual(tight.h("sm"), reg.h("sm"))

    def test_radius_hierarchy(self) -> None:
        m = K.Metrics(radius=8)
        self.assertEqual(m.r("control"), 8)
        self.assertGreater(m.r("card"), m.r("control"))
        self.assertEqual(K.Metrics(radius=0).r("card"), 0)
        self.assertGreater(m.r("pill"), 100)

    def test_clamping(self) -> None:
        self.assertEqual(K.clamp_scale(5), K.MAX_SCALE)
        self.assertEqual(K.clamp_scale(0.1), K.MIN_SCALE)
        self.assertEqual(K.clamp_scale("junk"), 1.0)
        self.assertEqual(K.clamp_scale(float("nan")), 1.0)
        self.assertEqual(K.clamp_radius(99), 15)
        self.assertEqual(K.clamp_radius(-4), 0)
        self.assertEqual(K.clamp_radius("x"), K.DEFAULT_RADIUS)

    def test_auto_scale_steps_with_logical_screen_height(self) -> None:
        self.assertEqual(K.auto_scale(1080), 1.0)
        self.assertEqual(K.auto_scale(1440), 1.0)
        self.assertEqual(K.auto_scale(1600), 1.25)
        self.assertEqual(K.auto_scale(2160), 1.5)
        self.assertEqual(K.auto_scale(4000), 2.0)

    def test_every_type_role_exists(self) -> None:
        m = K.Metrics()
        for role in K.TYPE_SCALE:
            self.assertGreaterEqual(m.fs(role), 8)


# --------------------------------------------------------------------------
# Themes
# --------------------------------------------------------------------------


class ThemeTests(unittest.TestCase):
    def test_original_nine_are_unchanged_and_first(self) -> None:
        for expected, theme in zip(ORIGINAL_NINE, T.THEMES):
            self.assertEqual((theme.name, theme.bg_main, theme.bg_input, theme.text_primary,
                              theme.text_secondary, theme.accent), expected)
            self.assertEqual(theme.accent2, "")
            self.assertFalse(theme.light)

    def test_there_are_at_least_24_unique_themes(self) -> None:
        self.assertGreaterEqual(len(T.THEMES), 24)
        names = [t.name.casefold() for t in T.THEMES]
        self.assertEqual(len(names), len(set(names)))

    def test_theme_kinds_are_covered(self) -> None:
        self.assertGreaterEqual(sum(t.light for t in T.THEMES), 4)
        self.assertGreaterEqual(sum(t.hc for t in T.THEMES), 1)
        self.assertGreaterEqual(sum(t.has_gradient for t in T.THEMES), 5)
        self.assertGreaterEqual(sum(t.glow > 0 for t in T.THEMES), 5)

    def test_secondary_text_is_readable_on_every_page(self) -> None:
        for t in T.THEMES:
            p = T.derive_palette(t)
            self.assertGreaterEqual(T.contrast_ratio(p.text2, p.bg), 4.5, t.name)
            self.assertGreaterEqual(T.contrast_ratio(p.text2, p.raised), 4.5, t.name)

    def test_all_colours_are_valid_hex(self) -> None:
        for t in T.THEMES:
            for value in (t.bg_main, t.bg_input, t.text_primary, t.text_secondary, t.accent):
                self.assertEqual(T.normalize_hex(value), value, t.name)
            for value in (t.accent2, t.hud.key_white, t.hud.key_black, t.hud.key_label, t.hud.key_hot):
                self.assertTrue(value == "" or T.normalize_hex(value) == value, t.name)
            self.assertIn(t.hud.note_style, T.NOTE_STYLES)

    def test_new_themes_are_readable(self) -> None:
        for t in T.THEMES[T.ORIGINAL_COUNT:]:
            self.assertGreaterEqual(T.contrast_ratio(t.text_primary, t.bg_main), 4.5, t.name)
            self.assertGreaterEqual(T.contrast_ratio(t.text_secondary, t.bg_input), 4.5, t.name)
            self.assertGreaterEqual(T.contrast_ratio(t.accent, t.bg_main), 3.0, t.name)
            if t.hc:
                self.assertGreaterEqual(T.contrast_ratio(t.text_primary, t.bg_main), 7.0, t.name)

    def test_on_accent_text_is_readable_on_every_theme(self) -> None:
        for t in T.THEMES:
            p = T.derive_palette(t)
            self.assertGreaterEqual(T.contrast_ratio(p.on_accent, p.accent), 3.0, t.name)
            self.assertGreaterEqual(T.contrast_ratio(p.on_accent, p.accent2), 3.0, t.name)

    def test_palette_derivation_is_valid_and_layered(self) -> None:
        for t in T.THEMES:
            p = T.derive_palette(t)
            for field_name in ("bg", "sidebar", "surface", "raised", "overlay", "text", "text2", "dim",
                               "border", "border_hi", "accent", "accent2", "accent_hover",
                               "accent_press", "accent_soft", "on_accent", "ok", "warn", "danger"):
                self.assertIsNotNone(T.normalize_hex(getattr(p, field_name)), f"{t.name}.{field_name}")
            self.assertEqual(p.gradient, t.has_gradient)
        dark = T.derive_palette(T.THEMES[0])
        self.assertLess(T.luminance(dark.sidebar), T.luminance(dark.bg))
        light = T.derive_palette(next(t for t in T.THEMES if t.name == "Daylight"))
        self.assertLess(T.luminance(light.sidebar), T.luminance(light.bg))

    def test_colour_maths(self) -> None:
        self.assertEqual(T.mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(T.mix("#102030", "#ffffff", 0), "#102030")
        self.assertAlmostEqual(T.contrast_ratio("#000000", "#ffffff"), 21.0, places=1)
        self.assertEqual(T.normalize_hex("ABC"), "#aabbcc")
        self.assertIsNone(T.normalize_hex("#12"))
        self.assertIsNone(T.normalize_hex(5))
        fixed = T.ensure_contrast("#777777", "#808080", 4.5)
        self.assertGreaterEqual(T.contrast_ratio(fixed, "#808080"), 4.5)

    def test_legacy_five_colour_theme_still_builds(self) -> None:
        t = T.Theme("Plain", "#101010", "#202020", "#ffffff", "#cccccc", "#ff0000")
        self.assertIn("QWidget", T.build_stylesheet(t, 4))
        self.assertEqual(T.next_theme_index(len(T.THEMES) - 1), 0)
        self.assertIs(T.theme_by_index(len(T.THEMES)), T.THEMES[0])

    def test_stylesheet_builds_for_every_theme_scale_and_radius(self) -> None:
        for t in T.THEMES:
            for scale, radius in ((1.0, 6), (2.0, 0), (0.75, 15)):
                css = T.build_stylesheet(t, radius, scale)
                self.assertEqual(css.count("{"), css.count("}"), t.name)
                self.assertNotIn("{p.", css)
                self.assertIn(t.bg_main, css)


class ThemeJsonTests(unittest.TestCase):
    def test_every_theme_round_trips_through_json(self) -> None:
        for t in T.THEMES:
            back = T.import_json(T.export_json(t))
            self.assertEqual(replace(back, builtin=True), t, t.name)

    def test_export_is_readable_json_with_format_marker(self) -> None:
        data = json.loads(T.export_json(T.THEMES[0]))
        self.assertEqual(data["format"], T.THEME_FORMAT)
        self.assertEqual(data["colors"]["accent"], "#d08770")

    def test_import_rejects_bad_input_with_clear_messages(self) -> None:
        for text, needle in (("not json", "JSON"), ("[1, 2]", "object"),
                             ('{"format": "other", "name": "x"}', "format"),
                             ('{"format": "autopiano-theme", "name": ""}', "name"),
                             ('{"name": "x"}', "colors"),
                             ('{"name": "x", "colors": {"bg_main": "#000000"}}', "accent"),
                             ('{"name": "x", "colors": {"bg_main": "red", "bg_input": "#000000", '
                              '"text_primary": "#fff", "text_secondary": "#fff", "accent": "#fff"}}',
                              "bg_main")):
            with self.assertRaises(ValueError, msg=text) as ctx:
                T.import_json(text)
            self.assertIn(needle, str(ctx.exception))

    def test_import_normalises_and_clamps(self) -> None:
        text = json.dumps({"name": "  Mine\x00 ", "glow": 9, "colors": {
            "bg_main": "#ABC", "bg_input": "112233", "text_primary": "#FFFFFF",
            "text_secondary": "#cccccc", "accent": "#ff0000"},
            "hud": {"note_style": "wavy", "panel_alpha": 0.1}})
        t = T.import_json(text)
        self.assertEqual((t.name, t.bg_main, t.bg_input, t.glow), ("Mine", "#aabbcc", "#112233", 1.0))
        self.assertEqual(t.hud.note_style, "block")
        self.assertEqual(t.hud.panel_alpha, 0.4)
        self.assertFalse(t.builtin)

    def test_long_names_are_trimmed(self) -> None:
        self.assertEqual(len(T.clean_name("x" * 200)), T.MAX_NAME)


class ThemeRegistryAndFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_registry_orders_builtin_then_custom_and_wraps(self) -> None:
        reg = T.ThemeRegistry()
        mine = reg.add_custom(replace(T.THEMES[0], name="Mine"))
        self.assertEqual(len(reg), len(T.THEMES) + 1)
        self.assertEqual(reg.themes[-1].name, "Mine")
        self.assertTrue(reg.is_custom("mine"))
        self.assertFalse(mine.builtin)
        self.assertEqual(reg.next_index(len(reg) - 1), 0)
        self.assertEqual(reg.index_of("MINE"), len(reg) - 1)
        self.assertEqual(reg.index_of("nonexistent"), 0)

    def test_custom_theme_cannot_replace_a_builtin(self) -> None:
        reg = T.ThemeRegistry()
        stored = reg.add_custom(replace(T.THEMES[0], name="Cosmic"))
        self.assertEqual(stored.name, "Cosmic 2")
        self.assertEqual(reg.themes[0].bg_main, "#101216")
        self.assertEqual(reg.unique_name("Cosmic"), "Cosmic 3")

    def test_same_name_custom_replaces_and_remove_works(self) -> None:
        reg = T.ThemeRegistry()
        reg.add_custom(replace(T.THEMES[0], name="Mine", accent="#111111"))
        reg.add_custom(replace(T.THEMES[0], name="mine", accent="#222222"))
        self.assertEqual(len(reg.custom), 1)
        self.assertEqual(reg.custom[0].accent, "#222222")
        self.assertTrue(reg.remove_custom("MINE"))
        self.assertFalse(reg.remove_custom("MINE"))

    def test_save_load_delete_custom_theme_files(self) -> None:
        theme = replace(T.THEMES[3], name='We:ird/Name?', builtin=False)
        path = T.save_custom_theme(self.tmp, theme)
        self.assertTrue(path.exists())
        self.assertTrue(path.parent.name == T.CUSTOM_DIR)
        loaded, problems = T.load_custom_themes(self.tmp)
        self.assertEqual(problems, [])
        self.assertEqual(loaded[0].name, theme.name)
        self.assertTrue(T.delete_custom_theme(self.tmp, theme.name))
        self.assertFalse(T.delete_custom_theme(self.tmp, theme.name))

    def test_invalid_theme_files_are_skipped_not_fatal(self) -> None:
        folder = T.custom_dir(self.tmp)
        folder.mkdir()
        (folder / "bad.json").write_text("{nope", encoding="utf-8")
        (folder / "binary.json").write_bytes(b"\xff\xfe\x00\x01")
        T.save_custom_theme(self.tmp, replace(T.THEMES[1], name="Good", builtin=False))
        loaded, problems = T.load_custom_themes(self.tmp)
        self.assertEqual([t.name for t in loaded], ["Good"])
        self.assertEqual(len(problems), 2)

    def test_missing_folder_is_fine(self) -> None:
        self.assertEqual(T.load_custom_themes(self.tmp / "nope"), ([], []))


# --------------------------------------------------------------------------
# HUD 2.0
# --------------------------------------------------------------------------


class HudLayoutTests(unittest.TestCase):
    def test_default_full_m_preset_is_the_v1_size(self) -> None:
        self.assertEqual(HL.PRESET_SIZES["full"]["M"], (780, 310))

    def test_presets_are_ordered_and_above_the_minimum(self) -> None:
        for variant in HL.VARIANTS:
            sizes = [HL.preset_size(variant, p) for p in HL.SIZE_PRESETS]
            self.assertEqual(sizes, sorted(sizes), variant)
            mw, mh = HL.MIN_SIZES[variant]
            for w, h in sizes:
                self.assertGreaterEqual(w, mw)
                self.assertGreaterEqual(h, mh)

    def test_layout_parts_stay_inside_and_do_not_overlap(self) -> None:
        for variant in HL.VARIANTS:
            sizes = [HL.preset_size(variant, p) for p in HL.SIZE_PRESETS] + [HL.MIN_SIZES[variant]]
            for w, h in sizes:
                lay = HL.compute_layout(variant, w, h)
                parts = {n: getattr(lay, n) for n in ("header", "readout", "progress", "lane", "keys", "aux")
                         if getattr(lay, n) is not None}
                for name, r in parts.items():
                    self.assertGreaterEqual(r[0], -0.01, (variant, w, h, name))
                    self.assertGreaterEqual(r[1], -0.01, (variant, w, h, name))
                    self.assertLessEqual(r[0] + r[2], w + 0.01, (variant, w, h, name))
                    self.assertLessEqual(r[1] + r[3], h + 0.01, (variant, w, h, name))
                    self.assertGreaterEqual(r[2], 0)
                    self.assertGreaterEqual(r[3], 0)
                names = list(parts)
                for i, a in enumerate(names):
                    for b in names[i + 1:]:
                        self.assertFalse(overlaps(parts[a], parts[b]), (variant, w, h, a, b))

    def test_each_variant_has_the_parts_it_promises(self) -> None:
        full = HL.compute_layout("full", 780, 310)
        self.assertTrue(all(x is not None for x in (full.header, full.readout, full.progress,
                                                      full.lane, full.keys, full.aux)))
        self.assertEqual(full.rows, 16)
        bar = HL.compute_layout("bar", 560, 60)
        self.assertIsNone(bar.keys)
        self.assertIsNone(bar.lane)
        self.assertIsNotNone(bar.header)
        keys = HL.compute_layout("keys", 780, 150)
        self.assertIsNotNone(keys.keys)
        self.assertIsNone(keys.lane)
        self.assertIsNone(keys.header)
        roll = HL.compute_layout("roll", 560, 520)
        self.assertGreater(roll.lane[3], roll.keys[3] * 3)          # the roll is mostly falling notes
        self.assertGreater(roll.rows, 16)

    def test_scale_factor_grows_with_size(self) -> None:
        self.assertAlmostEqual(HL.scale_factor("full", 780, 310), 1.0)
        self.assertGreater(HL.scale_factor("full", 1320, 500), 1.4)
        self.assertLessEqual(HL.scale_factor("full", 9999, 9999), 1.8)

    def test_preset_detection_and_clamping(self) -> None:
        self.assertEqual(HL.preset_for_size("full", 781, 309), "M")
        self.assertEqual(HL.preset_for_size("roll", 420, 380), "S")
        self.assertEqual(HL.preset_for_size("full", 700, 300), "Custom")
        self.assertEqual(HL.clamp_size("full", 10, 10), HL.MIN_SIZES["full"])
        self.assertEqual(HL.preset_size("bar", "nope"), HL.PRESET_SIZES["bar"]["M"])
        self.assertEqual(HL.valid_variant("nope"), "full")
        self.assertEqual(HL.valid_variant("roll"), "roll")

    def test_count_in_badge_fits_the_minimum_sizes(self) -> None:
        for variant, (w, h) in HL.MIN_SIZES.items():
            d, font = HudOverlay.count_in_metrics(w, h)
            self.assertLessEqual(d, w, variant)
            self.assertLessEqual(d, h, variant)
            self.assertLessEqual(font, d, variant)

    def test_flow_layout_uses_the_design_spacing(self) -> None:
        host = QWidget()
        flow = FlowLayout(host)
        flow.setSpacing(8)
        self.assertEqual(flow.spacing(), 8)
        a, b = QWidget(), QWidget()
        for widget in (a, b):
            widget.setFixedSize(100, 30)
            flow.addWidget(widget)
        host.resize(400, 60)
        host.show()
        QApplication.processEvents()
        self.assertEqual(b.geometry().x() - (a.geometry().x() + a.geometry().width()), 8)
        host.close()

    def test_transport_row_stacks_below_its_breakpoint(self) -> None:
        left, right = [QLabel("A"), QLabel("B")], [QLabel("C")]
        row = _TransportRow(left, right)
        row.show()
        row.resize(300, 100)
        QApplication.processEvents()
        self.assertTrue(row.is_stacked())
        row.resize(700, 100)
        QApplication.processEvents()
        self.assertFalse(row.is_stacked())
        row.close()

    def test_key_fade_curve(self) -> None:
        self.assertEqual(HL.key_alpha(-1), 0.0)
        self.assertEqual(HL.key_alpha(0), 0.0)
        self.assertGreater(HL.key_alpha(0.01), 0.3)             # quick attack
        self.assertEqual(HL.key_alpha(HL.FADE_ATTACK_S + 0.001), 1.0)
        self.assertEqual(HL.key_alpha(HL.FADE_HOLD_S), 1.0)
        samples = [HL.key_alpha(HL.FADE_HOLD_S + i * 0.02) for i in range(1, 17)]
        self.assertEqual(samples, sorted(samples, reverse=True))   # only ever fades
        self.assertEqual(HL.key_alpha(HL.fade_total_s()), 0.0)
        self.assertEqual(HL.key_alpha(5.0), 0.0)


class HudWidgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.settings = QSettings(os.path.join(self.tmp, "s.ini"), QSettings.Format.IniFormat)

    def _playing_hud(self, theme: T.Theme, variant: str) -> HudOverlay:
        hud = HudOverlay(theme, 6)
        hud.set_variant(variant, HL.preset_size(variant, "M"))
        song = eng.parse_sheet("[ceg] d  - e f [gx] t y")
        st = eng.PlaySettings(delay_ms=200)
        plan = eng.build_plan(song, st, "T")
        hud.on_started(eng.PlayInfo("T", plan, st, 0, 1, True))
        hud.on_state(eng.PLAYING)
        now = time.perf_counter()
        hud.on_step(eng.StepInfo(index=1, total=len(plan.steps), t_fire=now, t_next=now + 0.2,
                                 elapsed_s=1.0, remaining_s=4.0, notes_played=3, nps=3.0, delay_ms=200,
                                 speed=1.0, keys=plan.steps[1].keys, avg_late_ms=0.1, max_late_ms=1.0))
        hud.on_keys("ceg-", now)
        return hud

    def test_every_variant_paints_in_every_theme_without_error(self) -> None:
        for theme in T.THEMES:
            for variant in HL.VARIANTS:
                hud = self._playing_hud(theme, variant)
                pm = hud.grab()
                self.assertFalse(pm.isNull(), (theme.name, variant))
                self.assertEqual((pm.width(), pm.height()), HL.preset_size(variant, "M"))
                hud.close()

    def test_idle_hud_paints_too(self) -> None:
        for variant in HL.VARIANTS:
            hud = HudOverlay()
            hud.set_variant(variant)
            self.assertFalse(hud.grab().isNull())

    def test_variant_and_size_persist_per_variant(self) -> None:
        hud = HudOverlay()
        hud.set_variant("roll", (500, 600))
        hud.move(QPoint(120, 140))
        hud.save_geometry(self.settings)
        hud.set_variant("full", (900, 350))
        hud.save_geometry(self.settings)
        self.assertEqual(int(self.settings.value("hud/w")), 900)          # full keeps the V1 key
        self.assertEqual(int(self.settings.value("hud/w_roll")), 500)
        again = HudOverlay()
        again.restore_geometry(self.settings)
        self.assertEqual(again.variant, "full")
        self.assertEqual((again.width(), again.height()), (900, 350))

    def test_v1_settings_file_still_restores(self) -> None:
        self.settings.setValue("hud/x", 30)
        self.settings.setValue("hud/y", 40)
        self.settings.setValue("hud/w", 700)
        self.settings.setValue("hud/h", 280)
        self.settings.setValue("hud/opacity", 0.7)
        hud = HudOverlay()
        hud.restore_geometry(self.settings)
        self.assertEqual((hud.variant, hud.width(), hud.height()), ("full", 700, 280))
        self.assertAlmostEqual(hud.windowOpacity(), 0.7, places=1)

    def test_corrupt_hud_settings_fall_back(self) -> None:
        self.settings.setValue("hud/variant", "banana")
        self.settings.setValue("hud/w", "wide")
        hud = HudOverlay()
        hud.restore_geometry(self.settings)
        self.assertEqual(hud.variant, "full")
        self.assertGreaterEqual(hud.width(), HL.MIN_SIZES["full"][0])

    def test_size_presets_resize_and_report(self) -> None:
        hud = HudOverlay()
        hud.set_variant("keys")
        for preset in HL.SIZE_PRESETS:
            hud.set_size_preset(preset)
            self.assertEqual(hud.size_preset(), preset)
        hud.resize(777, 133)
        self.assertEqual(hud.size_preset(), "Custom")

    def test_size_cannot_go_below_the_variant_minimum(self) -> None:
        hud = HudOverlay()
        hud.set_variant("bar", (10, 10))
        self.assertGreaterEqual(hud.height(), HL.MIN_SIZES["bar"][1])

    def test_skin_resolution_for_every_theme(self) -> None:
        for theme in T.THEMES:
            sk = resolve_skin(theme)
            for value in (sk.white, sk.black, sk.white_label, sk.black_label, sk.hot_white, sk.hot_black):
                self.assertIsNotNone(T.normalize_hex(value), theme.name)
            self.assertGreaterEqual(T.contrast_ratio(sk.white_label, sk.white), 3.0, theme.name)
            self.assertGreaterEqual(T.contrast_ratio(sk.black_label, sk.black), 3.0, theme.name)
        cosmic = resolve_skin(T.THEMES[0])           # original skins keep the V1 key colours
        self.assertEqual(cosmic.white, T.mix("#81a1c1", "#ffffff", 0.78))
        self.assertEqual(cosmic.black, T.mix("#101216", "#000000", 0.55))
        self.assertEqual(cosmic.hot_white, "#d08770")

    def test_static_layers_are_cached_between_frames(self) -> None:
        hud = self._playing_hud(T.THEMES[0], "full")
        hud.show()
        hud.grab()
        key = hud._layers_key
        layer = hud._layers["panel"].cacheKey()
        hud.repaint()
        hud.repaint()
        self.assertEqual(hud._layers_key, key)
        self.assertEqual(hud._layers["panel"].cacheKey(), layer)    # the very same pixmap, not rebuilt
        hud.resize(hud.width() + 10, hud.height())
        hud.repaint()
        self.assertNotEqual(hud._layers_key, key)
        hud.close()

    def test_a_frame_is_cheap(self) -> None:
        hud = self._playing_hud(T.THEMES[0], "roll")
        hud.grab()
        t0 = time.perf_counter()
        for _ in range(30):
            hud.repaint()
        per_frame_ms = (time.perf_counter() - t0) / 30 * 1000
        self.assertLess(per_frame_ms, 25.0)          # generous: offscreen CI machines vary

    def test_edit_mode_toggles_and_still_paints(self) -> None:
        hud = HudOverlay()
        hud.set_edit_mode(True)
        self.assertTrue(hud.edit_mode)
        self.assertFalse(hud.grab().isNull())
        hud.set_edit_mode(False)
        self.assertFalse(hud.edit_mode)

    def test_timer_stops_when_nothing_animates(self) -> None:
        hud = HudOverlay()
        hud.show()
        hud._tick()
        hud._tick()
        self.assertFalse(hud._timer.isActive())
        hud.close()


# --------------------------------------------------------------------------
# Layout modes, prefs, small pure helpers
# --------------------------------------------------------------------------


class LayoutModeTests(unittest.TestCase):
    def test_modes_and_fallbacks(self) -> None:
        self.assertEqual(set(LM.MODES), {"full", "compact", "mini"})
        self.assertEqual(LM.valid_mode("nope"), "full")
        self.assertEqual(LM.valid_mode(None), "full")
        self.assertEqual(LM.main_mode("mini"), "full")
        self.assertEqual(LM.main_mode("compact"), "compact")

    def test_compact_is_smaller_and_tighter_than_full(self) -> None:
        full, compact = LM.MODES["full"], LM.MODES["compact"]
        self.assertLess(compact.min_size[0], full.min_size[0])
        self.assertLess(compact.density, full.density)
        self.assertTrue(full.sidebar_expanded and full.drawer_pinned and full.show_chips)
        self.assertFalse(compact.sidebar_expanded or compact.drawer_pinned)

    def test_fit_size_clamps_to_min_and_screen(self) -> None:
        avail = (1920, 1000)
        self.assertEqual(LM.fit_size("full", 1.0, avail), (1240, 800))
        self.assertEqual(LM.fit_size("full", 1.0, avail, (100, 100)), (1040, 680))
        self.assertEqual(LM.fit_size("full", 1.0, avail, (5000, 5000)), (1920, 1000))
        self.assertEqual(LM.fit_size("full", 1.0, (800, 600)), (800, 600))
        self.assertEqual(LM.fit_size("compact", 2.0, (3840, 2000)), (1760, 1280))
        self.assertEqual(LM.fit_size("compact", 1.0, avail, (0, 0)), LM.MODES["compact"].min_size)


class PrefsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "p.ini")

    def prefs(self) -> Prefs:
        return Prefs(QSettings(self.path, QSettings.Format.IniFormat))

    def test_defaults(self) -> None:
        p = self.prefs()
        self.assertEqual((p.theme, p.radius, p.scale, p.animations), ("Cosmic", 6, "auto", True))
        self.assertEqual((p.layout_mode, p.last_main_mode), ("full", "full"))
        self.assertIsNone(p.window_size("full"))
        self.assertIsNone(p.window_pos())
        self.assertIsNone(p.mini_pos())
        self.assertFalse(p.card_collapsed("anything"))

    def test_round_trip_through_a_real_ini_file(self) -> None:
        p = self.prefs()
        p.theme, p.radius, p.scale, p.animations = "Synthwave", 11, 1.5, False
        p.layout_mode, p.last_main_mode = "mini", "compact"
        p.set_window_size("full", 1300, 850)
        p.set_window_size("compact", 900, 640)
        p.set_window_pos(10, 20)
        p.set_mini_pos(300, 40)
        p.set_card_collapsed("tempo", True)
        p._s.sync()
        q = self.prefs()
        self.assertEqual((q.theme, q.radius, q.scale, q.animations), ("Synthwave", 11, 1.5, False))
        self.assertEqual((q.layout_mode, q.last_main_mode), ("mini", "compact"))
        self.assertEqual((q.window_size("full"), q.window_size("compact")), ((1300, 850), (900, 640)))
        self.assertEqual((q.window_pos(), q.mini_pos()), ((10, 20), (300, 40)))
        self.assertTrue(q.card_collapsed("tempo"))
        self.assertFalse(q.card_collapsed("song"))

    def test_auto_scale_round_trips(self) -> None:
        p = self.prefs()
        p.scale = 2.0
        p.scale = "auto"
        self.assertEqual(p.scale, "auto")

    def test_corrupt_values_never_crash(self) -> None:
        s = QSettings(self.path, QSettings.Format.IniFormat)
        for key, value in (("appearance/radius", "wide"), ("appearance/scale", "huge"),
                           ("appearance/animations", "maybe"), ("layout/mode", "sideways"),
                           ("window/size_full", "big"), ("window/pos", "a,b"), ("mini/pos", 5),
                           ("appearance/theme", "")):
            s.setValue(key, value)
        p = Prefs(s)
        self.assertEqual((p.radius, p.scale, p.animations, p.layout_mode, p.theme),
                         (6, "auto", True, "full", "Cosmic"))
        self.assertIsNone(p.window_size("full"))
        self.assertIsNone(p.window_pos())
        self.assertIsNone(p.mini_pos())

    def test_values_are_clamped_on_write_and_read(self) -> None:
        p = self.prefs()
        p.radius, p.scale = 99, 9.0
        self.assertEqual((p.radius, p.scale), (15, 2.0))

    def test_helpers(self) -> None:
        self.assertTrue(as_bool("true", False))
        self.assertFalse(as_bool("0", True))
        self.assertTrue(as_bool("???", True))
        self.assertEqual(parse_pair("1240x800"), (1240, 800))
        self.assertIsNone(parse_pair("0x5"))
        self.assertIsNone(parse_pair("axb"))
        self.assertEqual(parse_scale("AUTO"), "auto")
        self.assertEqual(parse_scale("1.25"), 1.25)
        self.assertEqual(parse_scale("junk"), "auto")


class SmallHelperTests(unittest.TestCase):
    def test_ruler_position_maps_progress_into_the_loop_range(self) -> None:
        self.assertEqual(ruler_position(0.5, 0, 100), 0.5)
        self.assertAlmostEqual(ruler_position(0.0, 20, 80), 0.2)
        self.assertAlmostEqual(ruler_position(1.0, 20, 80), 0.8)
        self.assertAlmostEqual(ruler_position(0.5, 20, 80), 0.5)
        self.assertEqual(ruler_position(5.0, 0, 100), 1.0)                 # clamped
        self.assertAlmostEqual(ruler_position(0.5, 90, 10), 0.1)           # inverted range collapses

    def test_scale_choices_map_both_ways(self) -> None:
        self.assertEqual(scale_choice_value(0), "auto")
        self.assertEqual(SCALE_CHOICES[0], "Auto")
        for i in range(1, len(SCALE_CHOICES)):
            self.assertEqual(scale_choice_index(scale_choice_value(i)), i)
        self.assertEqual(scale_choice_index(1.0), SCALE_CHOICES.index("100%"))
        self.assertEqual(scale_choice_index(1.3), SCALE_CHOICES.index("125%"))


# --------------------------------------------------------------------------
# Icons and widgets
# --------------------------------------------------------------------------


class IconTests(unittest.TestCase):
    def test_every_icon_draws_something(self) -> None:
        self.assertGreaterEqual(len(ICON_NAMES), 30)
        for name in ICON_NAMES:
            image = icon_pixmap(name, "#ffffff", 48).toImage()
            drawn = any(image.pixelColor(x, y).alpha() > 0 for x in range(0, 48, 2) for y in range(0, 48, 2))
            self.assertTrue(drawn, name)

    def test_unknown_icon_is_a_blank_not_a_crash(self) -> None:
        image = icon_pixmap("no-such-icon", "#ffffff", 24).toImage()
        self.assertTrue(all(image.pixelColor(x, y).alpha() == 0 for x in range(24) for y in range(24)))

    def test_icons_recolour(self) -> None:
        a = icon_pixmap("play", "#ff0000", 32).toImage().pixelColor(14, 16)
        self.assertGreater(a.red(), 200)
        self.assertLess(a.blue(), 50)


class WidgetTests(unittest.TestCase):
    def setUp(self) -> None:
        manager.configure(T.THEMES[0], scale=1.0, density=1.0, radius=6, animations=False)

    def test_toggle_is_a_checkbox(self) -> None:
        t = Toggle("x")
        seen = []
        t.toggled.connect(seen.append)
        t.setChecked(True)
        self.assertTrue(t.isChecked())
        t.toggle()
        self.assertEqual(seen, [True, False])
        self.assertEqual(t._pos.value, 0.0)
        t.setChecked(True)
        self.assertEqual(t._pos.value, 1.0)

    def test_toggle_click_flips_it(self) -> None:
        t = Toggle()
        t.show()
        QTest.mouseClick(t, Qt.MouseButton.LeftButton)
        self.assertTrue(t.isChecked())

    def test_setting_row_click_on_text_flips_the_toggle(self) -> None:
        row = SettingRow("Title", "hint")
        row.resize(400, 60)
        row.show()
        QTest.mouseClick(row.title, Qt.MouseButton.LeftButton)
        self.assertTrue(row.toggle.isChecked())

    def test_segmented_selection_signals_and_keys(self) -> None:
        seg = Segmented(["ms", "BPM", "x"])
        seg.show()
        seen = []
        seg.currentIndexChanged.connect(seen.append)
        seg.setCurrentIndex(1)
        seg.setCurrentIndex(1)                      # no change, no signal
        self.assertEqual(seen, [1])
        seg.set_current_silent(2)
        self.assertEqual((seg.currentIndex(), seen), (2, [1]))
        seg.setCurrentIndex(99)                     # clamps
        self.assertEqual(seg.currentIndex(), 2)
        QTest.keyClick(seg, Qt.Key.Key_Left)
        self.assertEqual(seg.currentIndex(), 1)
        self.assertEqual(seg.currentText(), "BPM")

    def test_segmented_click_selects_the_clicked_segment(self) -> None:
        seg = Segmented(["a", "b", "c", "d"])
        seg.resize(400, 32)
        seg.show()
        QTest.mouseClick(seg, Qt.MouseButton.LeftButton, pos=QPoint(380, 16))
        self.assertEqual(seg.currentIndex(), 3)

    def test_slider_jumps_to_the_clicked_position(self) -> None:
        s = AccentSlider()
        s.setRange(0, 100)
        s.resize(300, 24)
        s.show()
        QTest.mouseClick(s, Qt.MouseButton.LeftButton, pos=QPoint(290, 12))
        self.assertGreater(s.value(), 90)
        QTest.mouseClick(s, Qt.MouseButton.LeftButton, pos=QPoint(5, 12))
        self.assertLess(s.value(), 5)

    def test_slider_keeps_the_qslider_api(self) -> None:
        s = AccentSlider()
        s.setRange(5, 30)
        seen = []
        s.valueChanged.connect(seen.append)
        s.setValue(12)
        QTest.keyClick(s, Qt.Key.Key_Right)
        self.assertEqual(seen, [12, 13])

    @staticmethod
    def _wheel(widget) -> None:
        pos = QPointF(widget.width() / 2, widget.height() / 2)
        event = QWheelEvent(pos, pos, QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, event)

    def test_wheel_over_value_controls_scrolls_instead_of_changing_them(self) -> None:
        slider = AccentSlider()
        slider.setRange(0, 100)
        slider.setValue(50)
        slider.resize(300, 24)
        slider.show()
        self._wheel(slider)
        self.assertEqual(slider.value(), 50)

        combo = Combo()
        combo.addItems(["a", "b", "c"])
        combo.setCurrentIndex(0)
        combo.resize(200, 32)
        combo.show()
        self._wheel(combo)
        self.assertEqual(combo.currentIndex(), 0)

        spin = Spin()
        spin.setRange(0, 100)
        spin.setValue(50)
        spin.resize(120, 32)
        spin.show()
        self._wheel(spin)
        self.assertEqual(spin.value(), 50)

        dspin = DSpin()
        dspin.setRange(0.0, 100.0)
        dspin.setValue(50.0)
        dspin.resize(120, 32)
        dspin.show()
        self._wheel(dspin)
        self.assertEqual(dspin.value(), 50.0)

    def test_wheel_over_a_value_control_scrolls_the_page(self) -> None:
        from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget
        area = QScrollArea()
        area.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        sliders = []
        for _ in range(20):
            slider = AccentSlider()
            slider.setRange(0, 100)
            slider.setValue(50)
            lay.addWidget(slider)
            sliders.append(slider)
        area.setWidget(body)
        area.resize(400, 200)
        area.show()
        QApplication.processEvents()
        self.assertGreater(area.verticalScrollBar().maximum(), 0)
        self._wheel(sliders[0])
        QApplication.processEvents()
        self.assertGreater(area.verticalScrollBar().value(), 0)
        self.assertEqual(sliders[0].value(), 50)

    def test_every_button_variant_paints_every_state(self) -> None:
        for variant in ("primary", "secondary", "ghost", "danger"):
            for checked in (False, True):
                b = Button("Go", "play", variant=variant, hint="F4")
                b.setCheckable(True)
                b.setChecked(checked)
                b.resize(b.sizeHint())
                self.assertFalse(b.grab().isNull())
                b.setEnabled(False)
                self.assertFalse(b.grab().isNull())

    def test_button_sizes_follow_the_tokens(self) -> None:
        self.assertEqual(Button("x", size="lg").sizeHint().height(), manager.metrics.h("lg"))
        self.assertEqual(Button("", "play").sizeHint().width(), manager.metrics.h("md"))
        wide = Button("Play", "play", hint="F4").sizeHint().width()
        self.assertGreater(wide, Button("Play", "play").sizeHint().width())

    def test_button_click_emits_and_hint_text_do_not_change_text(self) -> None:
        b = Button("Play", hint="F4")
        seen = []
        b.clicked.connect(lambda: seen.append(1))
        b.show()
        QTest.mouseClick(b, Qt.MouseButton.LeftButton)
        self.assertEqual((seen, b.text()), ([1], "Play"))

    def test_card_collapse_and_expand(self) -> None:
        card = Card("Title", collapsible=True, key="k")
        from PySide6.QtWidgets import QLabel
        card.add(QLabel("body"))
        states = []
        card.collapsedChanged.connect(states.append)
        card.set_collapsed(True)
        self.assertTrue(card.collapsed)
        self.assertTrue(card._host.isHidden())
        card.set_collapsed(True)                        # no change -> no signal
        card.set_collapsed(False)
        self.assertEqual(states, [True, False])
        self.assertFalse(card._host.isHidden())

    def test_tab_host_matches_the_qtabwidget_api(self) -> None:
        from PySide6.QtWidgets import QLabel
        tabs = TabHost()
        for i in range(3):
            tabs.addTab(QLabel(str(i)), f"T{i}")
        seen = []
        tabs.currentChanged.connect(seen.append)
        self.assertEqual((tabs.count(), tabs.currentIndex()), (3, 0))
        tabs.setCurrentIndex(2)
        self.assertEqual((tabs.currentIndex(), seen), (2, [2]))
        self.assertEqual(tabs.widget(1).text(), "1")
        tabs.setCurrentIndex(7)                         # out of range is ignored
        self.assertEqual(tabs.currentIndex(), 2)

    def test_sidebar_selection_and_collapse(self) -> None:
        sb = Sidebar()
        for name in ("A", "B", "C"):
            sb.add_page(name, "play")
        seen = []
        sb.currentChanged.connect(seen.append)
        sb.set_current(2)
        sb.set_current(2)
        sb.set_current(9)
        self.assertEqual((sb.current(), seen), (2, [2]))
        wide = sb.width()
        sb.set_expanded(False, animate=False)
        self.assertLess(sb.width(), wide)
        self.assertEqual(sb.width(), sb.rail_width())
        sb.set_expanded(True, animate=False)
        self.assertEqual(sb.width(), sb.full_width())

    def test_theme_grid_lists_every_theme_and_emits(self) -> None:
        grid = ThemeGrid()
        grid.resize(900, 600)
        grid.set_themes(list(T.THEMES), "Frost")
        self.assertEqual(len(grid._tiles), len(T.THEMES))
        checked = [t.theme.name for t in grid._tiles if t.isChecked()]
        self.assertEqual(checked, ["Frost"])
        got = []
        grid.themeClicked.connect(got.append)
        grid._tiles[4].click()
        self.assertEqual(got, [T.THEMES[4].name])
        self.assertFalse(grid._tiles[0].grab().isNull())

    def test_ruler_paints_idle_active_and_looped(self) -> None:
        r = Ruler()
        r.resize(400, 28)
        for active in (False, True):
            r.set_progress(0.4, active)
            r.set_loop(20, 70)
            self.assertFalse(r.grab().isNull())

    def test_style_manager_scales_registered_layouts(self) -> None:
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        w = QWidget()
        lay = QVBoxLayout(w)
        manager.spaced(lay, (1, 2, 3, 4), 1)
        self.assertEqual((lay.contentsMargins().left(), lay.contentsMargins().top(), lay.spacing()), (8, 16, 8))
        w2 = QWidget()
        manager.sized(w2, w=100)
        manager.configure(scale=2.0)
        self.assertEqual((lay.contentsMargins().left(), lay.spacing(), w2.width()), (16, 16, 200))
        manager.configure(scale=1.0, density=0.75)
        self.assertEqual(lay.contentsMargins().left(), 6)


# --------------------------------------------------------------------------
# The main window
# --------------------------------------------------------------------------

from tests import fixtures  # noqa: E402

LIB = fixtures.SONGS_DIR


def _copy_songs(dest: Path, count: int = 4) -> list[Path]:
    songs = fixtures.song_files()[:count]
    out = []
    for s in songs:
        target = dest / s.name
        shutil.copy2(s, target)
        out.append(target)
    return out


class WindowTestCase(unittest.TestCase):
    """Builds a MainWindow on a throw-away copy of a few songs (never your real library)."""

    def setUp(self) -> None:
        import ui as U
        self.U = U
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.songs = _copy_songs(self.tmp)
        self.ini = str(self.tmp / "s.ini")
        self.wins: list = []
        from unittest import mock
        patcher = mock.patch.object(U.MainWindow, "_screen_avail", lambda self: (2560, 1440))
        patcher.start()                                    # a roomy virtual screen, also while constructing
        self.addCleanup(patcher.stop)
        self.addCleanup(self._close_all)

    def _close_all(self) -> None:
        from PySide6.QtCore import QEvent
        for win in self.wins:
            win.close()
            for obj in (win.mini, win.hud, win):              # parentless windows would otherwise pile up
                obj.deleteLater()
        self.wins.clear()
        _app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        manager.configure(T.THEMES[0], scale=1.0, density=1.0, radius=6, animations=False)

    def make(self, **prefs) -> "object":
        settings = QSettings(self.ini, QSettings.Format.IniFormat)
        settings.setValue("appearance/animations", False)
        for key, value in prefs.items():
            settings.setValue(key.replace("__", "/"), value)
        self.backend = eng.RecordingInput()
        engine = eng.Engine(self.backend, eng.EngineSignals())
        hud = HudOverlay()
        win = self.U.MainWindow(engine, hud, self.tmp, settings, None)
        self.wins.append(win)
        self.engine, self.hud, self.settings = engine, hud, settings
        return win

    @staticmethod
    def pump(n: int = 3) -> None:
        for _ in range(n):
            _app.processEvents()


class V14LookTests(WindowTestCase):
    """The V1.4 theme chip and the one-time signature skin."""

    def test_a_stock_profile_gets_the_v14_skin_once(self) -> None:
        win = self.make()
        self.assertEqual(win.theme.name, "Cobalt")
        self.assertTrue(win._prefs.v14_look)
        self.assertIn(str(len(T.THEMES)), win.theme_hint.text())

    def test_a_chosen_skin_is_left_alone(self) -> None:
        win = self.make(appearance__theme="Synthwave")
        self.assertEqual(win.theme.name, "Synthwave")
        self.assertTrue(win._prefs.v14_look)              # offered once, never overrides a choice

    def test_the_theme_chip_opens_the_theme_card(self) -> None:
        win = self.make()
        win.theme_card.set_collapsed(True)
        win.theme_chip.clicked.emit()
        self.assertEqual(win.page_title.text(), "Appearance")
        self.assertFalse(win.theme_card.collapsed)
        self.assertIn(win.theme.name, win.diag.text())

    def test_the_header_chip_names_the_live_theme(self) -> None:
        win = self.make()
        win._on_theme_clicked("Synthwave")
        self.assertIn("Synthwave", win.theme_chip.toolTip())
        self.assertIn("glow", win.hud_skin_note.text())


class MiniPlayerRestoreTests(WindowTestCase):
    """Mini Player -> window: the size, the maximized state and the layout come back."""

    def test_leaving_mini_restores_the_window_size(self) -> None:
        win = self.make()
        win.resize(1200, 800)
        win.show()
        self.pump()
        win.set_layout_mode("mini")
        self.pump()
        win.leave_mini()
        self.pump()
        self.assertTrue(win.isVisible())
        self.assertEqual((win.width(), win.height()), (1200, 800))
        self.assertEqual(win.centralWidget().size(), win.size())

    def test_leaving_mini_keeps_a_maximized_window_maximized(self) -> None:
        win = self.make()
        win.showMaximized()
        self.pump()
        self.assertTrue(win.isMaximized())
        win.set_layout_mode("mini")
        self.pump()
        self.assertTrue(win._prefs.window_maximized("full"))
        win.leave_mini()
        self.pump()
        self.assertTrue(win.isMaximized())
        self.assertEqual(win.centralWidget().size(), win.size())

    def test_a_scale_change_keeps_a_maximized_window_maximized(self) -> None:
        win = self.make()
        win.showMaximized()
        self.pump()
        self.assertTrue(win.isMaximized())
        before = win.minimumWidth()
        win.apply_scale(2.0)
        self.pump()
        self.assertTrue(win.isMaximized())
        self.assertGreater(win.minimumWidth(), before)      # the minimum follows the new scale
        big = win.minimumWidth()
        win.apply_scale(1.0)
        self.pump()
        self.assertTrue(win.isMaximized())
        self.assertLess(win.minimumWidth(), big)

    def test_a_maximized_window_reopens_maximized(self) -> None:
        win = self.make()
        win.showMaximized()
        self.pump()
        win._save_window_geometry()
        self.settings.sync()
        again = self.make()
        again.show_initial()
        self.pump()
        self.assertTrue(again.isMaximized())


class TitleBarTests(unittest.TestCase):
    """The Windows colour order for the themed title bar."""

    def test_colorref_uses_windows_byte_order(self) -> None:
        self.assertEqual(win_chrome._colorref("#112233"), 0x00332211)


class ThemedIconTests(WindowTestCase):
    """The title-bar icon is the app mark drawn in the active theme colours."""

    def test_the_window_icon_matches_the_theme(self) -> None:
        win = self.make(appearance__theme="Stealth")
        self.assertFalse(win.windowIcon().isNull())
        sizes = {(s.width(), s.height()) for s in win.windowIcon().availableSizes()}
        self.assertIn((16, 16), sizes)
        self.assertIn((32, 32), sizes)
        before = win.windowIcon().pixmap(32).toImage()
        win._on_theme_clicked("Synthwave")
        after = win.windowIcon().pixmap(32).toImage()
        self.assertFalse(after.isNull())
        self.assertNotEqual(before.pixelColor(6, 6), after.pixelColor(6, 6))


class FullscreenTests(WindowTestCase):
    """F11 uses the whole screen without losing the window's own size."""

    def test_the_header_f11_cap_toggles_full_screen(self) -> None:
        win = self.make()
        win.show()
        win.activateWindow()
        self.pump()
        self.assertEqual(win.chip_box.cap_text("fullscreen"), hotkey_ui.FULLSCREEN_KEY)
        QTest.mouseClick(win.chip_box._items["fullscreen"], Qt.MouseButton.LeftButton)
        self.pump()
        self.assertTrue(win.isFullScreen())
        QTest.mouseClick(win.chip_box._items["fullscreen"], Qt.MouseButton.LeftButton)
        self.pump()
        self.assertFalse(win.isFullScreen())

    def test_the_f11_key_is_bound(self) -> None:
        win = self.make()
        win.show()
        win.activateWindow()
        self.pump()
        QTest.keyClick(win, Qt.Key.Key_F11)
        self.pump()
        self.assertTrue(win.isFullScreen())
        QTest.keyClick(win, Qt.Key.Key_F11)
        self.pump()
        self.assertFalse(win.isFullScreen())

    def test_f11_enters_and_leaves_full_screen(self) -> None:
        win = self.make()
        win.show()
        self.pump()
        win.toggle_fullscreen()
        self.pump()
        self.assertTrue(win.isFullScreen())
        win.toggle_fullscreen()
        self.pump()
        self.assertFalse(win.isFullScreen())
        self.assertTrue(win.isVisible())

    def test_esc_leaves_full_screen(self) -> None:
        win = self.make()
        win.show()
        self.pump()
        win.toggle_fullscreen()
        self.pump()
        win.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                    Qt.KeyboardModifier.NoModifier))
        self.pump()
        self.assertFalse(win.isFullScreen())

    def test_a_maximized_window_returns_maximized(self) -> None:
        win = self.make()
        win.showMaximized()
        self.pump()
        win.toggle_fullscreen()
        self.pump()
        win.toggle_fullscreen()
        self.pump()
        self.assertTrue(win.isMaximized())

    def test_going_to_the_mini_player_leaves_full_screen(self) -> None:
        win = self.make()
        win.show()
        self.pump()
        win.toggle_fullscreen()
        self.pump()
        win.set_layout_mode("mini")
        self.pump()
        win.leave_mini()
        self.pump()
        self.assertFalse(win.isFullScreen())
        self.assertTrue(win.isVisible())

    def test_a_scale_change_keeps_full_screen(self) -> None:
        win = self.make()
        win.resize(1200, 800)
        win.show()
        self.pump()
        win._save_window_geometry()
        size = win._prefs.window_size(win._layout_mode)
        win.toggle_fullscreen()
        self.pump()
        win.apply_scale(1.25)
        self.pump()
        self.assertTrue(win.isFullScreen())
        win._save_window_geometry()
        self.assertEqual(win._prefs.window_size(win._layout_mode), size)
        win.leave_fullscreen()
        self.pump()
        self.assertFalse(win.isFullScreen())
        self.assertTrue(win.isVisible())

    def test_full_screen_does_not_overwrite_the_window_size(self) -> None:
        win = self.make()
        win.resize(1100, 760)
        win.show()
        self.pump()
        win._save_window_geometry()
        size = win._prefs.window_size(win._layout_mode)
        win.toggle_fullscreen()
        self.pump()
        win._save_window_geometry()
        self.assertEqual(win._prefs.window_size(win._layout_mode), size)


class WindowV1CompatibilityTests(WindowTestCase):
    def test_defaults_give_the_same_play_settings_as_v1(self) -> None:
        """Every V1 default is unchanged; a dash is now a rest on purpose (V1.5)."""
        win = self.make()
        st = win._settings_from_ui()
        self.assertEqual((st.delay_ms, st.speed, st.humanize_on, st.humanize_ms, st.strum_on, st.strum_ms,
                          st.fatigue_on, st.sustain, st.arpeggio, st.polyphony, st.invert_case,
                          st.transpose_octaves, st.dash_is_rest, st.loop_start_pct, st.loop_end_pct,
                          st.tempo_exact),
                         (120, 1.0, True, 15, True, 10, True, False, False, 8, False, 0, True, 0.0, 100.0,
                          False))

    def test_every_v1_control_still_exists_under_its_old_name(self) -> None:
        win = self.make()
        for name in ("delay_spin", "bpm_spin", "div_combo", "human_spin", "strum_spin", "rpt_check",
                     "human_check", "chord_check", "fatigue_check", "song_name", "trans_combo", "arp_check",
                     "pedal_check", "invert_check", "dash_check", "poly_spin", "corner_slider", "top_btn",
                     "hud_btn", "hud_edit_btn", "opacity_slider", "queue_box", "play_queue_btn", "tree",
                     "speed_slider", "speed_label", "tabs", "editors", "profile_combo", "scrubber",
                     "stat_notes", "stat_chords", "stat_duration", "loop_start", "loop_end", "diag",
                     "progress_label", "active_note", "current_song", "play_btn", "stop_btn", "pause_btn",
                     "suspend_btn"):
            self.assertTrue(hasattr(win, name), name)
        self.assertEqual(len(win.editors), 3)
        self.assertEqual((win.tabs.count(), win.tabs.currentIndex()), (3, 0))
        self.assertTrue(all(c.isChecked() for c in (win.human_check, win.chord_check, win.fatigue_check)))
        self.assertEqual(win.trans_combo.currentIndex(), 3)

    def test_hotkey_dispatch_and_f9_cycle_through_all_themes(self) -> None:
        win = self.make()
        start = win._theme_index
        total = len(win._registry)
        seen = {win.theme.name}
        for _ in range(total):
            win.on_hotkey("theme")
            seen.add(win.theme.name)
        self.assertEqual(win._theme_index, start)               # full circle
        self.assertEqual(len(seen), total)
        self.assertGreaterEqual(total, 24)
        win.on_hotkey("nonsense")                               # unknown names are ignored

    def test_theme_choice_is_remembered(self) -> None:
        win = self.make()
        win.cycle_theme()
        name = win.theme.name
        self.settings.sync()
        again = self.make()
        self.assertEqual(again.theme.name, name)

    def test_loading_a_legacy_song_fills_the_ui_and_never_modifies_the_file(self) -> None:
        win = self.make()
        target = self.songs[0]
        before = target.read_bytes()
        win.library_panel.select_name(target.stem)
        win._load_selected()
        self.pump()
        self.assertEqual(win.editor.toPlainText(), storage.read_song(target).sheet)
        self.assertEqual(win.song_name.text(), target.stem)
        self.assertEqual(target.read_bytes(), before)
        win._recalc_stats()
        self.assertNotEqual(win.stat_notes.value_text(), "0")
        self.assertEqual(target.read_bytes(), before)           # stats / theme / layout never write songs

    def test_a_legacy_song_does_not_inherit_the_last_song_s_speed(self) -> None:
        win = self.make()
        win.speed_slider.setValue(20)                          # 2.0x left on from another song
        (self.tmp / "Legacy Speed.txt").write_bytes(
            b"150\r\nGeneral\r\nNone\r\n---MUSIC---\r\na b c d")
        win._load_name("Legacy Speed")
        self.pump()
        self.assertEqual(win.speed_slider.value(), 10)
        self.assertTrue(win.speed_note.isHidden())
        storage.write_song(self.tmp / "Fast Saved.txt", storage.SongData(
            sheet="a b c d", delay_ms=150, bpm=100.0, beat_div=4, mode="ms", speed=2.0))
        win._load_name("Fast Saved")
        self.pump()
        self.assertEqual(win.speed_slider.value(), 20)          # its own saved speed is kept
        self.assertFalse(win.speed_note.isHidden())

    def test_save_and_update_write_the_song_file(self) -> None:
        win = self.make()
        win.editor.setPlainText("[ceg] d e")
        win.song_name.setText("My Test Song")
        win.delay_spin.setValue(222)
        win._save_new()
        saved = self.tmp / "My Test Song.txt"
        self.assertTrue(saved.exists())
        self.assertEqual(storage.read_song(saved).sheet, "[ceg] d e")
        win.editor.setPlainText("[ceg] d e f")
        win._update_current()
        self.assertEqual(storage.read_song(saved).sheet, "[ceg] d e f")

    def test_tempo_modes_stay_consistent(self) -> None:
        win = self.make()
        self.assertFalse(win._settings_from_ui().tempo_exact)
        win.mode_seg.setCurrentIndex(1)
        self.assertEqual(win._mode, "bpm")
        self.assertTrue(win.bpm_spin.isEnabled() and not win.delay_spin.isEnabled())
        self.assertTrue(win._settings_from_ui().tempo_exact)      # the BPM is played exactly
        win.bpm_spin.setValue(300.0)
        self.assertEqual(win.delay_spin.value(), eng.bpm_to_ms(300.0, 4))
        win.mode_seg.setCurrentIndex(0)
        self.assertTrue(win.delay_spin.isEnabled())
        self.assertFalse(win._settings_from_ui().tempo_exact)
        win.bpm_spin.setValue(150.0)                              # typing a BPM asks for BPM mode
        self.assertEqual(win._mode, "bpm")
        self.assertTrue(win._settings_from_ui().tempo_exact)
        self.assertEqual(win.delay_spin.value(), eng.bpm_to_ms(150.0, 4))

    def test_loading_a_fast_song_reads_the_bpm_at_the_right_division(self) -> None:
        win = self.make()
        storage.write_song(self.tmp / "Fast Song.txt", storage.SongData(
            sheet="u u u u", delay_ms=95, bpm=631.58, beat_div=4, mode="ms"))
        win._refresh_tree()
        win.library_panel.select_name("Fast Song")
        win._load_selected()
        self.pump()
        self.assertEqual(win._mode, "ms")
        self.assertEqual(win.delay_spin.value(), 95)             # the song's step is untouched
        self.assertEqual(win.div_combo.currentText(), "16")
        self.assertAlmostEqual(win.bpm_spin.value(), eng.ms_to_bpm(95, 16), places=2)
        self.assertIn("1/16", win.diag.text())

    def test_a_bpm_song_with_a_step_rate_bpm_is_relabelled_without_changing_the_step(self) -> None:
        win = self.make()
        storage.write_song(self.tmp / "Fast Exact.txt", storage.SongData(
            sheet="u u u u", delay_ms=115, bpm=519.5, beat_div=4, mode="bpm"))
        win._refresh_tree()
        win.library_panel.select_name("Fast Exact")
        win._load_selected()
        self.pump()
        self.assertEqual(win._mode, "bpm")                      # still exact timing
        self.assertEqual(win.div_combo.currentText(), "16")
        self.assertAlmostEqual(win.bpm_spin.value(), 130.43, places=2)
        self.assertEqual(win.delay_spin.value(), eng.bpm_to_ms(519.5, 4))   # same step
        self.assertIn("1/16", win.diag.text())

    def test_a_legacy_song_is_read_at_a_musical_division(self) -> None:
        win = self.make()
        (self.tmp / "Old Tune.txt").write_bytes(
            b"220\r\nGeneral\r\nNone\r\n---MUSIC---\r\nu u u u")
        win._refresh_tree()
        win.library_panel.select_name("Old Tune")
        win._load_selected()
        self.pump()
        self.assertEqual(win.delay_spin.value(), 220)            # the step is untouched
        self.assertEqual(win.div_combo.currentText(), "8")
        self.assertAlmostEqual(win.bpm_spin.value(), eng.ms_to_bpm(220, 8), places=2)
        self.assertIn("1/8", win.diag.text())

    def test_a_song_with_tempo_changes_keeps_each_change_in_time(self) -> None:
        win = self.make()
        storage.write_song(self.tmp / "Marked Song.txt", storage.SongData(
            sheet="u u u u", delay_ms=95, bpm=631.58, beat_div=4, mode="ms",
            extras={"marks": "t@0=155"}))
        win._refresh_tree()
        win.library_panel.select_name("Marked Song")
        win._load_selected()
        self.pump()
        self.assertEqual(win.div_combo.currentText(), "16")
        self.assertAlmostEqual(win.bpm_spin.value(), 157.89, places=2)
        self.assertAlmostEqual(win._marks[0].bpm, 38.75, places=2)
        self.assertEqual(win._settings_from_ui().tempo_changes[0][1], eng.bpm_to_ms(155, 4))

    def test_paste_timing_sets_bpm_and_match_length(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        QApplication.clipboard().setText("01:29 · 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertEqual(win._mode, "bpm")
        self.assertAlmostEqual(win._parse_length(win.length_edit.text()) or 0.0, 89.0)
        steps = len(eng.parse_sheet(win.editor.toPlainText()).events)
        st = win._settings_from_ui()
        self.assertAlmostEqual(steps * st.delay_ms / 1000.0, 89.0, delta=0.5)
        self.assertIn("Site timing", win._diag_text)

    def test_paste_timing_accepts_bpm_alone(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("Tempo 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertEqual(win._mode, "bpm")
        self.assertAlmostEqual(win.bpm_spin.value(), 120.0)
        self.assertEqual(win.length_edit.text(), "")
        self.assertIn("Site BPM", win._diag_text)

    def test_paste_timing_ignores_a_zero_length(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("00:00 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertEqual(win._mode, "bpm")
        self.assertEqual(win.length_edit.text(), "")
        self.assertAlmostEqual(win.bpm_spin.value(), 120.0)

    def test_paste_timing_without_values_is_reported(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("hello")
        self.assertFalse(win.paste_timing())
        self.assertIn("Paste timing", win._diag_text)

    def test_paste_timing_button_accepts_a_length_alone(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        QApplication.clipboard().setText("1:29")
        win.paste_timing_btn.click()
        self.assertEqual(win._mode, "bpm")
        self.assertAlmostEqual(win._parse_length(win.length_edit.text()) or 0.0, 89.0)
        self.assertIn("Site length", win._diag_text)

    def test_paste_timing_with_a_length_needs_a_sheet(self) -> None:
        win = self.make()
        win.editor.setPlainText("")
        QApplication.clipboard().setText("1:29")
        self.assertTrue(win.paste_timing())
        self.assertIn("Add notes first", win._diag_text)

    def test_paste_timing_repeats_without_growing_the_message(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        QApplication.clipboard().setText("01:29 · 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertTrue(win.paste_timing())
        self.assertEqual(win._diag_text.count("Site timing"), 1)

    def test_paste_timing_rejects_a_page_block(self) -> None:
        win = self.make()
        QApplication.clipboard().setText("01:29 120 BPM 02:00 130 BPM")
        self.assertFalse(win.paste_timing())
        self.assertIn("copy only", win._diag_text.lower())

    def test_undo_paste_timing_restores_the_previous_tempo_and_length(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        before_bpm = win.bpm_spin.value()
        self.assertEqual(win.length_edit.text(), "")
        QApplication.clipboard().setText("01:29 · 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertTrue(win.undo_timing_btn.isEnabled())
        self.assertTrue(win.undo_paste_timing())
        self.assertAlmostEqual(win.bpm_spin.value(), before_bpm)
        self.assertEqual(win.length_edit.text(), "")
        self.assertFalse(win.undo_timing_btn.isEnabled())

    def test_saving_keeps_the_source_link_and_length(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.song_name.setText("Source Test")
        win.song_link_edit.setText("sheetmusicgo.com/en/robloxpiano/source-test")
        win.length_edit.setText("1:29")
        win._save_new()
        path = self.tmp / "Source Test.txt"
        self.assertTrue(path.is_file())
        back = storage.read_song(path)
        source = "https://www.sheetmusicgo.com/en/robloxpiano/source-test"
        self.assertEqual(back.extras.get(storage.SOURCE_KEY), source)
        self.assertEqual(back.extras.get(storage.LENGTH_KEY), "1:29")
        again = self.make()
        again._load_song_data(back, "Source Test")
        self.assertEqual(again.song_link_edit.text(), source)
        self.assertEqual(again.length_edit.text(), "1:29")

    def test_loading_a_song_clears_the_previous_match_length(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.length_edit.setText("1:00")
        win._on_length_edit()
        self.assertIsNotNone(win._match_target)
        win._load_song_data(storage.SongData(sheet="c d", delay_ms=200, category="General"), "Other")
        self.assertIsNone(win._match_target)

    def test_an_unreadable_length_clears_the_old_match_target(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.length_edit.setText("1:00")
        self.assertTrue(win._on_length_edit())
        self.assertIsNotNone(win._match_target)
        win.length_edit.setText("soon")
        self.assertFalse(win._on_length_edit())
        self.assertIsNone(win._match_target)

    def test_switching_tracks_drops_the_previous_match_target(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.length_edit.setText("1:00")
        win._on_length_edit()
        self.assertIsNotNone(win._match_target)
        win.tabs.setCurrentIndex(1)
        self.assertIsNone(win._match_target)
        win.tabs.setCurrentIndex(0)
        self.assertIsNone(win._match_target)

    def test_a_changed_song_link_marks_the_tab_dirty(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.song_name.setText("Link Dirty")
        win._save_new()
        self.assertFalse(win._tab_is_dirty(0))
        win.song_link_edit.setText("sheetmusicgo.com/en/robloxpiano/link-dirty")
        self.assertTrue(win._tab_is_dirty(0))

    def test_a_changed_match_length_marks_the_tab_dirty(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.song_name.setText("Length Dirty")
        win._save_new()
        self.assertFalse(win._tab_is_dirty(0))
        win.length_edit.setText("1:29")
        self.assertTrue(win._tab_is_dirty(0))

    def test_loading_ignores_an_unsafe_link_and_bad_length(self) -> None:
        win = self.make()
        song = storage.SongData(sheet="c d", delay_ms=200,
                                extras={storage.SOURCE_KEY: "javascript:alert(1)",
                                        storage.LENGTH_KEY: "soon"})
        win._apply_song_settings(song)
        self.assertEqual(win.song_link_edit.text(), "")
        self.assertEqual(win.length_edit.text(), "")

    def test_a_whole_sheet_paste_clears_the_old_link_length_and_undo(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.song_link_edit.setText("https://www.sheetmusicgo.com/en/robloxpiano/old")
        win.length_edit.setText("1:00")
        QApplication.clipboard().setText("1:00 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertTrue(win.undo_timing_btn.isEnabled())
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W")
        win._on_paste(True)
        self.assertEqual(win.song_link_edit.text(), "")
        self.assertEqual(win.length_edit.text(), "")
        self.assertFalse(win.undo_timing_btn.isEnabled())
        self.assertIsNone(win._match_target)
        saved = win._song_from_ui("General")
        self.assertNotIn(storage.SOURCE_KEY, saved.extras)
        self.assertNotIn(storage.LENGTH_KEY, saved.extras)

    def test_midi_import_clears_the_old_link_length_and_undo(self) -> None:
        from types import SimpleNamespace
        win = self.make()
        win.editor.setPlainText("a b c d e f g h")
        win.song_link_edit.setText("https://www.sheetmusicgo.com/en/robloxpiano/old")
        win.length_edit.setText("1:29")
        QApplication.clipboard().setText("1:29 120 BPM")
        self.assertTrue(win.paste_timing())
        self.assertTrue(win.undo_timing_btn.isEnabled())
        result = SimpleNamespace(sheet="c d e", beat_div=8, bpm=120.0, delay_ms=100,
                                 marks=(), title="MIDI", warnings=[], notes=3, steps=3)
        win._apply_import_result(result)
        self.assertEqual(win.song_link_edit.text(), "")
        self.assertEqual(win.length_edit.text(), "")
        self.assertFalse(win.undo_timing_btn.isEnabled())
        self.assertIsNone(win._match_target)

    def test_match_length_fits_the_bpm_to_the_printed_time(self) -> None:
        win = self.make()
        sheet = "a b c d e f g h"
        win.editor.setPlainText(sheet)
        steps = len(eng.parse_sheet(sheet).events)
        win.length_edit.setText("3:06")
        win._on_length_edit()
        self.assertEqual(win._mode, "bpm")
        self.assertTrue(win._settings_from_ui().tempo_exact)         # exact grid, no jitter
        secs = steps * win._settings_from_ui().delay_ms / 1000.0
        self.assertAlmostEqual(secs, 186.0, delta=0.5)
        self.assertIn("Match length", win.diag.text())

    def test_match_length_respects_speed_and_space_separators(self) -> None:
        win = self.make()
        sheet = "3 0 W r . [ wx ] 0 W"                 # a site sheet copied with spaces
        win.editor.setPlainText(sheet)
        win.space_check.setChecked(True)
        self.assertTrue(win._settings_from_ui().space_is_separator)
        steps = len(eng.parse_sheet(sheet, space_is_separator=True).events)
        self.assertEqual(steps, 7)
        win.speed_slider.setValue(5)                   # 0.5x
        win.length_edit.setText("1:00")
        win._on_length_edit()
        st = win._settings_from_ui()
        played = steps * eng.effective_delay_ms(st.delay_ms, st.speed, st.sustain) / 1000.0
        self.assertAlmostEqual(played, 60.0, delta=1.0)
        self.assertIn("Match length", win.diag.text())

    def test_speed_above_one_says_the_played_tempo_and_length(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d " * 20)
        win._recalc_stats()
        self.assertTrue(win.speed_note.isHidden())
        win.speed_slider.setValue(20)                        # 2.0x
        self.pump()
        self.assertFalse(win.speed_note.isHidden())
        st = win._settings_from_ui()
        bpm = eng.ms_to_bpm(eng.effective_delay_ms(st.delay_ms, st.speed, st.sustain),
                            int(win.div_combo.currentText()))
        self.assertIn("2x", win.speed_note.text())
        self.assertIn(f"{bpm:.0f} BPM", win.speed_note.text())
        win.speed_slider.setValue(10)                        # back to 1.0x
        self.pump()
        self.assertTrue(win.speed_note.isHidden())

    def test_a_tempo_change_at_the_start_is_not_hidden_by_target_bpm(self) -> None:
        win = self.make()
        self.assertTrue(win.start_note.isHidden())
        storage.write_song(self.tmp / "Marked Start.txt", storage.SongData(
            sheet="a b c d", delay_ms=141, bpm=212.0, beat_div=8, mode="ms",
            extras={"marks": "t@0=106"}))
        win._load_name("Marked Start")
        self.pump()
        self.assertFalse(win.start_note.isHidden())
        self.assertIn("Starts at 106 BPM", win.start_note.text())
        self.assertIn("Target BPM", win.start_note.text())

    def test_the_speed_note_uses_a_tempo_change_at_the_start(self) -> None:
        win = self.make()
        storage.write_song(self.tmp / "Marked Start.txt", storage.SongData(
            sheet="a b c d", delay_ms=141, bpm=212.0, beat_div=8, mode="ms",
            extras={"marks": "t@0=106"}))
        win._load_name("Marked Start")
        win.speed_slider.setValue(20)                        # 2.0x
        self.pump()
        note = win.speed_note.text()
        self.assertIn("106", note)
        self.assertNotIn("423", note)                        # the base 212 x2, not the mark 106 x2
        st = win._settings_from_ui()
        played = eng.ms_to_bpm(eng.effective_delay_ms(eng.bpm_to_ms(106, 8), st.speed, st.sustain),
                               int(win.div_combo.currentText()))
        self.assertIn(f"{played:.0f} BPM", note)

    def test_pasting_a_site_copy_reads_its_spaces_as_gaps(self) -> None:
        win = self.make()
        win.mode_seg.setCurrentIndex(1)
        win.div_combo.setCurrentText("4")
        win.bpm_spin.setValue(120.0)
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)   # what a paste leaves behind
        win._on_paste(True)                                  # a whole-sheet paste
        self.assertTrue(win.space_check.isChecked())
        self.assertEqual(win.div_combo.currentText(), "8")     # the site's groups are eighth notes
        self.assertIn("separate the notes", win.diag.text())
        st = win._settings_from_ui()
        parsed = eng.parse_sheet(win.editor.toPlainText(), st.dash_is_rest, st.space_is_separator)
        plan = eng.build_plan(parsed, st)
        self.assertAlmostEqual(plan.duration_s(st), len(plan.steps) * 250 / 1000, delta=1.0)
        # every step is an eighth note at 120 BPM (250 ms), not 500 ms

    def test_match_length_warns_when_a_later_tempo_change_undoes_it(self) -> None:
        win = self.make()
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)
        win.space_check.setChecked(True)
        win.mode_seg.setCurrentIndex(1)
        win.div_combo.setCurrentText("4")
        win.bpm_spin.setValue(120.0)
        win.length_edit.setText("3:06")
        win._on_length_edit()
        self.assertIn("Match length", win.diag.text())
        win.div_combo.setCurrentText("8")                   # the grid changes after the match
        self.assertIn("these settings play", win.diag.text())

    def test_typing_plain_text_leaves_the_space_reading_alone(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c")
        win._on_paste(True)
        self.assertFalse(win.space_check.isChecked())

    def test_pasting_a_chord_into_a_saved_song_keeps_its_reading(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d " * 40)
        win._saved_flags[win.editor.toPlainText().strip()] = False
        win.editor.setPlainText("a b c d " * 40 + "[ cg ]")
        win._on_paste(False)                                 # a snippet, not a whole sheet
        self.assertFalse(win.space_check.isChecked())

    def test_a_partial_loop_still_shows_the_whole_song_length(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d " * 20)
        win._recalc_stats()
        full = win.stat_duration.value_text()
        win.loop_end.setValue(50)
        self.pump()
        self.assertTrue(win.stat_duration.value_text().endswith(full))
        self.assertIn(" of ", win.stat_duration.value_text())

    def test_match_length_fits_the_whole_sheet_under_a_loop(self) -> None:
        win = self.make()
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)
        win.space_check.setChecked(True)
        win.mode_seg.setCurrentIndex(1)
        win.loop_start.setValue(50)
        win.length_edit.setText("3:06")
        win._on_length_edit()
        st = win._settings_from_ui()
        full = replace(st, loop_start_pct=0.0, loop_end_pct=100.0)
        parsed = eng.parse_sheet(win.editor.toPlainText(), st.dash_is_rest, st.space_is_separator)
        self.assertAlmostEqual(eng.build_plan(parsed, full).duration_s(full), 186.0, delta=2.0)

    def test_match_length_keeps_the_bpm_near_the_printed_one(self) -> None:
        win = self.make()
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 98)   # 686 steps, like the real sheet
        win.space_check.setChecked(True)
        win.mode_seg.setCurrentIndex(1)                            # the user is on the BPM grid
        win.div_combo.setCurrentText("4")
        win.bpm_spin.setValue(120.0)
        win.length_edit.setText("3:06")
        win._on_length_edit()
        self.assertEqual(win.div_combo.currentText(), "8")        # 110.65 BPM, not 221.4
        self.assertAlmostEqual(win.bpm_spin.value(), 110.65, places=2)

    def test_space_switch_says_what_both_readings_cost(self) -> None:
        win = self.make()
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)     # a site copy: spaces everywhere
        win._recalc_stats()
        self.assertFalse(win.space_note.isHidden())
        note = win.space_note.text()
        self.assertIn("every space is a rest", note)
        self.assertIn("only separate the notes", note)           # both lengths are shown
        win.space_check.setChecked(True)
        win._recalc_stats()
        self.assertTrue(win._settings_from_ui().space_is_separator)
        self.assertFalse(win.space_note.isHidden())              # the other reading is never silent
        self.assertTrue(win.space_note.text().startswith("On,"))  # the active reading comes first

    def test_space_note_is_quiet_for_a_saved_song(self) -> None:
        win = self.make()
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)
        win._saved_flags[win.editor.toPlainText().strip()] = False   # this text is what the file holds
        win._recalc_stats()
        self.assertTrue(win.space_note.isHidden())

    def test_pasting_over_a_loaded_song_still_explains_the_spaces(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d " * 20)
        win._saved_flags[win.editor.toPlainText().strip()] = False
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)   # a site copy replaced it
        win._recalc_stats()
        self.assertFalse(win.space_note.isHidden())

    def test_each_tab_keeps_the_reading_its_sheet_was_saved_with(self) -> None:
        win = self.make()
        win.editor.setPlainText("a b c d " * 40)              # track 1: a saved AHK sheet
        win._saved_flags[win.editor.toPlainText().strip()] = False
        win.tabs.setCurrentIndex(1)
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)   # track 2: a saved site sheet
        win._saved_flags[win.editor.toPlainText().strip()] = True
        win.space_check.setChecked(True)
        win._recalc_stats()
        win.tabs.setCurrentIndex(0)                           # back to the AHK track
        self.assertFalse(win.space_check.isChecked())         # its own reading, not the other tab's
        self.assertTrue(win.space_note.isHidden())
        win.tabs.setCurrentIndex(1)
        self.assertTrue(win.space_check.isChecked())

    def test_space_note_counts_only_what_will_play(self) -> None:
        win = self.make()
        win.editor.setPlainText("3 0 W r [ Wx ] 0 W " * 20)
        win.loop_start.setValue(50)
        win._recalc_stats()
        st = win._settings_from_ui()
        parsed = eng.parse_sheet(win.editor.toPlainText(), st.dash_is_rest, st.space_is_separator)
        steps = len(eng.build_plan(parsed, st).steps)     # the looped range, not the whole sheet
        self.assertIn(f"{steps} steps", win.space_note.text())

    def test_remembered_space_switch_is_restored_at_startup(self) -> None:
        win = self.make(notation__spaces_separate=True)
        self.assertTrue(win.space_check.isChecked())
        self.assertTrue(win._settings_from_ui().space_is_separator)

    def test_loading_a_site_sheet_restores_its_space_separators(self) -> None:
        win = self.make()
        win.space_check.setChecked(False)
        win._apply_song_settings(storage.SongData(sheet="3 0 W r", delay_ms=500, mode="bpm",
                                                  bpm=120, beat_div=8, space_is_separator=True))
        self.assertTrue(win.space_check.isChecked())
        self.assertTrue(win._settings_from_ui().space_is_separator)
        win._apply_song_settings(storage.SongData(sheet="a b", delay_ms=120))
        self.assertFalse(win.space_check.isChecked())     # a file without the key was made with rests

    def test_length_parsing_and_bad_input(self) -> None:
        win = self.make()
        self.assertEqual(win._parse_length("3:06"), 186.0)
        self.assertEqual(win._parse_length("186"), 186.0)
        self.assertEqual(win._parse_length("1:02:03"), 3723.0)
        self.assertIsNone(win._parse_length("soon"))
        self.assertIsNone(win._parse_length("0:00"))
        before = win._settings_from_ui()
        win.length_edit.setText("soon")
        win._on_length_edit()
        self.assertEqual(win._settings_from_ui().delay_ms, before.delay_ms)
        self.assertIn("mm:ss", win.diag.text())

    def test_profiles_change_only_humanize_and_strum(self) -> None:
        win = self.make()
        win.profile_combo.setCurrentIndex(1)
        self.assertEqual((win.human_spin.value(), win.strum_spin.value()), (0, 0))
        win.profile_combo.setCurrentIndex(2)
        self.assertEqual((win.human_spin.value(), win.strum_spin.value()), (32, 22))

    def test_play_requires_a_real_sheet_and_goes_through_the_engine(self) -> None:
        win = self.make()
        win.tabs.setCurrentIndex(1)                              # untouched placeholder
        win.play()
        self.assertIn("Empty", win._diag_text)
        self.assertEqual(self.backend.log, [])
        win.tabs.setCurrentIndex(0)
        win.editor.setPlainText("c d e")
        win.delay_spin.setValue(20)
        win.play()
        deadline = time.time() + 5
        while (self.engine.state != eng.STOPPED or not self.backend.log) and time.time() < deadline:
            self.pump()
            time.sleep(0.01)
        self.pump(3)
        downs = [ch for _t, kind, ch in self.backend.log if kind == "down"]
        self.assertEqual(downs, ["c", "d", "e"])                 # keys came from the engine, not the UI

    def test_sheet_editor_keeps_undoable_replace(self) -> None:
        win = self.make()
        ed = win.editor
        ed.setPlainText("abc")
        ed.replace_text("xyz")
        ed.undo()
        self.assertEqual(ed.toPlainText(), "abc")

    def test_chord_quantizer_button_still_works(self) -> None:
        win = self.make()
        win.editor.setPlainText("c  d")
        win._quantize()
        self.assertEqual(win.editor.toPlainText(), eng.quantize_sheet("c  d"))

    def test_queue_add_clear(self) -> None:
        win = self.make()
        win.library_panel.select_name(self.songs[1].stem)
        win._queue_add()
        self.assertEqual(len(win._queue), 1)
        self.assertIn("Queue 1", win.diag.text())
        win._queue_clear()
        self.assertEqual(win._queue, [])

    def test_suspend_button_calls_the_hotkey_manager(self) -> None:
        class FakeHotkeys:
            calls = 0

            def toggle_suspend(self) -> None:
                FakeHotkeys.calls += 1

        settings = QSettings(self.ini, QSettings.Format.IniFormat)
        settings.setValue("appearance/animations", False)
        backend = eng.RecordingInput()
        win = self.U.MainWindow(eng.Engine(backend, eng.EngineSignals()), HudOverlay(), self.tmp, settings,
                                FakeHotkeys())
        self.wins.append(win)
        self.assertTrue(win.suspend_btn.isEnabled())
        win.suspend_btn.click()
        self.assertEqual(FakeHotkeys.calls, 1)
        win.on_hotkeys_suspended(True)
        self.assertEqual(win.suspend_btn.text(), "Resume hotkeys")
        self.assertIn("suspended", win.suspend_chip._text)
        bare = self.make()
        self.assertFalse(bare.suspend_btn.isEnabled())              # no manager (tests) -> disabled

    def test_suspend_state_shows_a_notice(self) -> None:
        win = self.make()
        win.on_hotkeys_suspended(True)
        self.assertFalse(win.subtitle.isHidden())
        self.assertIn("F8", win.subtitle.text())
        win.on_hotkeys_suspended(False)
        self.assertTrue(win.subtitle.isHidden())


class WindowShellTests(WindowTestCase):
    def test_six_pages_switch_with_the_sidebar(self) -> None:
        win = self.make()
        win.show_initial()
        self.assertEqual(win.stack.count(), 6)
        for i, title in enumerate(("Play", "Practice", "Library", "Studio", "Appearance",
                                   "Hotkeys")):
            win.show_page(i)
            self.pump()
            self.assertEqual(win.stack.currentIndex(), i)
            self.assertEqual(win.page_title.text(), title)
            self.assertEqual(win.page_hint.text(), self.U.PAGE_HINTS[i])
            self.assertTrue(win.page_hint.text())
            self.assertFalse(win.grab().isNull())

    def test_switching_to_the_library_does_not_rebuild_the_table(self) -> None:
        from unittest import mock
        win = self.make()
        win.show_initial()
        self.pump()
        with mock.patch.object(win.library_panel, "rebuild") as rebuilt:
            win.show_page(2)
            self.pump()
        rebuilt.assert_not_called()
        self.assertEqual(win.stack.currentIndex(), 2)

    def test_a_second_page_switch_replaces_the_first_snapshot(self) -> None:
        win = self.make()
        win.show_initial()
        win.motion_check.setChecked(True)
        self.pump()
        win.stack.setCurrentIndex(1)
        first = win.stack._fx_overlay
        self.assertIsNotNone(first)
        win.stack.setCurrentIndex(2)
        self.assertEqual(win.stack.currentIndex(), 2)
        self.assertIsNot(win.stack._fx_overlay, first)
        self.assertFalse(first.isVisible())

    def test_play_main_column_has_no_sideways_scroll(self) -> None:
        if not QFontDatabase.families():
            self.skipTest("the offscreen platform has no fonts; text widths are not real")
        win = self.make()
        win.show_initial()
        win.show_page(0)
        self.pump(5)
        try:
            for scale, size in ((0.75, (1040, 680)), (1.0, (1040, 800)), (1.0, (1240, 800)),
                                (1.25, (1550, 1000))):
                manager.configure(scale=scale)
                win.resize(*size)
                self.pump(5)
                self.assertEqual(win.main_scroll.horizontalScrollBar().maximum(), 0,
                                 (scale, size))
        finally:
            manager.configure(scale=1.0)

    def _assert_header_strip_fits(self, win, tag: object) -> None:
        """Every cap and label keeps its full width, and the strip height holds them."""
        from ui import HEADER_KEYS
        from widgets import KeyCap

        self.assertTrue(win.chip_box.isVisible(), tag)
        left = win.chip_box.mapTo(win, QPoint(0, 0)).x()
        right = win.chip_box.mapTo(win, QPoint(win.chip_box.width(), 0)).x()
        self.assertGreaterEqual(left, 0, tag)
        self.assertLessEqual(right, win.width(), tag)
        labels = [lab for lab in win.chip_box.findChildren(QLabel)
                  if lab.objectName() == "hint"]
        caps = win.chip_box.findChildren(KeyCap)
        self.assertEqual(len(labels), len(HEADER_KEYS), tag)
        self.assertEqual(len(caps), len(HEADER_KEYS), tag)
        for label in labels:
            self.assertTrue(label.isVisible(), (tag, label.text()))
            self.assertGreaterEqual(label.width(), label.sizeHint().width(),
                                    (tag, label.text()))
        for cap in caps:
            self.assertTrue(cap.isVisible(), tag)
            self.assertGreaterEqual(cap.width(), cap.sizeHint().width(), tag)
        self.assertGreaterEqual(win.chip_box.height(),
                                win.chip_box.heightForWidth(win.chip_box.width()), tag)

    def test_header_strip_shows_every_key_without_clipping(self) -> None:
        win = self.make()
        win.show_initial()
        self.pump(5)
        self.assertEqual(win.chip_box.cap_text("preview"), "F2")
        labels = [lab.text() for lab in win.chip_box.findChildren(QLabel)
                  if lab.objectName() == "hint"]
        self.assertIn("Preview", labels)                       # the user can see what F2 does
        for width in (1040, 1240, 1400, 1600):
            win.resize(width, 800)
            self.pump(5)
            self._assert_header_strip_fits(win, width)
        try:
            for scale, size in ((1.25, (1600, 900)), (2.0, (1800, 1000))):
                manager.configure(scale=scale)
                win.resize(*size)
                self.pump(8)
                self._assert_header_strip_fits(win, (scale, win.width()))
        finally:
            manager.configure(scale=1.0)
        try:
            win.set_hotkey_preset(True)                         # longer Ctrl+Alt caps still wrap
            win.resize(1400, 800)
            self.pump(8)
            self._assert_header_strip_fits(win, "safe preset")
            self.assertEqual(win.chip_box.cap_text("preview"), "Ctrl+Alt+F2")
        finally:
            win.set_hotkey_preset(False)

    def test_play_side_panel_does_not_crop_its_cards(self) -> None:
        # Long values used to widen the drawer cards past its viewport, so the
        # right edge was invisible and reachable only by sideways scrolling.
        # 90 % covers the older 1600 px screenshot; the test below covers the
        # lower Game focus / analysis / profile cards at 75 %.
        win = self.make()
        win.show_initial()
        win.show_page(0)
        self.pump(5)
        area = win.drawer._content
        page = win.stack.currentWidget()
        try:
            for scale in (1.0, 0.9):
                manager.configure(scale=scale)
                for width in (1280, 1600):
                    win.resize(width, 800)
                    self.pump(5)
                    self.assertLessEqual(area.widget().minimumSizeHint().width(),
                                         area.viewport().width(), (scale, width))
                    self.assertLessEqual(area.widget().width(), area.viewport().width(),
                                         (scale, width))
                    for card in area.widget().findChildren(Card):
                        self.assertLessEqual(card.minimumSizeHint().width(), area.viewport().width(),
                                             (scale, width, card.key))
                        card_right = card.mapTo(area.viewport(), QPoint(card.width(), 0)).x()
                        self.assertLessEqual(card_right, area.viewport().width(),
                                             (scale, width, card.key))
                    right = win.drawer.mapTo(page, QPoint(win.drawer.width(), 0)).x()
                    self.assertLessEqual(right, page.width(), (scale, width))
        finally:
            manager.configure(scale=1.0)

    def test_preview_and_metronome_live_in_studio(self) -> None:
        # Preview through the speakers sat below the fold in the Play drawer;
        # it belongs with the other sound settings on the Studio page.
        win = self.make()
        win.show_initial()
        win.show_page(3)
        self.pump(5)
        studio = win.stack.widget(3)
        for control in (win.preview_check, win.metro_check, win.count_check, win.volume_slider):
            self.assertTrue(studio.isAncestorOf(control))
            self.assertTrue(control.isVisible())
            self.assertFalse(win.drawer.isAncestorOf(control))
        self.assertTrue(win.preview_row.isVisible())

    def test_studio_columns_stack_at_the_minimum_width(self) -> None:
        # 1040 px is the smallest supported window; two side-by-side columns
        # clipped the Pitch/Chords/Notation cards, so they stack instead.
        win = self.make()
        win.show_initial()
        win.show_page(3)
        win.resize(1240, 800)
        self.pump(8)
        self.assertFalse(win.studio_columns.is_stacked())
        try:
            manager.configure(scale=1.25)          # the larger fonts need the stack too
            self.pump(8)
            self.assertTrue(win.studio_columns.is_stacked())
        finally:
            manager.configure(scale=1.0)
        self.pump(8)
        self.assertFalse(win.studio_columns.is_stacked())

        win.resize(1040, 680)
        self.pump(8)
        self.assertTrue(win.studio_columns.is_stacked())
        page = win.stack.widget(3)
        for card in win.studio_columns.findChildren(Card):
            self.assertLessEqual(card.minimumSizeHint().width(), page.width(), card.key)
            right = card.mapTo(page, card.rect().topRight()).x()
            self.assertLessEqual(right, page.width(), card.key)
        for control in win.studio_columns.findChildren(Button) + \
                win.studio_columns.findChildren(Segmented):
            if control.isVisible():
                self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())

    def test_play_layout_has_an_horizontal_fallback_at_125_percent(self) -> None:
        # A larger UI scale makes the editor wider than its column. The main
        # column must become horizontally scrollable, and the drawer cards must
        # still fit; the drawer itself no longer has a horizontal fallback.
        win = self.make()
        self.assertEqual(win.open_song_btn.text(), "Open song")
        try:
            manager.configure(scale=1.25)
            win.show_initial()
            win.resize(1280, 720)
            win.show_page(0)
            self.pump(8)
            self.assertEqual(win.main_scroll.horizontalScrollBarPolicy(),
                             Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.assertEqual(win.main_scroll.verticalScrollBarPolicy(),
                             Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.assertGreater(win.main_scroll.horizontalScrollBar().maximum(), 0)
            self.assertGreater(win.main_scroll.verticalScrollBar().maximum(), 0)
            main = win.main_scroll
            main.ensureWidgetVisible(win.play_btn)
            self.pump(5)
            pos = win.play_btn.mapTo(main.viewport(), QPoint(0, 0))
            self.assertGreaterEqual(pos.x(), 0)
            self.assertLessEqual(pos.x() + win.play_btn.width(), main.viewport().width())
            self.assertGreaterEqual(pos.y(), 0)
            self.assertLessEqual(pos.y() + win.play_btn.height(), main.viewport().height())
            area = win.drawer._content
            self.assertEqual(area.horizontalScrollBarPolicy(),
                             Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.assertEqual(area.horizontalScrollBar().maximum(), 0)
            for card in area.widget().findChildren(Card):
                pos = card.mapTo(area.viewport(), QPoint(0, 0))
                self.assertLessEqual(pos.x() + card.width(), area.viewport().width(), card.key)
        finally:
            manager.configure(scale=1.0)

    def test_play_drawer_actions_and_tempo_fit_inside_their_cards(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(0)
        self.pump(5)
        area = win.drawer._content
        song = next(card for card in area.widget().findChildren(Card) if card.key == "song")
        tempo = next(card for card in area.widget().findChildren(Card) if card.key == "tempo")
        groups = ((win.save_btn, win.save_copy_btn), (win.export_btn, win.copy_btn),
                  (win.new_btn, win.open_btn, win.import_btn),
                  (win.browse_btn, win.paste_btn))
        try:
            for scale in (0.75, 1.0, 1.25):
                manager.configure(scale=scale)
                self.assertEqual(win.drawer.full_width(), manager.metrics.px(360),
                                 "the Play panel keeps its original width")
                for width in (1040, 1280, 1600):
                    win.resize(width, 800)
                    self.pump(5)
                    for group in groups:
                        self.assertEqual(len({b.y() for b in group}), 1,
                                         (scale, width, group[0].text()))
                        for left, right in zip(group, group[1:]):
                            self.assertGreater(right.x(), left.x(),
                                               (scale, width, left.text(), right.text()))
                        for button in group:
                            right = button.mapTo(song, button.rect().topRight()).x()
                            self.assertLessEqual(right, song.width(), (scale, width, button.text()))
                    self.assertEqual(area.horizontalScrollBarPolicy(),
                                     Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                    self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                    for card in (song, tempo):
                        right = card.mapTo(area.viewport(), card.rect().topRight()).x()
                        self.assertLessEqual(right, area.viewport().width(), (scale, width, card.key))
                        right = card.mapTo(win, card.rect().topRight()).x()
                        self.assertLessEqual(right, win.width(), (scale, width, card.key))
                    for control in (win.mode_seg, win.delay_spin, win.bpm_spin, win.div_combo,
                                    win.length_edit):
                        right = control.mapTo(tempo, control.rect().topRight()).x()
                        self.assertLessEqual(right, tempo.width(), (scale, width, control))
                    for control in (win.song_link_edit, win.open_link_btn):
                        right = control.mapTo(song, control.rect().topRight()).x()
                        self.assertLessEqual(right, song.width(), (scale, width, control))
        finally:
            manager.configure(scale=1.0)

    def test_play_drawer_caps_oversized_content_instead_of_scrolling_sideways(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(0)
        self.pump(5)
        area = win.drawer._content
        games = next(card for card in area.widget().findChildren(Card) if card.key == "games")
        analysis = next(card for card in area.widget().findChildren(Card) if card.key == "analysis")
        try:
            manager.configure(scale=0.75)
            win.resize(1600, 900)
            self.pump(5)
            # A real value must wrap inside its card, not be clipped at the edge.
            win.stat_key.setText("F sharp harmonic minor with a long descriptive suffix")
            # Simulate a long Windows-font label or a wide value in a lower card.
            win.game_note.setMinimumWidth(2000)
            self.pump(8)
            self.assertEqual(area.horizontalScrollBar().maximum(), 0)
            self.assertLessEqual(area.widget().width(), area.viewport().width())
            right = games.mapTo(area.viewport(), games.rect().topRight()).x()
            self.assertLessEqual(right, area.viewport().width())
            right = win.stat_key.mapTo(analysis, win.stat_key.rect().topRight()).x()
            self.assertLessEqual(right, analysis.width())
            self.assertGreater(win.stat_key.height(), win.stat_key.fontMetrics().height())
        finally:
            manager.configure(scale=1.0)

    def test_play_transport_is_reachable_at_720px_tall(self) -> None:
        # The main scroll area must expose the bottom transport instead of
        # clipping its last 47 px at the common 1280x720 window size.
        win = self.make()
        win.show_initial()
        win.resize(1280, 720)
        win.show_page(0)
        self.pump(8)
        main = win.main_scroll
        self.assertEqual(main.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.assertGreater(main.verticalScrollBar().maximum(), 0)
        main.verticalScrollBar().setValue(main.verticalScrollBar().maximum())
        self.pump(5)
        pos = win.play_btn.mapTo(main.viewport(), QPoint(0, 0))
        self.assertGreaterEqual(pos.y(), 0)
        self.assertLessEqual(pos.y() + win.play_btn.height(), main.viewport().height())

    def test_add_songs_button_is_icon_only_until_its_label_fits(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(2)
        self.pump(8)
        button = win.add_songs_btn
        for width in (800, 1000):
            win.resize(width, 900)
            self.pump(8)
            self.assertEqual(button.text(), "", width)
            self.assertLessEqual(button.width(), button.sizeHint().width() + 1)
        for width in (1200, 1600):
            win.resize(width, 900)
            self.pump(8)
            self.assertEqual(button.text(), "Add songs\u2026", width)
            self.assertGreaterEqual(button.width(), button.sizeHint().width())

    def test_library_has_an_add_songs_button(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(2)
        win.resize(800, 800)
        self.pump(8)
        button = win.add_songs_btn
        self.assertTrue(button.isVisible())
        self.assertTrue(button.toolTip())
        # The default 800 px window leaves no room for the label: icon only, never
        # a clipped half word.
        self.assertEqual(button.text(), "")
        pos = button.mapTo(win.library_panel, QPoint(0, 0))
        self.assertGreaterEqual(pos.x(), 0)
        self.assertLessEqual(pos.x() + button.width(), win.library_panel.width() + 1)
        win.resize(1600, 900)
        self.pump(8)
        self.assertEqual(button.text(), "Add songs\u2026")
        self.assertGreaterEqual(button.width(), button.sizeHint().width())
        pos = button.mapTo(win.library_panel, QPoint(0, 0))
        self.assertLessEqual(pos.x() + button.width(), win.library_panel.width() + 1)

    def test_about_text_stays_inside_a_narrow_window(self) -> None:
        # The theme grid and the Layout/HUD cards make this page wider than the
        # default 800 px window. The text follows the viewport, so the install
        # explanation is readable without scrolling sideways at all.
        win = self.make()
        win.show_initial()
        win.show_page(4)
        self.pump(5)
        about = next(card for card in win.findChildren(Card) if card.key == "about")
        about.set_collapsed(False, animate=False)
        area = win.stack.currentWidget()
        win.resize(800, 800)
        self.pump(5)
        viewport = area.viewport().width()
        for label in (win.about_version, win.about_build, win.about_author, win.about_fullscreen,
                      win.about_folder, win.install_state):
            self.assertTrue(label.text(), label)
            self.assertLessEqual(label.width(), viewport)
            pos = label.mapTo(area.viewport(), QPoint(0, 0))
            self.assertGreaterEqual(pos.x(), 0)
            self.assertLessEqual(pos.x() + label.width(), viewport + 1,
                                 label.text()[:40])
            self.assertGreater(label.height(), 0)
        self.assertGreater(area.horizontalScrollBar().maximum(), 0,
                           "the rest of the page stays reachable")

    def test_about_actions_fit_the_default_window(self) -> None:
        # Regression: the About buttons sat in a two-column grid whose natural
        # width was wider than the page, so the right column was unreachable at
        # the default 800 px window (the page cannot scroll sideways).
        win = self.make()
        win.show_initial()
        win.show_page(4)
        self.pump(5)
        about = next(card for card in win.findChildren(Card) if card.key == "about")
        about.set_collapsed(False, animate=False)
        area = win.stack.currentWidget()
        buttons = (win.update_check_btn, win.diag_copy_btn, win.folder_open_btn,
                   win.desktop_shortcut_btn, win.install_btn, win.uninstall_btn,
                   win.welcome_btn)
        for width in (800, 1200):
            win.resize(width, 800)
            self.pump(5)
            for button in buttons:
                area.ensureWidgetVisible(button)
                self.pump(5)
                self.assertTrue(button.isVisible(), (width, button.text()))
                pos = button.mapTo(area.viewport(), QPoint(0, 0))
                self.assertGreaterEqual(pos.x(), 0, (width, button.text()))
                self.assertLessEqual(pos.x() + button.width(), area.viewport().width(),
                                     (width, button.text()))

    def test_layout_modes_switch_and_are_remembered(self) -> None:
        win = self.make()
        win.show_initial()
        win.set_layout_mode("compact")
        self.pump()
        self.assertEqual(win._layout_mode, "compact")
        self.assertFalse(win.sidebar.expanded)
        self.assertTrue(win.chip_box.isHidden())
        self.assertFalse(win.tune_btn.isHidden())
        self.assertFalse(win.drawer.is_open())
        self.assertLess(manager.metrics.density, 1.0)
        win.set_layout_mode("full")
        self.pump()
        self.assertTrue(win.sidebar.expanded)
        self.assertTrue(win.drawer.is_open())
        self.assertEqual(manager.metrics.density, 1.0)
        win.set_layout_mode("compact")
        self.settings.sync()
        again = self.make()
        self.assertEqual(again._layout_mode, "compact")
        self.assertEqual(again.layout_seg.currentIndex(), 1)

    def test_compact_tune_button_slides_the_side_panel(self) -> None:
        win = self.make(layout__mode="compact")
        win.show_initial()
        self.pump()
        self.assertFalse(win.drawer.is_open())
        win.tune_btn.click()
        self.assertTrue(win.drawer.is_open())
        self.assertEqual(win.play_btn._hint, "")                # key caps make room
        win.tune_btn.click()
        self.assertFalse(win.drawer.is_open())
        self.assertEqual(win.play_btn._hint, "F4")

    def test_window_size_is_remembered_per_mode(self) -> None:
        win = self.make()
        win.show_initial()
        win.resize(1300, 850)
        win._save_window_geometry()
        win.set_layout_mode("compact")
        win.resize(910, 700)
        win._save_window_geometry()
        win.set_layout_mode("full")
        self.pump()
        self.assertEqual((win.width(), win.height()), (1300, 850))
        win.set_layout_mode("compact")
        self.pump()
        self.assertEqual((win.width(), win.height()), (910, 700))
        self.settings.sync()
        again = self.make()
        self.assertEqual(Prefs(self.settings).window_size("compact"), (910, 700))

    def test_window_respects_the_minimum_size_of_its_mode(self) -> None:
        win = self.make()
        win.show_initial()
        mw, mh = LM.MODES["full"].min_size
        self.assertGreaterEqual(win.minimumWidth(), mw)
        self.assertGreaterEqual(win.minimumHeight(), mh)
        win.set_layout_mode("compact")
        self.assertEqual(win.minimumWidth(), LM.MODES["compact"].min_size[0])

    def test_mini_player_replaces_the_window_and_comes_back(self) -> None:
        win = self.make()
        win.show_initial()
        win.set_layout_mode("compact")
        win.set_layout_mode("mini")
        self.pump()
        self.assertTrue(win.mini.isVisible())
        self.assertFalse(win.isVisible())
        flags = win.mini.windowFlags()
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertEqual(win.mini.width(), K.Metrics().px(380))
        win.mini.back_btn.click()
        self.pump()
        self.assertFalse(win.mini.isVisible())
        self.assertTrue(win.isVisible())
        self.assertEqual(win._layout_mode, "compact")           # returns to the last windowed mode

    def test_starting_in_mini_shows_only_the_mini_player(self) -> None:
        win = self.make(layout__mode="mini")
        win.show_initial()
        self.pump()
        self.assertTrue(win.mini.isVisible())
        self.assertFalse(win.isVisible())

    def test_mini_player_buttons_use_the_window_slots(self) -> None:
        win = self.make()
        calls = []
        win.play = lambda: calls.append("play")
        win.toggle_pause = lambda: calls.append("pause")
        win.mini._host = win
        win.mini._snap = (eng.STOPPED, "t", 0.0, 0.0, 0.0)
        win.mini.play_btn.click()
        win.mini._snap = (eng.PLAYING, "t", 0.1, 1.0, 2.0)
        win.mini.play_btn.click()
        self.assertEqual(calls, ["play", "pause"])

    def test_mini_snapshot_reflects_state(self) -> None:
        win = self.make()
        state, title, frac, elapsed, remaining = win.mini_snapshot()
        self.assertEqual((state, frac, elapsed, remaining), (eng.STOPPED, 0.0, 0.0, 0.0))
        self.assertTrue(title)
        win.mini.refresh()
        self.assertEqual(win.mini.snapshot()[0], eng.STOPPED)
        self.assertFalse(win.mini.grab().isNull())

    def test_ui_scale_changes_live_and_is_remembered(self) -> None:
        win = self.make()
        win.show_initial()
        base_h = manager.metrics.h("md")
        win.scale_combo.setCurrentIndex(SCALE_CHOICES.index("150%"))
        self.pump()
        self.assertEqual(manager.metrics.scale, 1.5)
        self.assertEqual(manager.metrics.h("md"), round(base_h * 1.5))
        self.assertGreater(win.minimumWidth(), 1040)
        self.settings.sync()
        again = self.make()
        self.assertEqual(manager.metrics.scale, 1.5)
        self.assertEqual(again.scale_combo.currentText(), "150%")
        win.scale_combo.setCurrentIndex(0)
        self.assertEqual(win._scale_pref, "auto")

    def test_scale_applies_to_painted_widgets_and_the_stylesheet(self) -> None:
        win = self.make()
        win.show_initial()
        win.scale_combo.setCurrentIndex(SCALE_CHOICES.index("200%"))
        self.pump()
        self.assertEqual(win.play_btn.sizeHint().height(), 80)
        self.assertIn("26px", _app.styleSheet())                # body font 13 px * 2

    def test_corner_rounding_slider_changes_radius_and_is_remembered(self) -> None:
        win = self.make()
        win.corner_slider.setValue(12)
        self.assertEqual((win._radius, manager.metrics.radius), (12, 12))
        self.assertEqual(win.corner_value.text(), "12")
        self.assertEqual(Prefs(self.settings).radius, 12)

    def test_animations_can_be_switched_off_and_on(self) -> None:
        win = self.make()
        changes: list[int] = []

        def changed() -> None:
            changes.append(1)

        manager.changed.connect(changed)
        self.addCleanup(manager.changed.disconnect, changed)
        win.motion_check.setChecked(True)
        self.assertTrue(manager.animations)
        self.assertEqual(win.motion_check._pos.value, 1.0)
        win.motion_check.setChecked(False)
        self.assertFalse(manager.animations)
        self.assertEqual(win.motion_check._pos.value, 0.0)    # the knob lands at once
        self.assertFalse(Prefs(self.settings).animations)
        self.assertEqual(changes, [])                         # no page relayout or sheet re-polish
        win.motion_check.setChecked(True)
        self.assertEqual(win.motion_check._pos.value, 1.0)
        self.assertEqual(changes, [])
        win._on_theme_clicked("Aurora")                        # a real visual change still relayouts
        self.assertTrue(changes)

    def test_the_window_fills_its_own_theme_background(self) -> None:
        wrong = QPalette()
        wrong.setColor(QPalette.ColorRole.Window, QColor("#ff00ff"))   # prove the window fixes it
        QApplication.instance().setPalette(wrong)
        win = self.make()
        app = QApplication.instance()
        self.assertEqual(app.palette().color(QPalette.ColorRole.Window).name(), manager.palette.bg)
        self.assertEqual(app.palette().color(QPalette.ColorRole.Base).name(), manager.palette.raised)
        for widget in (win.centralWidget(), win.stack, win.sidebar):
            self.assertTrue(widget.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent), widget)
        img = win.grab().toImage()
        holes = [(x, y) for x in range(3, img.width(), 29) for y in range(3, img.height(), 29)
                 if (img.pixel(x, y) & 0x00FFFFFF) == 0]      # an opaque root never leaves black
        self.assertEqual(holes, [])
        win._on_theme_clicked("Daylight")                    # a light skin follows too
        self.assertTrue(manager.palette.light)
        self.assertEqual(app.palette().color(QPalette.ColorRole.Window).name(), manager.palette.bg)
        self.assertEqual(app.palette().color(QPalette.ColorRole.WindowText).name(), manager.palette.text)

    def test_top_window_switch_does_not_show_a_hidden_window(self) -> None:
        win = self.make()
        self.assertFalse(win.isVisible())
        win.top_btn.setChecked(True)
        self.assertTrue(win._topmost)
        self.assertFalse(win.isVisible())       # no show() -> no native window is recreated
        win.top_btn.setChecked(False)
        self.assertFalse(win._topmost)

    def test_the_sheet_card_tabs_keep_their_own_background(self) -> None:
        host = TabHost()
        self.addCleanup(host.deleteLater)
        self.assertFalse(host._stack.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
        host.addTab(QWidget(), "one")
        host.resize(300, 200)
        host.show()
        self.assertFalse(host._stack.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))

    def test_a_page_switch_does_not_repaint_the_whole_window(self) -> None:
        win = self.make()
        win.show_initial()
        self.pump(6)
        paints: list = []

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if obj is win and event.type() == QEvent.Type.Paint:
                    paints.append(event.rect())
                return False

        watcher = Watch()
        win.installEventFilter(watcher)
        self.addCleanup(win.removeEventFilter, watcher)
        win.show_page(2)
        self.pump(6)
        self.assertEqual(paints, [], paints)                 # the opaque root stops it here

    def test_turning_animations_off_mid_crossfade_does_not_repaint_the_window(self) -> None:
        win = self.make()
        win.show_initial()
        win.motion_check.setChecked(True)
        self.pump()
        crossfade(win.centralWidget(), lambda: None)         # the full-window snapshot overlay
        self.assertIsNotNone(getattr(win.centralWidget(), "_fade_overlay", None))
        paints: list = []

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if obj is win and event.type() == QEvent.Type.Paint:
                    paints.append(event.rect())
                return False

        watcher = Watch()
        win.installEventFilter(watcher)
        self.addCleanup(win.removeEventFilter, watcher)
        win.motion_check.setChecked(False)                   # lands the crossfade at once
        self.pump(6)
        self.assertIsNone(getattr(win.centralWidget(), "_fade_overlay", None))
        self.assertEqual(paints, [], paints)

    def test_turning_animations_off_stops_a_running_fade(self) -> None:
        win = self.make()
        win.show_initial()
        win.motion_check.setChecked(True)             # animations on, so a fade starts
        self.pump()
        win.stack.setCurrentIndex(1)                  # a page crossfade is now running
        overlay = win.stack._fx_overlay
        self.assertIsNotNone(overlay)
        self.assertIsNone(win.stack.currentWidget().graphicsEffect())
        win.motion_check.setChecked(False)
        self.assertIsNone(win.stack._fx_overlay)
        self.assertIsNone(win.stack._fx_anim)
        self.assertFalse(overlay.isVisible())
        win.motion_check.setChecked(True)
        win._on_theme_clicked("Aurora")               # a theme crossfade is now running
        overlay = getattr(win.centralWidget(), "_fade_overlay", None)
        self.assertIsNotNone(overlay)
        win.motion_check.setChecked(False)
        self.assertIsNone(getattr(win.centralWidget(), "_fade_overlay", None))
        self.assertFalse(overlay.isVisible())         # gone at once, not on the next loop turn
        win.motion_check.setChecked(True)
        win.stack.setCurrentIndex(0)                  # a page fade and a crossfade together
        win._on_theme_clicked("Cobalt")
        overlay = getattr(win.centralWidget(), "_fade_overlay", None)
        self.assertIsNotNone(overlay)
        win.motion_check.setChecked(False)
        self.assertIsNone(win.stack.currentWidget().graphicsEffect())
        self.assertIsNone(getattr(win.centralWidget(), "_fade_overlay", None))
        self.assertFalse(overlay.isVisible())

    def test_a_page_switch_crossfades_a_snapshot_and_keeps_the_new_page_live(self) -> None:
        win = self.make()
        win.show_initial()
        win.motion_check.setChecked(True)
        self.pump()
        win.stack.setCurrentIndex(1)
        self.assertIsNone(win.stack.currentWidget().graphicsEffect())
        overlay = win.stack._fx_overlay
        self.assertIsNotNone(overlay)
        self.assertTrue(overlay.isVisible())
        QTest.qWait(260)                  # longer than the 180 ms fade
        self.assertIsNone(win.stack._fx_overlay)
        self.assertIsNone(win.stack._fx_anim)

    def test_theme_click_applies_to_app_and_hud(self) -> None:
        win = self.make()
        win._on_theme_clicked("Daylight")
        self.assertEqual(win.theme.name, "Daylight")
        self.assertEqual(manager.palette.bg, "#f3f5f9")
        self.assertEqual(win.hud._theme.name, "Daylight")
        self.assertTrue(win.theme_grid._tiles[win._theme_index].isChecked())
        self.assertFalse(win.theme_delete_btn.isEnabled())

    def test_crossfade_leaves_no_overlay_behind(self) -> None:
        win = self.make()
        win.show_initial()
        manager.configure(animations=True, apply=False)
        win._on_theme_clicked("Aurora")
        self.pump(2)
        deadline = time.time() + 2
        while time.time() < deadline:
            self.pump()
            time.sleep(0.02)
        from PySide6.QtWidgets import QLabel
        leftovers = [c for c in win.centralWidget().children() if isinstance(c, QLabel) and c.pixmap() is not None
                     and not c.pixmap().isNull() and c.parent() is win.centralWidget()]
        self.assertEqual(leftovers, [])
        self.assertEqual(win.theme.name, "Aurora")

    def test_collapsed_cards_are_remembered(self) -> None:
        win = self.make()
        win.show_initial()
        card = win.song_name.parentWidget()
        while card is not None and not isinstance(card, Card):
            card = card.parentWidget()
        card.set_collapsed(True)
        self.assertTrue(Prefs(self.settings).card_collapsed("song"))
        self.settings.sync()
        again = self.make()
        self.assertTrue(again.song_name.parentWidget().parentWidget().parentWidget().isHidden()
                        or Prefs(self.settings).card_collapsed("song"))

    def test_hud_controls_follow_the_hud(self) -> None:
        win = self.make()
        win.hud_variant_seg.setCurrentIndex(HL.VARIANTS.index("roll"))
        self.assertEqual(win.hud.variant, "roll")
        win.hud_size_seg.setCurrentIndex(2)
        self.assertEqual(win.hud.size_preset(), "L")
        win.hud.resize(555, 444)
        win._sync_hud_controls()
        self.assertFalse(win.hud_size_note.isHidden())
        win.hud_variant_seg.setCurrentIndex(HL.VARIANTS.index("full"))
        self.assertEqual(win.hud.variant, "full")
        win.hud_btn.setChecked(True)
        self.assertTrue(win.hud.isVisible())
        self.assertTrue(win.hud_nav.isChecked())
        win.hud_nav.setChecked(False)
        self.assertFalse(win.hud.isVisible())
        self.assertFalse(win.hud_btn.isChecked())
        win.hud_edit_btn.setChecked(True)
        self.assertTrue(win.hud.edit_mode)

    def test_hud_variant_choice_survives_a_restart(self) -> None:
        win = self.make()
        win.hud_variant_seg.setCurrentIndex(HL.VARIANTS.index("bar"))
        win.hud_size_seg.setCurrentIndex(3)
        self.settings.sync()
        again = self.make()
        self.assertEqual((again.hud.variant, again.hud.size_preset()), ("bar", "XL"))
        self.assertEqual(again.hud_variant_seg.currentText(), "Bar")

    def test_corrupt_preferences_do_not_stop_the_window(self) -> None:
        win = self.make(appearance__theme="no such theme", layout__mode="???", appearance__scale="huge",
                        window__size_full="big", appearance__radius="x")
        win.show_initial()
        self.assertEqual(win.theme.name, "Cobalt")          # the V1.4 look is the new stock skin
        self.assertEqual(win._layout_mode, "full")
        self.assertTrue(win.isVisible())


class PageStackFastSwitchTests(unittest.TestCase):
    """A second switch during a fade starts from the mixed picture on screen."""

    def setUp(self) -> None:
        manager.configure(T.THEMES[0], scale=1.0, density=1.0, radius=6, animations=True)
        self.addCleanup(manager.configure, T.THEMES[0], scale=1.0, density=1.0, radius=6,
                        animations=False)

    def test_a_second_switch_keeps_the_mixed_picture(self) -> None:
        stack = PageStack()
        self.addCleanup(stack.deleteLater)
        stack.resize(320, 200)
        for color in ("#ff0000", "#00ff00", "#0000ff", "#ffff00"):
            page = QWidget()
            page.setAutoFillBackground(True)
            palette = page.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor(color))
            page.setPalette(palette)
            stack.addWidget(page)
        stack.show()
        QTest.qWait(30)
        stack.setCurrentIndex(1)
        stack._fx_anim.setCurrentTime(80)       # still in the 180 ms fade
        stack.setCurrentIndex(2)
        overlay = stack._fx_overlay
        self.assertIsNotNone(overlay)
        image = overlay.pixmap().toImage()
        self.assertFalse(image.isNull())
        color = image.pixelColor(image.width() // 2, image.height() // 2)
        self.assertGreater(color.red(), 20)     # the old page is still visible
        self.assertGreater(color.green(), 20)   # with the page behind it
        # A third quick switch keeps every page that is still on screen.
        stack._fx_anim.setCurrentTime(80)
        stack.setCurrentIndex(3)
        third = stack._fx_overlay
        self.assertIsNotNone(third)
        self.assertIsNot(third, overlay)
        image = third.pixmap().toImage()
        color = image.pixelColor(image.width() // 2, image.height() // 2)
        self.assertGreater(color.red(), 20)
        self.assertGreater(color.green(), 20)
        self.assertGreater(color.blue(), 20)
        # And switching back to a page already under the fade still works.
        stack._fx_anim.setCurrentTime(60)
        stack.setCurrentIndex(0)
        self.assertEqual(stack.currentIndex(), 0)
        self.assertIsNotNone(stack._fx_overlay)
        self.assertIsNot(stack._fx_overlay, third)


class WindowThemeEditorTests(WindowTestCase):
    def test_editing_a_builtin_makes_a_copy_and_keeps_the_original(self) -> None:
        win = self.make()
        win._on_theme_clicked("Midnight")
        win._edit_theme()
        dlg = win._editor_dialog
        self.assertIsNotNone(dlg)
        self.assertNotEqual(dlg.name_edit.text(), "Midnight")
        dlg.fields["accent"].set_value("#00ff99")
        self.assertEqual(manager.palette.accent, "#00ff99")           # live preview
        self.assertEqual(win._registry.get("Midnight").accent, "#4f8cff")
        dlg.reject()
        self.assertEqual(manager.palette.accent, "#4f8cff")           # cancel restores
        self.assertEqual(win.theme.name, "Midnight")

    def test_saving_creates_a_file_a_tile_and_selects_it(self) -> None:
        win = self.make()
        win._new_theme()
        dlg = win._editor_dialog
        dlg.name_edit.setText("My Theme")
        dlg.fields["bg_main"].set_value("#202020")
        dlg._save()
        self.pump()
        self.assertEqual(win.theme.name, "My Theme")
        self.assertTrue((self.tmp / T.CUSTOM_DIR / "My Theme.json").exists())
        self.assertTrue(win._registry.is_custom("My Theme"))
        self.assertEqual(len(win.theme_grid._tiles), len(T.THEMES) + 1)
        self.assertTrue(win.theme_delete_btn.isEnabled())
        again = self.make()
        self.assertTrue(again._registry.is_custom("My Theme"))
        self.assertEqual(again.theme.name, "My Theme")                # the choice is remembered too

    def test_custom_theme_joins_the_f9_cycle_last(self) -> None:
        win = self.make()
        win._registry.add_custom(replace(T.THEMES[0], name="Zed"))
        win._theme_index = len(T.THEMES) - 1
        win.cycle_theme()
        self.assertEqual(win.theme.name, "Zed")
        win.cycle_theme()
        self.assertEqual(win.theme.name, T.THEMES[0].name)

    def test_import_json_file_creates_a_custom_theme(self) -> None:
        win = self.make()
        path = self.tmp / "incoming.json"
        path.write_text(T.export_json(replace(T.THEMES[5], name="Imported")), encoding="utf-8")
        from unittest import mock
        with mock.patch.object(self.U.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            win._import_theme()
        self.assertEqual(win.theme.name, "Imported")
        self.assertTrue((self.tmp / T.CUSTOM_DIR / "Imported.json").exists())

    def test_export_writes_json_that_imports_back(self) -> None:
        win = self.make()
        win._on_theme_clicked("Sunset")
        out = self.tmp / "out.json"
        from unittest import mock
        with mock.patch.object(self.U.QFileDialog, "getSaveFileName", return_value=(str(out), "")):
            win._export_theme()
        self.assertEqual(replace(T.import_json(out.read_text(encoding="utf-8")), builtin=True),
                         win._registry.get("Sunset"))

    def test_delete_custom_theme(self) -> None:
        win = self.make()
        win._registry.add_custom(replace(T.THEMES[2], name="Gone"))
        T.save_custom_theme(self.tmp, win._registry.get("Gone"))
        win._on_theme_clicked("Gone")
        from unittest import mock
        with mock.patch.object(self.U.QMessageBox, "question", return_value=self.U.QMessageBox.StandardButton.Yes):
            win._delete_theme()
        self.assertFalse(win._registry.is_custom("Gone"))
        self.assertFalse((self.tmp / T.CUSTOM_DIR / "Gone.json").exists())
        win._on_theme_clicked("Cosmic")
        win._delete_theme()                                          # built-ins can never be deleted
        self.assertEqual(win.theme.name, "Cosmic")

    def test_editor_fields_describe_the_theme_and_ignore_bad_hex(self) -> None:
        from theme_editor import ThemeEditor
        base = replace(T.THEMES[3], builtin=False)
        dlg = ThemeEditor(base)
        self.assertEqual(replace(dlg.current_theme(), name=base.name), base)
        dlg.fields["accent"].edit.setText("#zzz")
        dlg.fields["accent"]._typed("#zzz")
        self.assertEqual(dlg.current_theme().accent, base.accent)       # keeps the last good colour
        dlg.fields["accent2"].set_value("#123456")
        dlg.note_seg.setCurrentIndex(3)
        dlg.glow.setValue(40)
        t = dlg.current_theme()
        self.assertEqual((t.accent2, t.hud.note_style, t.glow), ("#123456", "glow", 0.4))
        previews = []
        dlg.previewed.connect(previews.append)
        light = next(t for t in T.THEMES if t.light)
        dlg.load_theme(light)
        self.assertEqual(dlg.name_edit.text(), light.name)
        self.assertTrue(dlg.light_row.toggle.isChecked())
        self.assertEqual(len(previews), 1)

    def test_editor_warns_about_unreadable_text(self) -> None:
        from theme_editor import ThemeEditor
        dlg = ThemeEditor(replace(T.THEMES[0], builtin=False))
        dlg.fields["text_secondary"].set_value("#111216")
        self.assertIn("hard to read", dlg.contrast_chip._text)


class PracticePageTests(WindowTestCase):
    """Practice is a lesson, not playback: it waits for each key and sends nothing."""

    def test_practice_waits_for_every_key_and_finishes_the_pass(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d [ce]")
        page._analyse_sheet()
        page.start()
        self.assertTrue(page._running)
        self.assertEqual(page._session.total, 3)
        self.assertEqual(page._session.step_text, "Step 1 of 3")
        page.keyboard.keyPressed.emit("x")
        self.assertEqual((page._session.position, page._session.wrong_keys), (0, 1))
        self.assertEqual(page.pressed_cap.label(), "X")
        self.assertEqual(page.keyboard.pressed_key(), "x")
        page.keyboard.keyPressed.emit("c")
        self.assertEqual(page.pressed_cap.label(), "C")
        self.assertEqual(page.keyboard.pressed_key(), "c")
        self.assertEqual(page._session.position, 1)
        page.keyboard.keyPressed.emit("d")
        self.assertEqual(page._session.position, 2)
        page.keyboard.keyPressed.emit("c")
        self.assertFalse(page._session.finished)
        page.keyboard.keyPressed.emit("e")
        self.assertTrue(page._session.finished)
        self.assertFalse(page._running)
        self.assertEqual(page.step_stat.value_text(), "3 / 3")
        self.assertIn("Finished", page.meta_label.text())

    def test_the_play_page_sends_its_sheet_to_practice(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(0)
        win.editor.replace_text("q w e")
        win.practice_btn.click()
        self.pump(3)
        self.assertEqual(win.stack.currentIndex(), 1)
        self.assertEqual(win.page_title.text(), "Practice")
        self.assertEqual(win.practice_page.sheet_edit.toPlainText(), "q w e")

    def test_f4_does_not_send_keys_while_practice_is_open(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        win.play()
        self.assertEqual(self.engine.state, eng.STOPPED)
        self.assertIn("Practice", win._diag_text)

    def test_the_sheet_is_read_only_during_a_pass_and_stop_unlocks_it(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        self.assertTrue(page.sheet_edit.isReadOnly())
        self.assertEqual(page.sheet_edit.focusPolicy(), Qt.FocusPolicy.NoFocus)
        page.stop_btn.click()
        self.pump()
        self.assertFalse(page._running)
        self.assertFalse(page.sheet_edit.isReadOnly())
        self.assertEqual(page.sheet_edit.focusPolicy(), Qt.FocusPolicy.StrongFocus)

    def test_the_game_overlay_follows_the_pass_and_reads_global_keys(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win.focus_target.setText("Roblox")
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.game_check.setChecked(True)
        page.start()
        try:
            self.assertIsNotNone(page._overlay)
            self.assertTrue(page._overlay.isVisible())
            self.assertTrue(page._overlay_timer.isActive())
            from practice import note_name
            self.assertIn(note_name("c"), page._overlay._note)

            class FakeGlobal:
                def poll(self):
                    return ["c"]

                def reset(self):
                    pass

            page._global = FakeGlobal()
            win.isActiveWindow = lambda: False
            page._foreground_title = lambda: "Discord"
            page._poll_global()
            self.assertEqual(page._session.position, 0)   # another app's key is ignored
            page._foreground_title = lambda: "Roblox - Piano"
            page._poll_global()
            self.assertEqual(page._session.position, 1)
            self.assertIn(note_name("d"), page._overlay._note)
            self.assertEqual(self.backend.log, [])         # reading a game key sends nothing
        finally:
            page.stop()
            self.assertFalse(page._overlay.isVisible())
            self.assertFalse(page._overlay_timer.isActive())
            page.shutdown()
            page.game_check.setChecked(False)              # keep the next test's prefs clear
            win.focus_target.clear()

    def test_a_clicked_key_scores_in_practice(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        try:
            rect = page.keyboard._key_rects()["c"]
            QTest.mouseClick(page.keyboard, Qt.MouseButton.LeftButton,
                             pos=rect.center().toPoint())
            self.assertEqual(page._session.position, 1)
        finally:
            page.stop()

    def test_volume_and_test_keep_the_piano_focused(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        try:
            QTest.mouseClick(page.volume_slider, Qt.MouseButton.LeftButton)
            self.pump()
            self.assertTrue(page.keyboard.hasFocus())
            QTest.mouseClick(page.sound_test_btn, Qt.MouseButton.LeftButton)
            self.pump()
            self.assertTrue(page.keyboard.hasFocus())
            page.keyboard.keyPressed.emit("c")
            self.assertEqual(page._session.position, 1)
        finally:
            page.stop()

    def test_practice_names_a_zero_volume(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.volume_slider.setValue(0)
        self.assertTrue(page.audio_hint.isVisible())
        self.assertIn("Volume is 0", page.audio_hint.text())
        page.volume_slider.setValue(70)
        self.assertFalse(page.audio_hint.isVisible())

    def test_the_test_button_plays_a_chord(self) -> None:
        class FakeMixer:
            def __init__(self):
                self.notes = []

            def note_on(self, key, hold=None, gain=1.0):
                self.notes.append(key)
                return True

            def warm_keys(self, text):
                pass

        class FakeAudio:
            running = True

            def __init__(self):
                self.mixer = FakeMixer()

            def start(self):
                return True

            def set_volume(self, value):
                pass

        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win._audio = FakeAudio()
        try:
            page.volume_slider.setValue(0)
            QTest.mouseClick(page.sound_test_btn, Qt.MouseButton.LeftButton)
            self.assertEqual(page.volume_slider.value(), 70)
            self.assertEqual(win._audio.mixer.notes, ["c", "e", "g"])
            self.assertIn("70%", page.state_label.text())
        finally:
            win._audio = None

    def test_practice_volume_moves_the_studio_volume(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win.volume_slider.setValue(80)
        self.pump()
        self.assertEqual(page.volume_slider.value(), 80)
        page.volume_slider.setValue(35)
        self.pump()
        self.assertEqual(win.volume_slider.value(), 35)

    def test_idle_controls_keep_the_piano_focused_and_playing(self) -> None:
        class FakeMixer:
            def __init__(self):
                self.notes = []

            def note_on(self, key, hold=None, gain=1.0):
                self.notes.append(key)
                return True

            def warm_keys(self, text):
                pass

        class FakeAudio:
            running = True

            def __init__(self):
                self.mixer = FakeMixer()

            def start(self):
                return True

            def set_volume(self, value):
                pass

        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win._audio = FakeAudio()
        try:
            for control in (page.volume_slider, page.sound_test_btn, page.names_row.toggle,
                            page.auto_row.toggle):
                QTest.mouseClick(control, Qt.MouseButton.LeftButton)
                self.pump()
                self.assertTrue(page.keyboard.hasFocus(), control)
            QTest.keyClick(page.keyboard, Qt.Key.Key_K)
            self.assertEqual(win._audio.mixer.notes[-1], "k")
            self.assertEqual(page.eyebrow.text(), "FREE PLAY")
            self.assertEqual(page.pressed_cap.label(), "K")
            self.assertEqual(page.keyboard.pressed_key(), "k")
        finally:
            win._audio = None

    def test_free_play_sounds_every_key_before_a_pass_starts(self) -> None:
        class FakeMixer:
            def __init__(self):
                self.notes = []

            def note_on(self, key, hold=None, gain=1.0):
                self.notes.append(key)
                return True

            def warm_keys(self, text):
                pass

        class FakeAudio:
            running = True

            def __init__(self):
                self.mixer = FakeMixer()

            def start(self):
                return True

            def set_volume(self, value):
                pass

        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win._audio = FakeAudio()
        try:
            from practice import note_name
            self.assertEqual(page.pressed_cap.label(), "")
            page.keyboard.keyPressed.emit("c")
            self.assertEqual(page.eyebrow.text(), "FREE PLAY")
            self.assertEqual(page.pressed_cap.label(), "C")
            self.assertEqual(page.keyboard.pressed_key(), "c")
            self.assertEqual(page.prompt_label.text(), note_name("c"))
            page.keyboard.keyPressed.emit("x")       # a wrong key still sounds in free play
            self.assertEqual(win._audio.mixer.notes, ["c", "x"])
            self.assertEqual(page.pressed_cap.label(), "X")
            page.keyboard.keyPressed.emit("C")       # a black key needs Shift
            self.assertEqual(page.pressed_cap.label(), "SHIFT+C")
            self.assertEqual(page.keyboard.pressed_key(), "C")
            self.assertEqual(page.prompt_label.text(), note_name("C"))
            self.assertIn("Paste a sheet", page.state_label.text())   # no lesson loaded yet
            self.assertEqual(page._session.position, 0)   # free play never scores
        finally:
            win._audio = None

    def test_a_pressed_key_looks_down_and_springs_back(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.keyboard.press("c")
        self.assertEqual(page.keyboard.pressed_key(), "c")
        self.assertGreater(page.keyboard._pulse.t, 0.0)
        QTest.qWait(400)
        self.assertEqual(page.keyboard.pressed_key(), "")
        self.assertEqual(page.keyboard._pulse.t, 0.0)
        page.pressed_cap.press("C")
        self.assertEqual(page.pressed_cap.label(), "SHIFT+C")
        QTest.qWait(400)
        self.assertEqual(page.pressed_cap._pulse.t, 0.0)

    def test_a_clicked_key_lights_up_and_names_the_key(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        point = page.keyboard._key_rects()["c"].center().toPoint()
        QTest.mouseClick(page.keyboard, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point)
        self.assertEqual(page.pressed_cap.label(), "C")
        self.assertEqual(page.keyboard.pressed_key(), "c")
        self.assertTrue(page.eyebrow.text().startswith("FREE PLAY"))

    def test_turning_motion_off_stops_a_press_in_flight(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        manager.configure(animations=True)
        try:
            page.keyboard.press("c")
            QTest.qWait(40)
            self.assertTrue(page.keyboard._pulse.is_moving())
            manager.configure(animations=False)
            QTest.qWait(30)
            self.assertFalse(page.keyboard._pulse.is_moving())
            self.assertGreater(page.keyboard._pulse.t, 0.0)
            QTest.qWait(300)
            self.assertEqual(page.keyboard._pulse.t, 0.0)
        finally:
            manager.configure(animations=False)

    def test_practice_opens_the_audio_output_when_the_pass_starts(self) -> None:
        class StartMixer:
            def warm_keys(self, text):
                pass

        class StartAudio:
            running = False

            def __init__(self):
                self.mixer = StartMixer()
                self.starts = 0

            def start(self):
                self.starts += 1
                self.running = True
                return True

            def set_volume(self, value):
                pass

        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        fake = StartAudio()
        win._audio = fake
        try:
            page.sheet_edit.setPlainText("c")
            page._analyse_sheet()
            page.start()
            self.assertEqual(fake.starts, 1)
        finally:
            page.stop()
            win._audio = None

    def test_practice_plays_every_key_through_the_synth(self) -> None:
        class FakeMixer:
            def __init__(self):
                self.notes = []

            def note_on(self, key, hold=None, gain=1.0):
                self.notes.append((key, gain))
                return True

            def warm_keys(self, text):
                pass

        class FakeAudio:
            running = True

            def __init__(self):
                self.mixer = FakeMixer()

            def start(self):
                return True

            def set_volume(self, value):
                pass

        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        fake = FakeAudio()
        win._audio = fake
        try:
            page.sheet_edit.setPlainText("c d")
            page._analyse_sheet()
            page.start()
            page.keyboard.keyPressed.emit("x")          # wrong key: still audible, softer
            page.keyboard.keyPressed.emit("c")          # right key
            self.assertEqual([note[0] for note in fake.mixer.notes], ["x", "c"])
            self.assertLess(fake.mixer.notes[0][1], fake.mixer.notes[1][1])
        finally:
            page.stop()
            win._audio = None

    def test_practice_reports_when_audio_cannot_start(self) -> None:
        class DeadMixer:
            def warm_keys(self, text):
                pass

        class DeadAudio:
            running = False
            error = "No device"
            mixer = DeadMixer()

            def start(self):
                return False

        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win._audio = DeadAudio()
        try:
            page.sheet_edit.setPlainText("c")
            page._analyse_sheet()
            page.start()
            self.assertTrue(page.audio_hint.isVisible())
            self.assertIn("No audio", page.audio_hint.text())
            self.assertIn("No device", page.audio_hint.text())
        finally:
            page.stop()
            win._audio = None

    def test_the_game_hud_needs_a_picked_game_window(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        win.focus_target.clear()
        page.game_check.setChecked(True)
        self.assertFalse(page.game_check.isChecked())
        self.assertIn("Pick the game window", page.state_label.text())
        self.assertIsNone(page._overlay)
        win.focus_target.setText("Roblox")
        self.assertIn("Roblox", page.game_row.hint.text())

    def test_the_practice_overlay_paints_without_a_window(self) -> None:
        from PySide6.QtGui import QPixmap
        from practice_hud import PracticeOverlay
        overlay = PracticeOverlay()
        try:
            overlay.set_prompt("C4 + G4", ["t", "o"], "Step 2 of 5", "95%  \u00b7  streak 3",
                               "Twinkle")
            image = QPixmap(overlay.size())
            image.fill(Qt.GlobalColor.transparent)
            overlay.render(image)
            self.assertFalse(image.isNull())
        finally:
            overlay.close()
            overlay.deleteLater()

    def test_the_library_practice_button_opens_the_song_in_practice(self) -> None:
        win = self.make()
        win.show_initial()
        self.pump(3)
        name = self.songs[0].stem
        win.library_panel.select_name(name)
        self.pump()
        self.assertTrue(win.library_panel.practice_btn.isEnabled())
        win.library_panel.practice_btn.click()
        self.pump(3)
        self.assertIs(win.stack.currentWidget(), win.practice_page)
        self.assertTrue(win.practice_page.sheet_edit.toPlainText().strip())
        self.assertEqual(win.practice_page.source_label.text(), f"Library: {name}")

    def test_a_library_song_loads_into_practice_without_a_paste(self) -> None:
        win = self.make()
        win.show_initial()
        self.pump(3)
        names = win.practice_library_names()
        self.assertTrue(names)
        name = names[0]
        song = storage.read_song(storage.song_path(win._folder, name))
        play_before = win.editor.toPlainText()
        win.practice_song(name)
        self.pump(3)
        page = win.practice_page
        self.assertEqual(page.sheet_edit.toPlainText(), song.sheet)
        self.assertIs(win.stack.currentWidget(), page)
        self.assertIn(name, page.source_label.text())
        self.assertFalse(page._running)
        self.assertEqual(win.editor.toPlainText(), play_before)  # the Play sheet was not replaced
        self.assertEqual(self.backend.log, [])                   # practice sends no key

    def test_the_library_picker_filters_and_returns_a_song(self) -> None:
        from practice_ui import LibraryPicker
        dialog = LibraryPicker(["Alpha", "Beta", "Gamma"])
        try:
            dialog.search.setText("bet")
            self.assertEqual(dialog.list.count(), 1)
            self.assertEqual(dialog.selected_name(), "Beta")
            dialog.search.clear()
            self.assertEqual(dialog.list.count(), 3)
        finally:
            dialog.deleteLater()

    def test_leaving_practice_ends_the_pass_and_unlocks_the_sheet(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        self.assertTrue(page.is_running())
        win.show_page(0)
        self.pump()
        self.assertFalse(page.is_running())
        self.assertFalse(page.sheet_edit.isReadOnly())

    def test_a_programmatic_sheet_change_unlocks_the_pass_at_once(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        self.assertTrue(page.sheet_edit.isReadOnly())
        page.sheet_edit.setPlainText("e")       # how Load or Use the Play sheet replaces it
        self.assertFalse(page._running)
        self.assertFalse(page.sheet_edit.isReadOnly())

    def test_show_names_switch_changes_the_keyboard_and_the_prompt(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c")
        page._analyse_sheet()
        page.start()
        self.assertTrue(page.keyboard._names)
        self.assertIn("F6", page.prompt_label.text())
        page.names_check.setChecked(False)
        self.assertFalse(page.keyboard._names)
        self.assertNotIn("F6", page.prompt_label.text())
        self.assertIn("1 key", page.prompt_label.text())

    def test_starting_practice_cancels_a_pending_count_in(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        win.count_check.setChecked(True)
        win.hud.show()
        self.pump(3)
        self.assertTrue(win.start_count_in(lambda: None))
        self.assertTrue(win.count_in_pending())
        page = win.practice_page
        page.sheet_edit.setPlainText("c d")
        page._analyse_sheet()
        page.start()
        self.assertFalse(win.count_in_pending())

    def test_the_play_template_is_not_turned_into_a_lesson(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(0)
        win.practice_btn.click()
        self.pump(3)
        self.assertEqual(win.stack.currentIndex(), 0)
        self.assertIn("Paste a sheet", win._diag_text)
        self.assertEqual(win.practice_page.sheet_edit.toPlainText(), "")

    def test_a_practice_range_only_teaches_that_range(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(3)
        page = win.practice_page
        page.sheet_edit.setPlainText("c d e f")
        page._analyse_sheet()
        page.from_spin.setValue(2)
        page.to_spin.setValue(3)
        page.start()
        self.assertEqual(page._session.total, 2)
        self.assertEqual(page._session.current.keys, ("d",))
        self.assertIn("Song steps 2-3 of 4", page.meta_label.text())


if __name__ == "__main__":
    unittest.main()
