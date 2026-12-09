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
import time
from array import array

from engine import CHROMATIC, KEYMAP, InputBackend

RATE = 22050
LOWEST_HZ = 65.4064                       # C2: key "1", the lowest of the 61 keys
MAX_VOICES = 32
MAX_PULL_FRAMES = 128                    # QAudioSink may ask for 8192; never render that far ahead
MAX_PARTIALS = 20                         # total sine components per note (strings included)
NOTE_PEAK = 14000                         # headroom: a chord is caught by the soft limiter
DEFAULT_HOLD_S = 1.2                      # direct Mixer use outside Preview still rings naturally
NOTE_SUSTAIN_S = 2.4                     # every key has this much sample; the step deadline gates it
RELEASE_S = 0.09                          # default damper fade; Preview shortens it to fit the step
MIN_BPM, MAX_BPM = 10.0, 600.0
_INDEX = {ch: i for i, ch in enumerate(CHROMATIC)}
_LIMIT = 30000.0                          # above this the mixer compresses, never clips
_KNEE = 2767.0                            # 30000 + 2767 = 32767


def release_gain(i: int, start: int, length: int) -> float:
    """Damper gain at sample ``i``: 1 at the gate, exactly 0 on the final sample."""
    if i < start:
        return 1.0
    return max(0.0, (start + length - 1 - i) / max(1, length - 1))


def pull_frames(maxlen: int) -> int:
    """Frames one ``readData`` call may return; QAudioSink can ask for 8192, which would
    quantize note onsets into 371 ms bursts.  A small pull keeps onsets close to their step."""
    return min(MAX_PULL_FRAMES, max(1, maxlen // 2))


def note_hz(index: int) -> float:
    """Frequency of piano key ``index`` (0 = C2 ... 60 = C7)."""
    return LOWEST_HZ * 2 ** (index / 12)


def _inharmonicity(index: int) -> float:
    """Piano strings are stiff, so partials sit a little sharp (more in the treble)."""
    return 0.00012 + 0.0016 * (index / 60.0) ** 1.5


def _hammer(rate: int, index: int) -> list[float]:
    """A short felt-hammer noise burst: the knock at the start of every piano note."""
    n = max(1, int(rate * 0.009))
    rng = random.Random(9173 + index * 131)
    out = [0.0] * n
    lowpass = 0.0
    cutoff = 0.55 + 0.25 * (index / 60.0)        # brighter towards the treble
    decay = 1.0 / (rate * 0.0025)
    for i in range(n):
        lowpass += cutoff * (rng.uniform(-1.0, 1.0) - lowpass)
        out[i] = lowpass * math.exp(-i * decay)
    return out


def render_note(index: int, rate: int = RATE, seconds: float = NOTE_SUSTAIN_S) -> array:
    """One piano-like note: detuned strings, inharmonic partials, hammer and decay.

    A real piano note is not a stack of equal sines: the three strings of a low
    note are tuned slightly apart (slow beating), the partials start with random
    phases, the top partials die away first, and a felt hammer gives a short
    broadband knock before the tone blooms.  Those details are what separate a
    piano from an organ, so this renderer models all of them.

    ``seconds`` is normally the shared cache length; a slow step asks for a
    longer render so its gate is never silently cut off by the sample length.
    """
    freq = note_hz(index)
    n = max(1, int(rate * max(0.2, seconds)))
    attack = max(1, int(rate * 0.0025))
    stiffness = _inharmonicity(index)
    rng = random.Random(104729 + index * 7919)
    # The middle of the piano gets two slightly detuned strings for the warm
    # beating; bass and treble use one string but many more partials, so low
    # notes keep their brightness instead of becoming a pure sine.
    strings = 2 if 24 <= index <= 36 else 1
    detunes = (-0.00052, 0.00052) if strings == 2 else (0.0,)
    partials: list[tuple[float, float, float, float]] = []
    for m in range(1, MAX_PARTIALS // strings + 1):
        f = freq * m * math.sqrt(1.0 + stiffness * m * m)
        if f > rate / 2 - 100:
            break
        amp = m ** -1.30
        amp *= 1.0 + 0.15 * math.exp(-((m - 2.2) / 1.8) ** 2)   # a little presence
        # Higher partials are damped faster; bass notes ring longer than treble.
        decay = (1.15 + 1.25 * (index / 60.0)) * (1.0 + 0.38 * (m - 1) ** 0.9)
        for d in detunes:
            partials.append((f * (1.0 + d), amp / len(detunes), decay, rng.uniform(0, 2 * math.pi)))
    hammer = _hammer(rate, index)
    out = [0.0] * n
    two_pi = 2 * math.pi
    fade_from = max(0, n - int(rate * 0.035))
    fade_span = max(1, n - 1 - fade_from)
    for i in range(n):
        t = i / rate
        # A bright prompt sound right after the hammer, then the mellow sustain.
        prompt = 0.66 + 0.34 * math.exp(-t * 24.0)
        v = 0.0
        for f, a, d, phase in partials:
            v += a * math.exp(-d * t) * math.sin(two_pi * f * t + phase)
        v *= prompt
        if i < len(hammer):
            v += hammer[i] * 0.10
        if i < attack:
            v *= i / attack
        if i >= fade_from:
            v *= (n - 1 - i) / fade_span
        out[i] = v
    peak = max(max(out), -min(out), 1e-9)
    scale = NOTE_PEAK / peak
    return array("h", (int(s * scale) for s in out))


def render_click(accent: bool = False, rate: int = RATE) -> array:
    """A short woodblock-like click (higher and louder when ``accent``)."""
    freq, amp = (1700.0, 15000) if accent else (1100.0, 10000)
    n = max(1, int(rate * 0.030))
    out = array("h", bytes(2 * n))
    rng = random.Random(17 if accent else 11)
    for i in range(n):
        t = i / rate
        env = math.exp(-t * 150.0)
        v = (math.sin(2 * math.pi * freq * t) + 0.35 * math.sin(2 * math.pi * freq * 1.47 * t))
        v += rng.uniform(-0.25, 0.25) * math.exp(-t * 700.0)
        out[i] = int(amp * env * v / 1.35)
    return out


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


class _Comb:
    __slots__ = ("buf", "idx", "store")

    def __init__(self, size: int) -> None:
        self.buf = [0.0] * max(1, size)
        self.idx = 0
        self.store = 0.0


class _AllPass:
    __slots__ = ("buf", "idx")

    def __init__(self, size: int) -> None:
        self.buf = [0.0] * max(1, size)
        self.idx = 0


class _Reverb:
    """A small, warm room around the piano (Schroeder combs + all-passes, mono)."""

    def __init__(self, rate: int) -> None:
        self._combs = [_Comb(int(rate * ms / 1000)) for ms in (29.7, 37.1, 41.1, 43.7)]
        self._aps = [_AllPass(int(rate * ms / 1000)) for ms in (5.0, 1.7)]
        self._feedback = 0.65
        self._damp = 0.30
        self._ap_gain = 0.5

    def reset(self) -> None:
        for c in self._combs:
            c.buf = [0.0] * len(c.buf)
            c.idx = 0
            c.store = 0.0
        for a in self._aps:
            a.buf = [0.0] * len(a.buf)
            a.idx = 0

    def step(self, x: float) -> float:
        wet = 0.0
        for c in self._combs:
            y = c.buf[c.idx]
            c.store = y * (1.0 - self._damp) + c.store * self._damp
            c.buf[c.idx] = x + c.store * self._feedback
            c.idx = (c.idx + 1) % len(c.buf)
            wet += y
        y = wet * 0.25 * (1.0 - self._feedback)   # keep the room under the dry piano
        for a in self._aps:
            buf = a.buf[a.idx]
            out = buf - y
            a.buf[a.idx] = y + buf * self._ap_gain
            a.idx = (a.idx + 1) % len(a.buf)
            y = out
        return y


class _Voice:
    __slots__ = ("buf", "pos", "release_start", "release_len", "key", "gain")

    def __init__(self, buf: array, key: str | None = None, gain: float = 1.0) -> None:
        self.buf = buf
        self.pos = 0
        self.release_start = -1          # absolute sample position; -1 means ring to the end
        self.release_len = 1
        self.key = key
        self.gain = min(1.5, max(0.0, gain))


class Mixer:
    """Mixes notes, clicks and the metronome into signed 16-bit mono PCM (thread-safe)."""

    def __init__(self, rate: int = RATE) -> None:
        self.rate = rate
        self.volume = 0.8
        self.note_seconds = DEFAULT_HOLD_S
        self._voices: list[_Voice] = []
        self._bank: dict[int, array] = {}
        self._clicks = {False: render_click(False, rate), True: render_click(True, rate)}
        self._reverb = _Reverb(rate)
        self._reverb_tail = 0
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
            self._reverb = _Reverb(rate)
            self._reverb_tail = 0
            with self._bank_lock:
                self._bank.clear()
            self._clicks = {False: render_click(False, rate), True: render_click(True, rate)}
            if self._metro_loop is not None:
                self._metro_loop = render_metronome_loop(self._metro_bpm, self._metro_beats, rate)
            self._metro_pos = 0

    # ---- notes and clicks ----------------------------------------------------------

    def _note(self, index: int, min_seconds: float = 0.0) -> array:
        with self._bank_lock:
            buf = self._bank.get(index)
            generation = self._generation
            rate = self.rate
        if buf is not None and len(buf) >= int(min_seconds * rate):
            return buf
        target = max(NOTE_SUSTAIN_S, min_seconds + 0.05)
        buf = render_note(index, rate, target)
        with self._bank_lock:
            retry = self._generation != generation    # the device changed while we rendered
            if not retry:
                self._bank[index] = buf
        return self._note(index, min_seconds) if retry else buf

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

    def note_on(self, ch: str, hold_seconds: float | None = None, gain: float = 1.0,
                release_seconds: float = RELEASE_S, deadline: float | None = None) -> bool:
        """Start key ``ch``; with ``deadline`` the note and its damper end there.

        The envelope is computed after ``_note`` so a cold render cannot push the
        note past its step.  Returns ``False`` only for a non-piano key; a note
        arriving after its deadline is dropped rather than smeared into the next step.
        """
        index = _INDEX.get(ch)
        if index is None:
            return False
        release_max = min(1.0, max(0.005, float(release_seconds)))
        remaining = None if deadline is None else max(0.0, deadline - time.perf_counter())
        buf = self._note(index, (remaining or 0.0) + release_max)
        if deadline is None:
            hold = self.note_seconds if hold_seconds is None else hold_seconds
            hold = min(8.0, max(0.005, float(hold)))
            release = release_max
        else:
            total = max(0.0, deadline - time.perf_counter())
            if total <= 0.002:
                return True                 # already too late to sound in this step
            release = min(release_max, max(0.002, total * 0.25))
            hold = max(0.002, total - release)
        voice = _Voice(buf, ch, gain)
        with self._lock:
            # Re-striking the same key damps the old string, like a piano jack.
            for old in self._voices:
                if old.key == ch and (old.release_start < 0 or old.release_start > old.pos):
                    old.release_start = old.pos
                    old.release_len = max(1, int(self.rate * 0.025))
            voice.release_start = max(int(hold * self.rate), 1)
            voice.release_len = max(1, int(self.rate * release))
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
            if old.release_start < 0 or old.release_start >= old.pos:
                old.release_start = old.pos
                old.release_len = fade

    def all_off(self, fade_ms: float = 12.0) -> None:
        """Silence every voice with a very short fade (no click)."""
        n = max(1, int(self.rate * fade_ms / 1000))
        with self._lock:
            for v in self._voices:
                v.release_start = v.pos
                v.release_len = n
            self._reverb.reset()
            self._reverb_tail = 0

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
        acc = [0.0] * count
        any_audio = False
        with self._lock:
            keep: list[_Voice] = []
            for v in self._voices:
                start = v.pos
                if start >= len(v.buf):
                    continue
                end = min(len(v.buf), start + count)
                if v.release_start >= 0:
                    end = min(end, v.release_start + v.release_len)
                if end <= start:
                    continue
                rs, rl = v.release_start, max(1, v.release_len)
                for i in range(start, end):
                    gain = release_gain(i, rs, rl) if rs >= 0 else 1.0
                    acc[i - start] += v.buf[i] * gain * v.gain
                v.pos = end
                any_audio = True
                if v.pos < len(v.buf) and not (rs >= 0 and v.pos >= rs + rl):
                    keep.append(v)
            self._voices = keep
            if self._metro_on and self._metro_loop:
                loop, pos, n = self._metro_loop, self._metro_pos, len(self._metro_loop)
                for i in range(count):
                    acc[i] += loop[(pos + i) % n]
                self._metro_pos = (pos + count) % n
                any_audio = True
            if any_audio or self._reverb_tail > 0:
                for i in range(count):
                    acc[i] = acc[i] * 0.93 + self._reverb.step(acc[i]) * 0.12
                self._reverb_tail = int(self.rate * 0.6) if any_audio else max(0, self._reverb_tail - count)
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

    _STEP_GAINS = (1.0, 0.94, 0.98, 0.91, 0.96)

    def __init__(self, mixer: Mixer) -> None:
        self.mixer = mixer
        self.note_seconds = DEFAULT_HOLD_S
        self.release_seconds = RELEASE_S
        self._deadline: float | None = None
        self._new_step = True
        self._steps = 0
        self._step_gain = 1.0

    def set_note_seconds(self, seconds: float, deadline: float | None = None) -> None:
        """Fit the following chord into the step: its damper ends exactly at ``deadline``."""
        step = min(8.0, max(0.03, float(seconds)))
        release = min(RELEASE_S, max(0.015, step * 0.20))
        self.release_seconds = release
        self.note_seconds = max(0.025, step - release)
        self._deadline = deadline
        self._step_gain = self._STEP_GAINS[self._steps % len(self._STEP_GAINS)]
        self._steps += 1
        self._new_step = True

    def key_down(self, ch: str) -> bool:
        if ch not in KEYMAP:
            return False
        # The first note of a step leads; the rest of its chord sits slightly back.
        gain = self._step_gain if self._new_step else 0.88
        self._new_step = False
        self.mixer.note_on(ch, self.note_seconds, gain, self.release_seconds,
                           deadline=self._deadline)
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

    def set_note_seconds(self, seconds: float, deadline: float | None = None) -> None:
        setter = getattr(self.preview, "set_note_seconds", None)
        if callable(setter):
            setter(seconds, deadline)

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
    from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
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
            return MAX_PULL_FRAMES * 2 + super().bytesAvailable()

        def readData(self, maxlen: int) -> bytes:  # noqa: N802
            return self._mixer.read(pull_frames(maxlen))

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
        """True only while the sink can still make sound.

        A sink that Windows stopped (device change, sleep, another app taking the
        endpoint) is not ``None`` but makes silence; the old check still said
        "running", so Preview stayed silent until it was switched off and on.
        """
        if self._sink is None:
            return False
        if not _HAVE_QT_AUDIO:
            return True
        try:
            # Compare the values: PySide6 can hand back an enum member from a
            # different wrapper, and enum members compare by identity.
            state = self._sink.state()
            return int(getattr(state, "value", state)) in (
                int(QAudio.State.ActiveState.value), int(QAudio.State.IdleState.value))
        except Exception:                     # deleted C++ object / unknown state
            return False

    def start(self) -> bool:
        """Open the default audio output; ``False`` (with ``error`` set) if that is not possible."""
        if self._sink is not None:
            if self.running:
                return True
            self.stop()                         # a stopped sink must be opened again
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
            if not self.running:                       # started in StoppedState: no sound
                self.stop()
                self.error = "The audio output did not start."
                return False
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
