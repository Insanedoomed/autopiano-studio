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

try:                                             # C-speed rate conversion for recorded keys
    import audioop
    _HAVE_AUDIOOP = True
except Exception:                                # pragma: no cover - Python 3.13 and later
    audioop = None                               # type: ignore[assignment]
    _HAVE_AUDIOOP = False

from engine import CHROMATIC, KEYMAP, InputBackend

RATE = 22050
SOFT_VELOCITY = 0.84                    # below this a key uses its soft (L) recording
LOWEST_HZ = 65.4064                       # C2: key "1", the lowest of the 61 keys
MAX_VOICES = 32
MAX_PULL_FRAMES = 256                    # QAudioSink may ask for 8192; never render that far ahead
MAX_PARTIALS = 20                         # total sine components per note (strings included)
NOTE_PEAK = 14000                         # headroom: a chord is caught by the soft limiter
DEFAULT_HOLD_S = 1.2                      # direct Mixer use outside Preview still rings naturally
NOTE_SUSTAIN_S = 2.4                     # every key has this much sample; the step deadline gates it
RELEASE_S = 0.09                          # default damper fade; Preview shortens it to fit the step
SAMPLE_RING_S = 0.85                     # a recorded key rings this long, like a Practice key press
MIN_BPM, MAX_BPM = 10.0, 600.0
_INDEX = {ch: i for i, ch in enumerate(CHROMATIC)}
_LIMIT = 30000.0                          # above this the mixer compresses, never clips
_KNEE = 2767.0                            # 30000 + 2767 = 32767
DEVICE_RATES = (48000, 44100, RATE)       # full-band first; the synth and the samples follow
TEST_KEYS = (24, 28, 31, 53, 21, 41)      # the Test chords (Preview C E G, Practice c e g)


def _key_indexes(text: str) -> list[int]:
    """Distinct piano key indexes in ``text``, in first-seen order."""
    return list(dict.fromkeys(_INDEX[ch] for ch in (text or "") if ch in _INDEX))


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


def resample_pcm(buf: array, old_rate: int, new_rate: int) -> array:
    """The same sound at another sample rate (device opened at 44.1 or 48 kHz)."""
    if not buf or old_rate == new_rate:
        return array("h", buf)
    if _HAVE_AUDIOOP:
        try:
            pcm, _state = audioop.ratecv(buf.tobytes(), 2, 1, old_rate, new_rate, None)
            out = array("h")
            out.frombytes(pcm)
            return out
        except Exception:                     # pragma: no cover - audioop refused
            pass
    step = old_rate / new_rate
    count = max(1, int(len(buf) / step))
    out = array("h")
    last = len(buf) - 1
    for i in range(count):
        position = i * step
        j = int(position)
        frac = position - j
        a = buf[j]
        b = buf[j + 1] if j < last else a
        out.append(int(a + (b - a) * frac))
    return out


def _inharmonicity(index: int) -> float:
    """Piano strings are stiff, so partials sit a little sharp (more in the treble)."""
    return 0.00012 + 0.0016 * (index / 60.0) ** 1.5


def _partial_amplitude(m: int, partials: "tuple[float, ...] | list[float] | None" = None) -> float:
    """Relative strength of partial ``m``: the studio default, or a learnt balance."""
    if partials is not None and 0 < m <= len(partials):
        return partials[m - 1]
    return m ** -1.30 * (1.0 + 0.15 * math.exp(-((m - 2.2) / 1.8) ** 2))


def default_partials() -> tuple[float, ...]:
    """The synth's own partial balance, normalised so the strongest is 1.0."""
    amps = [_partial_amplitude(m) for m in range(1, MAX_PARTIALS + 1)]
    top = max(amps) or 1.0
    return tuple(value / top for value in amps)


def blend_partials(partials: "tuple[float, ...] | list[float] | None",
                   mix: float = 0.8) -> tuple[float, ...] | None:
    """Mix a learnt balance with the studio's own, so the piano never loses its body."""
    if not partials:
        return None
    base = default_partials()
    blended = []
    for index, default in enumerate(base):
        value = float(partials[index]) if index < len(partials) else default
        value = min(1.0, max(0.0, value))
        blended.append(mix * value + (1.0 - mix) * default)
    top = max(blended) or 1.0
    return tuple(value / top for value in blended)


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


_RENDER_STATE = threading.local()         # warmup thread sets its slice pause here


def render_note(index: int, rate: int = RATE, seconds: float = NOTE_SUSTAIN_S,
                partials: "tuple[float, ...] | list[float] | None" = None) -> array:
    """One piano-like note: detuned strings, inharmonic partials, hammer and decay.

    A real piano note is not a stack of equal sines: the three strings of a low
    note are tuned slightly apart (slow beating), the partials start with random
    phases, the top partials die away first, and a felt hammer gives a short
    broadband knock before the tone blooms.  Those details are what separate a
    piano from an organ, so this renderer models all of them.

    ``seconds`` is normally the shared cache length; a slow step asks for a
    longer render so its gate is never silently cut off by the sample length.
    ``partials`` replaces the studio's harmonic balance (see ``piano_sound``).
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
    components: list[tuple[float, float, float, float]] = []
    for m in range(1, MAX_PARTIALS // strings + 1):
        f = freq * m * math.sqrt(1.0 + stiffness * m * m)
        if f > rate / 2 - 100:
            break
        amp = _partial_amplitude(m, partials)
        # Higher partials are damped faster; bass notes ring longer than treble.
        decay = (1.15 + 1.25 * (index / 60.0)) * (1.0 + 0.38 * (m - 1) ** 0.9)
        for d in detunes:
            components.append((f * (1.0 + d), amp / len(detunes), decay, rng.uniform(0, 2 * math.pi)))
    hammer = _hammer(rate, index)
    out = [0.0] * n
    two_pi = 2 * math.pi
    fade_from = max(0, n - int(rate * 0.035))
    fade_span = max(1, n - 1 - fade_from)
    pause = getattr(_RENDER_STATE, "pause", 0.0)
    slice_mask = getattr(_RENDER_STATE, "slice_mask", 2047)
    # Each partial is a rotating decay: z(i) = a * exp(-d*i/rate) * exp(i*(w*i + phase)).
    # Its imaginary part is the sine wave.  Advancing z with one complex multiply
    # replaces a sin and an exp for every partial, and the exact value is reset
    # once per block so rounding can never build up over a long note.
    angles = [two_pi * f / rate for f, _a, _d, _p in components]
    decays = [d / rate for _f, _a, d, _p in components]
    amps = [a for _f, a, _d, _p in components]
    phases = [phase for _f, _a, _d, phase in components]
    turns = [complex(math.cos(w), math.sin(w)) * math.exp(-d)
             for w, d in zip(angles, decays)]
    count = len(components)
    prompt_step = math.exp(-24.0 / rate)
    reset = 0
    zs: list[complex] = []
    prompt = 1.0
    for i in range(n):
        if i >= reset:
            reset = i + 1024
            t = i / rate
            zs = [amps[j] * math.exp(-decays[j] * i) *
                  complex(math.cos(angles[j] * i + phases[j]),
                          math.sin(angles[j] * i + phases[j]))
                  for j in range(count)]
            prompt = 0.66 + 0.34 * math.exp(-t * 24.0)
        if pause > 0 and (i & slice_mask) == slice_mask:
            # Let the window and audio thread take their turn between slices.
            time.sleep(pause)
        v = 0.0
        for j in range(count):
            z = zs[j]
            v += z.imag
            zs[j] = z * turns[j]
        v *= prompt
        prompt = 0.66 + (prompt - 0.66) * prompt_step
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
    """A smooth ceiling: loud chords compress instead of clipping into distortion.

    The curve approaches full scale but never reaches it, so even a very dense
    chord gets a rounded top, not the flat top that buzzes.
    """
    if sample > _LIMIT:
        over = sample - _LIMIT
        sample = _LIMIT + _KNEE * over / (over + _KNEE)
    elif sample < -_LIMIT:
        over = -sample - _LIMIT
        sample = -(_LIMIT + _KNEE * over / (over + _KNEE))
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
        self._warm_wanted = 0                 # a new tone while a warmup runs
        self._warm_pending: list[int] = []    # keys queued for the gentle key warmer
        self._warm_running = False
        self._warm_pause = 0.0002
        self._timbre: tuple[float, ...] | None = None   # learnt partial balance
        self._timbre_gen = 0                  # changes when the tone changes
        self._samples: dict[int, array] = {}  # recorded loud (H) key samples, by key index
        self._soft: dict[int, array] = {}     # recorded soft (L) key samples
        self._sample_name = ""                # the sound set the bank belongs to ("" = unknown)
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
            old_rate = self.rate
            self.rate = rate
            self._generation += 1
            self._voices.clear()
            self._reverb = _Reverb(rate)
            self._reverb_tail = 0
            with self._bank_lock:
                self._bank.clear()
                if self._samples:
                    # Recorded keys keep their pitch when the device runs at 44.1 or 48 kHz.
                    self._samples = {index: resample_pcm(buf, old_rate, rate)
                                     for index, buf in self._samples.items()}
                if self._soft:
                    self._soft = {index: resample_pcm(buf, old_rate, rate)
                                  for index, buf in self._soft.items()}
            self._clicks = {False: render_click(False, rate), True: render_click(True, rate)}
            if self._metro_loop is not None:
                self._metro_loop = render_metronome_loop(self._metro_bpm, self._metro_beats, rate)
            self._metro_pos = 0

    # ---- notes and clicks ----------------------------------------------------------

    def _note(self, index: int, min_seconds: float = 0.0, velocity: float = 1.0) -> array:
        with self._bank_lock:
            sample = None
            if velocity < SOFT_VELOCITY:
                sample = self._soft.get(index)
            if sample is None:
                sample = self._samples.get(index)
            if sample is None:
                sample = self._soft.get(index)
        if sample is not None:
            return sample
        with self._bank_lock:
            buf = self._bank.get(index)
            generation = self._generation
            timbre_gen = self._timbre_gen
            rate = self.rate
            partials = self._timbre
        if buf is not None and len(buf) >= int(min_seconds * rate):
            return buf
        target = max(NOTE_SUSTAIN_S, min_seconds + 0.05)
        buf = render_note(index, rate, target, partials)
        with self._bank_lock:
            # The device or the tone changed while we rendered: throw this one away.
            retry = self._generation != generation or self._timbre_gen != timbre_gen
            if not retry:
                self._bank[index] = buf
        return self._note(index, min_seconds, velocity) if retry else buf

    # ---- recorded key samples ---------------------------------------------------

    def set_sample(self, index: int, buf: array, layer: int = 1) -> None:
        """Use a recorded sample for one key (layer 1 is loud H, 0 is soft L)."""
        if not 0 <= index < len(CHROMATIC) or not buf:
            return
        with self._bank_lock:
            if layer:
                self._samples[index] = buf
            else:
                self._soft[index] = buf

    def clear_samples(self) -> None:
        """Forget every recorded sample; the synth notes play again."""
        with self._bank_lock:
            self._samples.clear()
            self._soft.clear()
            self._sample_name = ""

    def replace_samples(self, loud: dict[int, array], soft: dict[int, array] | None = None,
                        fade_ms: float = 30.0, name: str = "") -> None:
        """Swap the whole recorded bank at once, and fade notes still sounding.

        A switch must never let one key play the old sound and the next key the
        new one.  The fade and the swap happen under the voice lock, so a voice
        that starts after the swap always plays the new bank.  ``name`` records
        which sound the bank belongs to (the Preview check reads it back).
        """
        clean_loud = {int(index): buf for index, buf in (loud or {}).items()
                      if buf and 0 <= int(index) < len(CHROMATIC)}
        clean_soft = {int(index): buf for index, buf in (soft or {}).items()
                      if buf and 0 <= int(index) < len(CHROMATIC)}
        fade = max(1, int(self.rate * fade_ms / 1000.0)) if fade_ms > 0 else 0
        with self._lock:
            if fade:
                for voice in self._voices:
                    voice.release_start = voice.pos
                    voice.release_len = fade
                self._reverb.reset()
                self._reverb_tail = 0
            with self._bank_lock:
                self._samples = clean_loud
                self._soft = clean_soft
                self._sample_name = str(name or "")

    def sample_set_name(self) -> str:
        """The name of the set the current recorded bank came from, or ""."""
        with self._bank_lock:
            return self._sample_name

    def sample_count(self) -> int:
        """How many keys currently have a recorded sample."""
        with self._bank_lock:
            return len(self._samples)

    def _has_sample(self, index: int) -> bool:
        """True when key ``index`` has a recorded loud or soft key."""
        with self._bank_lock:
            return index in self._samples or index in self._soft

    def sample_layer(self, index: int) -> str:
        """``"loud"`` (H) or ``"soft"`` (L) for a recorded key, else ``""``."""
        with self._bank_lock:
            if index in self._samples:
                return "loud"
            return "soft" if index in self._soft else ""

    def sample_bank(self) -> dict[int, array]:
        """Copy of the loud recorded keys, for saving them to disk."""
        with self._bank_lock:
            return {index: array("h", buf) for index, buf in self._samples.items()}

    def sample_banks(self) -> tuple[dict[int, array], dict[int, array]]:
        """Copies of the loud and soft recorded keys, for saving them to disk."""
        with self._bank_lock:
            return ({index: array("h", buf) for index, buf in self._samples.items()},
                    {index: array("h", buf) for index, buf in self._soft.items()})

    def set_partials(self, partials: "tuple[float, ...] | list[float] | None",
                     warm: bool = True) -> None:
        """Use a learnt partial balance (``None`` restores the studio piano).

        Every cached note is dropped, so a new tone takes effect without a
        restart.  Notes already sounding keep their buffer and ring out
        normally.  Setting the tone that is already active changes nothing, so
        the warm bank and any running background work are kept.  With ``warm``
        a changed tone renders the bank again in the background; startup turns
        that off and calls :meth:`warm_async` once itself.
        """
        new_timbre = blend_partials(partials)
        with self._bank_lock:
            if new_timbre == self._timbre:
                return
            self._timbre = new_timbre
            self._timbre_gen += 1
            self._bank.clear()
        if warm:
            self.warm_async()

    def timbre(self) -> tuple[float, ...] | None:
        """The active learnt balance, or ``None`` for the studio tone."""
        return self._timbre

    def _warm_order(self) -> list[int]:
        """Every key, with the six Test chord keys first so Test answers at once."""
        first = [i for i in TEST_KEYS if 0 <= i < len(CHROMATIC)]
        return first + [i for i in range(len(CHROMATIC)) if i not in first]

    def warm(self, indexes: "list[int] | None" = None) -> None:
        """Render notes ahead of time (all 61 by default) so playing them never has to wait."""
        for i in (self._warm_order() if indexes is None else indexes):
            self._note(i)

    def warm_keys(self, text: str) -> None:
        """Render just the keys a sheet uses (the demo starts without a first-note pause)."""
        self.warm(sorted(_key_indexes(text)))

    def _ready_locked(self, index: int) -> bool:
        """True when key ``index`` has a recorded key or a cached note (holds ``_bank_lock``)."""
        return index in self._samples or index in self._soft or index in self._bank

    def missing_keys(self, text: str) -> tuple[int, ...]:
        """Keys in ``text`` that are not ready yet (no sample and no cached note)."""
        indexes = _key_indexes(text)
        with self._bank_lock:
            return tuple(index for index in indexes if not self._ready_locked(index))

    def warm_keys_async(self, text: str, pause: float = 0.0002) -> None:
        """Render the keys in ``text`` on one gentle background worker.

        The worker renders one key at a time and pauses between slices, so the
        window stays responsive.  A key that is already ready is skipped, and
        new requests join the same queue instead of starting another thread.
        """
        indexes = _key_indexes(text)
        if not indexes:
            return
        with self._bank_lock:
            for index in indexes:
                if index not in self._warm_pending:
                    self._warm_pending.append(index)
            self._warm_pending = [index for index in self._warm_pending
                                  if not self._ready_locked(index)]
            if self._warm_running or not self._warm_pending:
                return
            self._warm_running = True
            self._warm_pause = min(0.01, max(0.0, float(pause)))
        self._start_key_warm()

    def _start_key_warm(self) -> None:
        threading.Thread(target=self._run_key_warm, name="synth-keys-warm",
                         daemon=True).start()

    def _run_key_warm(self) -> None:
        _RENDER_STATE.pause = self._warm_pause
        _RENDER_STATE.slice_mask = 4095
        try:
            while True:
                with self._bank_lock:
                    index = None
                    while self._warm_pending:
                        candidate = self._warm_pending.pop(0)
                        if not self._ready_locked(candidate):
                            index = candidate
                            break
                if index is None:
                    return
                self._note(index)
                time.sleep(0)
        finally:
            _RENDER_STATE.pause = 0.0
            _RENDER_STATE.slice_mask = 2047
            with self._bank_lock:
                again = bool(self._warm_pending)
                if not again:
                    self._warm_running = False
            if again:
                self._start_key_warm()

    def warm_async(self) -> None:
        """Render every note on one background thread (never two warmups at once).

        A warmup asked for while another runs (a new tone arrived) runs again
        after it, so the cache always ends up made with the active tone.
        """
        with self._bank_lock:
            self._warm_wanted += 1
            if self._warming:
                return
            self._warming = True

        def run() -> None:
            _RENDER_STATE.pause = 0.001
            try:
                while True:
                    with self._bank_lock:
                        wanted = self._warm_wanted
                    for index in self._warm_order():
                        # Small pauses between render slices keep the window and
                        # a ringing chord smooth while the bank is built.
                        self._note(index)
                        time.sleep(0.001)
                    with self._bank_lock:
                        if wanted == self._warm_wanted:
                            return
            finally:
                _RENDER_STATE.pause = 0.0
                with self._bank_lock:
                    self._warming = False

        threading.Thread(target=run, name="synth-warmup", daemon=True).start()

    def note_on(self, ch: str, hold_seconds: float | None = None, gain: float = 1.0,
                release_seconds: float = RELEASE_S, deadline: float | None = None,
                velocity: float | None = None) -> bool:
        """Start key ``ch``; with ``deadline`` the note and its damper end there.

        ``velocity`` (0..1) picks the soft (L) or loud (H) recorded key; it
        defaults to the gain, so a softer note uses the softer recording.  A
        recorded key still rings for ``SAMPLE_RING_S`` after the step, like a
        Practice press, so Preview sounds like the Practice tab.  The envelope
        is computed after ``_note`` so a cold render cannot push the note past
        its step.  Returns ``False`` only for a non-piano key.
        """
        index = _INDEX.get(ch)
        if index is None:
            return False
        release_max = min(1.0, max(0.005, float(release_seconds)))
        remaining = None if deadline is None else max(0.0, deadline - time.perf_counter())
        strength = min(1.0, max(0.0, float(gain if velocity is None else velocity)))
        buf = self._note(index, (remaining or 0.0) + release_max, strength)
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
            if self._has_sample(index):
                # A piano key does not stop at the end of the step. Preview holds a
                # recorded key about as long as a Practice press, so the sheet sounds
                # like the Practice tab instead of a short, dry plink. A fast step gets
                # a shorter ring: on 16th notes a full ring piles up to the 32-voice
                # limit and sounds muddy instead of like a piano.
                hold = max(hold, min(SAMPLE_RING_S, max(0.30, total * 4.0)))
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
        # Every Preview note plays the same loud (H) recording as a Practice key
        # press, and only the level differs, so both tabs sound like one piano.
        # The softer (L) keys still give Practice its soft notes (see Practice).
        gain = self._step_gain if self._new_step else 0.82
        self._new_step = False
        self.mixer.note_on(ch, self.note_seconds, gain, self.release_seconds,
                           deadline=self._deadline, velocity=1.0)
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


def preferred_rate() -> int:
    """The best rate the default output takes for 16-bit mono: 48 kHz first.

    The recorded keys are 44.1 kHz stereo, so the old 22.05 kHz stream threw away
    every overtone above 11 kHz and sounded muffled.  Asking for the highest rate
    at start-up also lets the key bank be built once at that rate.
    """
    if not _HAVE_QT_AUDIO:
        return RATE
    try:
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            # No device yet (headset off): build the bank full-band anyway.  When
            # the device appears, the sink opens at its rate and no 22 kHz bank
            # has to be upsampled.
            return DEVICE_RATES[0]
        fmt = QAudioFormat()
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        for rate in DEVICE_RATES:
            fmt.setSampleRate(rate)
            if device.isFormatSupported(fmt):
                return rate
    except Exception:                         # pragma: no cover - depends on the audio stack
        pass
    return DEVICE_RATES[0]


class AudioOutput(QObject):  # type: ignore[misc]
    """Owns the mixer and, once started, the Qt audio sink that plays it."""

    def __init__(self) -> None:
        super().__init__()
        # Set the rate before the key bank loads, so the samples are converted
        # once at full bandwidth instead of 22.05 kHz and then upsampled.
        self.mixer = Mixer(preferred_rate())
        self.error = ""
        self._sink = None
        self._device = None
        # Called after the sink changes the mixer rate, so the recorded keys can
        # be loaded again from the cache at the new rate, never upsampled.
        self.on_rate_change = None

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
            for rate in DEVICE_RATES:
                fmt.setSampleRate(rate)
                if dev.isFormatSupported(fmt):
                    break
            else:
                self.error = "The audio device does not support 16-bit mono sound."
                return False
            old_rate = self.mixer.rate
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
            if self.mixer.rate != old_rate and callable(self.on_rate_change):
                try:
                    self.on_rate_change()
                except Exception:                     # a reload must never stop the sound
                    pass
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
