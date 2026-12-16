"""Tests for the piano tone match and the ``Piano_Sound`` folder.

The pure analysis runs on generated tones; one test reads a real WAV through
``QAudioDecoder`` (offscreen).  The window test uses a fake reader, so the suite
never needs a sound file from the user and never touches their folder.
"""

from __future__ import annotations

import math
import os
import random
import struct
import tempfile
import time
import unittest
import wave
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest

import audio
import paths
import piano_sound as PS
import test_design as base


def _tone(rate: int = PS.RATE, seconds: float = 2.0, f0: float = 220.0,
          gains: tuple[float, ...] = (1.0, 0.5, 0.25, 0.1, 0.05),
          noise: float = 0.0) -> array:
    """A steady harmonic tone, with optional broadband noise."""
    samples = array("f")
    phases = (0.3, 1.1, 2.0, 0.7, 2.6, 1.9)
    for index in range(int(rate * seconds)):
        t = index / rate
        value = 0.0
        for m, gain in enumerate(gains, start=1):
            value += gain * math.sin(2 * math.pi * f0 * m * t + phases[(m - 1) % len(phases)])
        if noise:
            value += noise * random.uniform(-1.0, 1.0)
        samples.append(value)
    return samples


def _write_note_wav(path: Path, midi: int, rate: int = 22050, seconds: float = 1.0) -> None:
    """A short sine named by its MIDI note, for the key-sample tests."""
    freq = PS.midi_hz(midi)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = array("h", (int(9000 * math.sin(2 * math.pi * freq * i / rate))
                             for i in range(int(rate * seconds))))
        handle.writeframes(frames.tobytes())


def _write_smpl_wav(path: Path, tone_midi: int, root_midi: int) -> None:
    """A short sine WAV with a ``smpl`` chunk whose MIDI unity note is ``root_midi``."""
    _write_note_wav(path, tone_midi, rate=22050, seconds=0.1)
    raw = path.read_bytes()
    out = bytearray(raw[:12])
    pos = 12
    while pos + 8 <= len(raw):
        cid = raw[pos:pos + 4]
        size = struct.unpack_from("<I", raw, pos + 4)[0]
        chunk = raw[pos:pos + 8 + size + (size & 1)]
        if cid == b"data":
            smpl = struct.pack("<9I", 0, 0, 22675, root_midi, 0, 0, 0, 0, 0)
            out += b"smpl" + struct.pack("<I", len(smpl)) + smpl
        out += chunk
        pos += 8 + size + (size & 1)
    out[4:8] = struct.pack("<I", len(out) - 8)
    path.write_bytes(bytes(out))


def _write_tone(path: Path, rate: int = 44100, seconds: float = 2.0,
                f0: float = 220.0) -> None:
    """A stereo 16-bit WAV with a piano-like harmonic mix."""
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for index in range(int(rate * seconds)):
            t = index / rate
            value = (math.sin(2 * math.pi * f0 * t)
                     + 0.5 * math.sin(2 * math.pi * 2 * f0 * t)
                     + 0.25 * math.sin(2 * math.pi * 3 * f0 * t))
            sample = int(12000 * value)
            frames += struct.pack("<hh", sample, sample)
        handle.writeframes(bytes(frames))


def _sf2_chunk(cid: bytes, data: bytes) -> bytes:
    """One RIFF sub-chunk, padded to an even length."""
    pad = b"\0" if len(data) % 2 else b""
    return cid + struct.pack("<I", len(data)) + data + pad


def _sf2_list(kind: bytes, data: bytes) -> bytes:
    """One LIST chunk (a named group of sub-chunks)."""
    body = kind + data
    pad = b"\0" if len(body) % 2 else b""
    return b"LIST" + struct.pack("<I", len(body)) + body + pad


def _write_sf2(path: Path, rate: int = 22050, seconds: float = 0.4) -> None:
    """A tiny two-layer SoundFont: grand piano preset, 4 roots, loud and soft."""
    roots = (48, 60, 72, 84)
    spans = ((36, 53), (54, 65), (66, 77), (78, 96))
    frames = int(rate * seconds)
    pcm = bytearray()
    headers = []
    offset = 0
    for layer, gain in ((1, 9000), (0, 5000)):
        for root in roots:
            data = array("h", (int(gain * math.sin(2 * math.pi * PS.midi_hz(root) * i / rate))
                               for i in range(frames)))
            start = offset
            pcm.extend(data.tobytes())
            offset += frames
            name = f"p{root}{'H' if layer else 'L'}".encode("ascii")
            headers.append(struct.pack("<20sIIIIIBbHH", name, start, offset, start + 8,
                                       offset - 8, rate, root, 0, 0, 1))
    headers.append(struct.pack("<20sIIIIIBbHH", b"EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0))
    shdr = b"".join(headers)

    def key_range(lo: int, hi: int) -> bytes:
        return struct.pack("<HH", 43, lo | (hi << 8))

    def vel_range(lo: int, hi: int) -> bytes:
        return struct.pack("<HH", 44, lo | (hi << 8))

    pgen = (vel_range(100, 127) + struct.pack("<HH", 41, 0)
            + vel_range(0, 99) + struct.pack("<HH", 41, 1))
    pbag = (struct.pack("<HH", 0, 0) + struct.pack("<HH", 2, 0)
            + struct.pack("<HH", 4, 0))
    phdr = (struct.pack("<20sHHHIII", b"Test Piano", 0, 0, 0, 0, 0, 0)
            + struct.pack("<20sHHHIII", b"EOP", 0, 0, 2, 0, 0, 0))

    igen_parts: list[bytes] = []
    ibag_parts: list[bytes] = []
    gen_index = bag_index = 0
    inst_bags = []
    for inst in range(2):
        inst_bags.append(bag_index)
        for j, (lo, hi) in enumerate(spans):
            ibag_parts.append(struct.pack("<HH", gen_index, 0))
            igen_parts.append(key_range(lo, hi))
            igen_parts.append(struct.pack("<HH", 53, inst * 4 + j))
            gen_index += 2
            bag_index += 1
        ibag_parts.append(struct.pack("<HH", gen_index, 0))      # terminal bag
        bag_index += 1
    inst = (struct.pack("<20sH", b"piano loud", inst_bags[0])
            + struct.pack("<20sH", b"piano soft", inst_bags[1])
            + struct.pack("<20sH", b"EOI", bag_index))

    pdta = (_sf2_chunk(b"phdr", phdr) + _sf2_chunk(b"pbag", pbag)
            + _sf2_chunk(b"pgen", pgen) + _sf2_chunk(b"inst", inst)
            + _sf2_chunk(b"ibag", b"".join(ibag_parts))
            + _sf2_chunk(b"igen", b"".join(igen_parts)) + _sf2_chunk(b"shdr", shdr))
    info = _sf2_list(b"INFO", _sf2_chunk(b"ifil", struct.pack("<HH", 2, 1))
                     + _sf2_chunk(b"INAM", b"Test Piano\0"))
    sdta = _sf2_list(b"sdta", _sf2_chunk(b"smpl", bytes(pcm)))
    body = info + sdta + _sf2_list(b"pdta", pdta)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"sfbk" + body)


def _write_sfz(path: Path, rate: int = 22050, seconds: float = 0.4) -> None:
    """A tiny two-layer SFZ piano: 4 roots, loud and soft samples in samples/."""
    roots = (48, 60, 72, 84)
    spans = ((36, 53), (54, 65), (66, 77), (78, 96))
    folder = path.parent / "samples"
    folder.mkdir(parents=True, exist_ok=True)
    for layer in ("H", "L"):
        for root in roots:
            _write_note_wav(folder / f"p{root}{layer}.wav", root, rate=rate, seconds=seconds)
    lines = ["// test piano", "<global>", "ampeg_attack=0.001", ""]
    for layer, vel in (("H", "lovel=100 hivel=127"), ("L", "lovel=0 hivel=99")):
        lines += ["<group>", vel]
        for root, (lo, hi) in zip(roots, spans):
            lines.append(f"<region> sample=samples/p{root}{layer}.wav "
                         f"lokey={lo} hikey={hi} pitch_keycenter={root}")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class AnalysisTests(unittest.TestCase):
    """The pure part: a recording's partial balance comes back as amplitudes."""

    def test_a_clean_tone_keeps_its_balance(self) -> None:
        result = PS.analyse(_tone())
        self.assertIsNotNone(result)
        partials, confidence, notes = result
        self.assertEqual(len(partials), PS.PARTIALS)
        self.assertGreater(partials[0], 0.95)
        self.assertAlmostEqual(partials[1], 0.55, delta=0.15)
        self.assertAlmostEqual(partials[2], 0.27, delta=0.15)
        self.assertLess(partials[6], 0.05)
        self.assertGreater(confidence, 0.7)
        self.assertGreaterEqual(notes, 1)

    def test_a_missing_fundamental_is_put_back_an_octave_up(self) -> None:
        result = PS.analyse(_tone(gains=(0.03, 1.0, 0.02, 0.5, 0.01)))
        self.assertIsNotNone(result)
        partials, _confidence, _notes = result
        self.assertGreater(partials[0], 0.9)
        self.assertAlmostEqual(partials[1], 0.5, delta=0.2)

    def test_plain_noise_is_not_a_piano(self) -> None:
        rng = random.Random(7)
        samples = array("f", (rng.uniform(-1.0, 1.0) for _ in range(PS.RATE * 2)))
        self.assertIsNone(PS.analyse(samples))

    def test_silence_is_not_a_piano(self) -> None:
        self.assertIsNone(PS.analyse(array("f", [0.0] * (PS.RATE * 2))))

    def test_a_short_file_is_not_a_piano(self) -> None:
        self.assertIsNone(PS.analyse(array("f", [0.1] * 500)))


class FolderAndCacheTests(unittest.TestCase):
    """The drop folder, the READ ME and the saved profile."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)

    def test_the_folder_writes_a_read_me_once(self) -> None:
        folder = PS.ensure_folder()
        readme = folder / PS.README_NAME
        self.assertTrue(readme.is_file())
        text = readme.read_text(encoding="utf-8")
        self.assertIn("Reload", text)
        self.assertIn("MP3", text)
        readme.write_text("my own notes", encoding="utf-8")
        PS.ensure_folder()
        self.assertEqual(readme.read_text(encoding="utf-8"), "my own notes")

    def test_the_newest_supported_file_wins(self) -> None:
        folder = PS.ensure_folder()
        old = folder / "old.wav"
        new = folder / "new.mp3"
        other = folder / "notes.txt"
        old.write_bytes(b"a")
        other.write_text("ignore me", encoding="utf-8")
        new.write_bytes(b"b")
        self.assertEqual(PS.newest(), new)
        self.assertEqual(len(PS.find_files()), 2)

    def test_a_profile_round_trips_and_knows_its_file(self) -> None:
        folder = PS.ensure_folder()
        path = folder / "piano.mp3"
        path.write_bytes(b"piano")
        stat = path.stat()
        profile = PS.Profile(partials=tuple([1.0] + [0.5] * 19), source=path.name,
                             size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                             confidence=0.9, seconds=4.0)
        PS.save_cache(profile)
        loaded = PS.load_cache()
        self.assertEqual(loaded, profile)
        self.assertTrue(loaded.matches(path))
        current_path, current_profile = PS.current()
        self.assertEqual(current_path, path)
        self.assertEqual(current_profile, profile)
        path.write_bytes(b"a different, longer file")
        self.assertIsNone(PS.current()[1])         # the cache is stale now

    def test_a_damaged_cache_is_ignored(self) -> None:
        PS.ensure_folder()
        PS.cache_file().write_text("{not json", encoding="utf-8")
        self.assertIsNone(PS.load_cache())

    def test_apply_cached_uses_the_saved_tone_without_a_render(self) -> None:
        folder = PS.ensure_folder()
        path = folder / "piano.mp3"
        path.write_bytes(b"piano")
        stat = path.stat()
        profile = PS.Profile(tuple([1.0] + [0.0] * 19), path.name, stat.st_size,
                             stat.st_mtime_ns, 0.8)
        PS.save_cache(profile)
        mixer = mock.Mock()
        self.assertEqual(PS.apply_cached(mixer), profile)
        mixer.set_partials.assert_called_once()
        args, kwargs = mixer.set_partials.call_args
        self.assertEqual(args[0], profile.partials)
        self.assertFalse(kwargs["warm"])

    def test_apply_with_no_profile_restores_the_studio_tone(self) -> None:
        mixer = mock.Mock()
        PS.apply(mixer, None)
        mixer.set_partials.assert_called_once_with(None)

    def test_start_makes_the_folder_warms_once_and_applies_nothing_new(self) -> None:
        mixer = mock.Mock()
        self.assertIsNone(PS.start(mixer))
        self.assertTrue((self.tmp / PS.FOLDER_NAME).is_dir())
        mixer.warm_async.assert_called_once()
        mixer.set_partials.assert_not_called()


_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def _note_name(midi: int) -> str:
    return f"{_NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def _amp(buf, freq: float, rate: int = PS.RATE, start: int = 2000, n: int = 2048) -> float:
    """Hann-windowed Goertzel amplitude of ``freq`` in a buffer."""
    coeff = 2.0 * math.cos(2.0 * math.pi * freq / rate)
    s1 = s2 = 0.0
    for i in range(start, min(len(buf), start + n)):
        taper = 0.5 - 0.5 * math.cos(2.0 * math.pi * (i - start) / (n - 1))
        s0 = float(buf[i]) * taper + coeff * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return math.sqrt(max(0.0, power)) / n


class _BankMixer:
    """The small part of ``audio.Mixer`` the key cache needs."""

    def __init__(self, rate: int = PS.RATE) -> None:
        self.rate = rate
        self._samples: dict[int, array] = {}

    def set_sample(self, index: int, buf: array) -> None:
        self._samples[index] = buf

    def clear_samples(self) -> None:
        self._samples.clear()

    def sample_count(self) -> int:
        return len(self._samples)

    def sample_bank(self) -> dict[int, array]:
        return {index: array("h", buf) for index, buf in self._samples.items()}


class _FakeSignal:
    def __init__(self) -> None:
        self.slots: list = []

    def connect(self, slot) -> None:
        self.slots.append(slot)

    def emit(self, *args) -> None:
        for slot in list(self.slots):
            slot(*args)


class _FakeLoader:
    """A loader that finishes at once, so the window test needs no decoder."""

    def __init__(self, mixer, parent=None) -> None:
        self.progress = _FakeSignal()
        self.ready = _FakeSignal()
        self.failed = _FakeSignal()
        self.running = True
        self.done = 0
        self.total = PS.KEY_COUNT
        self.errors: list = []

    def start(self, sample_set) -> bool:
        self.running = False
        self.done = PS.KEY_COUNT
        self.ready.emit(PS.KEY_COUNT)
        return True

    def cancel(self) -> None:
        self.running = False


class SampleSetTests(unittest.TestCase):
    """Names, the nearest recorded key, and the loud/soft layer choice."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.base = self.tmp / "Piano_Sound"
        (self.base / "samples").mkdir(parents=True)

    def test_note_names_parse(self) -> None:
        self.assertEqual(PS.note_midi("A4vH"), 69)
        self.assertEqual(PS.note_midi("C#4vL"), 61)
        self.assertEqual(PS.note_midi("Db2"), 37)
        self.assertEqual(PS.note_midi("C8vH"), 108)
        self.assertIsNone(PS.note_midi("piano"))
        self.assertIsNone(PS.note_midi("A"))

    def test_every_key_gets_its_nearest_recorded_key(self) -> None:
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(self.base / "samples" / f"{_note_name(midi)}vH.wav", midi)
        sample_set = PS.find_sample_set(self.base)
        self.assertIsNotNone(sample_set)
        self.assertEqual(len(sample_set.files), 5)
        self.assertEqual(sample_set.sources[0], 45)        # C2 -> A2
        self.assertEqual(sample_set.sources[33], 69)       # A4 exact
        self.assertEqual(sample_set.sources[34], 69)       # A#4 -> A4
        self.assertEqual(sample_set.sources[60], 93)       # C7 -> A6

    def test_the_loud_layer_wins_when_both_exist(self) -> None:
        _write_note_wav(self.base / "A4vH.wav", 69)
        _write_note_wav(self.base / "A4vL.wav", 69)
        for midi in (45, 57, 81, 93):
            _write_note_wav(self.base / f"{_note_name(midi)}vH.wav", midi)
        sample_set = PS.find_sample_set(self.base)
        self.assertEqual(sample_set.layers[69], 1)
        self.assertEqual(sample_set.files[69].name, "A4vH.wav")
        # The soft file is kept for quiet notes, not thrown away.
        self.assertEqual(sample_set.soft_files[69].name, "A4vL.wav")
        self.assertEqual(sample_set.note_count, 5)

    def test_each_layer_finds_its_own_nearest_note(self) -> None:
        for midi in (45, 57, 81, 93):
            _write_note_wav(self.base / "samples" / f"{_note_name(midi)}vH.wav", midi)
        _write_note_wav(self.base / "samples" / "A4vL.wav", 69)   # soft only
        sample_set = PS.find_sample_set(self.base)
        self.assertEqual(sample_set.sources[33], 81)        # A4: nearest H is A5
        self.assertEqual(sample_set.soft_sources[33], 69)   # the soft A4 is exact
        self.assertEqual(sample_set.soft_sources[0], 69)    # C2 uses the soft A4 too

    def test_legacy_becomes_the_saved_sound_once(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder() / "Legacy Grand Piano"
        folder.mkdir(parents=True, exist_ok=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        settings = QSettings(str(self.tmp / "s.ini"), QSettings.Format.IniFormat)
        settings.setValue("sound/set", PS.STUDIO)
        self.assertEqual(PS.ensure_main_set(settings), "Legacy Grand Piano")
        self.assertEqual(settings.value("sound/set"), "Legacy Grand Piano")
        self.assertTrue(settings.value(PS.MAIN_SET_FLAG, False, type=bool))
        # The user can pick Retro again; the one-time switch does not undo it.
        settings.setValue("sound/set", PS.STUDIO)
        self.assertIsNone(PS.ensure_main_set(settings))
        self.assertEqual(settings.value("sound/set"), PS.STUDIO)

    def test_legacy_grand_piano_is_the_main_set(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        for name, notes in (("Legacy Grand Piano", (45, 57, 69, 81, 93)),
                            ("Grand", (45, 57, 60, 69, 81, 93))):
            folder = base / name
            folder.mkdir(parents=True)
            for midi in notes:
                _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        sets = PS.find_sample_sets(base)
        self.assertEqual(PS.find_sample_set(base).name, "Legacy Grand Piano")
        self.assertEqual(PS.pick_sample_set(sets, None).name, "Legacy Grand Piano")
        self.assertEqual(PS.pick_sample_set(sets, "").name, "Legacy Grand Piano")
        self.assertEqual(PS.pick_sample_set(sets, "grand").name, "Grand")

    def test_the_soft_recording_is_quieter(self) -> None:
        rate = PS.RATE
        samples = array("h", (int(9000 * math.sin(2 * math.pi * 440 * i / rate))
                             for i in range(rate)))
        loud = PS._pitch_shift_midi(samples, 69.0, 24)
        soft = PS._pitch_shift_midi(samples, 69.0, 24, peak=PS.SAMPLE_PEAK_SOFT)
        self.assertGreaterEqual(max(loud), PS.SAMPLE_PEAK - 10)
        self.assertGreaterEqual(max(soft), PS.SAMPLE_PEAK_SOFT - 10)
        self.assertLess(max(soft), max(loud))

    def test_three_files_are_a_recording_not_a_set(self) -> None:
        for midi in (45, 57, 69):
            _write_note_wav(self.base / f"{_note_name(midi)}.wav", midi)
        self.assertIsNone(PS.find_sample_set(self.base))

    def test_each_folder_is_its_own_soundfont(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        for name in ("Grand", "Soft"):
            folder = base / name
            folder.mkdir(parents=True)
            for midi in (45, 57, 69, 81, 93):
                _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        _write_note_wav(base / "Grand" / "C4vH.wav", 60)
        sets = PS.find_sample_sets(base)
        self.assertEqual([s.name for s in sets], ["Grand", "Soft"])
        self.assertEqual(len(sets[0].files), 6)
        self.assertEqual(PS.pick_sample_set(sets, "soft").name, "Soft")
        self.assertIsNone(PS.pick_sample_set(sets, PS.STUDIO))
        self.assertEqual(PS.pick_sample_set(sets, None).name, "Grand")
        self.assertEqual(PS.pick_sample_set(sets, "missing").name, "Grand")

    def test_a_shifted_key_has_the_right_pitch(self) -> None:
        rate = PS.RATE
        samples = array("h", (int(9000 * math.sin(2 * math.pi * 440 * i / rate))
                             for i in range(rate)))
        shifted = PS._pitch_shift_midi(samples, 69.0, 24)   # A4 -> C4
        self.assertIsNotNone(shifted)
        self.assertGreaterEqual(max(shifted), PS.SAMPLE_PEAK - 10)
        self.assertGreater(_amp(shifted, audio.note_hz(24)), 5 * _amp(shifted, 440))


class BundledSoundTests(unittest.TestCase):
    """The sound fonts inside the packaged app install into the user's folder."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.bundle = self.tmp / "bundle"
        self.sound = self.bundle / PS.FOLDER_NAME / "Legacy Grand Piano"
        self.sound.mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            (self.sound / f"{_note_name(midi)}vH.flac").write_bytes(b"loud key")
            (self.sound / f"{_note_name(midi)}vL.flac").write_bytes(b"soft key")
        cache = self.sound / ".key-cache"
        cache.mkdir()
        (cache / "old.bin").write_bytes(b"cache")
        self.data = self.tmp / "data"
        paths.set_data_dir(self.data)
        self.addCleanup(paths.reset)
        patcher = mock.patch.object(paths, "bundle_dir", return_value=self.bundle)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_bundled_font_installs_and_becomes_the_main_sound(self) -> None:
        folder = PS.ensure_folder()
        legacy = folder / "Legacy Grand Piano"
        self.assertTrue((legacy / "A4vH.flac").is_file())
        self.assertFalse((legacy / ".key-cache").exists())
        sets = PS.find_sample_sets()
        self.assertEqual([s.name for s in sets], ["Legacy Grand Piano"])
        self.assertEqual(PS.find_sample_set().name, "Legacy Grand Piano")
        readme = (folder / PS.README_NAME).read_text(encoding="utf-8")
        self.assertIn("Legacy Grand Piano", readme)
        self.assertIn("Reload", readme)
        self.assertIn("SFZ", readme)
        settings = QSettings(str(self.tmp / "s.ini"), QSettings.Format.IniFormat)
        self.assertEqual(PS.ensure_main_set(settings), "Legacy Grand Piano")
        self.assertEqual(settings.value("sound/set"), "Legacy Grand Piano")

    def test_install_never_overwrites_or_removes_user_sounds(self) -> None:
        folder = PS.ensure_folder()
        own = folder / "My Sound"
        own.mkdir()
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(own / f"{_note_name(midi)}vH.wav", midi)
        legacy = folder / "Legacy Grand Piano"
        changed = legacy / "A4vH.flac"
        changed.write_bytes(b"my own edit")
        missing = legacy / "A2vH.flac"
        original = missing.read_bytes()
        missing.unlink()
        self.assertEqual(PS.install_bundled(folder), 1)   # only the missing key returns
        self.assertEqual(changed.read_bytes(), b"my own edit")
        self.assertEqual(missing.read_bytes(), original)
        self.assertEqual(PS.install_bundled(folder), 0)
        names = {s.name for s in PS.find_sample_sets()}
        self.assertEqual(names, {"Legacy Grand Piano", "My Sound"})

    def test_no_bundled_folder_copies_nothing(self) -> None:
        with mock.patch.object(paths, "bundle_dir", return_value=None):
            self.assertEqual(PS.install_bundled(self.tmp / "empty"), 0)
            self.assertIsNone(PS.bundled_folder())


class BuildDataTests(unittest.TestCase):
    """The PyInstaller specs bundle the sound fonts and fail loudly if they are missing."""

    def test_sound_datas_rejects_a_missing_or_empty_folder(self) -> None:
        from tools import build_data as BD
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        with self.assertRaises(FileNotFoundError):
            BD.sound_datas(tmp)
        (tmp / "Piano_Sound").mkdir()
        with self.assertRaises(RuntimeError):
            BD.sound_datas(tmp)
        (tmp / "Piano_Sound" / "A4vH.flac").write_bytes(b"key")
        self.assertEqual(len(BD.sound_datas(tmp)), 1)


class SoundFontTests(unittest.TestCase):
    """A .sf2 file in the folder is listed as its own sound and uses its piano."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.base = self.tmp / "Piano_Sound"
        self.base.mkdir()

    def test_a_soundfont_is_listed_as_its_own_sound(self) -> None:
        _write_sf2(self.base / "YDP Grand Piano.sf2")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["YDP Grand Piano"])
        found = sets[0]
        self.assertIsNotNone(found.sf2)
        self.assertEqual(found.note_count, PS.KEY_COUNT)
        self.assertEqual(len(found.sf2_names), PS.KEY_COUNT)
        self.assertEqual(len(found.sf2_soft_names), PS.KEY_COUNT)
        self.assertEqual(found.sample_label(24), "p60H")
        self.assertEqual(found.sample_label(24, soft=True), "p60L")
        self.assertEqual(PS.pick_sample_set(sets, "ydp grand piano").name, "YDP Grand Piano")

    def test_the_loud_and_soft_layers_come_from_their_velocity_zones(self) -> None:
        _write_sf2(self.base / "Tiny.sf2")
        found = PS.find_sample_sets(self.base)[0]
        info = PS.sf2_info(found.sf2)
        plan = info.plan(found.sf2_preset)
        loud, loud_root = plan[(1, 25)]        # C#4 sits on the edge of the C3..F3 zone
        soft, _soft_root = plan[(0, 25)]
        self.assertEqual(loud.sample_name, "p60H")
        self.assertEqual(soft.sample_name, "p60L")
        self.assertEqual(loud_root, 60.0)      # the sample's own pitch, shifted to C#4 later

    def test_a_bad_soundfont_is_not_listed_and_gives_a_reason(self) -> None:
        (self.base / "broken.sf2").write_bytes(b"not a soundfont")
        self.assertEqual(PS.find_sample_sets(self.base), [])
        problem = PS.invalid_sf2(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "broken.sf2")
        self.assertTrue(problem[1])

    def test_a_soundfont_with_the_same_name_as_a_folder_gets_its_own_name(self) -> None:
        folder = self.base / "Grand"
        folder.mkdir()
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        _write_sf2(self.base / "Grand.sf2")
        names = sorted(s.name for s in PS.find_sample_sets(self.base))
        self.assertEqual(names, ["Grand", "Grand (SF2)"])

    def test_a_changed_soundfont_drops_the_bank(self) -> None:
        _write_sf2(self.base / "Tiny.sf2")
        sample_set = PS.find_sample_sets(self.base)[0]
        mixer = _BankMixer(48000)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, array("h", [7] * 20))
        self.assertTrue(PS.save_sample_cache(mixer, sample_set))
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), PS.KEY_COUNT)
        path = sample_set.sf2
        stamp = path.stat().st_mtime_ns + 5_000_000_000
        os.utime(path, ns=(stamp, stamp))
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), 0)


class SfzTests(unittest.TestCase):
    """An .sfz file in the folder is listed as its own sound and uses its regions."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.base = self.tmp / "Piano_Sound"
        self.base.mkdir()

    def test_an_sfz_is_listed_as_its_own_sound(self) -> None:
        _write_sfz(self.base / "Test Piano.sfz")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["Test Piano"])
        found = sets[0]
        self.assertIsNotNone(found.sfz)
        self.assertTrue(found.soundfont)
        self.assertEqual(found.soundfont_kind, "SFZ file")
        self.assertEqual(found.note_count, PS.KEY_COUNT)
        self.assertEqual(found.sample_label(24), "p60H.wav")
        self.assertEqual(found.sample_label(24, soft=True), "p60L.wav")
        self.assertEqual(PS.pick_sample_set(sets, "test piano").name, "Test Piano")

    def test_the_loud_and_soft_layers_come_from_their_velocity_zones(self) -> None:
        _write_sfz(self.base / "Tiny.sfz")
        found = PS.find_sample_sets(self.base)[0]
        plan = PS.sfz_info(found.sfz).plan()
        loud = plan[(1, 25)]                   # C#4 sits on the edge of the C3..F3 zone
        soft = plan[(0, 25)]
        self.assertEqual(loud.sample_name, "p60H.wav")
        self.assertEqual(soft.sample_name, "p60L.wav")
        self.assertEqual(loud.root, 60.0)
        self.assertEqual((loud.key_low, loud.key_high), (54, 65))

    def test_sfz_includes_note_names_and_tuning_are_read(self) -> None:
        pack = self.base / "Pack"
        (pack / "Programs" / "mappings").mkdir(parents=True)
        samples = pack / "Samples"
        samples.mkdir()
        _write_note_wav(samples / "C4.wav", 60)
        included = pack / "Programs" / "mappings" / "map.sfz"
        included.write_text(
            "<region> sample=../Samples/C4.wav key=C4 tune=50 transpose=12\n",
            encoding="utf-8")
        main = pack / "Programs" / "My.sfz"
        main.write_text('#include "mappings/map.sfz"\n<region> sample=*sine key=60\n',
                        encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        self.assertEqual(found.name, "My")
        info = PS.sfz_info(found.sfz)
        self.assertEqual(len(info.regions), 1)          # the *sine generator is skipped
        region = info.regions[0]
        self.assertEqual(region.sample_name, "C4.wav")
        self.assertTrue(region.sample.is_file())
        self.assertEqual(region.root, 47.5)             # C4 - 12 semitones - 50 cents
        self.assertEqual(region.key_low, 60)
        self.assertEqual(region.key_high, 60)
        plan = info.plan()
        self.assertEqual(plan[(1, 0)].root, 47.5)       # far keys use the nearest region
        self.assertEqual(plan[(1, 24)].sample_name, "C4.wav")

    def test_key_sets_the_pitch_centre(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "A4.wav", 69)
        (pack / "Pack.sfz").write_text("<region> sample=samples/A4.wav key=69\n",
                                        encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        region = PS.sfz_info(found.sfz).plan()[(1, 69 - PS.KEY_LOWEST_MIDI)]
        self.assertEqual(region.root, 69.0)
        self.assertEqual(region.sample_name, "A4.wav")

    def test_changing_an_included_sfz_reparses_and_drops_the_bank(self) -> None:
        pack = self.base / "Pack"
        (pack / "Programs" / "mappings").mkdir(parents=True)
        samples = pack / "Samples"
        samples.mkdir()
        _write_note_wav(samples / "C4.wav", 60)
        included = pack / "Programs" / "mappings" / "map.sfz"
        included.write_text("<region> sample=../Samples/C4.wav key=C4\n", encoding="utf-8")
        (pack / "Programs" / "My.sfz").write_text('#include "mappings/map.sfz"\n',
                                                   encoding="utf-8")
        sample_set = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(sample_set.sfz).plan()[(1, 24)].root, 60.0)
        mixer = _BankMixer(48000)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, array("h", [7] * 20))
        self.assertTrue(PS.save_sample_cache(mixer, sample_set))
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), PS.KEY_COUNT)
        included.write_text("<region> sample=../Samples/C4.wav key=C4 transpose=12\n",
                            encoding="utf-8")
        info = PS.sfz_info(sample_set.sfz)
        self.assertEqual(info.plan()[(1, 24)].root, 48.0)
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), 0)

    def test_non_attack_trigger_regions_are_skipped(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "rel.wav", 60)
        _write_note_wav(samples / "sustain.wav", 60)
        (pack / "Pack.sfz").write_text(
            "<region> sample=samples/rel.wav lokey=60 hikey=60 trigger=release "
            "pitch_keycenter=60\n"
            "<region> sample=samples/sustain.wav lokey=60 hikey=62 pitch_keycenter=60\n",
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        plan = PS.sfz_info(found.sfz).plan()
        self.assertEqual(plan[(1, 24)].sample_name, "sustain.wav")

    def test_sfz_control_default_path_sets_the_sample_folder(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "Samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Pack.sfz").write_text("<control> default_path=Samples/\n"
                                        "<region> sample=C4.wav key=60\n",
                                        encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        region = PS.sfz_info(found.sfz).plan()[(1, 24)]
        self.assertEqual(region.sample_name, "C4.wav")
        self.assertTrue(region.sample.is_file())
        self.assertEqual(region.root, 60.0)

    def test_sfz_reads_paths_from_a_non_utf8_file(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        name = "Café.wav"
        _write_note_wav(samples / name, 60)
        (pack / "Pack.sfz").write_bytes(
            ("<region> sample=samples/" + name + " key=60\n").encode("cp1252"))
        found = PS.find_sample_sets(self.base)[0]
        region = PS.sfz_info(found.sfz).plan()[(1, 24)]
        self.assertEqual(region.sample_name, name)
        self.assertTrue(region.sample.is_file())

    def test_quoted_sample_path_keeps_a_double_slash(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Pack.sfz").write_text(
            '<region> sample="samples//C4.wav" key=60 // real comment\n',
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(found.sfz).plan()[(1, 24)].sample_name, "C4.wav")

    def test_include_angle_brackets_and_wildcards_are_read(self) -> None:
        pack = self.base / "Pack"
        (pack / "maps").mkdir(parents=True)
        (pack / "extra").mkdir()
        samples = pack / "Samples"
        samples.mkdir()
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "maps" / "one.sfz").write_text(
            "<region> sample=Samples/C4.wav key=60\n", encoding="utf-8")
        (pack / "extra" / "angle.sfz").write_text(
            "<region> sample=Samples/C4.wav key=62\n", encoding="utf-8")
        (pack / "Pack.sfz").write_text(
            '#include "maps/*.sfz"\n#include <extra/angle.sfz>\n', encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        info = PS.sfz_info(found.sfz)
        self.assertEqual(len(info.regions), 2)
        plan = info.plan()
        self.assertEqual(plan[(1, 24)].root, 60.0)
        self.assertEqual(plan[(1, 26)].root, 62.0)

    def test_a_new_file_in_a_wildcard_include_reparses_and_drops_the_bank(self) -> None:
        pack = self.base / "Pack"
        (pack / "maps").mkdir(parents=True)
        samples = pack / "Samples"
        samples.mkdir()
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "maps" / "a.sfz").write_text(
            "<region> sample=Samples/C4.wav key=60\n", encoding="utf-8")
        (pack / "Pack.sfz").write_text('#include "maps/*.sfz"\n', encoding="utf-8")
        sample_set = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(sample_set.sfz).plan()[(1, 26)].root, 60.0)
        mixer = _BankMixer(48000)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, array("h", [7] * 20))
        self.assertTrue(PS.save_sample_cache(mixer, sample_set))
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), PS.KEY_COUNT)
        (pack / "maps" / "b.sfz").write_text(
            "<region> sample=Samples/C4.wav key=62\n", encoding="utf-8")
        info = PS.sfz_info(sample_set.sfz)
        self.assertEqual(info.plan()[(1, 26)].root, 62.0)
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), 0)

    def test_unquoted_apostrophe_path_keeps_its_comment_out_of_the_region(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "Bob's.wav", 60)
        (pack / "Pack.sfz").write_text(
            "<region> sample=samples/Bob's.wav key=60 // key=72 sample=gone.wav\n",
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        region = PS.sfz_info(found.sfz).plan()[(1, 24)]
        self.assertEqual(region.sample_name, "Bob's.wav")
        self.assertEqual((region.key_low, region.key_high), (60, 60))
        self.assertEqual(region.root, 60.0)

    def test_pitch_keycenter_sample_reads_the_wav_root(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        path = samples / "C4.wav"
        _write_smpl_wav(path, tone_midi=60, root_midi=69)
        (pack / "Pack.sfz").write_text(
            "<region> sample=samples/C4.wav key=60 pitch_keycenter=sample\n",
            encoding="utf-8")
        sample_set = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(sample_set.sfz).plan()[(1, 24)].root, 69.0)
        _write_smpl_wav(path, tone_midi=60, root_midi=72)
        stamp = path.stat().st_mtime_ns + 5_000_000_000
        os.utime(path, ns=(stamp, stamp))
        self.assertEqual(PS.sfz_info(sample_set.sfz).plan()[(1, 24)].root, 72.0)

    def test_deleting_a_sample_after_the_first_read_is_reported(self) -> None:
        _write_sfz(self.base / "Tiny.sfz")
        found = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(found.sfz).plan()[(1, 24)].sample_name, "p60H.wav")
        (found.sfz.parent / "samples" / "p60H.wav").unlink()
        problem = PS.invalid_sfz(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "Tiny.sfz")
        self.assertIn("p60H.wav", problem[1])
        self.assertEqual(PS.find_sample_sets(self.base), [])

    def test_release_samples_beside_sfz_are_not_a_folder_sound(self) -> None:
        pack = self.base / "Pack"
        pack.mkdir()
        midis = (45, 57, 69, 81, 93)
        lines = ["<group>"]
        for midi in midis:
            name = _note_name(midi)
            _write_note_wav(pack / f"{name}vH.wav", midi)
            _write_note_wav(pack / f"{name}vH_rel.wav", midi)
            lines.append(f"<region> sample={name}vH.wav key={midi}")
        for midi in midis:
            name = _note_name(midi)
            lines.append(f"<region> sample={name}vH_rel.wav key={midi} trigger=release")
        (pack / "Pack.sfz").write_text("\n".join(lines) + "\n", encoding="utf-8")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["Pack"])
        self.assertIsNotNone(sets[0].sfz)

    def test_malformed_numbers_do_not_crash_the_parser(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Pack.sfz").write_text(
            "<region> sample=samples/C4.wav lokey=1e999 hikey=60 "
            "lovel=-1e999 hivel=1e999 pitch_keycenter=1e999 transpose=nan tune=inf\n",
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        region = PS.sfz_info(found.sfz).plan()[(1, 24)]
        self.assertEqual(region.root, 60.0)
        self.assertEqual((region.key_low, region.key_high), (0, 60))

    def test_an_sfz_include_loop_is_reported(self) -> None:
        (self.base / "loop.sfz").write_text('#include "loop.sfz"\n', encoding="utf-8")
        self.assertEqual(PS.find_sample_sets(self.base), [])
        problem = PS.invalid_sfz(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "loop.sfz")
        self.assertIn("itself", problem[1])

    def test_a_bad_sfz_is_not_listed_and_gives_a_reason(self) -> None:
        (self.base / "broken.sfz").write_text("not an sfz file\n", encoding="utf-8")
        self.assertEqual(PS.find_sample_sets(self.base), [])
        problem = PS.invalid_sfz(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "broken.sfz")
        self.assertIn("no sample regions", problem[1])
        (self.base / "missing.sfz").write_text("<region> sample=nowhere.wav\n",
                                                encoding="utf-8")
        problem = PS.invalid_sfz(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "missing.sfz")
        self.assertIn("nowhere.wav", problem[1])
        self.assertIn("was not found", problem[1])

    def test_an_sfz_skips_a_covered_missing_region(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "ok.wav", 62)
        (pack / "Partial.sfz").write_text(
            "<region> sample=samples/ok.wav lokey=60 hikey=64 pitch_keycenter=62\n"
            "<region> sample=samples/gone.wav lokey=60 hikey=64 pitch_keycenter=60\n",
            encoding="utf-8")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["Partial"])
        region = PS.sfz_info(sets[0].sfz).plan()[(1, 24)]
        self.assertEqual(region.sample_name, "ok.wav")

    def test_sfz_finds_samples_in_a_renamed_sample_folder(self) -> None:
        # The Salamander pack points at samples/ but the folder may be renamed
        # when the user installs it next to the SFZ file.
        renamed = self.base / "Salamander Grand Piano"
        renamed.mkdir()
        lines = ["<group> amp_veltrack=73 ampeg_release=1"]
        roots = (("C2", 36, 35, 37), ("A3", 57, 56, 58),
                 ("C4", 60, 59, 61), ("C6", 84, 83, 85))
        for name, midi, lo, hi in roots:
            for layer, vel in ((4, "lovel=37 hivel=43"),
                               (14, "lovel=105 hivel=112")):
                file_name = f"{name}v{layer}.flac"
                _write_note_wav(renamed / file_name, midi)
                lines.append(
                    f"<region> sample=samples/{file_name} lokey={lo} hikey={hi} "
                    f"{vel} pitch_keycenter={midi} tune=10")
        lines += [
            "<group> trigger=release volume=-4",
            "<region> sample=samples/rel1.flac lokey=60 hikey=60",
        ]
        (self.base / "SalamanderGrandPianoRetuned.sfz").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["SalamanderGrandPianoRetuned"])
        found = sets[0]
        self.assertEqual(found.sample_label(24), "C4v14.flac")
        self.assertEqual(found.sample_label(24, soft=True), "C4v4.flac")
        self.assertIsNone(PS.invalid_sfz(self.base))
        info = PS.sfz_info(found.sfz)
        self.assertTrue(info.is_current())
        proper = self.base / "samples"
        proper.mkdir()
        _write_note_wav(proper / "C4v4.flac", 60)
        self.assertFalse(info.is_current())

    def test_sfz_finds_samples_in_a_nested_renamed_folder(self) -> None:
        nested = self.base / "Salamander Grand Piano" / "samples"
        nested.mkdir(parents=True)
        lines = []
        for layer, lo, hi in ((4, 37, 43), (14, 105, 112)):
            for name, midi, lokey, hikey in (("C4", 60, 59, 61),
                                              ("C5", 72, 71, 73)):
                file_name = f"{name}v{layer}.flac"
                _write_note_wav(nested / file_name, midi)
                lines.append(f"<region> sample=samples/{file_name} "
                             f"lokey={lokey} hikey={hikey} lovel={lo} "
                             f"hivel={hi} pitch_keycenter={midi}")
        (self.base / "Salamander.sfz").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["Salamander"])
        self.assertEqual(sets[0].sample_label(24), "C4v14.flac")

    def test_sfz_does_not_borrow_another_key_folder_sample(self) -> None:
        legacy = self.base / "Legacy Grand Piano"
        legacy.mkdir()
        _write_note_wav(legacy / "A4vH.flac", 69)
        (self.base / "Missing.sfz").write_text(
            "<region> sample=samples/A4vH.flac key=60\n", encoding="utf-8")
        sets = [item for item in PS.find_sample_sets(self.base) if item.sfz]
        self.assertEqual(sets, [])
        problem = PS.invalid_sfz(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "Missing.sfz")
        self.assertIn("A4vH.flac", problem[1])

    def test_sfz_define_macros_are_expanded(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "map.sfz").write_text(
            "<region> sample=$ROOT/C4.wav key=$KEY\n", encoding="utf-8")
        (pack / "Pack.sfz").write_text(
            "#define $ROOT samples\n#define $KEY 60\n#include \"map.sfz\"\n",
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        info = PS.sfz_info(found.sfz)
        self.assertEqual(info.plan()[(1, 24)].sample_name, "C4.wav")
        self.assertEqual(info.plan()[(1, 24)].root, 60.0)

    def test_the_newest_broken_soundfont_is_reported(self) -> None:
        (self.base / "older.sfz").write_text("not an sfz\n", encoding="utf-8")
        (self.base / "newer.sf2").write_bytes(b"not a soundfont")
        old = (self.base / "older.sfz").stat().st_mtime_ns - 5_000_000_000
        os.utime(self.base / "older.sfz", ns=(old, old))
        problem = PS.invalid_soundfont(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "newer.sf2")
        self.assertEqual(problem[1], "a SoundFont")
        self.assertIn("not a SoundFont", problem[2])
        (self.base / "newest.sfz").write_text("broken too\n", encoding="utf-8")
        stamp = os.stat(self.base / "newest.sfz").st_mtime_ns + 5_000_000_000
        os.utime(self.base / "newest.sfz", ns=(stamp, stamp))
        problem = PS.invalid_soundfont(self.base)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "newest.sfz")
        self.assertEqual(problem[1], "an SFZ file")

    def test_an_sfz_with_the_same_name_as_a_folder_gets_its_own_name(self) -> None:
        folder = self.base / "Grand"
        folder.mkdir()
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        _write_sfz(self.base / "Grand.sfz")
        names = sorted(s.name for s in PS.find_sample_sets(self.base))
        self.assertEqual(names, ["Grand", "Grand (SFZ)"])

    def test_sfz_samples_beside_it_are_not_a_second_folder_sound(self) -> None:
        pack = self.base / "Pack"
        pack.mkdir()
        lines = ["<group>"]
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(pack / f"{_note_name(midi)}vH.wav", midi)
            lines.append(f"<region> sample={_note_name(midi)}vH.wav key={midi}")
        (pack / "Pack.sfz").write_text("\n".join(lines) + "\n", encoding="utf-8")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["Pack"])
        self.assertIsNotNone(sets[0].sfz)

    def test_a_deeply_nested_sfz_is_found(self) -> None:
        pack = self.base / "One" / "Two" / "Three"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Deep.sfz").write_text("<region> sample=samples/C4.wav key=60\n",
                                         encoding="utf-8")
        sets = PS.find_sample_sets(self.base)
        self.assertEqual([s.name for s in sets], ["Deep"])
        self.assertEqual(PS.sfz_info(sets[0].sfz).plan()[(1, 24)].root, 60.0)

    def test_an_included_file_can_use_paths_relative_to_itself(self) -> None:
        pack = self.base / "Pack"
        (pack / "Programs").mkdir(parents=True)
        samples = pack / "Samples"
        samples.mkdir()
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Programs" / "part.sfz").write_text(
            "<region> sample=../Samples/C4.wav key=60\n", encoding="utf-8")
        (pack / "Pack.sfz").write_text('#include "Programs/part.sfz"\n', encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(found.sfz).plan()[(1, 24)].sample_name, "C4.wav")

    def test_default_path_under_global_is_used(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "Samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Pack.sfz").write_text(
            "<global> default_path=Samples/\n<region> sample=C4.wav key=60\n",
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(found.sfz).plan()[(1, 24)].sample_name, "C4.wav")

    def test_a_utf16_sfz_is_read(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        text = "<region> sample=samples/C4.wav key=60\n"
        (pack / "Pack.sfz").write_bytes(text.encode("utf-16"))
        found = PS.find_sample_sets(self.base)[0]
        self.assertEqual(PS.sfz_info(found.sfz).plan()[(1, 24)].root, 60.0)

    def test_an_optional_wildcard_include_can_match_nothing(self) -> None:
        pack = self.base / "Pack"
        samples = pack / "samples"
        samples.mkdir(parents=True)
        _write_note_wav(samples / "C4.wav", 60)
        (pack / "Pack.sfz").write_text(
            '#include "maps/*.sfz"\n<region> sample=samples/C4.wav key=60\n',
            encoding="utf-8")
        found = PS.find_sample_sets(self.base)[0]
        info = PS.sfz_info(found.sfz)
        self.assertEqual(info.plan()[(1, 24)].root, 60.0)
        (pack / "maps").mkdir()
        (pack / "maps" / "extra.sfz").write_text(
            "<region> sample=samples/C4.wav key=62\n", encoding="utf-8")
        self.assertFalse(info.is_current())

    def test_a_changed_sfz_sample_drops_the_bank(self) -> None:
        _write_sfz(self.base / "Tiny.sfz")
        sample_set = PS.find_sample_sets(self.base)[0]
        mixer = _BankMixer(48000)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, array("h", [7] * 20))
        self.assertTrue(PS.save_sample_cache(mixer, sample_set))
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), PS.KEY_COUNT)
        path = sample_set.sfz.parent / "samples" / "p60H.wav"
        stamp = path.stat().st_mtime_ns + 5_000_000_000
        os.utime(path, ns=(stamp, stamp))
        self.assertEqual(PS.load_sample_cache(_BankMixer(48000), sample_set), 0)


class SampleCacheTests(unittest.TestCase):
    """The converted keys are saved, so the next start needs no decoding."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.base = self.tmp / "Piano_Sound"
        (self.base / "samples").mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(self.base / "samples" / f"{_note_name(midi)}vH.wav", midi)
        self.sample_set = PS.find_sample_set(self.base)

    def _full_bank(self, rate: int = PS.RATE, samples: int = 20) -> _BankMixer:
        mixer = _BankMixer(rate)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, array("h", [(index + 1) * 7] * samples))
        return mixer

    def test_a_saved_bank_comes_back_without_the_files(self) -> None:
        mixer = self._full_bank()
        self.assertTrue(PS.save_sample_cache(mixer, self.sample_set))
        path = PS.sample_cache_file(self.sample_set)
        self.assertTrue(path.is_file())
        other = _BankMixer()
        self.assertEqual(PS.load_sample_cache(other, self.sample_set), PS.KEY_COUNT)
        self.assertEqual(other.sample_count(), PS.KEY_COUNT)
        self.assertEqual(list(other._samples[33]), [34 * 7] * 20)

    def test_a_changed_key_file_drops_the_bank(self) -> None:
        self.assertTrue(PS.save_sample_cache(self._full_bank(), self.sample_set))
        path = self.sample_set.files[69]
        stamp = path.stat().st_mtime_ns + 5_000_000_000
        os.utime(path, ns=(stamp, stamp))
        self.assertEqual(PS.load_sample_cache(_BankMixer(), self.sample_set), 0)

    def test_a_narrow_bank_is_rebuilt_instead_of_upsampled(self) -> None:
        """A 22 kHz bank has no treble to give a 48 kHz mixer, so it is not used."""
        self.assertTrue(PS.save_sample_cache(self._full_bank(samples=PS.RATE), self.sample_set))
        other = _BankMixer(rate=48000)
        self.assertEqual(PS.load_sample_cache(other, self.sample_set), 0)
        self.assertEqual(other.sample_count(), 0)

    def test_a_full_band_bank_loads_at_48k(self) -> None:
        self.assertTrue(PS.save_sample_cache(
            self._full_bank(rate=48000, samples=48000), self.sample_set))
        other = _BankMixer(rate=48000)
        self.assertEqual(PS.load_sample_cache(other, self.sample_set), PS.KEY_COUNT)
        self.assertAlmostEqual(len(other._samples[0]) / 48000, 1.0, places=2)

    def test_a_48k_bank_still_plays_on_a_22k_device(self) -> None:
        self.assertTrue(PS.save_sample_cache(
            self._full_bank(rate=48000, samples=48000), self.sample_set))
        other = _BankMixer(rate=22050)
        self.assertEqual(PS.load_sample_cache(other, self.sample_set), PS.KEY_COUNT)
        self.assertAlmostEqual(len(other._samples[0]) / 22050, 1.0, places=2)

    def test_a_partial_bank_is_never_saved(self) -> None:
        mixer = _BankMixer()
        mixer.set_sample(33, array("h", [1] * 10))
        self.assertFalse(PS.save_sample_cache(mixer, self.sample_set))
        self.assertFalse(PS.sample_cache_file(self.sample_set).exists())

    def test_a_saved_bank_keeps_the_soft_layer(self) -> None:
        mixer = audio.Mixer(rate=PS.RATE)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, array("h", [(index + 1) * 7] * 20), 1)
            mixer.set_sample(index, array("h", [(index + 1) * 3] * 20), 0)
        self.assertTrue(PS.save_sample_cache(mixer, self.sample_set))
        other = audio.Mixer(rate=PS.RATE)
        self.assertEqual(PS.load_sample_cache(other, self.sample_set), PS.KEY_COUNT)
        loud, soft = other.sample_banks()
        self.assertEqual(loud[33][0], 34 * 7)
        self.assertEqual(soft[33][0], 34 * 3)


class PreviewSoundTests(unittest.TestCase):
    """Preview plays through the same mixer, so it plays the recorded keys too."""

    def test_a_preview_note_uses_the_recorded_key(self) -> None:
        mixer = audio.Mixer()
        index = 33
        buf = array("h", [2000] * 500)
        mixer.set_sample(index, buf)
        backend = audio.SynthBackend(mixer)
        self.assertTrue(backend.key_down(audio.CHROMATIC[index]))
        self.assertTrue(mixer._voices)
        self.assertIs(mixer._voices[-1].buf, buf)

    def test_a_quiet_note_uses_the_soft_key(self) -> None:
        mixer = audio.Mixer()
        loud = array("h", [2000] * 500)
        soft = array("h", [1200] * 500)
        index, other = 33, 34
        for key in (index, other):
            mixer.set_sample(key, loud, 1)
            mixer.set_sample(key, soft, 0)
        mixer.note_on(audio.CHROMATIC[index], gain=0.9)
        self.assertIs(mixer._voices[-1].buf, loud)
        mixer.note_on(audio.CHROMATIC[other], gain=0.7)
        self.assertIs(mixer._voices[-1].buf, soft)

    def test_a_preview_chord_uses_the_same_loud_key_as_practice(self) -> None:
        """Preview and Practice must sound like one piano, not two."""
        mixer = audio.Mixer()
        loud = array("h", [2000] * 500)
        soft = array("h", [1200] * 500)
        index, other = 33, 34
        for key in (index, other):
            mixer.set_sample(key, loud, 1)
            mixer.set_sample(key, soft, 0)
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.5)
        backend.key_down(audio.CHROMATIC[index])       # the step's lead note
        self.assertIs(mixer._voices[-1].buf, loud)
        backend.key_down(audio.CHROMATIC[other])       # a chord note
        self.assertIs(mixer._voices[-1].buf, loud)

    def test_a_preview_key_rings_like_a_practice_press(self) -> None:
        """A recorded key is not chopped at the end of a short step."""
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.set_sample(33, array("h", [2000] * 8000))
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.4, _time.perf_counter() + 0.4)   # a normal step
        backend.key_down(audio.CHROMATIC[33])
        voice = mixer._voices[-1]
        end = (voice.release_start + voice.release_len) / 8000.0
        self.assertGreaterEqual(end, audio.SAMPLE_RING_S - 0.02)

    def test_a_fast_step_gets_a_shorter_ring(self) -> None:
        """16th notes must not pile up to the 32-voice limit and sound muddy."""
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.set_sample(33, array("h", [2000] * 8000))
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.1, _time.perf_counter() + 0.1)
        backend.key_down(audio.CHROMATIC[33])
        voice = mixer._voices[-1]
        end = (voice.release_start + voice.release_len) / 8000.0
        self.assertLess(end, audio.SAMPLE_RING_S)      # shorter than a normal step
        self.assertGreaterEqual(end, 0.3)             # still rings like a piano

    def test_a_synth_key_still_ends_at_its_step(self) -> None:
        """The longer ring is for recorded keys only; Retro keeps the tight step."""
        import time as _time
        mixer = audio.Mixer(rate=8000)
        mixer.warm_keys(audio.CHROMATIC[33])
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(0.2, _time.perf_counter() + 0.2)
        backend.key_down(audio.CHROMATIC[33])
        voice = mixer._voices[-1]
        end = (voice.release_start + voice.release_len) / 8000.0
        self.assertLess(end, 0.25)


@unittest.skipUnless(PS._HAVE_QT, "QtMultimedia is not available")
class SampleLoaderTests(unittest.TestCase):
    """The real loader decodes a folder of keys and fills the mixer."""

    def test_a_five_key_folder_fills_all_61_keys(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        (base / "samples").mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(base / "samples" / f"{_note_name(midi)}vH.wav", midi)
        sample_set = PS.find_sample_set(base)
        mixer = audio.Mixer()
        loader = PS.SampleLoader(mixer)
        results: list = []
        failures: list = []
        loader.ready.connect(results.append)
        loader.failed.connect(failures.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 25.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(results, [61])

    def test_a_two_layer_folder_gives_dynamics(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        (base / "samples").mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(base / "samples" / f"{_note_name(midi)}vH.wav", midi)
            _write_note_wav(base / "samples" / f"{_note_name(midi)}vL.wav", midi)
        sample_set = PS.find_sample_set(base)
        self.assertEqual(len(sample_set.soft_files), 5)
        mixer = audio.Mixer()
        loader = PS.SampleLoader(mixer)
        results: list = []
        loader.ready.connect(results.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 35.0
        while not results and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(results, [61])
        loud, soft = mixer.sample_banks()
        self.assertEqual(len(soft), 61)
        self.assertLess(max(soft[33]), max(loud[33]))

    def test_a_bad_soft_file_still_saves_the_loud_bank(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        (base / "samples").mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(base / "samples" / f"{_note_name(midi)}vH.wav", midi)
        (base / "samples" / "A4vL.wav").write_bytes(b"not a wav")
        sample_set = PS.find_sample_set(base)
        mixer = audio.Mixer()
        loader = PS.SampleLoader(mixer)
        results: list = []
        loader.ready.connect(results.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 30.0
        while not results and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(results, [61])
        self.assertTrue(loader.errors)
        self.assertEqual(mixer.sample_count(), 61)
        self.assertTrue(PS.sample_cache_file(sample_set).is_file())
        self.assertEqual(mixer.sample_count(), 61)
        a4 = mixer._samples[33]
        self.assertGreater(_amp(a4, 440.0), 5 * _amp(a4, 660.0))
        c2 = mixer._samples[0]
        self.assertGreater(_amp(c2, PS.key_hz(0)), 3 * _amp(c2, 110.0))
        # The loader saves the bank after the keys are ready; a later start reads it.
        path = PS.sample_cache_file(sample_set)
        deadline = time.monotonic() + 10.0
        while not path.is_file() and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertTrue(path.is_file())
        second = audio.Mixer()
        self.assertEqual(PS.load_sample_cache(second, sample_set), 61)
        self.assertEqual(second.sample_count(), 61)
        self.assertGreater(_amp(second._samples[33], 440.0), 5 * _amp(second._samples[33], 660.0))

    def test_a_48k_device_keeps_the_recorded_pitch(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        (base / "samples").mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(base / "samples" / f"{_note_name(midi)}vH.wav", midi)
        sample_set = PS.find_sample_set(base)
        mixer = audio.Mixer()
        mixer.set_rate(48000)
        loader = PS.SampleLoader(mixer)
        results: list = []
        failures: list = []
        loader.ready.connect(results.append)
        loader.failed.connect(failures.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 40.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(results, [61])
        a4 = mixer._samples[33]
        self.assertGreater(_amp(a4, 440.0, rate=48000), 5 * _amp(a4, 660.0, rate=48000))


@unittest.skipUnless(PS._HAVE_QT, "QtMultimedia is not available")
class SoundFontLoaderTests(unittest.TestCase):
    """The real loader reads a SoundFont, shifts its samples to 61 keys and caches them."""

    def test_a_soundfont_fills_all_61_keys_at_the_right_pitch(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        self.addCleanup(lambda: __import__("shutil").rmtree(base.parent, True))
        base.mkdir()
        _write_sf2(base / "Tiny.sf2")
        sample_set = PS.find_sample_sets(base)[0]
        mixer = audio.Mixer(48000)
        loader = PS.SampleLoader(mixer)
        results: list = []
        failures: list = []
        loader.ready.connect(results.append)
        loader.failed.connect(failures.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 30.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(results, [PS.KEY_COUNT])
        loud, soft = mixer.sample_banks()
        self.assertEqual(len(loud), PS.KEY_COUNT)
        self.assertEqual(len(soft), PS.KEY_COUNT)
        self.assertGreaterEqual(max(max(loud[24]), -min(loud[24])), PS.SAMPLE_PEAK - 1)
        self.assertLessEqual(max(max(loud[24]), -min(loud[24])), PS.SAMPLE_PEAK)
        self.assertGreaterEqual(max(max(soft[24]), -min(soft[24])), PS.SAMPLE_PEAK_SOFT - 1)
        self.assertLessEqual(max(max(soft[24]), -min(soft[24])), PS.SAMPLE_PEAK_SOFT)
        # C4 is the sample itself; C#4 is the same sample shifted up one semitone.
        c4 = PS.midi_hz(60)
        c_sharp = PS.midi_hz(61)
        self.assertGreater(_amp(loud[24], c4, rate=48000, start=2000, n=8192),
                           5 * _amp(loud[24], c_sharp, rate=48000, start=2000, n=8192))
        self.assertGreater(_amp(loud[25], c_sharp, rate=48000, start=2000, n=8192),
                           5 * _amp(loud[25], c4, rate=48000, start=2000, n=8192))
        self.assertTrue(PS.sample_cache_file(sample_set).is_file())
        second = audio.Mixer(48000)
        self.assertEqual(PS.load_sample_cache(second, sample_set), PS.KEY_COUNT)
        self.assertEqual(second.sample_count(), PS.KEY_COUNT)

    def test_an_sfz_fills_all_61_keys_at_the_right_pitch(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        self.addCleanup(lambda: __import__("shutil").rmtree(base.parent, True))
        base.mkdir()
        _write_sfz(base / "Tiny.sfz")
        sample_set = PS.find_sample_sets(base)[0]
        mixer = audio.Mixer(48000)
        loader = PS.SampleLoader(mixer)
        results: list = []
        failures: list = []
        loader.ready.connect(results.append)
        loader.failed.connect(failures.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 30.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(results, [PS.KEY_COUNT])
        loud, soft = mixer.sample_banks()
        self.assertEqual(len(loud), PS.KEY_COUNT)
        self.assertEqual(len(soft), PS.KEY_COUNT)
        self.assertGreaterEqual(max(max(loud[24]), -min(loud[24])), PS.SAMPLE_PEAK - 1)
        self.assertLessEqual(max(max(loud[24]), -min(loud[24])), PS.SAMPLE_PEAK)
        self.assertGreaterEqual(max(max(soft[24]), -min(soft[24])), PS.SAMPLE_PEAK_SOFT - 1)
        self.assertLessEqual(max(max(soft[24]), -min(soft[24])), PS.SAMPLE_PEAK_SOFT)
        c4 = PS.midi_hz(60)
        c_sharp = PS.midi_hz(61)
        self.assertGreater(_amp(loud[24], c4, rate=48000, start=2000, n=8192),
                           5 * _amp(loud[24], c_sharp, rate=48000, start=2000, n=8192))
        self.assertGreater(_amp(loud[25], c_sharp, rate=48000, start=2000, n=8192),
                           5 * _amp(loud[25], c4, rate=48000, start=2000, n=8192))
        self.assertTrue(PS.sample_cache_file(sample_set).is_file())
        second = audio.Mixer(48000)
        self.assertEqual(PS.load_sample_cache(second, sample_set), PS.KEY_COUNT)
        self.assertEqual(second.sample_count(), PS.KEY_COUNT)

    def test_a_renamed_sfz_sample_folder_fills_all_61_keys(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        self.addCleanup(lambda: __import__("shutil").rmtree(base.parent, True))
        base.mkdir()
        renamed = base / "Salamander Grand Piano"
        renamed.mkdir()
        roots = (48, 60, 72, 84)
        spans = ((36, 53), (54, 65), (66, 77), (78, 96))
        for layer in ("H", "L"):
            for root in roots:
                _write_note_wav(renamed / f"p{root}{layer}.wav", root, seconds=0.25)
        lines = ["<global>", "ampeg_attack=0.001"]
        for layer, vel in (("H", "lovel=100 hivel=127"), ("L", "lovel=0 hivel=99")):
            lines += ["<group>", vel]
            for root, (lo, hi) in zip(roots, spans):
                lines.append(f"<region> sample=samples/p{root}{layer}.wav "
                             f"lokey={lo} hikey={hi} pitch_keycenter={root}")
        (base / "Salamander.sfz").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        sets = PS.find_sample_sets(base)
        self.assertEqual([s.name for s in sets], ["Salamander"])
        sample_set = sets[0]
        mixer = audio.Mixer(48000)
        loader = PS.SampleLoader(mixer)
        results: list = []
        failures: list = []
        loader.ready.connect(results.append)
        loader.failed.connect(failures.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 30.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(results, [PS.KEY_COUNT])
        loud, soft = mixer.sample_banks()
        self.assertEqual(len(loud), PS.KEY_COUNT)
        self.assertEqual(len(soft), PS.KEY_COUNT)
        self.assertTrue(PS.sample_cache_file(sample_set).is_file())
        second = audio.Mixer(48000)
        self.assertEqual(PS.load_sample_cache(second, sample_set), PS.KEY_COUNT)

    def test_sfz_transpose_and_tune_raise_the_played_pitch(self) -> None:
        base = Path(tempfile.mkdtemp()) / "Piano_Sound"
        self.addCleanup(lambda: __import__("shutil").rmtree(base.parent, True))
        base.mkdir()
        _write_note_wav(base / "A4.wav", 69, rate=22050, seconds=1.0)
        (base / "Shift.sfz").write_text(
            "<region> sample=A4.wav key=69 transpose=12 tune=100\n", encoding="utf-8")
        sample_set = PS.find_sample_sets(base)[0]
        index = 69 - PS.KEY_LOWEST_MIDI
        plan = PS.sfz_info(sample_set.sfz).plan()
        self.assertEqual(plan[(1, index)].root, 56.0)
        mixer = audio.Mixer(48000)
        loader = PS.SampleLoader(mixer)
        results: list = []
        failures: list = []
        loader.ready.connect(results.append)
        loader.failed.connect(failures.append)
        self.assertTrue(loader.start(sample_set))
        deadline = time.monotonic() + 30.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(results, [PS.KEY_COUNT])
        loud, _soft = mixer.sample_banks()
        source = PS.midi_hz(69)
        up = source * 2 ** (13 / 12)          # transpose +12 and tune +100 cents
        wrong = source * 2 ** (-13 / 12)      # the old bug shifted the other way
        self.assertGreater(_amp(loud[index], up, rate=48000, start=2000, n=8192),
                           5 * _amp(loud[index], wrong, rate=48000, start=2000, n=8192))


class MixerSampleTests(unittest.TestCase):
    """A recorded key replaces the synth note, and can be removed again."""

    def test_a_sample_replaces_one_key(self) -> None:
        mixer = audio.Mixer()
        buf = array("h", [123] * 50)
        mixer.set_sample(24, buf)
        self.assertEqual(mixer.sample_count(), 1)
        self.assertIs(mixer._note(24), buf)
        mixer.clear_samples()
        self.assertEqual(mixer.sample_count(), 0)

    def test_a_rate_change_keeps_a_recorded_key_in_tune(self) -> None:
        mixer = audio.Mixer()
        rate = mixer.rate
        buf = array("h", (int(12000 * math.sin(2 * math.pi * 440 * i / rate))
                          for i in range(int(rate * 0.5))))
        mixer.set_sample(24, buf)
        mixer.set_rate(48000)
        shifted = mixer._samples[24]
        self.assertGreater(len(shifted), int(rate * 0.5))
        self.assertGreater(_amp(shifted, 440.0, rate=48000), 5 * _amp(shifted, 880.0, rate=48000))

    def test_replacing_the_bank_swaps_both_layers_and_fades_old_notes(self) -> None:
        mixer = audio.Mixer()
        old = array("h", [2000] * 400)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, old, 1)
            mixer.set_sample(index, array("h", [500] * 400), 0)
        mixer.note_on(audio.CHROMATIC[24], 0.5, 0.9)
        voice = mixer._voices[-1]
        before = voice.release_start
        new_loud = array("h", [3000] * 400)
        new_soft = array("h", [1000] * 400)
        mixer.replace_samples({index: new_loud for index in range(PS.KEY_COUNT)},
                              {index: new_soft for index in range(PS.KEY_COUNT)},
                              name="Legacy Grand Piano")
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)
        self.assertIs(mixer._samples[24], new_loud)
        self.assertIs(mixer._soft[24], new_soft)
        self.assertEqual(mixer.sample_set_name(), "Legacy Grand Piano")
        self.assertLess(voice.release_start, before)      # faded, not cut
        self.assertGreater(voice.release_len, 1)
        mixer.replace_samples({}, {})
        self.assertEqual(mixer.sample_count(), 0)
        self.assertEqual(mixer._soft, {})
        self.assertEqual(mixer.sample_set_name(), "")


class MixerToneTests(unittest.TestCase):
    """The synth keeps the balance and rebuilds its cache when the tone changes."""

    def test_a_new_tone_drops_the_cached_notes(self) -> None:
        mixer = audio.Mixer()
        mixer.warm([24])
        self.assertTrue(mixer._bank)
        mixer.set_partials([1.0] + [0.0] * 19, warm=False)
        self.assertEqual(mixer._bank, {})
        self.assertIsNotNone(mixer.timbre())
        mixer.set_partials(None, warm=False)
        self.assertIsNone(mixer.timbre())

    def test_the_test_chord_keys_are_warmed_first(self) -> None:
        mixer = audio.Mixer(48000)
        seen: list[int] = []
        mixer._note = lambda index: seen.append(index)
        mixer.warm()
        self.assertEqual(seen[:len(audio.TEST_KEYS)], list(audio.TEST_KEYS))
        self.assertEqual(sorted(seen), list(range(len(audio.CHROMATIC))))

    def test_the_same_tone_keeps_the_cached_notes(self) -> None:
        mixer = audio.Mixer(8000)
        mixer.warm([24])
        note = mixer._bank[24]
        generation = mixer._timbre_gen
        with mock.patch.object(mixer, "warm_async") as warm:
            mixer.set_partials(None)
        warm.assert_not_called()
        self.assertIs(mixer._bank[24], note)
        self.assertEqual(mixer._timbre_gen, generation)
        mixer.set_partials([1.0] + [0.0] * 19, warm=False)
        newer = mixer._bank
        self.assertEqual(newer, {})
        with mock.patch.object(mixer, "warm_async") as warm:
            mixer.set_partials([1.0] + [0.0] * 19)
        warm.assert_not_called()
        self.assertEqual(mixer.timbre(), audio.blend_partials([1.0] + [0.0] * 19))

    def test_the_profile_shapes_the_rendered_note(self) -> None:
        profile = (1.0, 0.0, 0.0) + (0.0,) * 17
        buf = audio.render_note(24, audio.RATE, 0.6, profile)
        f0 = audio.note_hz(24)
        start = int(0.15 * audio.RATE)
        n = 2048

        def amp(freq: float) -> float:
            coeff = 2.0 * math.cos(2.0 * math.pi * freq / audio.RATE)
            s1 = s2 = 0.0
            for i in range(start, start + n):
                taper = 0.5 - 0.5 * math.cos(2.0 * math.pi * (i - start) / (n - 1))
                s0 = buf[i] * taper + coeff * s1 - s2
                s2, s1 = s1, s0
            power = s1 * s1 + s2 * s2 - coeff * s1 * s2
            return math.sqrt(max(0.0, power))

        self.assertGreater(amp(f0), 20 * amp(2 * f0))
        self.assertGreater(amp(f0), 20 * amp(3 * f0))


@unittest.skipUnless(PS._HAVE_QT, "QtMultimedia is not available")
class ReaderTests(unittest.TestCase):
    """A real WAV goes through the decoder and comes back as a profile."""

    def test_a_wav_is_decoded_and_analysed(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, True))
        path = folder / "note.wav"
        _write_tone(path)
        results: list = []
        failures: list = []
        reader = PS.SoundReader()
        reader.ready.connect(results.append)
        reader.failed.connect(failures.append)
        self.assertTrue(reader.start(path))
        deadline = time.monotonic() + 20.0
        while not results and not failures and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 1)
        profile = results[0]
        self.assertEqual(profile.source, "note.wav")
        self.assertEqual(len(profile.partials), PS.PARTIALS)
        self.assertGreater(profile.partials[0], 0.9)
        self.assertGreater(profile.partials[1], 0.2)
        self.assertGreater(profile.confidence, 0.5)
        self.assertGreater(profile.seconds, 1.0)

    def test_a_missing_file_reports_a_failure(self) -> None:
        failures: list = []
        reader = PS.SoundReader()
        reader.failed.connect(failures.append)
        self.assertFalse(reader.start(Path("no-such-file.mp3")))
        self.assertEqual(len(failures), 1)
        self.assertIn("no file", failures[0].lower())


class SoundRowTests(base.WindowTestCase):
    """Practice > Learning aids: reload applies a tone and Studio tone drops it."""

    def test_reload_applies_a_learnt_tone_and_studio_tone_removes_it(self) -> None:
        import practice_ui
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder()
        (folder / "piano.wav").write_bytes(b"fake wav")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        setter = mock.Mock()
        win._audio = SimpleNamespace(mixer=SimpleNamespace(set_partials=setter))
        profile = PS.Profile(tuple([1.0] + [0.0] * 19), "piano.wav", 8, 1, 0.9, 3.0)

        class FakeReader:
            def __init__(self, parent=None) -> None:
                self.ready = PS._NoSignal()
                self.failed = PS._NoSignal()

            def start(self, path) -> bool:
                self.ready.emit(profile)
                return True

            def cancel(self) -> None:
                pass

        with mock.patch.object(practice_ui.piano_sound, "SoundReader", FakeReader):
            page._reload_piano_sound()
        self.assertEqual(page.sound_label.text(), 'Matched to "piano.wav"')
        setter.assert_called_once_with(profile.partials, warm=False)
        self.assertTrue(PS.cache_file().is_file())

        page._use_studio_sound()
        setter.assert_called_with(None, warm=False)
        self.assertFalse(PS.cache_file().exists())
        self.assertEqual(page.sound_label.text(), "Retro")

    def test_a_failed_reload_keeps_the_tone_that_is_playing(self) -> None:
        import practice_ui
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder()
        (folder / "piano.wav").write_bytes(b"fake wav")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        setter = mock.Mock()
        win._audio = SimpleNamespace(mixer=SimpleNamespace(set_partials=setter))
        profile = PS.Profile(tuple([1.0] + [0.0] * 19), "piano.wav", 8, 1, 0.9, 3.0)
        page._sound_ready(profile)
        self.assertEqual(page.sound_label.text(), 'Matched to "piano.wav"')
        page._sound_failed("The file is broken.")
        self.assertEqual(page.sound_label.text(), 'Matched to "piano.wav"')
        self.assertIn("did not change", page.sound_hint.text())

    def test_a_file_that_is_not_audio_is_named(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder()
        (folder / "piano.xyz").write_bytes(b"not audio")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        page._refresh_sound()
        self.assertIn("piano.xyz", page.sound_hint.text())
        self.assertIn("MP3", page.sound_hint.text())

    def test_a_bad_soundfont_file_is_named(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder()
        (folder / "broken.sf2").write_bytes(b"not a soundfont")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        page._refresh_sound()
        self.assertIn("broken.sf2", page.sound_hint.text())
        self.assertIn("SoundFont", page.sound_hint.text())
        page._reload_piano_sound()
        self.assertIn("broken.sf2", page.sound_hint.text())

    def test_a_bad_sfz_file_is_named(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder()
        (folder / "broken.sfz").write_text("not an sfz file\n", encoding="utf-8")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        page._refresh_sound()
        self.assertIn("broken.sfz", page.sound_hint.text())
        self.assertIn("SFZ", page.sound_hint.text())
        page._reload_piano_sound()
        self.assertIn("broken.sfz", page.sound_hint.text())
        self.assertIn("SFZ", page.sound_hint.text())

    def test_a_bad_sfz_is_named_even_when_a_working_folder_exists(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        folder = PS.ensure_folder()
        legacy = folder / "Legacy Grand Piano"
        legacy.mkdir(parents=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(legacy / f"{_note_name(midi)}vH.wav", midi)
        (folder / "broken.sfz").write_text("not an sfz file\n", encoding="utf-8")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        win._prefs.set_text("sound/set", "Legacy Grand Piano")
        page._reload_piano_sound()
        self.assertIn("broken.sfz", page.sound_hint.text())
        self.assertIn("SFZ", page.sound_hint.text())

    def test_studio_sound_that_is_already_active_keeps_its_warm_notes(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        mixer = audio.Mixer(8000)
        mixer.warm([24])
        note = mixer._bank[24]
        generation = mixer._timbre_gen
        win._audio = SimpleNamespace(mixer=mixer)
        with mock.patch.object(mixer, "warm_async") as warm:
            page._use_studio_sound()
        warm.assert_not_called()
        self.assertIs(mixer._bank[24], note)
        self.assertEqual(mixer._timbre_gen, generation)

    def test_switching_from_a_learnt_tone_to_retro_starts_no_warmup(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        mixer = audio.Mixer(8000)
        mixer.set_partials([1.0] + [0.0] * 19, warm=False)
        win._audio = SimpleNamespace(mixer=mixer)
        with mock.patch.object(mixer, "warm_async") as warm:
            page._use_studio_sound()
        warm.assert_not_called()
        self.assertIsNone(mixer.timbre())
        self.assertEqual(mixer._bank, {})
        self.assertEqual(page.sound_label.text(), "Retro")

    def test_studio_piano_during_a_load_is_not_undone_by_a_late_result(self) -> None:
        import practice_ui
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        folder = PS.ensure_folder()
        (folder / "piano.wav").write_bytes(b"fake wav")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        setter = mock.Mock()
        win._audio = SimpleNamespace(mixer=SimpleNamespace(set_partials=setter))
        profile = PS.Profile(tuple([1.0] + [0.0] * 19), "piano.wav", 8, 1, 0.9, 3.0)

        class HeldReader:
            def __init__(self, parent=None) -> None:
                self.ready = PS._NoSignal()
                self.failed = PS._NoSignal()
                self.cancelled = False

            def start(self, path) -> bool:
                return True

            def cancel(self) -> None:
                self.cancelled = True

        with mock.patch.object(practice_ui.piano_sound, "SoundReader", HeldReader):
            page._reload_piano_sound()
            held = page._sound_reader
            page._use_studio_sound()
            self.assertTrue(held.cancelled)
            held.ready.emit(profile)
        self.assertEqual(page.sound_label.text(), "Retro")
        setter.assert_called_once_with(None, warm=False)
        self.assertFalse(PS.cache_file().exists())

    def test_preview_card_buttons_open_and_reload_the_sound_folder(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        win = self.make()
        page = win.practice_page
        with mock.patch.object(page, "_open_sound_folder") as opened, \
                mock.patch.object(page, "_reload_piano_sound") as reloaded:
            win.preview_sound_folder_btn.click()
            win.preview_sound_reload_btn.click()
        opened.assert_called_once_with()
        reloaded.assert_called_once_with()

    def test_the_label_shows_recorded_keys_and_studio_piano_clears_them(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        mixer = SimpleNamespace(sample_count=lambda: 12, set_partials=mock.Mock(),
                                clear_samples=mock.Mock())
        win._audio = SimpleNamespace(mixer=mixer)
        page._refresh_sound()
        self.assertEqual(page.sound_label.text(), "Using key samples (12 of 61 keys)")
        page._sample_progress(10, 61)
        self.assertEqual(page.sound_label.text(), "Loading key samples: 10 of 61")
        page._sample_ready(61)
        self.assertEqual(page.sound_label.text(), "Using key samples (61 of 61 keys)")
        page._use_studio_sound()
        mixer.clear_samples.assert_called_once()
        self.assertEqual(page.sound_label.text(), "Retro")

    def test_practice_plays_a_soft_key_with_the_soft_recording(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        mixer = audio.Mixer()
        loud = array("h", [2000] * 400)
        soft = array("h", [1200] * 400)
        for index in (24, 25):
            mixer.set_sample(index, loud, 1)
            mixer.set_sample(index, soft, 0)
        win._audio = SimpleNamespace(mixer=mixer, running=True, set_volume=lambda value: None)
        page._play_key(audio.CHROMATIC[24], velocity=0.3)
        self.assertIs(mixer._voices[-1].buf, soft)
        page._play_key(audio.CHROMATIC[25], velocity=1.0)
        self.assertIs(mixer._voices[-1].buf, loud)

    def _legacy_set(self, with_cache: bool = True):
        folder = PS.ensure_folder() / "Legacy Grand Piano"
        folder.mkdir(parents=True, exist_ok=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        sample_set = PS.find_sample_set()
        if with_cache:
            mixer = audio.Mixer()
            for index in range(PS.KEY_COUNT):
                mixer.set_sample(index, array("h", [11] * 80), 1)
                mixer.set_sample(index, array("h", [7] * 80), 0)
            PS.save_sample_cache(mixer, sample_set)
        self.addCleanup(PS.set_active, PS.STUDIO)
        PS.set_active(sample_set.name)
        return sample_set

    def test_preview_loads_the_saved_bank_instead_of_using_retro(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self._legacy_set(with_cache=True)
        win = self.make()
        mixer = audio.Mixer()
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="")
        win._switch = SimpleNamespace(use_preview=True)
        self.assertTrue(win.preview_ready())
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)

    def test_preview_does_not_play_an_old_bank_under_a_new_name(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self._legacy_set(with_cache=True)
        win = self.make()
        mixer = audio.Mixer()
        old = array("h", [99] * 400)
        mixer.replace_samples({index: old for index in range(PS.KEY_COUNT)}, {},
                              fade_ms=0, name="Some Other Sound")
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="")
        win._switch = SimpleNamespace(use_preview=True)
        self.assertTrue(win.preview_ready(), win._diag_text)
        self.assertEqual(mixer.sample_set_name(), "Legacy Grand Piano")
        self.assertIsNot(mixer._samples[24], old)

    def test_preview_waits_instead_of_playing_retro_for_an_unloaded_set(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self._legacy_set(with_cache=False)
        win = self.make()
        win._audio = SimpleNamespace(mixer=audio.Mixer(), running=True,
                                     start=lambda: True, error="")
        win._switch = SimpleNamespace(use_preview=True)
        self.assertFalse(win.preview_ready())
        self.assertIn("Loading Legacy Grand Piano", win._diag_text)

    def test_the_test_button_plays_the_loaded_key_and_names_it(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        sample_set = self._legacy_set(with_cache=True)
        win = self.make()
        mixer = audio.Mixer()
        self.assertEqual(PS.load_sample_cache(mixer, sample_set), PS.KEY_COUNT)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True,
                                     set_volume=lambda value: None, error="")
        win._switch = SimpleNamespace(use_preview=True)
        win.preview_test_btn.click()
        self.assertEqual(len(mixer._voices), 3)
        caption = win.preview_sound_status.text()
        self.assertIn("Legacy Grand Piano", caption)
        self.assertIn("loud (H)", caption)
        loud = {id(buf) for buf in mixer._samples.values()}
        self.assertTrue(all(id(voice.buf) in loud for voice in mixer._voices))

    def test_preview_refuses_a_partial_key_set_so_no_note_uses_retro(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self._legacy_set(with_cache=False)
        win = self.make()
        mixer = audio.Mixer()
        mixer.set_sample(24, array("h", [5] * 60), 1)   # only one key is loaded
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="")
        win._switch = SimpleNamespace(use_preview=True)
        self.assertFalse(win.preview_ready())
        self.assertIn("1 of 61 keys", win._diag_text)
        self.assertIn("Retro", win._diag_text)

    def test_a_bad_soft_file_is_reported_with_a_full_bank(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        win._audio = SimpleNamespace(mixer=SimpleNamespace(sample_count=lambda: 61,
                                                          set_partials=mock.Mock()))
        page._sound_loader = SimpleNamespace(errors=["A4vL.wav"], running=False)
        page._sample_ready(61)
        self.assertIn("soft key file", page.sound_hint.text())
        self.assertIn("A4vL.wav", page.sound_hint.text())

    def test_the_picker_lists_key_folders_and_remembers_the_choice(self) -> None:
        import practice_ui
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        folder = PS.ensure_folder()
        for name in ("Grand", "Soft"):
            target = folder / name
            target.mkdir()
            for midi in (45, 57, 69, 81, 93):
                _write_note_wav(target / f"{_note_name(midi)}vH.wav", midi)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        self.assertTrue(page.sound_combo.isVisible())
        self.assertEqual(page.sound_combo.count(), 3)
        self.assertEqual(page.sound_combo.itemText(0), "Retro")
        self.assertEqual({page.sound_combo.itemText(i) for i in (1, 2)},
                         {"Grand", "Soft"})
        mixer = SimpleNamespace(sample_count=lambda: 61, set_sample=mock.Mock(),
                                clear_samples=mock.Mock())
        win._audio = SimpleNamespace(mixer=mixer)
        with mock.patch.object(practice_ui.piano_sound, "SampleLoader", _FakeLoader):
            page._on_sound_choice(1)
            chosen = page.sound_combo.itemData(1)
            self.pump(4)
            self.assertEqual(win.preview_sound_combo.currentData(), chosen)
            # The Preview card can pick a sound too, and Practice follows it.
            other = next(name for name in ("Grand", "Soft") if name != chosen)
            index = win.preview_sound_combo.findData(other)
            self.assertGreaterEqual(index, 0)
            win.preview_sound_combo.setCurrentIndex(index)
            self.pump(4)
            self.assertEqual(PS.active_name(), other)
            self.assertEqual(page.sound_combo.currentData(), other)
            self.assertEqual(win._prefs.text("sound/set", ""), other)
            self.assertIn("61 of 61", win.preview_sound_status.text())
            # Retro is the first entry on both pickers.
            win.preview_sound_combo.setCurrentIndex(0)
            self.pump(4)
            self.assertEqual(win._prefs.text("sound/set", ""), PS.STUDIO)
            self.assertEqual(PS.active_name(), PS.STUDIO)
            self.assertEqual(page.sound_label.text(), "Retro")
            self.assertIn("Retro", win.preview_sound_status.text())
        self.assertEqual(win._prefs.text("sound/set", ""), PS.STUDIO)
        self.assertEqual(PS.active_name(), PS.STUDIO)
        self.assertEqual(page.sound_label.text(), "Retro")

    def test_a_dead_key_folder_falls_back_to_the_built_in_piano(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        win._prefs.set_text("sound/set", "Grand")
        win._audio = SimpleNamespace(mixer=SimpleNamespace(sample_count=lambda: 0))
        page._sample_failed("The files could not be read.")
        self.assertEqual(win._prefs.text("sound/set", ""), PS.STUDIO)
        self.assertEqual(PS.active_name(), PS.STUDIO)
        self.assertEqual(page.sound_label.text(), "Retro")
        self.assertIn("built-in", page.sound_hint.text())
        self.assertIn("could not be read", win.preview_sound_status.text())
        self.assertIn("Retro", win.preview_sound_status.text())

    def test_reload_with_no_file_explains_where_to_put_one(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        page._reload_piano_sound()
        self.assertIn("No sound file yet", page.sound_hint.text())
        self.assertIn("Piano_Sound", page.sound_hint.text())

    def test_a_new_soundfont_is_loaded_by_reload_and_waits(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        folder = PS.ensure_folder()
        _write_sf2(folder / "YDP Grand Piano.sf2")
        mixer = audio.Mixer(48000)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True,
                                     error="", set_volume=lambda value: None)
        win._switch = SimpleNamespace(use_preview=True)
        page._reload_piano_sound()
        self.pump(4)
        self.assertEqual(PS.active_name(), "YDP Grand Piano")
        self.assertEqual(win._prefs.text("sound/set", ""), "YDP Grand Piano")
        self.assertIn("YDP Grand Piano", win.preview_sound_combo.currentText())
        self.assertTrue(win._sound_waiting)
        self.assertFalse(win.preview_test_btn.isEnabled())
        self.assertFalse(page.sound_test_btn.isEnabled())
        self.assertEqual(win.preview_test_btn.text(), "Wait")
        deadline = time.monotonic() + 30.0
        while mixer.sample_count() < PS.KEY_COUNT and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)
        # The load is done, but Test and Play wait for the short settle time.
        self.assertTrue(win._sound_waiting)
        self.assertIn("Wait a moment", win.preview_sound_status.text())
        self.assertIn("61 of 61", win.preview_sound_status.text())
        self.assertFalse(win.preview_ready())
        self.assertIn("Wait a moment", win._diag_text)
        win.preview_test_btn.click()              # disabled: nothing plays yet
        self.assertEqual(mixer.voice_count(), 0)
        win.end_sound_wait()
        self.assertTrue(win.preview_test_btn.isEnabled())
        self.assertTrue(page.sound_test_btn.isEnabled())
        self.assertTrue(win.preview_ready())
        win.preview_test_btn.click()
        self.assertEqual(mixer.voice_count(), 3)
        caption = win.preview_sound_status.text()
        self.assertIn("YDP Grand Piano", caption)
        self.assertIn("p60H", caption)

    def test_a_new_sfz_is_loaded_by_reload_and_waits(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        folder = PS.ensure_folder()
        _write_sfz(folder / "Salamander.sfz")
        mixer = audio.Mixer(48000)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True,
                                     error="", set_volume=lambda value: None)
        win._switch = SimpleNamespace(use_preview=True)
        page._reload_piano_sound()
        self.pump(4)
        self.assertEqual(PS.active_name(), "Salamander")
        self.assertEqual(win._prefs.text("sound/set", ""), "Salamander")
        self.assertIn("Salamander", win.preview_sound_combo.currentText())
        self.assertTrue(win._sound_waiting)
        self.assertEqual(win.preview_test_btn.text(), "Wait")
        deadline = time.monotonic() + 30.0
        while mixer.sample_count() < PS.KEY_COUNT and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)
        self.assertTrue(win._sound_waiting)
        win.end_sound_wait()
        self.assertTrue(win.preview_test_btn.isEnabled())
        win.preview_test_btn.click()
        self.assertEqual(mixer.voice_count(), 3)
        caption = win.preview_sound_status.text()
        self.assertIn("Salamander", caption)
        self.assertIn("p60H.wav", caption)

    def test_a_late_tone_result_does_not_end_a_new_sound_wait(self) -> None:
        import practice_ui
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        folder = PS.ensure_folder()
        (folder / "piano.wav").write_bytes(b"fake wav")
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        mixer = audio.Mixer(48000)
        setter = mock.Mock()
        mixer.set_partials = setter
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True,
                                     error="", set_volume=lambda value: None)
        profile = PS.Profile(tuple([1.0] + [0.0] * 19), "piano.wav", 8, 1, 0.9, 3.0)

        class HeldReader:
            def __init__(self, parent=None) -> None:
                self.ready = PS._NoSignal()
                self.failed = PS._NoSignal()

            def start(self, path) -> bool:
                return True

            def cancel(self) -> None:
                pass

        class HeldLoader:
            def __init__(self, mixer, parent=None) -> None:
                self.progress = PS._NoSignal()
                self.ready = PS._NoSignal()
                self.failed = PS._NoSignal()
                self.running = True
                self.done = 0
                self.total = 1
                self.errors: list = []

            def start(self, sample_set) -> bool:
                return True

            def cancel(self) -> None:
                self.running = False

        with mock.patch.object(practice_ui.piano_sound, "SoundReader", HeldReader):
            page._reload_piano_sound()
            held = page._sound_reader
            self.assertIsNotNone(held)
            other = folder / "Other"
            other.mkdir()
            for midi in (45, 57, 69, 81, 93):
                _write_note_wav(other / f"{_note_name(midi)}vH.wav", midi)
            page._rebuild_sound_menu()
            found = next(s for s in PS.find_sample_sets() if s.name == "Other")
            with mock.patch.object(practice_ui.piano_sound, "SampleLoader", HeldLoader):
                page._start_samples(found)
            self.assertTrue(win._sound_waiting)
            self.assertIn("Loading", page.sound_label.text())
            # The tone read from the old choice finishes late: it must change nothing.
            held.ready.emit(profile)
            held.failed.emit("The old file could not be read.")
            setter.assert_not_called()
            self.assertFalse(PS.cache_file().exists())
            self.assertTrue(win._sound_waiting)
            self.assertFalse(win.preview_test_btn.isEnabled())
            self.assertIn("Loading", page.sound_label.text())
            page._sound_loader.cancel()

    def test_a_reload_after_a_restart_loads_a_new_soundfont(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        folder = PS.ensure_folder()
        legacy = folder / "Legacy Grand Piano"
        legacy.mkdir()
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(legacy / f"{_note_name(midi)}vH.wav", midi)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        self.assertIn("Legacy Grand Piano", [s.name for s in win.practice_page._sound_sets])
        self.settings.sync()                      # first launch has saved the names it saw
        _write_sf2(folder / "YDP Grand Piano.sf2")  # dropped in while the app was closed
        win2 = self.make()
        win2.show_initial()
        win2.show_page(1)
        self.pump(4)
        page = win2.practice_page
        self.assertIn("YDP Grand Piano", [s.name for s in page._sound_sets])
        mixer = audio.Mixer(48000)
        win2._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True,
                                      error="", set_volume=lambda value: None)
        win2._switch = SimpleNamespace(use_preview=True)
        page._reload_piano_sound()
        self.pump(4)
        self.assertEqual(PS.active_name(), "YDP Grand Piano")
        deadline = time.monotonic() + 30.0
        while mixer.sample_count() < PS.KEY_COUNT and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)
        self.assertEqual(mixer.sample_set_name(), "YDP Grand Piano")

    def test_an_sfz_added_while_closed_is_picked_by_reload(self) -> None:
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        folder = PS.ensure_folder()
        legacy = folder / "Legacy Grand Piano"
        legacy.mkdir()
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(legacy / f"{_note_name(midi)}vH.wav", midi)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        self.settings.sync()
        _write_sfz(folder / "YDP Grand Piano.sfz")  # dropped in while the app was closed
        win2 = self.make()
        win2.show_initial()
        win2.show_page(1)
        self.pump(4)
        page = win2.practice_page
        self.assertIn("YDP Grand Piano", [s.name for s in page._sound_sets])
        mixer = audio.Mixer(48000)
        win2._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True,
                                      error="", set_volume=lambda value: None)
        win2._switch = SimpleNamespace(use_preview=True)
        page._reload_piano_sound()
        self.pump(4)
        self.assertEqual(PS.active_name(), "YDP Grand Piano")
        deadline = time.monotonic() + 30.0
        while mixer.sample_count() < PS.KEY_COUNT and time.monotonic() < deadline:
            QTest.qWait(25)
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)
        self.assertEqual(mixer.sample_set_name(), "YDP Grand Piano")

    def test_switching_keeps_the_old_bank_until_the_new_one_is_ready(self) -> None:
        import practice_ui
        paths.set_data_dir(self.tmp)
        self.addCleanup(paths.reset)
        self.addCleanup(PS.set_active, PS.STUDIO)
        self._legacy_set(with_cache=True)
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        mixer = audio.Mixer(48000)
        old = array("h", [11] * 80)
        for index in range(PS.KEY_COUNT):
            mixer.set_sample(index, old, 1)
        win._audio = SimpleNamespace(mixer=mixer, running=True, start=lambda: True, error="")
        win._switch = SimpleNamespace(use_preview=True)
        folder = PS.ensure_folder() / "Other"
        folder.mkdir(parents=True, exist_ok=True)
        for midi in (45, 57, 69, 81, 93):
            _write_note_wav(folder / f"{_note_name(midi)}vH.wav", midi)
        page._rebuild_sound_menu()

        class HeldLoader:
            def __init__(self, mixer, parent=None) -> None:
                self.progress = PS._NoSignal()
                self.ready = PS._NoSignal()
                self.failed = PS._NoSignal()
                self.running = True
                self.done = 0
                self.total = 1
                self.errors: list = []

            def start(self, sample_set) -> bool:
                return True

            def cancel(self) -> None:
                self.running = False

        with mock.patch.object(practice_ui.piano_sound, "SampleLoader", HeldLoader):
            found = next(s for s in PS.find_sample_sets() if s.name == "Other")
            page._start_samples(found)
        # While the new set loads, every old key still plays the old sample.
        self.assertEqual(mixer.sample_count(), PS.KEY_COUNT)
        self.assertIs(mixer._samples[24], old)
        self.assertTrue(win._sound_waiting)
        self.assertIn("Loading", win.preview_sound_status.text())
        self.assertFalse(win.preview_test_btn.isEnabled())
        page._sound_loader.cancel()

    def test_test_sound_waits_after_a_switch(self) -> None:
        win = self.make()
        win.show_initial()
        win.show_page(1)
        self.pump(4)
        page = win.practice_page
        win._sound_waiting = True
        try:
            page._test_sound()
            self.assertIn("Wait a moment", page.state_label.text())
        finally:
            win._sound_waiting = False


if __name__ == "__main__":
    unittest.main()
