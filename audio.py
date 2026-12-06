"""Audio for Preview mode and the metronome: a tiny pure-Python synth plus an optional Qt audio output.

* :class:`Mixer` (pure) renders 16-bit mono PCM: piano-like notes, one-shot clicks and a looping metronome.
* :class:`SynthBackend` is an input backend that plays the engine's keys through the mixer instead of
  sending them to a game; :class:`SwitchBackend` lets the engine use either without being rebuilt.
* :class:`AudioOutput` (Qt) feeds the mixer to the speakers with ``QAudioSink``. If there is no audio
  device, or QtMultimedia is missing, it reports that and everything else keeps working.

Notes are rendered once per key and cached (``Mixer.warm_async`` does all 61 in the background), so
playing a note costs a copy, not a synthesis.
"""

from __future__ import annotations

import math
import random
import threading
from array import array

from engine import CHROMATIC, KEYMAP, InputBackend

RATE = 22050
LOWEST_HZ = 65.4064                       # C2: key "1", the lowest of the 61 keys
MAX_VOICES = 16
MAX_PARTIALS = 14                         # per note; the Nyquist limit trims the treble
NOTE_PEAK = 14000                         # headroom: a chord is caught by the soft limiter
MIN_BPM, MAX_BPM = 10.0, 600.0
_INDEX = {ch: i for i, ch in enumerate(CHROMATIC)}
_LIMIT = 30000.0                          # above this the mixer compresses, never clips
_KNEE = 2767.0                            # 30000 + 2767 = 32767


def note_hz(index: int) -> float:
    """Frequency of piano key ``index`` (0 = C2 ... 60 = C7)."""
    return LOWEST_HZ * 2 ** (index / 12)


def _inharmonicity(index: int) -> float:
    """Piano strings are stiff, so partials sit a little sharp (more in the treble)."""
    return 0.00012 + 0.0016 * (index / 60.0) ** 1.5


def _hammer(rate: int, index: int) -> list[float]:
    """A very short filtered noise burst: the felt hammer striking the string."""
    n = max(1, int(rate * 0.018))
    rng = random.Random(9173 + index * 131)
    out = [0.0] * n
    lowpass = 0.0
    cutoff = 0.42 + 0.30 * (index / 60.0)        # brighter towards the treble
    decay = 1.0 / (rate * 0.0045)
    for i in range(n):
        lowpass += cutoff * (rng.uniform(-1.0, 1.0) - lowpass)
        out[i] = lowpass * math.exp(-i * decay)
    return out


def render_note(index: int, rate: int = RATE) -> array:
    """One piano-like note: inharmonic partials, a hammer attack and a natural decay."""
    freq = note_hz(index)
    seconds = max(0.55, 2.10 - index * 0.024)
    n = int(rate * seconds)
    attack = max(1, int(rate * 0.003))
    stiffness = _inharmonicity(index)
    # Two slightly different strings per note give the slow beating of a real piano.
    detune = 0.00045
    partials: list[tuple[float, float, float]] = []
    for m in range(1, MAX_PARTIALS + 1):
        f = freq * m * math.sqrt(1.0 + stiffness * m * m)
        if f > rate / 2 - 150:
            break
        amp = m ** -1.25
        decay = (1.55 + 1.35 * (index / 60.0)) * (1.0 + 0.42 * (m - 1))
        if m <= 3:
            partials.append((f * (1.0 - detune), amp * 0.5, decay))
            partials.append((f * (1.0 + detune), amp * 0.5, decay))
        else:
            partials.append((f, amp, decay))
    norm = sum(a for _f, a, _d in partials) or 1.0
    hammer = _hammer(rate, index)
    buf = array("h", bytes(2 * n))
    two_pi = 2 * math.pi
    fade_from = max(0, n - int(rate * 0.02))
    fade_span = max(1, n - 1 - fade_from)
    for i in range(n):
        t = i / rate
        v = 0.0
        for f, a, d in partials:
            v += a * math.exp(-d * t) * math.sin(two_pi * f * t)
        if i < len(hammer):
            v += hammer[i] * 0.16
        if i < attack:
            v *= i / attack
        if i >= fade_from:
            v *= (n - 1 - i) / fade_span
        buf[i] = int(v / norm * NOTE_PEAK)
    return buf


def render_click(accent: bool = False, rate: int = RATE) -> array:
    """A short woodblock-like click (higher and louder when ``accent``)."""
    freq, amp = (1700.0, 15000) if accent else (1100.0, 10000)
    n = int(rate * 0.035)
    return array("h", [int(amp * math.exp(-i / rate * 120) * math.sin(2 * math.pi * freq * i / rate))
                       for i in range(n)])


def render_metronome_loop(bpm: float, beats: int, rate: int = RATE) -> array:
    """One bar of clicks (accent on beat 1) that repeats seamlessly."""
    bpm = min(MAX_BPM, max(MIN_BPM, bpm))
    period = max(1, round(rate * 60 / bpm))
    beats = max(1, beats)
    loop = array("h", bytes(2 * period * beats))
    for b in range(beats):
        click = render_click(b == 0, rate)
        base = b * period
        for i, s in enumerate(click[:period]):
            loop[base + i] = s
    return loop


def _soft_clip(sample: float) -> int:
    """A smooth ceiling: loud chords compress a little instead of clipping into distortion."""
    if sample > _LIMIT:
        x = min(1.0, (sample - _LIMIT) / _KNEE)
        sample = _LIMIT + _KNEE * (1.0 - (1.0 - x) * (1.0 - x))
    elif sample < -_LIMIT:
        x = min(1.0, (-sample - _LIMIT) / _KNEE)
        sample = -(_LIMIT + _KNEE * (1.0 - (1.0 - x) * (1.0 - x)))
    return int(sample)


class _Voice:
    __slots__ = ("buf", "pos", "fade")

    def __init__(self, buf: array) -> None:
        self.buf, self.pos, self.fade = buf, 0, -1       # fade >= 0: samples left in a fade-out


class Mixer:
    """Mixes notes, clicks and the metronome into signed 16-bit mono PCM (thread-safe)."""

    def __init__(self, rate: int = RATE) -> None:
        self.rate = rate
        self.volume = 0.8
        self._voices: list[_Voice] = []
        self._bank: dict[int, array] = {}
        self._clicks = {False: render_click(False, rate), True: render_click(True, rate)}
        self._lock = threading.Lock()
        self._bank_lock = threading.Lock()
        self._generation = 0                  # changes when the device sample rate changes
        self._warming = False
        self._metro_on = False
        self._metro_bpm = 120.0
        self._metro_beats = 4
        self._metro_loop: array | None = None
        self._metro_pos = 0

    def set_rate(self, rate: int) -> None:
        """Change the sample rate (e.g. to what the audio device supports); drops cached sounds."""
        with self._lock:
            if rate == self.rate:
                return
            self.rate = rate
            self._generation += 1
            self._voices.clear()
            with self._bank_lock:
                self._bank.clear()
            self._clicks = {False: render_click(False, rate), True: render_click(True, rate)}
            if self._metro_loop is not None:
                self._metro_loop = render_metronome_loop(self._metro_bpm, self._metro_beats, rate)
            self._metro_pos = 0

    # ---- notes and clicks ----------------------------------------------------------

    def _note(self, index: int) -> array:
        with self._bank_lock:
            buf = self._bank.get(index)
            generation = self._generation
            rate = self.rate
        if buf is not None:
            return buf
        buf = render_note(index, rate)
        with self._bank_lock:
            retry = self._generation != generation    # the device changed while we rendered
            if not retry:
                self._bank[index] = buf
        return self._note(index) if retry else buf

    def warm(self, indexes: "list[int] | None" = None) -> None:
        """Render notes ahead of time (all 61 by default) so playing them never has to wait."""
        for i in (range(len(CHROMATIC)) if indexes is None else indexes):
            self._note(i)

    def warm_keys(self, text: str) -> None:
        """Render just the keys a sheet uses (the demo starts without a first-note pause)."""
        self.warm(sorted({_INDEX[ch] for ch in text if ch in _INDEX}))

    def warm_async(self) -> None:
        """Render every note on one background thread (never two warmups at once)."""
        with self._bank_lock:
            if self._warming:
                return
            self._warming = True

        def run() -> None:
            try:
                self.warm()
            finally:
                with self._bank_lock:
                    self._warming = False

        threading.Thread(target=run, name="synth-warmup", daemon=True).start()

    def note_on(self, ch: str) -> bool:
        """Start the note for key ``ch``; ``False`` if it is not one of the 61 piano keys."""
        index = _INDEX.get(ch)
        if index is None:
            return False
        voice = _Voice(self._note(index))
        with self._lock:
            self._voices.append(voice)
            self._make_room()
        return True

    def click(self, accent: bool = False) -> None:
        with self._lock:
            self._voices.append(_Voice(self._clicks[accent]))
            self._make_room()

    def _make_room(self) -> None:
        """Fade the oldest voices out instead of cutting them mid-wave (that clicks)."""
        overflow = len(self._voices) - MAX_VOICES
        if overflow <= 0:
            return
        fade = max(1, int(self.rate * 0.012))
        for old in self._voices[:overflow]:
            if old.fade < 0:
                old.fade = fade

    def all_off(self, fade_ms: float = 12.0) -> None:
        """Silence every voice with a very short fade (no click)."""
        n = max(1, int(self.rate * fade_ms / 1000))
        with self._lock:
            for v in self._voices:
                v.fade = n if v.fade < 0 else min(v.fade, n)

    def voice_count(self) -> int:
        with self._lock:
            return len(self._voices)

    # ---- metronome -------------------------------------------------------------------

    def set_metronome(self, on: bool, bpm: float | None = None, beats: int | None = None) -> None:
        """Turn the metronome on/off and/or change tempo / beats per bar (the phase is kept)."""
        with self._lock:
            new_bpm = self._metro_bpm if bpm is None else min(MAX_BPM, max(MIN_BPM, float(bpm)))
            new_beats = self._metro_beats if beats is None else max(1, int(beats))
            if (new_bpm, new_beats) != (self._metro_bpm, self._metro_beats) or self._metro_loop is None:
                old = self._metro_loop
                self._metro_bpm, self._metro_beats = new_bpm, new_beats
                self._metro_loop = render_metronome_loop(new_bpm, new_beats, self.rate)
                self._metro_pos = int(self._metro_pos / len(old) * len(self._metro_loop)) if old else 0
            self._metro_on = bool(on)

    def restart_metronome(self) -> None:
        """Put the next sample at beat 1 (used when playback starts)."""
        with self._lock:
            self._metro_pos = 0

    @property
    def metronome_on(self) -> bool:
        return self._metro_on

    @property
    def metronome_bpm(self) -> float:
        return self._metro_bpm

    # ---- rendering -----------------------------------------------------------------------

    def read(self, count: int) -> bytes:
        """``count`` samples of mixed audio as little-endian int16 bytes."""
        acc = [0] * count
        any_audio = False
        with self._lock:
            keep: list[_Voice] = []
            for v in self._voices:
                chunk = v.buf[v.pos:v.pos + count]
                if not chunk:
                    continue
                if v.fade >= 0:                          # fade-out ramp
                    total = max(1, v.fade)
                    chunk = array("h", [int(s * max(0.0, (v.fade - i) / total)) for i, s in enumerate(chunk)])
                    v.fade -= len(chunk)
                    if v.fade <= 0:
                        continue
                for i, s in enumerate(chunk):
                    acc[i] += s
                any_audio = True
                v.pos += len(chunk)
                if v.pos < len(v.buf):
                    keep.append(v)
            self._voices = keep
            if self._metro_on and self._metro_loop:
                loop, pos, n = self._metro_loop, self._metro_pos, len(self._metro_loop)
                for i in range(count):
                    acc[i] += loop[(pos + i) % n]
                self._metro_pos = (pos + count) % n
                any_audio = True
        if not any_audio:
            return bytes(2 * count)
        vol = self.volume
        out = array("h", [_soft_clip(s * vol) for s in acc])
        if not _LITTLE:
            out.byteswap()
        return out.tobytes()


_LITTLE = array("h", [1]).tobytes() == b"\x01\x00"


# --------------------------------------------------------------------------
# Input backends
# --------------------------------------------------------------------------


class SynthBackend:
    """Input backend that plays the keys as sound (Preview mode). It never sends a key anywhere."""

    def __init__(self, mixer: Mixer) -> None:
        self.mixer = mixer

    def key_down(self, ch: str) -> bool:
        if ch not in KEYMAP:
            return False
        self.mixer.note_on(ch)
        return True

    def key_up(self, ch: str) -> None:          # notes ring out on their own, like a piano
        return None

    def release_all(self) -> None:
        self.mixer.all_off()


class SwitchBackend:
    """Forwards to the real keyboard or to the synth; switch only while playback is stopped."""

    def __init__(self, real: InputBackend, preview: InputBackend) -> None:
        self.real, self.preview = real, preview
        self.use_preview = False

    @property
    def _active(self) -> InputBackend:
        return self.preview if self.use_preview else self.real

    def key_down(self, ch: str) -> bool:
        return self._active.key_down(ch)

    def key_up(self, ch: str) -> None:
        self._active.key_up(ch)

    def release_all(self) -> None:              # always let go of everything, whichever was in use
        self.real.release_all()
        self.preview.release_all()


# --------------------------------------------------------------------------
# Qt output (optional)
# --------------------------------------------------------------------------

try:                                            # QtMultimedia ships with PySide6, but never rely on it
    from PySide6.QtCore import QIODevice, QObject
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
    _HAVE_QT_AUDIO = True
except Exception:                                # pragma: no cover - depends on the installation
    _HAVE_QT_AUDIO = False
    QObject = object                              # type: ignore[assignment,misc]
    QIODevice = object                            # type: ignore[assignment,misc]


if _HAVE_QT_AUDIO:
    class _MixerDevice(QIODevice):
        """A read-only, never-ending stream of the mixer's output."""

        def __init__(self, mixer: Mixer) -> None:
            super().__init__()
            self._mixer = mixer
            self.open(QIODevice.OpenModeFlag.ReadOnly)

        def isSequential(self) -> bool:  # noqa: N802
            return True

        def bytesAvailable(self) -> int:  # noqa: N802
            return 16384 + super().bytesAvailable()

        def readData(self, maxlen: int) -> bytes:  # noqa: N802
            return self._mixer.read(max(1, maxlen // 2))

        def writeData(self, data) -> int:  # noqa: N802
            return 0


class AudioOutput(QObject):  # type: ignore[misc]
    """Owns the mixer and, once started, the Qt audio sink that plays it."""

    def __init__(self) -> None:
        super().__init__()
        self.mixer = Mixer()
        self.error = ""
        self._sink = None
        self._device = None

    @property
    def running(self) -> bool:
        return self._sink is not None

    def start(self) -> bool:
        """Open the default audio output; ``False`` (with ``error`` set) if that is not possible."""
        if self._sink is not None:
            return True
        if not _HAVE_QT_AUDIO:
            self.error = "Audio is not available (QtMultimedia could not be loaded)."
            return False
        try:
            dev = QMediaDevices.defaultAudioOutput()
            if dev.isNull():
                self.error = "No audio output device was found."
                return False
            fmt = QAudioFormat()
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            for rate in (RATE, 44100, 48000):
                fmt.setSampleRate(rate)
                if dev.isFormatSupported(fmt):
                    break
            else:
                self.error = "The audio device does not support 16-bit mono sound."
                return False
            self.mixer.set_rate(fmt.sampleRate())
            sink = QAudioSink(dev, fmt, self)
            sink.setBufferSize(int(fmt.sampleRate() * 2 * 0.12))
            self._device = _MixerDevice(self.mixer)
            sink.start(self._device)
            self._sink = sink
            self.mixer.warm_async()                    # the first note never waits for the synth
            self.error = ""
            return True
        except Exception as exc:                  # pragma: no cover - depends on the audio stack
            self.error = f"Audio could not start: {exc}"
            self._sink = None
            return False

    def stop(self) -> None:
        """Close the audio output (the mixer keeps its settings)."""
        if self._sink is not None:
            try:
                self._sink.stop()
            except Exception:                     # pragma: no cover
                pass
            self._sink = None
            self._device = None

    def set_volume(self, volume: float) -> None:
        self.mixer.volume = min(1.0, max(0.0, volume))

    def warm_keys(self, text: str) -> None:
        """Render the notes a sheet uses, so its first step never waits for the synth."""
        self.mixer.warm_keys(text)
