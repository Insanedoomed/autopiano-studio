"""Phase 3: everything V2 added on top of V1's transport, as a mixin for the main window.

* Preview mode (the sheet plays through the speakers; no key is sent) and the metronome.
* The 3-2-1 count-in, shown on the HUD before the keys start.
* The game-focus guard (pause when the game is not the foreground window).
* Tempo changes and bookmarks stored in the song header (V1 ignores those lines).
* The song analysis numbers, per-song humanize profiles, MIDI import, the tray icon and
  editable global hotkeys.

The Windows-only parts (foreground window, hotkey registration, audio device) are isolated
in ``focus_guard``, ``main.HotkeyManager`` and ``audio``; everything here is ordinary Qt.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

import audio
import engine as eng
import feel
import focus_guard as fguard
import game_profiles
import hotkey_ui
import marks as mark_mod
import midi_ui
import paths
import piano_sound
import profiles as prof
import safety
import song_stats as stats
import tray as tray_mod
from engine import PLAYING, STOPPED

if TYPE_CHECKING:
    from engine import PlaySettings
    from storage import SongData


class Phase3Mixin:
    """The Phase 3 behaviour (the widgets themselves are built in ``phase3_ui``)."""

    # ---- startup ---------------------------------------------------------------

    def setup_phase3(self) -> None:
        """Called once at the end of ``MainWindow.__init__`` (every card exists)."""
        self._marks: list[mark_mod.Mark] = []
        self._focus = fguard.FocusGuard()
        self._custom_profiles = prof.load(self._folder)
        self._profile_items = prof.all_profiles(self._custom_profiles)
        self._games = game_profiles.load(self._folder)
        self._hotkey_preset = self._saved_hotkey_preset()
        self._hotkey_bindings = self._load_bindings(self._hotkey_preset)
        self._hotkey_banner = ""
        self._count_left = 0
        self._counting = False
        self._counted = False
        self._count_action = None
        self._metro_bpm = 0.0
        self._pending_preview: bool | None = None
        self._resume_at: tuple[int, str] | None = None
        self._play_mode = "cursor"
        self._tray = None
        self._sound_waiting = False
        self._phase3_ready = True
        self._engine.guard = self._focus_ok        # checked before every step sends its keys
        self._build_phase3_timers()
        self._restore_phase3()
        self._refresh_profiles()
        self._refresh_marks()
        self._apply_hotkey_bindings()
        self._sync_hotkey_controls()
        self._refresh_game_profiles()
        if not self._safe_mode:
            self._build_tray()
        self._sync_preview_caption()
        self.update_metronome()

    def _build_phase3_timers(self) -> None:
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(False)
        self._count_timer.setInterval(500)
        self._count_timer.timeout.connect(self._count_tick)

        self._resume_timer = QTimer(self)
        self._resume_timer.setInterval(30)               # polls until the old run released its keys
        self._resume_timer.timeout.connect(self._resume_tick)

        self._focus_timer = QTimer(self)
        self._focus_timer.setInterval(100)               # ten looks a second: pause quickly
        self._focus_timer.timeout.connect(self.check_focus)
        self._focus_timer.start()

        self._hotkey_watch = QTimer(self)                # a dead hotkey thread is restarted once
        self._hotkey_watch.setInterval(2000)
        self._hotkey_watch.timeout.connect(self._hotkey_watch_tick)
        if self._hotkeys is not None and getattr(self._hotkeys, "supported", True):
            self._hotkey_watch.start()

        self._hotkey_retry_left = 0
        self._hotkey_retry = QTimer(self)               # a key another program owned is retried
        self._hotkey_retry.setInterval(4000)
        self._hotkey_retry.timeout.connect(self._retry_hotkeys)

        self._preview_audio_warned = False
        self._audio_failures = 0
        self._audio_watch = QTimer(self)                 # a stopped sink looks on but is silent
        self._audio_watch.setInterval(3000)
        self._audio_watch.timeout.connect(self._audio_watch_tick)
        self._audio_watch.start()

        self._sound_wait_timer = QTimer(self)            # short settle after a sound switch
        self._sound_wait_timer.setSingleShot(True)
        self._sound_wait_timer.timeout.connect(self.end_sound_wait)

        self._retro_warm_timer = QTimer(self)            # gentle Retro warm-up after a switch
        self._retro_warm_timer.setSingleShot(True)
        self._retro_warm_timer.setInterval(40)
        self._retro_warm_timer.timeout.connect(self._warm_retro_now)

        self._preview_sync_timer = QTimer(self)          # show another page's sound choice
        self._preview_sync_timer.setSingleShot(True)
        self._preview_sync_timer.timeout.connect(self._sync_preview_sound)

    # ---- sound switch wait -----------------------------------------------------

    def _set_test_buttons_waiting(self, waiting: bool) -> None:
        """Disable Test beside Preview and in Practice while a sound gets ready."""
        page = getattr(self, "practice_page", None)
        buttons = ((getattr(self, "preview_test_btn", None), "Test"),
                   (getattr(page, "sound_test_btn", None), "Test sound"))
        for button, label in buttons:
            if button is None:
                continue
            try:
                button.setEnabled(not waiting)
                button.setText("Wait" if waiting else label)
            except RuntimeError:                     # the window is closing
                pass

    def _hold_sound_wait(self, delay_ms: int = 0) -> None:
        """Block Test and Play; with a delay, wait that long before they work again."""
        timer = getattr(self, "_sound_wait_timer", None)
        if timer is not None:
            timer.stop()
        self._sound_waiting = True
        self._set_test_buttons_waiting(True)
        if delay_ms > 0 and timer is not None:
            timer.start(delay_ms)
        self.update_preview_sound_status()

    def begin_sound_wait(self) -> None:
        """A sound switch started: block Test and Play until it is ready."""
        self._hold_sound_wait()

    def finish_sound_wait(self, delay_ms: int | None = None) -> None:
        """The new sound is ready: wait a moment so old notes fade, then allow Test/Play."""
        delay = piano_sound.SOUND_SETTLE_MS if delay_ms is None else max(0, int(delay_ms))
        if delay <= 0:
            self.end_sound_wait()
            return
        self._hold_sound_wait(delay)

    def end_sound_wait(self) -> None:
        """The settle time is over: Test and Play work again."""
        timer = getattr(self, "_sound_wait_timer", None)
        if timer is not None:
            timer.stop()
        self._sound_waiting = False
        self._set_test_buttons_waiting(False)
        self.update_preview_sound_status()

    def _audio_watch_tick(self) -> None:
        """Reopen a Preview or metronome sink that Windows stopped behind our back."""
        if self._audio is None:
            return
        needed = self.metro_check.isChecked() or (
            self._switch is not None and getattr(self._switch, "use_preview", False))
        if not needed:
            return
        if self._audio.running:
            self._preview_audio_warned = False
            self._audio_failures = 0
            self._audio_watch.setInterval(3000)
            return
        if self._audio.start():
            self._preview_audio_warned = False
            self._audio_failures = 0
            self._audio_watch.setInterval(3000)
            self._set_diag("The audio output was restarted (the device changed).")
        else:
            # A missing device must not be reopened (and reported) every 3 s.
            self._audio_failures = min(6, self._audio_failures + 1)
            self._audio_watch.setInterval(min(60000, 3000 * (2 ** self._audio_failures)))
            if not self._preview_audio_warned:
                self._preview_audio_warned = True
                self._set_diag(self._audio.error or "The audio output stopped; sound is off.")

    def ensure_preview_audio(self) -> bool:
        """Reopen Preview's sink before a run, so its first note is not silent.

        False means Preview is on but the speakers cannot start; the caller must
        not start a silent run (no key would be sent either).  A metronome-only
        failure is not fatal: the keys can still play.
        """
        if self._audio is None or self._switch is None:
            return True
        if not getattr(self._switch, "use_preview", False):
            if not self.metro_check.isChecked() or self._audio.running:
                return True
        if self._audio.running:
            return True
        if self._audio.start():
            self._preview_audio_warned = False
            self._audio_failures = 0
            self._audio_watch.setInterval(3000)
            return True
        return False

    def _ensure_sound_bank(self, name: str) -> tuple[bool, str]:
        """Make sure every key of the chosen set has its recorded key.

        Returns ``(True, "")`` when all 61 keys are ready, else ``(False, message)``
        with what to do.  Preview and the Test chord share this one rule, so a
        chosen key set can never quietly play the Retro synth instead.
        """
        if name == piano_sound.STUDIO or self._audio is None:
            return True, ""
        mixer = self._audio.mixer
        counter = getattr(mixer, "sample_count", None)

        def loaded_keys() -> int:
            return int(counter()) if callable(counter) else 0

        namer = getattr(mixer, "sample_set_name", None)

        def bank_name() -> str:
            try:
                return str(namer() or "") if callable(namer) else ""
            except Exception:
                return ""

        def ready_bank() -> bool:
            # 61 keys of some other sound must never count as the chosen sound.
            return loaded_keys() >= piano_sound.KEY_COUNT and bank_name() in ("", name)

        if ready_bank():
            return True, ""
        loader = piano_sound.active_loader()
        if loader is not None and getattr(loader, "running", False):
            return False, (f"Loading {name}... It is ready when all "
                           f"{piano_sound.KEY_COUNT} keys are loaded. Try again in a moment.")
        found = next((s for s in piano_sound.find_sample_sets() if s.name == name), None)
        keys_now = loaded_keys()
        if found is not None and (keys_now == 0 or keys_now >= piano_sound.KEY_COUNT):
            try:
                piano_sound.load_sample_cache(mixer, found)
            except Exception:
                pass
            if ready_bank():
                return True, ""
            page = getattr(self, "practice_page", None)
            starter = getattr(page, "_start_samples", None)
            if callable(starter):
                starter(found)                       # the page shows the progress
                if ready_bank():
                    return True, ""
                return False, (f"Loading {name}... Try again when all "
                               f"{piano_sound.KEY_COUNT} keys are ready.")
        return False, (f"{name} has {loaded_keys()} of {piano_sound.KEY_COUNT} keys. "
                       f"Open Practice > Learning aids > Piano sound > Reload, then try again. "
                       f"Preview never falls back to Retro.")

    def preview_ready(self) -> bool:
        """Audio and sound check before a run; a Preview run with the wrong sound is canceled."""
        if not self.ensure_preview_audio():
            if self._switch is None or not getattr(self._switch, "use_preview", False):
                return True                              # only the silent metronome is affected
            error = self._audio.error if self._audio is not None else ""
            self._set_diag((error + " " if error else "") +
                           "Preview is on but the speakers are not available; no keys were sent.")
            return False
        if self._switch is None or not getattr(self._switch, "use_preview", False):
            return True
        if self._audio is None:
            return True
        if getattr(self, "_sound_waiting", False):
            self._set_diag("Sound changed. Wait a moment, then press Play.")
            self.update_preview_sound_status()
            return False
        name = piano_sound.active_name()
        if name == piano_sound.STUDIO:
            return True
        ready, message = self._ensure_sound_bank(name)
        if ready:
            return True
        self._set_diag(message)
        self.update_preview_sound_status()
        return False

    def _restore_phase3(self) -> None:
        """Restore the switches saved by the last run (never while a run is playing)."""
        self.focus_target.setText(self._prefs.text("focus/target"))
        self.volume_slider.setValue(self._saved_volume())
        self.count_check.setChecked(self._prefs.flag("play/count_in"))
        self.focus_check.setChecked(self._prefs.flag("focus/enabled"))
        self._silent(self.preview_check,
                     lambda: self.preview_check.setChecked(self._prefs.flag("audio/preview")))
        self.metro_check.setChecked(self._prefs.flag("audio/metronome"))
        self._restore_metronome_beats()
        # The switch is restored without its toggled signal, so apply the saved route
        # too: otherwise the card says "Preview on" while the first run still sends
        # keys to the game, and the first F2 press seems to do nothing.
        if self._switch is not None:
            self._switch.use_preview = bool(self.preview_check.isChecked())
        self.refresh_focus_hint()

    def _saved_volume(self) -> int:
        """The saved Preview volume (a hand-edited ini never stops the app from starting)."""
        try:
            return min(100, max(0, int(float(self._prefs.text("audio/volume", "70") or 70))))
        except (TypeError, ValueError):
            return 70

    # ---- preview + metronome -----------------------------------------------------

    def _restore_metronome_beats(self) -> None:
        """Restore the saved beats per bar (2/4, 3/4, 4/4 ...)."""
        spin = getattr(self, "beats_spin", None)
        if spin is None:
            return
        try:
            value = int(float(self._prefs.text("audio/beats_per_bar", "4") or 4))
        except (TypeError, ValueError):
            value = 4
        self._silent(spin, lambda: spin.setValue(max(spin.minimum(), min(spin.maximum(), value))))

    def _metro_beats(self) -> int:
        """The configured beats per bar (4 when the control is not built yet)."""
        spin = getattr(self, "beats_spin", None)
        return max(1, min(12, int(spin.value()))) if spin is not None else 4

    def on_metronome_beats(self, value: int) -> None:
        """The metronome's bar length changed: save it and use it now."""
        value = max(1, min(12, int(value)))
        self._prefs.set_text("audio/beats_per_bar", str(value))
        if self._audio is not None and self.metro_check.isChecked():
            bpm = self._metro_bpm or self._bpm_for(self._settings_from_ui().delay_ms)
            self._audio.mixer.set_metronome(True, bpm, value)
        self._set_diag(f"Metronome: {value} beat" + ("s" if value != 1 else "") + " per bar")

    def _sync_preview_caption(self) -> None:
        """Show Preview's state on the header strip, on every page."""
        check = getattr(self, "preview_check", None)
        strip = getattr(self, "chip_box", None)
        if check is not None and strip is not None and hasattr(strip, "set_caption"):
            strip.set_caption("preview", "Preview on" if check.isChecked() else "Preview")

    # ---- the sound Preview plays ----------------------------------------------

    def _sync_preview_sound(self) -> None:
        """List the built-in piano and every key folder, and show the active one."""
        combo = getattr(self, "preview_sound_combo", None)
        if combo is None:
            return
        try:
            self._preview_sound_busy = True
            try:
                combo.clear()
                combo.addItem("Retro", piano_sound.STUDIO)
                for found in piano_sound.find_sample_sets():
                    combo.addItem(found.name, found.name)
                index = combo.findData(piano_sound.active_name())
                combo.setCurrentIndex(index if index >= 0 else 0)
            finally:
                self._preview_sound_busy = False
            self.update_preview_sound_status()
        except RuntimeError:
            pass                                  # the window closed while the update waited

    def update_preview_sound_status(self, message: str = "") -> None:
        """Say, on the Play page, which sound Preview plays and how far a load is."""
        label = getattr(self, "preview_sound_status", None)
        if label is None:
            return
        name = piano_sound.active_name()
        mixer = getattr(getattr(self, "_audio", None), "mixer", None)
        counter = getattr(mixer, "sample_count", None)
        count = int(counter()) if callable(counter) else 0
        loader = piano_sound.active_loader()
        if loader is None or not getattr(loader, "running", False):
            loader = getattr(getattr(self, "practice_page", None), "_sound_loader", None)
        loading = loader is not None and getattr(loader, "running", False)
        if loading or (not count and name != piano_sound.STUDIO):
            text = f"Loading {name}... Preview waits for all {piano_sound.KEY_COUNT} keys."
        elif name == piano_sound.STUDIO:
            text = "Preview uses Retro."
        else:
            text = f"Preview uses {name} ({count} of {piano_sound.KEY_COUNT} keys)."
        if message:
            text = f"{message} {text}"
        if getattr(self, "_pending_start", None) is not None:
            shown = "Retro" if name == piano_sound.STUDIO else name
            text = f"Preparing {shown}... The run starts when its keys are ready."
        if getattr(self, "_sound_waiting", False):
            text = (f"{text} Wait for the keys before Test or Play." if loading
                    else f"{text} Wait a moment, then press Test or Play.")
        label.setText(text)
        label.setVisible(bool(text))

    def warm_retro_soon(self) -> None:
        """Warm the Test chords and the open sheets gently after a tone change.

        The settle wait after a sound switch gives the background worker a head
        start, so Test and the first Play press answer at once instead of
        building several notes on the window thread.
        """
        timer = getattr(self, "_retro_warm_timer", None)
        if timer is not None:
            timer.start()

    def _warm_retro_now(self) -> None:
        mixer = getattr(getattr(self, "_audio", None), "mixer", None)
        warmer = getattr(mixer, "warm_keys_async", None)
        if not callable(warmer) or piano_sound.active_name() != piano_sound.STUDIO:
            return
        # Test chord first, then the open sheets, capped so a huge sheet does
        # not keep the background busy for many seconds without a Play press.
        texts = ["".join(eng.CHROMATIC[i] for i in audio.TEST_KEYS
                          if 0 <= i < len(eng.CHROMATIC))]
        editor = getattr(self, "editor", None)
        if editor is not None:
            texts.append(editor.toPlainText())
        sheet = getattr(getattr(self, "practice_page", None), "sheet_edit", None)
        if sheet is not None:
            texts.append(sheet.toPlainText())
        valid = set(eng.CHROMATIC)
        chars = list(dict.fromkeys(
            ch for text in texts for ch in text if ch in valid))[:18]
        if not chars:
            return
        try:
            warmer("".join(chars))
        except Exception:
            pass

    def on_sound_changed(self, _name: str = "") -> None:
        """Another page picked a sound: show it here after the picker's signal returns."""
        timer = getattr(self, "_preview_sync_timer", None)
        if timer is None:
            self._sync_preview_sound()
        else:
            timer.start()

    def _preview_says(self, text: str) -> None:
        """Show the same message on the Preview card and on the header strip."""
        self.preview_sound_status.setText(text)
        self.preview_sound_status.setVisible(True)
        self._set_diag(text)

    def on_preview_test(self) -> None:
        """Play a short chord through the Preview path and name the key samples it used."""
        if self._audio is None:
            self._set_diag("Test chord: the audio output is not available.")
            return
        if getattr(self, "_sound_waiting", False):
            self._preview_says("Sound changed. Wait a moment, then press Test.")
            return
        stopped = (self._engine.state != STOPPED
                   or getattr(self, "_pending_start", None) is not None)
        if stopped:
            self.stop()          # the test chord is a standalone sound
        self.cancel_count_in()
        if not self._audio.running and not self._audio.start():
            error = (getattr(self._audio, "error", "") or "").strip()
            self._set_diag(f"Test chord: {error}" if error
                           else "Test chord: the speakers are not available.")
            return
        mixer = self._audio.mixer
        name = piano_sound.active_name()
        ready, message = self._ensure_sound_bank(name)
        if not ready:
            self._preview_says(message)
            return
        setter = getattr(self._audio, "set_volume", None)
        if callable(setter):
            setter(self.volume_slider.value() / 100.0)
        chord = "".join(eng.CHROMATIC[i] for i in (24, 28, 31))   # C4 E4 G4, a middle chord
        backend = audio.SynthBackend(mixer)
        backend.set_note_seconds(1.0)
        for key in chord:
            backend.key_down(key)
        title = "Retro (the built-in piano)"
        if name != piano_sound.STUDIO:
            found = next((s for s in piano_sound.find_sample_sets() if s.name == name), None)
            layer = mixer.sample_layer(eng.CHROMATIC.index(chord[0]))
            layer_text = "soft (L)" if layer == "soft" else "loud (H)"
            names: list[str] = []
            if found is not None:
                for key in chord:
                    index = eng.CHROMATIC.index(key)
                    soft = mixer.sample_layer(index) == "soft"
                    label = found.sample_label(index, soft=soft)
                    if label and label not in names:
                        names.append(label)
            title = (f"{name}, {layer_text} samples {', '.join(names)}" if names
                     else f"{name}, {layer_text} keys")
        message = ("Run stopped. " if stopped else "") + f"Test chord C E G: {title}."
        self._preview_says(message)

    def on_preview_sound(self, index: int) -> None:
        """The Preview card's picker: Preview and Practice use this sound."""
        if getattr(self, "_preview_sound_busy", False) or index < 0:
            return
        name = self.preview_sound_combo.itemData(index)
        page = getattr(self, "practice_page", None)
        if isinstance(name, str) and page is not None:
            if self._engine.state != STOPPED:
                # A new bank clears the live keys while it loads. Stop the run so no
                # note can fall back to the Retro synth in the middle of the song.
                self.stop()
                self._set_diag("Sound changed: the run stopped. Press Play to hear it.")
            page.choose_sound(name)

    def on_preview_sound_folder(self) -> None:
        """Open the sound folder from the Preview card."""
        page = getattr(self, "practice_page", None)
        opener = getattr(page, "_open_sound_folder", None)
        if callable(opener):
            opener()
            return
        piano_sound.ensure_folder()
        paths.open_folder(piano_sound.folder())

    def on_preview_sound_reload(self) -> None:
        """Read Piano_Sound again from the Preview card (new fonts load at once)."""
        page = getattr(self, "practice_page", None)
        reloader = getattr(page, "_reload_piano_sound", None)
        if callable(reloader):
            reloader()
        else:
            self._sync_preview_sound()

    def on_preview(self, on: bool) -> None:
        """Preview mode: the sheet plays as sound through the speakers (no key is sent)."""
        self._prefs.set_flag("audio/preview", on)
        self._sync_preview_caption()
        self.cancel_pending_start()
        if self._engine.state != STOPPED:
            # No key may change hands in the middle of a step.  Stop the run once and
            # apply the switch as soon as it has released its keys, instead of making
            # the user click the switch off and on again.
            self._pending_preview = bool(on)
            self._set_diag("Stopping the run; Preview switches when the keys are released.")
            self.stop()
            return
        if self._audio is None or self._switch is None:
            if on:
                self._silent(self.preview_check, lambda: self.preview_check.setChecked(False))
                self._prefs.set_flag("audio/preview", False)
                self._sync_preview_caption()
                self._set_diag("Preview needs the audio output (QtMultimedia); keys still work.")
            return
        if on:
            self._switch.use_preview = True
            if self._audio.running or self._audio.start():
                self._preview_audio_warned = False
                self._audio_failures = 0
                self._audio_watch.setInterval(3000)
                self._set_diag("Preview on: the sheet plays through the speakers, no key is sent")
            else:
                # Keep the user's choice: a missing device is often temporary, and
                # the watchdog must still see that Preview wants sound.  No key is
                # sent either way, so this is safe; the message says what happened.
                self._set_diag((self._audio.error or "The audio output could not start.")
                               + " Preview stays on and retries.")
            self.refresh_focus_hint()
        else:
            self._switch.use_preview = False
            self._audio.mixer.all_off()
            if not self.metro_check.isChecked():
                self._audio.stop()
            self._set_diag("Preview off: the keys go to the game again")
            self.refresh_focus_hint()

    def on_metronome(self, on: bool) -> None:
        """The metronome clicks one beat per beat; it needs Preview (the audio output)."""
        if self._engine.state != STOPPED:
            self._silent(self.metro_check, lambda: self.metro_check.setChecked(not on))
            self._prefs.set_flag("audio/metronome", not on)
            self._set_diag("Stop the run first: the metronome may only switch while stopped.")
            return
        self._prefs.set_flag("audio/metronome", on)
        if self._audio is None:
            if on:
                self._silent(self.metro_check, lambda: self.metro_check.setChecked(False))
                self._set_diag("The metronome needs Preview (the audio output).")
            return
        if on and not self.preview_check.isChecked():
            self.preview_check.setChecked(True)      # sound needs the output running
        if not on and self._audio.running and not self.preview_check.isChecked():
            self._audio.stop()
        self.update_metronome()
        self._set_diag("Metronome on" if on else "Metronome off")

    def _bpm_for(self, delay_ms: float) -> float:
        """The click loop's BPM for a step delay at the current beat division."""
        return eng.ms_to_bpm(max(1.0, delay_ms), int(self.div_combo.currentText()))

    def restart_metronome(self) -> None:
        """Line the metronome's phase up with the start of a run."""
        if self._audio is not None and self._audio.running and self.metro_check.isChecked():
            info = getattr(self, "_play_info", None)
            plan = getattr(info, "plan", None) if info is not None else None
            delays = getattr(plan, "step_delay_ms", ()) if plan is not None else ()
            self._metro_bpm = self._bpm_for(delays[0] if delays else self._settings_from_ui().delay_ms)
            self._audio.mixer.set_metronome(True, self._metro_bpm, self._metro_beats())
            self._audio.mixer.restart_metronome()

    def metro_follow(self, step) -> None:
        """Keep the clicks at the tempo of the step being played, tempo marks included."""
        if self._audio is None or not self.metro_check.isChecked():
            return
        bpm = self._bpm_for(step.delay_ms)
        if abs(bpm - self._metro_bpm) > 0.05:            # only when a tempo change was crossed
            self._metro_bpm = bpm
            self._audio.mixer.set_metronome(True, bpm, self._metro_beats())

    def update_metronome(self) -> None:
        """Keep the metronome in step with the Tempo card (called on every tempo change)."""
        if not getattr(self, "_phase3_ready", False) or self._audio is None:
            return
        if self._engine.state != STOPPED:
            return                                       # a run's own marks drive the clicks
        bpm = self._bpm_for(self._settings_from_ui().delay_ms)
        self._metro_bpm = bpm
        self._audio.mixer.set_metronome(self.metro_check.isChecked(), bpm, self._metro_beats())

    def on_volume(self, value: int) -> None:
        """The Preview / metronome volume (0-100)."""
        if self._audio is not None:
            self._audio.set_volume(value / 100.0)
        if getattr(self, "_phase3_ready", False):
            self._prefs.set_text("audio/volume", str(int(value)))

    # ---- count-in ----------------------------------------------------------------

    def on_count_in(self, on: bool) -> None:
        self._prefs.set_flag("play/count_in", on)

    def cancel_count_in(self) -> None:
        """Cancel a running count-in: Stop, Panic and starting another run all do."""
        self._count_timer.stop()
        self._counting = False
        self._counted = False
        self._count_action = None
        self._hud.set_count_in(0)

    def count_in_pending(self) -> bool:
        """True while a 3-2-1 is running: a second start is ignored, never stacked."""
        return self._counting

    def start_count_in(self, action=None) -> bool:
        """3-2-1 on the HUD, then ``action`` starts (the default is Play).

        Play, queue playback and *From cursor / Selection / Loop A-B* all go through
        here, so the count-in happens before any of them. Stop cancels it.
        """
        self.cancel_resume()                            # a new start beats a pending restart
        if self._counting or self._counted or self._engine.state != STOPPED:
            return False
        if not self.count_check.isChecked() or not self._hud.isVisible():
            return False
        self._counting = True
        self._count_left = 3
        self._count_action = action or getattr(self, "_play_now", self.play)
        self._hud.set_count_in(3)
        self._count_timer.start()
        return True

    def _count_tick(self) -> None:
        self._count_left -= 1
        if self._count_left > 0:
            self._hud.set_count_in(self._count_left)
            return
        self._count_timer.stop()
        self._hud.set_count_in(0)
        self._counting = False
        action = self._count_action or getattr(self, "_play_now", self.play)
        self._count_action = None
        self._counted = True                       # the action's own start will not count again
        try:
            action()
        finally:
            self._counted = False

    # ---- game-focus guard ----------------------------------------------------------

    def on_focus_settings(self, *_args) -> None:
        """Save the guard's switch and the window title it waits for."""
        on = self.focus_check.isChecked()
        target = self.focus_target.text().strip()
        self._focus.enabled = on
        self._focus.target = target
        self._prefs.set_flag("focus/enabled", on)
        self._prefs.set_text("focus/target", target)
        self.refresh_focus_hint()
        if on and not target:
            self._set_diag("Type part of the game window title (or use Pick window).")

    def refresh_focus_hint(self) -> None:
        """The Game focus card says whether the keys are protected right now."""
        row = getattr(self, "focus_row", None)
        if row is None:
            return
        on = self.focus_check.isChecked()
        preview = getattr(self, "_switch", None) is not None and self._switch.use_preview
        if preview:
            text = "Preview is on: it keeps playing; Game focus only applies to keys."
        elif not on:
            text = "Off: the notes go to whichever window has focus. Pick the game to pause instead."
        elif not self.focus_target.text().strip():
            text = "Pick the game window: until then a run pauses instead of typing."
        else:
            text = "Keys stop as soon as it notices and the held note is released; it resumes when " \
                   "you click back."
        row.hint.setText(text)
        row.hint.setVisible(True)

    def check_focus(self) -> None:
        """Pause when the game is not the foreground window, resume when it is back."""
        if not getattr(self, "_phase3_ready", False):
            return
        self._focus.enabled = self.focus_check.isChecked()
        self._focus.target = self.focus_target.text()
        if self._switch is not None and self._switch.use_preview:
            return                                       # Preview sends no key: keys only
        if self._focus.enabled and not self._focus.target.strip():
            if self._engine.state == eng.PLAYING:         # switched on but no window picked
                self._focus.guard_paused = True
                self._engine.set_paused(True)
            if self._focus.guard_paused:
                self._set_diag("Paused: pick the game window for Game focus (or switch it off).")
            return
        action = self._focus.check(self._engine.state)
        if action == fguard.PAUSE:
            self._engine.set_paused(True)
            self._set_diag("Paused: the game is not the focused window")
        elif action == fguard.RESUME:
            self._engine.set_paused(False)
            if self._focus.enabled and self._focus.target.strip():
                self._set_diag("Resumed: the game is focused again")
            else:
                self._set_diag("Resumed: Game focus is off again")
        elif self._focus.guard_paused and self._engine.state == eng.PAUSED:
            self._set_diag("Paused: the game is not the focused window")   # the key hook paused it

    def _focus_ok(self) -> bool:
        """Engine guard (playback thread): may this key be sent right now?

        Checked before every key, so after the game loses the focus the rest of the chord is
        dropped and no note is typed into the clicked window. No Qt widget is touched here.
        """
        if self._engine.state != PLAYING:
            return True
        if self._switch is not None and self._switch.use_preview:
            return True                                    # Preview sends no key: keys only
        if not self._focus.enabled:
            return True
        if not self._focus.target.strip():
            self._focus.guard_paused = True
            self._engine.set_paused(True)                  # switched on but no window picked
            return False
        if self._focus.check(PLAYING) != fguard.PAUSE:
            return True
        self._engine.set_paused(True)                  # the UI's 100 ms check shows the message
        return False

    def pick_focus_window(self) -> None:
        """Pick the game window by part of its title."""
        titles = fguard.list_window_titles()
        if not titles:
            self._set_diag("No window titles were found (this needs Windows).")
            return
        title, ok = QInputDialog.getItem(self, "Game focus",
                                          "Pause unless this window is focused:", titles, 0, False)
        if ok and title:
            self.focus_target.setText(title.strip())
            self.on_focus_settings()
            self._check_admin_hint()      # warn now, not only on the first Play

    # ---- tempo changes and bookmarks -------------------------------------------------

    def _mark_offset(self) -> int:
        """The text cursor's position; a selection marks the start of the selection."""
        cur = self.editor.textCursor()
        return max(0, cur.selectionStart() if cur.hasSelection() else cur.position())

    def tempo_at(self, offset: int) -> float:
        """The BPM in effect at ``offset`` (the last tempo change, or the base BPM)."""
        before = [m for m in mark_mod.tempos(getattr(self, "_marks", ())) if m.offset <= offset]
        return before[-1].bpm if before else self.bpm_spin.value()

    def _step_number(self, offset: int) -> int:
        """The 1-based step a character offset falls in, using the sheet's space reading."""
        return mark_mod.step_index_at(self.editor.toPlainText(), offset,
                                      self.space_check.isChecked()) + 1

    def _sync_tempo_here(self) -> None:
        """Keep the Tempo card's cursor BPM in step with the cursor and the marks."""
        spin = getattr(self, "tempo_here", None)
        if spin is None or not getattr(self, "_phase3_ready", False):
            return
        self._silent(spin, lambda: spin.setValue(self.tempo_at(self._mark_offset())))

    def _at_a_step(self, offset: int) -> bool:
        """True when a tempo change at ``offset`` would affect a real step (not past the end)."""
        text = self.editor.toPlainText()
        starts = mark_mod.token_starts(text, self.space_check.isChecked())
        return bool(starts) and mark_mod.step_index_at(text, offset,
                                                       self.space_check.isChecked()) < len(starts)

    def add_tempo_mark(self) -> None:
        """A tempo change at the text cursor, using the BPM shown for that spot."""
        spin = getattr(self, "tempo_here", None)
        bpm = spin.value() if spin is not None else self.bpm_spin.value()
        offset = self._mark_offset()
        if not self._at_a_step(offset):
            self._set_diag("Put the cursor on a note (not after the last one) to add a tempo change.")
            return
        self._marks = mark_mod.normalize([*self._marks, mark_mod.tempo(offset, bpm)],
                                          len(self.editor.toPlainText()))
        self._after_marks(f"Tempo change at step {self._step_number(offset)}: {bpm:g} BPM "
                          "(saved with the song)", select=offset)

    def add_bookmark(self) -> None:
        """A named place in the sheet, at the text cursor."""
        label, ok = QInputDialog.getText(self, "Bookmark", "Name this place in the sheet:")
        if not ok:
            return
        offset = self._mark_offset()
        self._marks = mark_mod.normalize([*self._marks, mark_mod.bookmark(offset, label)],
                                          len(self.editor.toPlainText()))
        self._after_marks(f"Bookmark at step {self._step_number(offset)}", affects_playback=False)

    def remove_bookmark(self) -> None:
        """Remove the bookmark selected in the Bookmarks card (tempo changes stay)."""
        row = self.marks_list.currentRow()
        bookmarks = mark_mod.bookmarks(self._marks)
        if not (0 <= row < len(bookmarks)):
            self._set_diag("Select a bookmark in the list to remove it.")
            return
        offset = bookmarks[row].offset
        self._marks = [m for m in self._marks
                       if not (m.kind == mark_mod.BOOKMARK and m.offset == offset)]
        self._after_marks(f"Removed the bookmark at step {self._step_number(offset)}",
                          affects_playback=False)

    def remove_tempo_mark(self) -> None:
        """Remove the tempo change selected in the Tempo card (bookmarks stay)."""
        row = self.tempo_marks_list.currentRow()
        tempos = mark_mod.tempos(self._marks)
        if not (0 <= row < len(tempos)):
            self._set_diag("Select a tempo change in the list to remove it.")
            return
        offset = tempos[row].offset
        self._marks = [m for m in self._marks
                       if not (m.kind == mark_mod.TEMPO and m.offset == offset)]
        self._after_marks(f"Removed the tempo change at step {self._step_number(offset)}")

    def _on_tempo_mark_selected(self, _row: int) -> None:
        """Show the selected tempo change in the edit controls."""
        self._update_tempo_controls()

    def _on_tempo_mark_bpm(self, bpm: float) -> None:
        """Edit the BPM of the selected tempo change in place."""
        row = self.tempo_marks_list.currentRow()
        tempos = mark_mod.tempos(self._marks)
        if not (0 <= row < len(tempos)):
            return
        target = tempos[row]
        self._marks = mark_mod.normalize([
            mark_mod.tempo(m.offset, bpm) if (m.kind == mark_mod.TEMPO and m.offset == target.offset)
            else m for m in self._marks], len(self.editor.toPlainText()))
        self._after_marks(f"Tempo change at step {self._step_number(target.offset)} is now "
                          f"{bpm:g} BPM", select=target.offset)

    def go_to_tempo_mark(self) -> None:
        """Put the editor cursor on the selected tempo change."""
        row = self.tempo_marks_list.currentRow()
        tempos = mark_mod.tempos(self._marks)
        if not (0 <= row < len(tempos)):
            return
        target = tempos[row]
        self.editor.set_cursor(target.offset)
        self.editor.setFocus()
        self._sync_tempo_here()
        self._set_diag(f"Moved to the tempo change at step {self._step_number(target.offset)}: "
                       f"{target.bpm:g} BPM")

    def _after_marks(self, message: str, select: int | None = None,
                     affects_playback: bool = True) -> None:
        self._refresh_marks(select)
        self._recalc_stats()
        if affects_playback:
            self.restart_from_marks()                  # a tempo changed mid-run is heard at once
        self._set_diag(message)

    def restart_from_marks(self) -> None:
        """A mark changed during a run: carry on from the step being played at the new tempo."""
        info = getattr(self, "_play_info", None)
        plan = getattr(self, "_plan", None)
        step = getattr(getattr(self, "_clock", None), "step", None)
        if info is None or plan is None or step is None or not info.from_editor:
            return                                     # queue tracks pick the marks up next track
        if self._engine.state == STOPPED or not plan.steps:
            return
        idx = min(max(step.index, 0), len(plan.steps) - 1)
        self._resume_at = (plan.steps[idx].src_start + self._play_offset, self._play_mode)
        self._engine.stop()                            # the keys are released; the timer restarts
        self._resume_timer.start()
        self._set_diag("Marks changed: carrying on from here at the new tempo.")

    def _resume_tick(self) -> None:
        if self._resume_at is None:
            self._resume_timer.stop()
            return
        if self._engine.state != STOPPED:
            return                                     # the old run is still releasing its keys
        pos, mode = self._resume_at
        self._resume_at = None
        self._resume_timer.stop()
        if mode == "cursor":
            self.editor.set_cursor(pos)
        self._play_from_now(mode)

    def cancel_resume(self) -> None:
        """Stop (or a new start) drops a pending restart after a mark change."""
        self._resume_at = None
        self._resume_timer.stop()

    def _refresh_marks(self, select: int | None = None) -> None:
        """Rebuild the Studio bookmark list and the Tempo card's tempo-change list."""
        if not getattr(self, "marks_list", None):
            return
        text = self.editor.toPlainText()
        starts = mark_mod.token_starts(text, self.space_check.isChecked())
        step_at = lambda off: bisect_left(starts, off) + 1  # noqa: E731 - one pass for every mark
        current = self.marks_list.currentRow()
        bookmarks = mark_mod.bookmarks(self._marks)
        self.marks_list.clear()
        for mark in bookmarks:
            self.marks_list.addItem(f"{mark.label}  \u00b7  step {step_at(mark.offset)}")
        self.marks_list.setCurrentRow(current if 0 <= current < len(bookmarks)
                                     else (len(bookmarks) - 1 if bookmarks else -1))

        if not getattr(self, "tempo_marks_list", None):
            return
        current = self.tempo_marks_list.currentRow()
        tempos = mark_mod.tempos(self._marks)
        self.tempo_marks_list.blockSignals(True)
        self.tempo_marks_list.clear()
        for mark in tempos:
            self.tempo_marks_list.addItem(f"{mark.bpm:g} BPM  \u00b7  step "
                                          f"{step_at(mark.offset)}")
        if select is not None:
            row = next((i for i, m in enumerate(tempos) if m.offset == select), -1)
        else:
            row = current if 0 <= current < len(tempos) else (len(tempos) - 1 if tempos else -1)
        self.tempo_marks_list.setCurrentRow(row)
        self.tempo_marks_list.blockSignals(False)
        self._update_tempo_controls()
        self._sync_tempo_here()
        self._tab_marks[self._tab_index] = list(self._marks)
        self._remember_marks(text)

    def _update_tempo_controls(self) -> None:
        """Enable the Tempo card's selected-change controls only when one is selected."""
        if not getattr(self, "tempo_marks_list", None):
            return
        tempos = mark_mod.tempos(self._marks)
        row = self.tempo_marks_list.currentRow()
        has = 0 <= row < len(tempos)
        self.tempo_empty.setVisible(not tempos)
        self.tempo_marks_list.setVisible(bool(tempos))
        self.tempo_edit_box.setVisible(bool(tempos))
        for widget in (self.tempo_mark_bpm, self.tempo_go_btn, self.tempo_remove_btn):
            widget.setEnabled(has)
        if has:
            self._silent(self.tempo_mark_bpm, lambda: self.tempo_mark_bpm.setValue(tempos[row].bpm))

    def _tempo_changes(self) -> tuple[tuple[int, int], ...]:
        """``PlaySettings.tempo_changes`` from the tempo marks (base delay per offset)."""
        div = int(self.div_combo.currentText())
        return mark_mod.tempo_changes_for(getattr(self, "_marks", ()), div)

    def slice_settings(self, start: int = 0, end: int | None = None) -> "PlaySettings":
        """The UI settings with only the tempo marks inside ``start``..``end`` (a part of the sheet)."""
        st = self._settings_from_ui()
        marks = getattr(self, "_marks", ())
        if not marks:
            return st
        div = int(self.div_combo.currentText())
        return replace(st, tempo_changes=mark_mod.tempo_changes_for(marks, div, start, end))

    # ---- save / load extras ----------------------------------------------------------

    def _humanize_toggles(self) -> list:
        return [self.human_check, self.chord_check, self.fatigue_check]

    def song_extras(self) -> dict[str, str]:
        """The header extras V2 adds (V1 ignores them when it loads the file).

        Only a custom profile is written: the V1 presets are matched from the values
        again when the file loads, so a default save needs no ``profile:`` line.
        """
        toggles = tuple(check.isChecked() for check in self._humanize_toggles())
        found = prof.match(self._profile_items, self.human_spin.value(), self.strum_spin.value(),
                           toggles)
        name = found.name if found is not None and not found.builtin else None
        extras = prof.to_extras({}, name, toggles)
        swing = getattr(self, "swing_spin", None)
        if swing is not None and swing.value() > 0:
            extras["swing"] = f"{swing.value():g}"
        return mark_mod.to_extras(extras, self._marks)

    def apply_song_extras(self, song: "SongData") -> None:
        """Marks and the per-song humanize profile from a loaded song's header."""
        self._marks = mark_mod.normalize(song.display_marks(),
                                          len(self.editor.toPlainText()))
        self._refresh_marks()
        swing = getattr(self, "swing_spin", None)
        if swing is not None:
            value = round(feel.swing_percent(song.extras.get("swing", 0)))
            self._silent(swing, lambda: swing.setValue(value))
            swing.setEnabled(self._mode == "ms")
            self._tab_swing[self._tab_index] = value
        name, toggles = prof.from_extras(song.extras)
        if toggles is not None:
            for check, on in zip(self._humanize_toggles(), toggles):
                self._silent(check, lambda c=check, o=on: c.setChecked(o))
        self._refresh_profiles(name)
        self._recalc_stats()                          # the Analysis card follows the new marks

    # ---- per-song humanize profiles -----------------------------------------------------

    def _refresh_profiles(self, selected: str = "") -> None:
        """List the built-in and custom profiles in the Studio combo."""
        if not getattr(self, "profile_combo", None):
            return
        self._profile_items = prof.all_profiles(self._custom_profiles)
        names = [p.name for p in self._profile_items] + [prof.CUSTOM]
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(names)
        if not selected:
            toggles = tuple(check.isChecked() for check in self._humanize_toggles())
            found = prof.match(self._profile_items, self.human_spin.value(), self.strum_spin.value(),
                               toggles)
            selected = found.name if found else prof.CUSTOM
        index = next((i for i, name in enumerate(names) if name.casefold() == selected.casefold()),
                     len(names) - 1)
        self.profile_combo.setCurrentIndex(index)
        self.profile_combo.blockSignals(False)

    def apply_profile(self, index: int) -> None:
        """A profile preset changes the humanize / strum values and its own switches."""
        items = getattr(self, "_profile_items", ())
        if not (0 <= index < len(items)):
            return
        profile = items[index]
        self.human_spin.setValue(profile.humanize_ms)
        self.strum_spin.setValue(profile.strum_ms)
        if profile.toggles is not None:
            for check, on in zip(self._humanize_toggles(), profile.toggles):
                check.setChecked(on)
        self._recalc_stats()

    def save_profile(self) -> None:
        """Save the current humanize values (and switches) as a named profile."""
        name, ok = QInputDialog.getText(self, "Save profile", "Name for this humanize profile:")
        if not ok:
            return
        problem = prof.name_error(name)
        if problem:
            QMessageBox.warning(self, "Save profile", problem)
            return
        clean = name.strip()
        toggles = tuple(check.isChecked() for check in self._humanize_toggles())
        self._custom_profiles = [p for p in self._custom_profiles
                                 if p.name.casefold() != clean.casefold()]
        self._custom_profiles.append(prof.Profile(clean, self.human_spin.value(),
                                                   self.strum_spin.value(), toggles))
        try:
            prof.save(self._folder, self._custom_profiles)
        except OSError as exc:
            self._set_diag(f"Could not save the profile: {exc}")
            return
        self._refresh_profiles(clean)
        self._set_diag(f"Profile '{clean}' saved")

    def delete_profile(self) -> None:
        """Delete the selected custom profile (built-in ones cannot be deleted)."""
        index = self.profile_combo.currentIndex()
        if not (0 <= index < len(self._profile_items)):
            return
        profile = self._profile_items[index]
        if profile.builtin:
            self._set_diag(f"'{profile.name}' is built in and cannot be deleted.")
            return
        answer = QMessageBox.question(self, "Delete profile", f"Delete the profile '{profile.name}'?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._custom_profiles = [p for p in self._custom_profiles
                                 if p.name.casefold() != profile.name.casefold()]
        try:
            prof.save(self._folder, self._custom_profiles)
        except OSError as exc:
            self._set_diag(f"Could not save the profiles: {exc}")
            return
        self._refresh_profiles()
        self._set_diag(f"Profile '{profile.name}' deleted")

    # ---- MIDI import -----------------------------------------------------------------

    def _import_midi(self) -> None:
        """Convert a .mid file into a new sheet (nothing is changed until Insert)."""
        dialog = midi_ui.MidiDialog(self, self._folder)
        if dialog.exec() != midi_ui.MidiDialog.DialogCode.Accepted:
            return
        result = dialog.result_data()
        if result is None:
            return
        if not self._confirm_discard("replace the sheet with the MIDI import"):
            return
        self._apply_import_result(result)

    def _apply_import_result(self, result) -> None:
        """Put a converted MIDI (or a dropped .mid) into the editor."""
        self._saved_flags.pop(self.editor.toPlainText().strip(), None)
        self._loaded_filename = ""
        self._reset_song_fields()                 # the old link, length and undo do not fit this sheet
        self.editor.setPlainText(result.sheet)
        self._taps.clear()                        # a new sheet is a new tap attempt
        if result.beat_div in (4, 8, 16):
            self._silent(self.div_combo, lambda: self.div_combo.setCurrentText(str(result.beat_div)))
        self._silent(self.bpm_spin, lambda: self.bpm_spin.setValue(result.bpm))
        self._silent(self.delay_spin, lambda: self.delay_spin.setValue(result.delay_ms))
        self._set_mode("bpm")
        self._marks = mark_mod.normalize(result.marks, len(result.sheet))
        self._refresh_marks()
        if result.title:
            self.song_name.setText(result.title[:60])
        self._recalc_stats()
        extra = f"; {result.warnings[0]}" if result.warnings else ""
        self._set_diag(f"MIDI imported: {result.notes} notes, {result.steps} steps, "
                       f"{result.bpm:g} BPM{extra}")

    # ---- song analysis ------------------------------------------------------------------

    def refresh_song_stats(self, text: str, st: "PlaySettings", parsed=None) -> None:
        """The Analysis card (pure Python; ``parsed`` saves parsing the sheet twice)."""
        if not getattr(self, "stat_difficulty", None):
            return
        analysis = stats.analyze(text, st, parsed)
        self.stat_difficulty.setText(f"{analysis.label or '-'}  ({analysis.difficulty:.0f}/100)")
        self.stat_peak.setText(f"{analysis.peak_nps:.1f} notes/s")
        self.stat_range.setText(analysis.range_text)
        self.stat_key.setText(analysis.key_text)

    # ---- tray + hotkeys --------------------------------------------------------------------

    def _build_tray(self) -> None:
        self._tray = tray_mod.build(self, self.theme.accent, {
            "Show window": self._tray_show,
            "Play / pause": self.toggle_pause,
            "Stop": self.stop,
            "Preview": self.toggle_preview,
            "Open songs folder": self.open_data_folder,
            "Quit": QApplication.quit})

    def _tray_show(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_preview(self) -> None:
        """Flip Preview from the tray or its hotkey (all paths use the same check)."""
        self.preview_check.setChecked(not self.preview_check.isChecked())

    # ---- hotkeys: bindings, the safe preset, and the thread watchdog ---------------

    def _saved_hotkey_preset(self) -> str:
        preset = self._prefs.text("hotkeys/preset", "default")
        return preset if preset in hotkey_ui.PRESETS else "default"

    @staticmethod
    def _binding_key(preset: str, name: str) -> str:
        """Where a preset's binding lives (the default preset keeps V2's keys)."""
        return f"hotkeys/{name}" if preset == "default" else f"hotkeys/{preset}/{name}"

    def _load_bindings(self, preset: str) -> dict[str, str]:
        """A preset's bindings: saved ones, else the preset's defaults (never a surprise)."""
        defaults = hotkey_ui.preset_bindings(preset)
        out: dict[str, str] = {}
        for name, default in defaults.items():
            raw = self._prefs.text(self._binding_key(preset, name), default) or default
            parsed = hotkey_ui.parse_binding(raw)
            # A saved plain F11 belongs to the window's full-screen key (and the
            # game's own F11), so an old file falls back to that action's default.
            out[name] = (raw if parsed and not hotkey_ui.is_local_key(*parsed)
                         else default)
        return out

    def _store_bindings(self, preset: str, bindings: dict[str, str]) -> None:
        for name, text in bindings.items():
            self._prefs.set_text(self._binding_key(preset, name), text)

    def set_hotkey_preset(self, safe: bool) -> None:
        """Switch between the F-key bindings and the Ctrl+Alt safe preset (both are kept)."""
        preset = "safe" if safe else "default"
        if preset == self._hotkey_preset:
            return
        self._store_bindings(self._hotkey_preset, self._hotkey_bindings)
        self._hotkey_preset = preset
        self._prefs.set_text("hotkeys/preset", preset)
        self._hotkey_bindings = self._load_bindings(preset)
        self._apply_hotkey_bindings()
        self._sync_hotkey_controls()
        self._set_diag("Safe hotkey preset: Ctrl+Alt+F2-F10 (games keep their F-keys)" if safe
                       else "Default hotkeys: F2-F10 on their own")

    def _sync_hotkey_controls(self) -> None:
        toggle = getattr(self, "hotkey_safe_toggle", None)
        if toggle is not None:
            self._silent(toggle, lambda: toggle.setChecked(self._hotkey_preset == "safe"))
        for name, cap in getattr(self, "hotkey_caps", {}).items():
            cap.setText(self._hotkey_bindings.get(name, hotkey_ui.DEFAULTS[name]))
        strip = getattr(self, "chip_box", None)
        if strip is not None and hasattr(strip, "set_bindings"):
            strip.set_bindings(self._hotkey_bindings)

    def _apply_hotkey_bindings(self) -> None:
        if self._hotkeys is None or not hasattr(self._hotkeys, "set_bindings"):
            return
        self._hotkeys.set_bindings({name: hotkey_ui.parse_binding(text) or (0, 0)
                                    for name, text in self._hotkey_bindings.items()})

    def change_hotkey(self, name: str) -> None:
        """Record a new F-key for ``name`` (it is saved and used immediately)."""
        dialog = hotkey_ui.KeyCaptureDialog(hotkey_ui.ACTION_LABELS.get(name, name), self)
        if dialog.exec() != hotkey_ui.KeyCaptureDialog.DialogCode.Accepted or dialog.vk is None:
            return
        mods = hotkey_ui.SAFE_MODS if self._hotkey_preset == "safe" else 0
        if hotkey_ui.is_local_key(mods, dialog.vk):
            self._set_diag("F11 is reserved for full screen in this window. Choose another key.")
            return
        text = hotkey_ui.binding_name(mods, dialog.vk)
        taken = next((n for n, bound in self._hotkey_bindings.items()
                      if n != name and bound == text), "")
        if taken:
            self._set_diag(f"{text} is already used by "
                           f"'{hotkey_ui.ACTION_LABELS.get(taken, taken)}'.")
            return
        self._hotkey_bindings[name] = text
        self._prefs.set_text(self._binding_key(self._hotkey_preset, name), text)
        self._apply_hotkey_bindings()
        self._sync_hotkey_controls()
        self._set_diag(f"'{hotkey_ui.ACTION_LABELS.get(name, name)}' is now {text}")

    def _hotkey_watch_tick(self) -> None:
        """Restart a dead hotkey thread once; if that fails, say how to get in."""
        hotkeys = self._hotkeys
        if hotkeys is None or not getattr(hotkeys, "supported", True):
            return
        if hotkeys.is_alive():
            return
        safety.release_all("hotkey thread")      # no hotkey can stop the run any more
        if self._hotkey_restarts >= 1:
            self._hotkey_watch.stop()
            self._set_hotkey_banner("Hotkeys stopped: restart the app, or start it with --safe-mode")
            return
        self._hotkey_restarts += 1
        safety.shared().hotkey_restarts += 1
        try:
            restarted = bool(hotkeys.restart())
        except Exception as exc:
            restarted = False
            self._set_diag(f"Could not restart the hotkeys: {exc}")
        if restarted:
            self._set_diag("The hotkey thread had stopped; it was restarted (F2-F10 work again).")
            self._apply_hotkey_bindings()
        else:
            self._hotkey_watch.stop()
            self._set_hotkey_banner("Hotkeys stopped: restart the app, or start it with --safe-mode")

    def _set_hotkey_banner(self, text: str) -> None:
        """A headline that survives the normal subtitle updates."""
        self._hotkey_banner = text
        if not self._safe_mode:
            self._update_subtitle(False)
        self._set_diag(text)

    def panic(self) -> None:
        """The panic key: stop everything at once and let go of every key."""
        self.cancel_count_in()
        self.cancel_resume()
        self._engine.stop()
        safety.release_all("panic")
        if self._audio is not None:
            self._audio.mixer.all_off()
        self._set_diag("Panic stop: everything released")

    # ---- per-game profiles ---------------------------------------------------------

    def _refresh_game_profiles(self, select: str = "") -> None:
        combo = getattr(self, "game_combo", None)
        if combo is None:
            return
        names = [p.name for p in self._games]
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(names or ["(no profiles yet)"])
        if select and select in names:
            combo.setCurrentIndex(names.index(select))
        combo.blockSignals(False)
        self._update_game_note()

    def _selected_game(self) -> game_profiles.GameProfile | None:
        combo = getattr(self, "game_combo", None)
        if combo is None:
            return None
        index = combo.currentIndex()
        if not (0 <= index < len(self._games)):
            return None
        return self._games[index]

    def _game_title(self) -> str:
        """The window title a profile should match: the picked game, or the foreground one."""
        return self.focus_target.text().strip() or fguard.foreground_title()

    def profile_for_game(self, title: str | None = None) -> game_profiles.GameProfile | None:
        """The profile that matches the game in the foreground (or the picked window)."""
        return game_profiles.match(self._games, self._game_title() if title is None else title)

    def _update_game_note(self) -> None:
        note = getattr(self, "game_note", None)
        if note is None:
            return
        profile = self._selected_game()
        if profile is None:
            note.setText("Save a profile to switch tempo, transpose and speed per game.")
            return
        bits = [f"window title contains \"{profile.title or '?'}\""]
        if profile.delay_ms:
            bits.append(f"{profile.delay_ms} ms")
        if profile.speed:
            bits.append(f"{profile.speed:g}x")
        bits.append(f"transpose {profile.transpose:+d}")
        if profile.theme:
            bits.append(f"theme {profile.theme}")
        note.setText("  \u00b7  ".join(bits))

    def _game_adjusted_settings(self, st):
        """Apply the matching profile at the start of a run (never while it plays)."""
        if self._engine.state != STOPPED:
            return st
        profile = self.profile_for_game()
        if profile is None:
            self._active_game = ""
            return st
        self._active_game = profile.name
        if profile.theme and profile.theme != self.theme.name and \
                any(t.name == profile.theme for t in self._registry.themes):
            self._on_theme_clicked(profile.theme)
        self._set_diag(f"Game profile '{profile.name}' applied")
        return game_profiles.apply(profile, st)

    def save_game_profile(self) -> bool:
        """Save the current tempo / transpose / speed as this game's profile."""
        title = self._game_title()
        default = (title.split(" - ")[-1] if title else "")[:game_profiles.MAX_NAME] or "Game"
        name = self._ask_name("Save game profile", "Name for this game profile:", default)
        if not name.strip():
            return False
        others = [p for p in self._games if p.name.casefold() != name.strip().casefold()]
        problem = game_profiles.name_error(name, others)
        if problem:
            QMessageBox.warning(self, "Save game profile", problem)
            return False
        st = self._settings_from_ui()
        profile = game_profiles.clamp(name, title or name.strip(),
                                      self.trans_combo.currentIndex() - 3, st.delay_ms, st.speed,
                                      self.theme.name)
        self._games = others + [profile]
        try:
            game_profiles.save(self._folder, self._games)
        except OSError as exc:
            QMessageBox.critical(self, "Save game profile", f"Could not save the profile:\n{exc}")
            return False
        self._refresh_game_profiles(profile.name)
        self._set_diag(f"Game profile '{profile.name}' saved (applied when this game is focused)")
        return True

    def apply_game_profile(self) -> bool:
        """Put the selected profile's values on the controls (only while stopped)."""
        if self._engine.state != STOPPED:
            self._set_diag("Stop the run first: a game profile cannot change a playing sheet.")
            return False
        profile = self._selected_game()
        if profile is None:
            self._set_diag("Save a game profile first.")
            return False
        if profile.delay_ms:
            self._set_mode("ms")
            self.delay_spin.setValue(profile.delay_ms)
        if profile.speed:
            self.speed_slider.setValue(int(round(profile.speed * 10)))
        self.trans_combo.setCurrentIndex(profile.transpose + 3)
        if profile.theme and any(t.name == profile.theme for t in self._registry.themes):
            self._on_theme_clicked(profile.theme)
        self._set_diag(f"Game profile '{profile.name}' applied")
        self._update_game_note()
        return True

    def delete_game_profile(self) -> bool:
        profile = self._selected_game()
        if profile is None:
            return False
        if QMessageBox.question(self, "Delete game profile",
                                f"Delete the game profile '{profile.name}'?") \
                != QMessageBox.StandardButton.Yes:
            return False
        self._games = [p for p in self._games if p.name.casefold() != profile.name.casefold()]
        try:
            game_profiles.save(self._folder, self._games)
        except OSError as exc:
            self._set_diag(f"Could not save the game profiles: {exc}")
            return False
        self._refresh_game_profiles()
        self._set_diag(f"Game profile '{profile.name}' deleted")
        return True

    def toggle_hud_edit_hotkey(self) -> None:
        """The HUD edit-mode hotkey (drag to move, drag the corner to resize)."""
        button = getattr(self, "hud_edit_btn", None)
        if button is None:
            return
        button.setChecked(not button.isChecked())
        self._set_diag("HUD edit mode on" if button.isChecked() else "HUD edit mode off")
