"""HUD overlay 2.0: frameless, always-on-top, click-through, themed.

Four variants (see :mod:`hud_layout`): the V1 *full* HUD, a slim *bar*, a
*keys*-only keyboard and a tall falling *roll*. Each theme carries a HUD skin
(key colours and note-block style). All drawing is QPainter; the window only
repaints while something is animating and is capped at ~60 fps (30 fps while it
is only fading keys). Static parts (panel, white keys, labels) are cached in
pixmaps, so a frame only draws what moves. The widget never talks to the
playback thread - it only receives the engine's Qt signals on the UI thread.

The window plumbing (click-through styles, edit-mode dragging, geometry
persistence) is unchanged from V1.
"""

from __future__ import annotations

import ctypes
import sys
import time
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QWidget

from engine import (KEYMAP, PAUSED, PLAYING, SHARP_AFTER_WHITE, STOPPED, WHITE_KEYS, PlaybackClock,
                    PlayInfo, StepInfo, format_clock, ms_to_bpm)
from hud_layout import (DEFAULT_VARIANT, MIN_SIZES, PRESET_SIZES, HudLayout, clamp_size,
                        compute_layout, fade_total_s, key_alpha, preset_for_size, preset_size,
                        valid_variant)
from paintutil import qc
from themes import THEMES, Palette, Theme, derive_palette, ensure_contrast, mix, readable_on
from tokens import FONT_MONO

FRAME_MS = 16             # ~60 fps while playing
IDLE_FRAME_MS = 33        # ~30 fps while only key highlights fade
DEFAULT_SIZE = QSize(*PRESET_SIZES["full"]["M"])
MIN_SIZE = QSize(*MIN_SIZES["full"])
GRIP = 20                 # resize grip size in edit mode
COUNT_IN_DIAMETER = 104.0 # count-in badge diameter at scale 1
COUNT_IN_FONT = 82.0      # digit size inside that badge
COUNT_IN_MAX_HEIGHT = 0.84  # ... and the most of the HUD height it may use (slim Bar style)

_WHITE_INDEX = {ch: i for i, ch in enumerate(WHITE_KEYS)}
_SHARP_INDEX = {sharp: i for i, sharp in SHARP_AFTER_WHITE.items()}

# --- Win32 extended window styles (click-through without focus steal) --------
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000
_SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED


def apply_window_styles(hwnd: int, click_through: bool) -> None:
    """Set WS_EX_LAYERED | NOACTIVATE | TOOLWINDOW and toggle WS_EX_TRANSPARENT."""
    if sys.platform != "win32" or not hwnd:
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    getter = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
    setter = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
    getter.restype = ctypes.c_ssize_t
    getter.argtypes = (ctypes.c_void_p, ctypes.c_int)
    setter.restype = ctypes.c_ssize_t
    setter.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t)
    style = getter(hwnd, _GWL_EXSTYLE) | _WS_EX_LAYERED | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW
    style = (style | _WS_EX_TRANSPARENT) if click_through else (style & ~_WS_EX_TRANSPARENT)
    setter(hwnd, _GWL_EXSTYLE, style)
    user32.SetWindowPos.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint)
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_FLAGS)


# --------------------------------------------------------------------------
# Skin resolution
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SkinColors:
    """Concrete HUD colours for one theme (the theme's HudSkin with derived defaults filled in)."""

    white: str
    black: str
    white_label: str
    black_label: str
    hot_white: str
    hot_black: str
    note_style: str
    panel_alpha: float
    panel: str
    border: str
    edge: str


def resolve_skin(theme: Theme) -> SkinColors:
    """Fill the empty fields of ``theme.hud`` with the V1-style derived colours."""
    sk = theme.hud
    white = sk.key_white or mix(theme.text_primary, "#ffffff", 0.78)
    black = sk.key_black or mix(theme.bg_main, "#000000", 0.55)
    white_label = sk.key_label or ensure_contrast(mix("#ffffff", theme.bg_main, 0.65), white, 3.2)
    black_label = ensure_contrast(mix(theme.text_primary, "#ffffff", 0.7), black, 3.5)
    hot_white = sk.key_hot or theme.accent
    edge = mix(theme.bg_main, theme.text_primary, 0.35)
    return SkinColors(white, black, white_label, black_label, hot_white,
                      mix(hot_white, "#ffffff", 0.35), sk.note_style,
                      max(0.4, min(1.0, sk.panel_alpha)), theme.bg_main, edge, edge)


class HudOverlay(QWidget):
    """The overlay window."""

    geometry_changed = Signal()

    def __init__(self, theme: Theme = THEMES[0], radius: int = 4) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setWindowTitle("PianoEngineHUD")
        self.setMinimumSize(MIN_SIZE)
        self.resize(DEFAULT_SIZE)

        self._theme = theme
        self._pal: Palette = derive_palette(theme)
        self._skin: SkinColors = resolve_skin(theme)
        self._radius = radius
        self._variant = DEFAULT_VARIANT
        self._edit = False
        self._clock = PlaybackClock()
        self._plan = None
        self._title = "No song playing"
        self._track_suffix = ""
        self._idle_delay_ms = 120
        self._idle_speed = 1.0
        self._beat_div = 4
        self._count_in = 0
        self._presses: dict[str, float] = {}
        self._dirty = True
        self._layers: dict[str, QPixmap] = {}
        self._layers_key: tuple | None = None
        self._layout_cache: HudLayout | None = None
        self._fonts: dict[tuple[int, bool], QFont] = {}
        self._drag: tuple[str, QPoint, QPoint, QSize] | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

        self._persist = QTimer(self)
        self._persist.setSingleShot(True)
        self._persist.setInterval(400)
        self._persist.timeout.connect(self.geometry_changed)

    # ------------------------------------------------------------------ API

    @property
    def variant(self) -> str:
        return self._variant

    def size_preset(self) -> str:
        """``'S'`` / ``'M'`` / ``'L'`` / ``'XL'`` or ``'Custom'`` for the current size."""
        return preset_for_size(self._variant, self.width(), self.height())

    def set_count_in(self, count: int) -> None:
        """Show ``3`` / ``2`` / ``1`` (``0`` hides it) before the keys start, in the game."""
        count = max(0, int(count))
        if count != self._count_in:
            self._count_in = count
            self.update()

    def set_variant(self, variant: str, size: tuple[int, int] | None = None) -> None:
        """Switch variant; ``size`` (if given) is applied, otherwise the ``M`` preset."""
        variant = valid_variant(variant)
        self._variant = variant
        self.setMinimumSize(*MIN_SIZES[variant])
        w, h = size if size is not None else preset_size(variant, "M")
        self.resize(*clamp_size(variant, w, h))
        self._invalidate_layers()

    def set_size_preset(self, preset: str) -> None:
        """Resize to a preset of the current variant (top-left corner stays put)."""
        self.resize(*clamp_size(self._variant, *preset_size(self._variant, preset)))

    def set_theme(self, theme: Theme, radius: int) -> None:
        """Apply a theme (and its HUD skin) and the corner-rounding value."""
        self._theme, self._radius = theme, radius
        self._pal = derive_palette(theme)
        self._skin = resolve_skin(theme)
        self._invalidate_layers()

    def set_opacity(self, value: float) -> None:
        """Window opacity 0.2 .. 1.0."""
        self.setWindowOpacity(max(0.2, min(1.0, value)))

    def set_context(self, title: str, delay_ms: int, speed: float, beat_div: int) -> None:
        """What to show while idle (and the beat division used for the BPM readout)."""
        self._idle_delay_ms, self._idle_speed, self._beat_div = max(1, delay_ms), speed, beat_div
        if title:
            self._title = title
        self._invalidate()

    def set_edit_mode(self, on: bool) -> None:
        """Edit mode: the window accepts the mouse so it can be dragged and resized."""
        self._edit = on
        self._apply_styles()
        self.setCursor(Qt.CursorShape.SizeAllCursor if on else Qt.CursorShape.ArrowCursor)
        self._invalidate()
        if not on:
            self.geometry_changed.emit()

    @property
    def edit_mode(self) -> bool:
        return self._edit

    @staticmethod
    def _size_keys(variant: str) -> tuple[str, str]:
        """QSettings keys of a variant's size (``full`` keeps the V1 keys ``hud/w`` / ``hud/h``)."""
        return ("hud/w", "hud/h") if variant == "full" else (f"hud/w_{variant}", f"hud/h_{variant}")

    def restore_geometry(self, settings: QSettings) -> None:
        """Restore variant, position, size and opacity (falls back to the AHK default 50,50)."""
        variant = valid_variant(settings.value("hud/variant", DEFAULT_VARIANT))
        kw, kh = self._size_keys(variant)
        dw, dh = preset_size(variant, "M")
        try:
            size = (int(settings.value(kw, dw)), int(settings.value(kh, dh)))
        except (TypeError, ValueError):
            size = (dw, dh)
        self.set_variant(variant, size)
        pos = QPoint(int(settings.value("hud/x", 50)), int(settings.value("hud/y", 50)))
        visible = any(s.availableGeometry().contains(pos + QPoint(40, 20))
                      for s in QGuiApplication.screens())
        self.move(pos if visible else QPoint(50, 50))
        self.set_opacity(float(settings.value("hud/opacity", 0.85)))

    def save_geometry(self, settings: QSettings) -> None:
        """Persist variant, position, size and opacity."""
        kw, kh = self._size_keys(self._variant)
        settings.setValue("hud/variant", self._variant)
        settings.setValue("hud/x", self.x())
        settings.setValue("hud/y", self.y())
        settings.setValue(kw, self.width())
        settings.setValue(kh, self.height())
        settings.setValue("hud/opacity", round(self.windowOpacity(), 2))

    # ------------------------------------------------- engine signal slots

    def on_started(self, info: PlayInfo) -> None:
        self._clock.on_started(info)
        self._plan = info.plan
        self._title = info.title or "Untitled"
        self._track_suffix = f"  ({info.track_index + 1}/{info.track_count})" if info.track_count > 1 else ""
        self._wake()

    def on_step(self, step: StepInfo) -> None:
        self._clock.on_step(step)
        self._wake()

    def on_state(self, state: str) -> None:
        self._clock.on_state(state)
        if state == STOPPED:
            self._plan = None
        self._wake()

    def on_keys(self, chars: str, t: float) -> None:
        for ch in chars:
            self._presses[ch] = t
        self._wake()

    # --------------------------------------------------- window plumbing

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_styles()
        self._wake()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._invalidate_layers()
        self._persist.start()
        super().resizeEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802
        self._persist.start()
        super().moveEvent(event)

    def _apply_styles(self) -> None:
        if self.isVisible():
            apply_window_styles(int(self.winId()), click_through=not self._edit)

    def _invalidate_layers(self) -> None:
        self._layers_key = None
        self._layout_cache = None
        self._invalidate()

    def _invalidate(self) -> None:
        self._dirty = True
        self._wake()

    def _wake(self) -> None:
        self._dirty = True
        if self.isVisible() and not self._timer.isActive():
            self._timer.start()

    def _fading(self, now: float) -> bool:
        limit = fade_total_s()
        for ch in [c for c, t in self._presses.items() if now - t > limit]:
            del self._presses[ch]
        return bool(self._presses)

    def _tick(self) -> None:
        now = time.perf_counter()
        playing = self._clock.state == PLAYING
        animating = playing or self._fading(now)
        want = FRAME_MS if playing else IDLE_FRAME_MS
        if self._timer.interval() != want:
            self._timer.setInterval(want)
        if self._dirty or animating:
            self._dirty = False
            self.update()
        if not animating and not self._dirty:
            self._timer.stop()

    # ---------------------------------------------------------- mouse (edit)

    def _in_grip(self, pos: QPoint) -> bool:
        return pos.x() >= self.width() - GRIP and pos.y() >= self.height() - GRIP

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._edit:
            return
        pos = event.position().toPoint()
        if self._drag is None:
            self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._in_grip(pos)
                           else Qt.CursorShape.SizeAllCursor)
            return
        mode, start_global, origin, size0 = self._drag
        delta = event.globalPosition().toPoint() - start_global
        if mode == "move":
            self.move(origin + delta)
        else:
            mw, mh = MIN_SIZES[self._variant]
            self.resize(max(mw, size0.width() + delta.x()), max(mh, size0.height() + delta.y()))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._edit and event.button() == Qt.MouseButton.LeftButton:
            mode = "resize" if self._in_grip(event.position().toPoint()) else "move"
            self._drag = (mode, event.globalPosition().toPoint(), self.pos(), self.size())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.geometry_changed.emit()

    # ---------------------------------------------------------- helpers

    def _font(self, px: float, bold: bool = False) -> QFont:
        key = (max(7, round(px)), bold)
        font = self._fonts.get(key)
        if font is None:
            font = QFont()
            font.setFamilies(list(FONT_MONO))
            font.setStyleHint(QFont.StyleHint.Monospace)
            font.setPixelSize(key[0])
            font.setBold(bold)
            self._fonts[key] = font
        return font

    @staticmethod
    def _rect(r: tuple[float, float, float, float]) -> QRectF:
        return QRectF(*r)

    def _layout(self) -> HudLayout:
        lay = self._layout_cache
        if lay is None or lay.w != self.width() or lay.h != self.height() or lay.variant != self._variant:
            lay = compute_layout(self._variant, self.width(), self.height())
            self._layout_cache = lay
        return lay

    def _key_rect(self, ch: str, kb: QRectF) -> QRectF | None:
        """Rect of a piano key (white keys full height, sharps in the upper 62 %)."""
        kw = kb.width() / len(WHITE_KEYS)
        if ch in _WHITE_INDEX:
            return QRectF(kb.x() + _WHITE_INDEX[ch] * kw, kb.y(), kw, kb.height())
        if ch in _SHARP_INDEX:
            bw = kw * 0.62
            cx = kb.x() + (_SHARP_INDEX[ch] + 1) * kw
            return QRectF(cx - bw / 2, kb.y(), bw, kb.height() * 0.62)
        return None

    @staticmethod
    def _key_label_size(k: float, key_w: float, black: bool) -> int:
        """Pixel size of the letter printed on a key (cached and live labels share it)."""
        base, ratio = (9.0, 0.42) if black else (11.0, 0.5)
        return max(7 if black else 8, round(min(base * k, key_w * ratio)))

    def _paint_key_label(self, p: QPainter, ch: str, r: QRectF, k: float, black: bool,
                         color: str | QColor) -> None:
        """One key letter at the bottom of its key; the one place that sets its font."""
        p.setFont(self._font(self._key_label_size(k, r.width(), black)))
        p.setPen(qc(color))
        h = 12 * k if black else 13 * k
        gap = 1 * k if black else 2 * k
        p.drawText(QRectF(r.x(), r.bottom() - h - gap, r.width(), h),
                   Qt.AlignmentFlag.AlignCenter, ch)

    def _alpha_for(self, ch: str, now: float) -> float:
        t = self._presses.get(ch)
        return 0.0 if t is None else key_alpha(now - t)

    # -------------------------------------------------------------- painting

    def _layer_pixmap(self, w: float, h: float) -> QPixmap:
        dpr = self.devicePixelRatioF()
        pm = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        return pm

    def _build_layers(self, lay: HudLayout) -> None:
        """Cache the static parts: panel + white keys + labels, and the black keys."""
        sk, k = self._skin, lay.k
        w, h = self.width(), self.height()
        panel = self._layer_pixmap(w, h)
        p = QPainter(panel)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(0.5, 0.5, w - 1, h - 1)
        rad = 4 + self._radius
        # A barely-there vertical wash gives the flat panel a little depth, and a
        # gradient hairline along the top edge ties it to the active accent.
        wash = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        lift = 0.06 if not self._pal.light else 0.45
        wash.setColorAt(0.0, qc(mix(sk.panel, "#ffffff", lift), sk.panel_alpha))
        wash.setColorAt(1.0, qc(sk.panel, sk.panel_alpha))
        p.setBrush(QBrush(wash))
        p.setPen(QPen(qc(sk.border, 0.9), 1))
        p.drawRoundedRect(rect, rad, rad)
        hair = QLinearGradient(rect.left(), 0, rect.right(), 0)
        hair.setColorAt(0.0, qc(self._pal.accent, 0.0))
        hair.setColorAt(0.18, qc(self._pal.accent, 0.60))
        hair.setColorAt(0.82, qc(self._pal.accent2, 0.60))
        hair.setColorAt(1.0, qc(self._pal.accent2, 0.0))
        p.setPen(QPen(QBrush(hair), max(1.0, 1.2 * lay.k)))
        p.drawLine(QPointF(rect.left() + rad, rect.top() + 1.3),
                   QPointF(rect.right() - rad, rect.top() + 1.3))
        black = self._layer_pixmap(w, h)
        if lay.keys is not None:
            kb = self._rect(lay.keys)
            kw = kb.width() / len(WHITE_KEYS)
            if lay.lane is not None and lay.variant == "roll":      # faint column guides
                lane = self._rect(lay.lane)
                p.setPen(QPen(qc(self._pal.text, 0.05), 1))
                for i in range(1, len(WHITE_KEYS)):
                    x = kb.x() + i * kw
                    p.drawLine(QPointF(x, lane.top()), QPointF(x, lane.bottom()))
            grad = QLinearGradient(kb.topLeft(), kb.bottomLeft())
            grad.setColorAt(0, qc(sk.white))
            grad.setColorAt(1, qc(mix(sk.white, "#000000", 0.07)))
            p.setPen(QPen(qc(sk.edge), 1))
            p.setBrush(grad)
            for ch in WHITE_KEYS:
                r = self._key_rect(ch, kb)
                p.drawRect(r)
            if kw >= 12:
                for ch in WHITE_KEYS:
                    self._paint_key_label(p, ch, self._key_rect(ch, kb), k, False, sk.white_label)
            bp = QPainter(black)
            bp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            bp.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            bp.setPen(QPen(qc(sk.edge), 1))
            bp.setBrush(qc(sk.black))
            for sharp in _SHARP_INDEX:
                bp.drawRoundedRect(self._key_rect(sharp, kb), 2, 2)
            bp.setPen(QPen(qc(mix(sk.black, "#ffffff", 0.16), 0.9), 1))   # soft top bevel
            for sharp in _SHARP_INDEX:
                r = self._key_rect(sharp, kb)
                bp.drawLine(QPointF(r.left() + 2, r.top() + 2.2), QPointF(r.right() - 2, r.top() + 2.2))
            if kw >= 12:
                for sharp in _SHARP_INDEX:
                    self._paint_key_label(bp, sharp, self._key_rect(sharp, kb), k, True,
                                          sk.black_label)
            bp.end()
            aux = self._rect(lay.aux)
            p.setPen(QPen(qc(sk.edge), 1))
            p.setBrush(qc(mix(sk.panel, self._theme.text_primary, 0.10)))
            p.drawRoundedRect(aux, 4, 4)
        p.end()
        self._layers = {"panel": panel, "black": black}

    def _ensure_layers(self, lay: HudLayout) -> None:
        key = (self._variant, self.width(), self.height(), self.devicePixelRatioF(), self._theme,
               self._radius)
        if key != self._layers_key:
            self._build_layers(lay)
            self._layers_key = key

    def paintEvent(self, event) -> None:  # noqa: N802
        lay = self._layout()
        self._ensure_layers(lay)
        now = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.drawPixmap(0, 0, self._layers["panel"])
        if lay.progress is not None:
            self._paint_progress(p, self._rect(lay.progress))
        if lay.lane is not None and lay.keys is not None:
            self._paint_lane(p, lay, now)
        if lay.keys is not None:
            self._paint_keyboard(p, lay, now)
        if lay.header is not None:
            self._paint_header(p, lay)
        if self._edit:
            self._paint_edit(p, lay)
        if self._count_in:
            self._paint_count_in(p)
        p.end()

    # ---- header + readout -------------------------------------------------

    def _paint_chip(self, p: QPainter, right: float, y: float, h: float, k: float) -> float:
        """State chip aligned to ``right``; returns its left edge."""
        th, state = self._pal, self._clock.state
        text = {PLAYING: "PLAYING", PAUSED: "PAUSED"}.get(state, "STOPPED")
        font = self._font(11 * k, True)
        p.setFont(font)
        chip_w = QFontMetrics(font).horizontalAdvance(text) + 34 * k
        chip = QRectF(right - chip_w, y, chip_w, h)
        half = chip.height() / 2
        dot = max(2.0, 2.3 * k)
        dot_c = QPointF(chip.left() + 12 * k, chip.center().y())
        if state == PLAYING:
            p.setBrush(qc(th.accent))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(chip, half, half)
            p.setBrush(qc(th.on_accent))
            p.drawEllipse(dot_c, dot, dot)
            p.setPen(qc(th.on_accent))
        elif state == PAUSED:
            p.setBrush(qc(mix(th.bg, th.accent, 0.25)))
            p.setPen(QPen(qc(th.accent), 1.2))
            p.drawRoundedRect(chip, half, half)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(th.accent))
            p.drawEllipse(dot_c, dot, dot)
            p.setPen(qc(th.accent))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qc(mix(th.bg, th.text2, 0.5)), 1))
            p.drawRoundedRect(chip, half, half)
            p.setPen(QPen(qc(mix(th.bg, th.text2, 0.65)), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(dot_c, dot - 0.4, dot - 0.4)
            p.setPen(qc(mix(th.bg, th.text2, 0.7)))
        p.drawText(chip.adjusted(9 * k, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, text)
        return chip.left()

    def _clock_values(self) -> tuple[int, float, str, str, float, float]:
        clock, step = self._clock, self._clock.step
        if step is not None:
            nps = f"{step.nps:4.1f} n/s" if step.nps > 0 else "  -- n/s"
            return (step.delay_ms, step.speed, nps, f"{step.index + 1}/{step.total}",
                    clock.elapsed(), clock.remaining())
        return self._idle_delay_ms, self._idle_speed, "  -- n/s", "-/-", 0.0, 0.0

    def _paint_header(self, p: QPainter, lay: HudLayout) -> None:
        th, k = self._pal, lay.k
        head = self._rect(lay.header)
        delay_ms, speed, nps, where, elapsed, remaining = self._clock_values()
        clock_text = f"{format_clock(elapsed)} / -{format_clock(remaining)}"
        title = (self._title + self._track_suffix) or "-"
        if lay.variant == "full":
            left = self._paint_chip(p, head.right(), head.y() + k, head.height() - 2 * k, k)
            tfont = self._font(15 * k, True)
            p.setFont(tfont)
            p.setPen(qc(th.text))
            p.drawText(QRectF(head.x(), head.y(), left - head.x() - 6 * k, head.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QFontMetrics(tfont).elidedText(title, Qt.TextElideMode.ElideRight,
                                                      int(left - head.x() - 10 * k)))
            bpm = ms_to_bpm(max(1, delay_ms), self._beat_div)
            row = self._rect(lay.readout)
            p.setFont(self._font(12 * k))
            p.setPen(qc(th.text2))
            p.drawText(row, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       f"{bpm:5.0f} BPM  {delay_ms} ms  {speed:.1f}x")
            p.setPen(qc(th.accent))
            p.drawText(row, Qt.AlignmentFlag.AlignCenter, clock_text)
            p.setPen(qc(th.text2))
            p.drawText(row, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       f"{nps}   {where}")
        elif lay.variant == "bar":
            left = self._paint_chip(p, head.right(), head.y() + head.height() * 0.18,
                                    head.height() * 0.64, k)
            cfont = self._font(12 * k)
            cw = QFontMetrics(cfont).horizontalAdvance(clock_text)
            p.setFont(cfont)
            p.setPen(qc(th.accent))
            p.drawText(QRectF(left - cw - 14 * k, head.y(), cw + 4 * k, head.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, clock_text)
            tfont = self._font(14 * k, True)
            p.setFont(tfont)
            p.setPen(qc(th.text))
            room = left - cw - 28 * k - head.x()
            p.drawText(QRectF(head.x(), head.y(), room, head.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QFontMetrics(tfont).elidedText(title, Qt.TextElideMode.ElideRight, int(room)))
        else:                                              # roll
            cfont = self._font(11 * k)
            cw = QFontMetrics(cfont).horizontalAdvance(clock_text)
            p.setFont(cfont)
            p.setPen(qc(th.accent))
            p.drawText(head, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, clock_text)
            tfont = self._font(12 * k, True)
            p.setFont(tfont)
            p.setPen(qc(th.text))
            p.drawText(QRectF(head.x(), head.y(), head.width() - cw - 10 * k, head.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QFontMetrics(tfont).elidedText(title, Qt.TextElideMode.ElideRight,
                                                      int(head.width() - cw - 14 * k)))

    def _paint_progress(self, p: QPainter, rect: QRectF) -> None:
        th = self._pal
        half = rect.height() / 2
        p.setPen(QPen(qc(mix(th.bg, th.text, 0.16), 0.8), 1))
        p.setBrush(qc(mix(th.bg, th.text, 0.10)))
        p.drawRoundedRect(rect, half, half)
        frac = self._clock.progress()
        if frac > 0:
            fill = QRectF(rect.x(), rect.y(), max(rect.height(), rect.width() * frac), rect.height())
            p.setPen(Qt.PenStyle.NoPen)
            if th.gradient:
                grad = QLinearGradient(rect.topLeft(), rect.topRight())
                grad.setColorAt(0, qc(th.accent))
                grad.setColorAt(1, qc(th.accent2))
                p.setBrush(grad)
            else:
                p.setBrush(qc(th.accent))
            p.drawRoundedRect(fill, half, half)
            head_d = max(rect.height() * 2.1, 6.0)          # the playhead: a round cap on the fill
            cx = min(max(fill.right(), rect.left() + head_d / 2), rect.right() - head_d / 2)
            head = QRectF(cx - head_d / 2, rect.center().y() - head_d / 2, head_d, head_d)
            p.setBrush(qc(mix(th.accent2, "#ffffff", 0.30) if th.gradient else th.text))
            p.drawEllipse(head)

    # ---- note lane ----------------------------------------------------------

    def _note_color(self, j: int, rows: int, ch: str, fade: float) -> QColor:
        th = self._pal
        if j == 0:
            return qc(th.accent)
        if th.gradient:
            return qc(mix(th.accent, th.accent2, min(1.0, j / max(1, rows) * 1.4)), fade)
        return qc(th.text if ch in _SHARP_INDEX else th.text2, fade)

    def _draw_note(self, p: QPainter, style: str, r: QRectF, color: QColor, current: bool,
                   k: float) -> None:
        if style == "pill":
            rad = min(r.width(), r.height()) / 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(r, rad, rad)
        elif style == "bar":
            slim = QRectF(r.center().x() - r.width() * 0.2, r.y(), r.width() * 0.4, r.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(slim, 2 * k, 2 * k)
            r = slim
        elif style == "outline":
            fill = QColor(color)
            fill.setAlphaF(color.alphaF() * 0.22)
            p.setBrush(fill)
            p.setPen(QPen(color, 1.5 * k))
            p.drawRoundedRect(r.adjusted(0.75, 0.75, -0.75, -0.75), 3 * k, 3 * k)
        else:                                          # block, glow
            if style == "glow":
                halo = QColor(color)
                for i, a in ((3, 0.10), (2, 0.16), (1, 0.24)):
                    halo.setAlphaF(color.alphaF() * a)
                    p.setBrush(halo)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(r.adjusted(-i * k, -i * k, i * k, i * k), 3 * k + i, 3 * k + i)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(r, 3 * k, 3 * k)
        if current:                                    # emphasised current step
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qc(mix(self._pal.accent, "#ffffff", 0.55)), 1.5 * k))
            p.drawRoundedRect(r.adjusted(-1.5 * k, -1.5 * k, 1.5 * k, 1.5 * k), 4 * k, 4 * k)

    def _paint_lane(self, p: QPainter, lay: HudLayout, now: float) -> None:
        th, k, rows = self._pal, lay.k, lay.rows
        lane, kb, aux = self._rect(lay.lane), self._rect(lay.keys), self._rect(lay.aux)
        if lane.height() < 20:
            return
        style = self._skin.note_style
        p.save()
        p.setClipRect(lane)
        slot_h = lane.height() / (rows + 0.5)
        frac = self._clock.fraction() if self._clock.state != STOPPED else 0.0
        band = qc(th.text, 0.018)                           # alternating rows, barely visible
        for j in range(rows + 2):
            y = lane.bottom() - (j - frac) * slot_h
            if j % 2 == 0:
                p.fillRect(QRectF(lane.left(), y - slot_h, lane.width(), slot_h), band)
        p.setPen(QPen(qc(mix(th.bg, th.text, 0.12), 0.8), 1))
        for j in range(rows + 2):                       # faint beat grid, scrolls with the music
            y = lane.bottom() - (j - frac) * slot_h
            p.drawLine(QPointF(lane.left(), y), QPointF(lane.right(), y))
        plan, step = self._plan, self._clock.step
        if plan is not None and step is not None:
            base = step.index
            hit_y = lane.bottom() - (0 - frac) * slot_h
            for j in range(rows):
                i = base + j
                if i >= len(plan.steps):
                    break
                keys = plan.steps[i].keys
                if not keys:
                    continue
                y_bottom = lane.bottom() - (j - frac) * slot_h
                row_h = slot_h * 0.84
                row_top = y_bottom - row_h
                fade = max(0.28, 1.0 - j / (rows + 2))
                xs: list[float] = []
                for ch in keys:
                    r = self._key_rect(ch, kb)
                    if r is None:                      # non-piano key goes to the aux column
                        bx, bw = aux.x() + 2, aux.width() - 4
                    else:
                        bw = r.width() * (0.86 if ch in _WHITE_INDEX else 0.95)
                        bx = r.center().x() - bw / 2
                    xs.append(bx + bw / 2)
                    self._draw_note(p, style, QRectF(bx, row_top, bw, row_h),
                                    self._note_color(j, rows, ch, fade), j == 0, k)
                if len(xs) > 1:                         # chord bracket
                    p.setPen(QPen(qc(th.accent if j == 0 else th.text, 0.5 * fade), 1))
                    yc = row_top + row_h / 2
                    p.drawLine(QPointF(min(xs), yc), QPointF(max(xs), yc))
            if lay.variant == "roll":                    # hit line where notes reach the keys
                p.setPen(QPen(qc(th.accent, 0.55), 1.5 * k))
                p.drawLine(QPointF(lane.left(), lane.bottom() - 0.5), QPointF(lane.right(), lane.bottom() - 0.5))
        p.restore()

    # ---- keyboard highlights ---------------------------------------------

    def _paint_keyboard(self, p: QPainter, lay: HudLayout, now: float) -> None:
        sk, k = self._skin, lay.k
        kb, aux = self._rect(lay.keys), self._rect(lay.aux)
        glow = self._pal.glow > 0 or sk.note_style == "glow"
        p.setPen(Qt.PenStyle.NoPen)
        for ch in WHITE_KEYS:                            # lit white keys (under the black keys)
            a = self._alpha_for(ch, now)
            if a > 0:
                r = self._key_rect(ch, kb)
                inner = r.adjusted(0.5, 0.5, -0.5, -0.5)
                if glow:
                    grad = QLinearGradient(inner.topLeft(), inner.bottomLeft())
                    grad.setColorAt(0, qc(sk.hot_white, a * 0.55))
                    grad.setColorAt(1, qc(sk.hot_white, a))
                    p.setBrush(grad)
                else:
                    p.setBrush(qc(sk.hot_white, a))
                p.drawRect(inner)
        p.drawPixmap(0, 0, self._layers["black"])
        for sharp in _SHARP_INDEX:                       # lit black keys
            a = self._alpha_for(sharp, now)
            if a > 0:
                p.setBrush(qc(sk.hot_black, a))
                p.drawRoundedRect(self._key_rect(sharp, kb).adjusted(1, 1, -1, -1), 2, 2)
        # The key's own label sits in the cached layers, so a held key's colour
        # would cover it. Repaint the few lit labels in a readable ink instead.
        kw = kb.width() / len(WHITE_KEYS)
        if kw >= 12:
            for ch in WHITE_KEYS:
                if self._alpha_for(ch, now) > 0.25:
                    self._paint_key_label(p, ch, self._key_rect(ch, kb), k, False,
                                          readable_on(sk.hot_white))
            for sharp in _SHARP_INDEX:
                if self._alpha_for(sharp, now) > 0.25:
                    self._paint_key_label(p, sharp, self._key_rect(sharp, kb), k, True,
                                          readable_on(sk.hot_black))
        # aux column: the most recent non-piano key (-, |, _ ...), fading like the others
        recent = [(t, c) for c, t in self._presses.items()
                  if c in KEYMAP and c not in _WHITE_INDEX and c not in _SHARP_INDEX]
        if recent:
            _t, ch = max(recent)
            a = self._alpha_for(ch, now)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(sk.hot_white, a))
            p.drawRoundedRect(aux.adjusted(2, 2, -2, -2), 3, 3)
            p.setFont(self._font(18 * k, True))
            p.setPen(qc(self._pal.on_accent if a > 0.5 else self._pal.text))
            p.drawText(aux, Qt.AlignmentFlag.AlignCenter, ch)
        else:
            p.setFont(self._font(10 * k))
            p.setPen(qc(mix(self._pal.bg, self._pal.text2, 0.5)))
            p.drawText(aux, Qt.AlignmentFlag.AlignCenter, "other")

    @staticmethod
    def count_in_metrics(width: int, height: int) -> tuple[float, int]:
        """Badge diameter and digit size that fit inside a ``width`` x ``height`` overlay."""
        k = max(0.75, min(3.0, width / 900))
        d = min(COUNT_IN_DIAMETER * k, height * COUNT_IN_MAX_HEIGHT, width * 0.9)
        return d, max(14, round(d * COUNT_IN_FONT / COUNT_IN_DIAMETER))

    def _paint_count_in(self, p: QPainter) -> None:
        """The 3-2-1 count-in, drawn over everything (so it is visible in the game)."""
        # Centred on the whole overlay rather than on the keyboard: in Full the
        # number then sits over the note lane instead of hiding a chunk of keys.
        area = QRectF(0, 0, self.width(), self.height())
        d, font_px = self.count_in_metrics(self.width(), self.height())
        p.setFont(self._font(font_px, True))
        disc = QRectF(area.center().x() - d / 2, area.center().y() - d / 2, d, d)
        p.setBrush(qc(self._pal.bg, 0.62))                  # a badge, so the number reads on any game
        p.setPen(QPen(qc(self._pal.accent, 0.65), max(2.0, d / 40.0)))
        p.drawEllipse(disc)
        p.setPen(qc(self._pal.accent))
        p.drawText(disc, Qt.AlignmentFlag.AlignCenter, str(self._count_in))

    def _paint_edit(self, p: QPainter, lay: HudLayout) -> None:
        th = self._pal
        w, h = self.width(), self.height()
        panel = QRectF(0.5, 0.5, w - 1, h - 1)
        rad = 4 + self._radius
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qc(th.accent), 2, Qt.PenStyle.DashLine))
        p.drawRoundedRect(panel.adjusted(1, 1, -1, -1), rad, rad)
        if h >= 90:
            p.setFont(self._font(11, True))
            p.setPen(qc(th.accent))
            p.drawText(QRectF(0, panel.height() * 0.40, panel.width(), 20), Qt.AlignmentFlag.AlignCenter,
                       f"EDIT POSITION  {w} x {h} px  -  drag to move, drag the corner to resize")
        grip = QPainterPath()
        grip.moveTo(w - 2, h - GRIP)
        grip.lineTo(w - 2, h - 2)
        grip.lineTo(w - GRIP, h - 2)
        grip.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(th.accent, 0.8))
        p.drawPath(grip)
