"""The Phase 3 cards (built by ``pages``): preview, game focus, analysis, marks,
MIDI import, the profile buttons and the editable hotkeys.

Everything is a small builder that stores its controls on the window under a plain
attribute name, the same convention ``pages`` uses for V1's controls.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QVBoxLayout

import hotkey_ui
import piano_sound
from containers import Card
from style import manager
from ui_helpers import hbox as _hbox, label as _caption, wrap as _wrap
from widgets import AccentSlider, Button, Combo, KeyCap, SettingRow, Spin, Toggle, field

if TYPE_CHECKING:
    from ui import MainWindow


def _label(text: str, role: str = "hint") -> QLabel:
    return _caption(text, role, wrap=True)


def preview_card(win: "MainWindow") -> Card:
    """Preview through the speakers, the metronome, the volume and the count-in."""
    card = Card("Preview & metronome", icon="play", collapsible=True, key="preview")
    win.preview_row = SettingRow(
        "Preview through the speakers",
        "Plays the sheet as sound with the HUD, so nothing is sent to the game. "
        "Switching while a run plays stops that run first. Default hotkey: F2.")
    win.preview_check = win.preview_row.toggle
    win.metro_row = SettingRow(
        "Metronome", "One click per beat of the sheet (it needs Preview, which uses the output).")
    win.metro_check = win.metro_row.toggle
    win.count_row = SettingRow(
        "3-2-1 count-in",
        "Shows 3, 2 and 1 on the HUD before the keys start, so you can click into the game.")
    win.count_check = win.count_row.toggle
    for row in (win.preview_row, win.metro_row, win.count_row):
        card.add(row)
    win.beats_spin = Spin()
    win.beats_spin.setRange(1, 12)
    win.beats_spin.setValue(4)
    win.beats_spin.setToolTip("How many beats the metronome counts in a bar; beat 1 gets the "
                               "accent. Four is the usual 4/4.")
    win.beats_spin.valueChanged.connect(win.on_metronome_beats)
    card.add(field("Beats per bar", win.beats_spin,
                   "The first click of each bar is louder (3 for a waltz, 6 for 6/8)."))
    win.preview_sound_combo = Combo()
    win.preview_sound_combo.setToolTip("The sound Preview plays; Practice uses the same one")
    win.preview_sound_combo.currentIndexChanged.connect(win.on_preview_sound)
    win.preview_test_btn = Button("Test", "play", variant="ghost", size="sm")
    win.preview_test_btn.setToolTip("Play a short C E G chord with this sound through the same "
                                    "path Preview uses, and show which key sample it played")
    win.preview_test_btn.clicked.connect(win.on_preview_test)
    sound_row = _hbox(0.75)
    sound_row.addWidget(win.preview_sound_combo, 1)
    sound_row.addWidget(win.preview_test_btn)
    card.add(field("Piano sound", _wrap(sound_row),
                   "Retro is the built-in sound. The app includes Legacy Grand Piano. "
                   "Each key folder, SoundFont file (.sf2) or SFZ file (.sfz) is its own "
                   "soundfont; use Folder to add your own and Reload to load it. The first "
                   "load can take a few seconds. Wait a moment after a switch, then Test "
                   "plays a C E G chord."))
    sound_tools = _hbox(0.75)
    win.preview_sound_folder_btn = Button("Folder", variant="secondary", size="sm")
    win.preview_sound_folder_btn.setToolTip("Open Piano_Sound; put your own key folder, "
                                              "SoundFont (.sf2) or SFZ (.sfz) file there")
    win.preview_sound_folder_btn.clicked.connect(win.on_preview_sound_folder)
    win.preview_sound_reload_btn = Button("Reload", "refresh", variant="secondary", size="sm")
    win.preview_sound_reload_btn.setToolTip("Read Piano_Sound again and load a new or "
                                              "changed sound at once")
    win.preview_sound_reload_btn.clicked.connect(win.on_preview_sound_reload)
    sound_tools.addWidget(win.preview_sound_folder_btn)
    sound_tools.addWidget(win.preview_sound_reload_btn)
    sound_tools.addStretch(1)
    card.add(sound_tools)
    win.preview_sound_status = _caption("", "hint")
    win.preview_sound_status.setObjectName("hint")
    win.preview_sound_status.setWordWrap(True)
    card.add(win.preview_sound_status)
    piano_sound.changed_signal().connect(win.on_sound_changed)
    win._sync_preview_sound()
    win.preview_check.toggled.connect(win.on_preview)
    win.metro_check.toggled.connect(win.on_metronome)
    win.count_check.toggled.connect(win.on_count_in)
    row = _hbox(1)
    row.addWidget(QLabel("Volume"))
    win.volume_slider = AccentSlider()
    win.volume_slider.setRange(0, 100)
    win.volume_slider.setValue(70)
    win.volume_slider.valueChanged.connect(win.on_volume)
    row.addWidget(win.volume_slider, 1)
    card.add(_wrap(row))
    return card


def focus_card(win: "MainWindow") -> Card:
    """Pause playback when the chosen game window is not focused."""
    card = Card("Game focus", icon="eye", collapsible=True, key="focus")
    win.focus_row = SettingRow(
        "Pause when the game is not focused",
        "Keys stop as soon as it notices and the held note is released; it resumes when you "
        "click back.")
    win.focus_check = win.focus_row.toggle
    card.add(win.focus_row)
    win.focus_target = QLineEdit()
    win.focus_target.setPlaceholderText("part of the game window title")
    win.focus_target.editingFinished.connect(win.on_focus_settings)
    card.add(field("Game window title", win.focus_target,
                   "Type part of the title, or use Pick window."))
    win.focus_pick_btn = Button("Pick window", "search")
    win.focus_pick_btn.clicked.connect(win.pick_focus_window)
    card.add(win.focus_pick_btn)
    win.focus_check.toggled.connect(win.on_focus_settings)
    return card


def stats_card(win: "MainWindow") -> Card:
    """The Song analysis numbers (difficulty, peak, key range, estimated key)."""
    card = Card("Song analysis", icon="note", collapsible=True, key="analysis")
    for attr, title in (("stat_difficulty", "Difficulty"), ("stat_peak", "Peak"),
                        ("stat_range", "Key range"), ("stat_key", "Estimated key")):
        row = _hbox(1)
        row.addWidget(_label(title, "rowtitle"))
        row.addStretch(1)
        value = QLabel("-")
        value.setObjectName("value")
        value.setWordWrap(True)
        setattr(win, attr, value)
        row.addWidget(value)
        card.add(_wrap(row))
    return card


def marks_card(win: "MainWindow") -> Card:
    """Bookmarks, saved in the song header; tempo changes live in the Tempo card."""
    card = Card("Bookmarks", icon="tag", collapsible=True, key="marks")
    card.add(_label("Named places in the sheet, saved in the song's header: V1 ignores that line "
                    "and plays the file exactly as before. Tempo changes are in the Tempo card on "
                    "Play.", "hint"))
    win.marks_list = QListWidget()
    win.marks_list.setMinimumHeight(92)
    card.add(win.marks_list)
    win.mark_book_btn = Button("Add bookmark", "plus")
    win.mark_book_btn.clicked.connect(win.add_bookmark)
    card.add(win.mark_book_btn)
    row2 = _hbox(1)
    win.mark_remove_btn = Button("Remove bookmark", "trash", variant="danger")
    win.mark_remove_btn.setToolTip("Remove the selected bookmark; tempo changes are not touched.")
    win.mark_remove_btn.clicked.connect(win.remove_bookmark)
    row2.addWidget(win.mark_remove_btn)
    row2.addStretch(1)
    card.add(_wrap(row2))
    return card


def game_card(win: "MainWindow") -> Card:
    """Per-game tempo/transpose/speed profiles, saved in ``autopiano_games.json``."""
    card = Card("Game profiles", icon="tag", collapsible=True, key="games")
    card.add(_label("Save the tempo, transpose and speed a game needs. The profile whose window "
                    "title matches is applied when a run starts - never while one is playing.", "hint"))
    win.game_combo = Combo()
    win.game_combo.addItems(["(no profiles yet)"])
    win.game_combo.currentIndexChanged.connect(lambda _i: win._update_game_note())
    card.add(field("Profile", win.game_combo))
    win.game_save_btn = Button("Save this game\u2026", "save")
    win.game_save_btn.setToolTip("Remember the current delay, speed, transpose and theme for the "
                                 "window you picked in Game focus")
    win.game_apply_btn = Button("Apply", "check", variant="ghost")
    win.game_delete_btn = Button("", "trash", variant="ghost")
    win.game_save_btn.clicked.connect(win.save_game_profile)
    win.game_apply_btn.clicked.connect(win.apply_game_profile)
    win.game_delete_btn.clicked.connect(win.delete_game_profile)
    # Save gets its own full-width row; Apply + delete share the next one.
    card.add(win.game_save_btn)
    row = _hbox(1)
    row.addWidget(win.game_apply_btn)
    row.addWidget(win.game_delete_btn)
    row.addStretch(1)
    card.add(_wrap(row))
    win.game_note = _label("", "hint")
    card.add(win.game_note)
    return card


def midi_button(win: "MainWindow") -> Button:
    """The Import MIDI button (goes in the Play page's tool row)."""
    win.midi_btn = Button("Import MIDI", "import")
    win.midi_btn.setToolTip("Turn a .mid file into a sheet on a quantized step grid.")
    win.midi_btn.clicked.connect(win._import_midi)
    return win.midi_btn


def profile_buttons(win: "MainWindow") -> QWidget:
    """Save / delete for the humanize profiles (Studio page)."""
    row = _hbox(1)
    win.profile_save_btn = Button("Save profile", "save")
    win.profile_delete_btn = Button("Delete profile", "trash", variant="danger")
    win.profile_save_btn.clicked.connect(win.save_profile)
    win.profile_delete_btn.clicked.connect(win.delete_profile)
    row.addWidget(win.profile_save_btn)
    row.addWidget(win.profile_delete_btn)
    return _wrap(row)


def hotkey_bindings(win: "MainWindow") -> QWidget:
    """One row per global hotkey, with the current key and a Change button."""
    col = QVBoxLayout()
    manager.spaced(col, 0, 1)
    col.addWidget(_label("Press Change and then the new F-key. Hotkeys are F1-F24 only: the "
                          "piano plays letters as notes, so a letter hotkey would take that note "
                          "from the game. Bindings are saved and used at once, and again on the "
                          "next launch. Ctrl+K (command palette) and F11 (full screen) are "
                          "window-local and are not global hotkeys.", "hint"))
    win.hotkey_safe_toggle = Toggle("Safe preset: Ctrl+Alt+F2-F10")
    win.hotkey_safe_toggle.setToolTip("For games that use F2-F10 themselves: with Ctrl+Alt added, the "
                                      "game keeps its keys and the hotkeys still work.")
    win.hotkey_safe_toggle.toggled.connect(win.set_hotkey_preset)
    col.addWidget(win.hotkey_safe_toggle)
    col.addWidget(_label("The two presets keep their own bindings: switching back restores your "
                          "F-key bindings exactly as you saved them.", "hint"))
    win.hotkey_caps = {}
    for name, label in hotkey_ui.ACTION_LABELS.items():
        row = _hbox(1)
        cap = KeyCap(getattr(win, "_hotkey_bindings", {}).get(name, hotkey_ui.DEFAULTS[name]))
        win.hotkey_caps[name] = cap
        row.addWidget(cap)
        texts = QVBoxLayout()
        manager.spaced(texts, 0, 0.5)
        texts.addWidget(_label(label, "rowtitle"))
        texts.addWidget(_label(hotkey_ui.ACTION_HINTS[name], "hint"))
        row.addLayout(texts, 1)
        button = Button("Change", "edit", variant="ghost")
        button.clicked.connect(lambda _c=False, n=name: win.change_hotkey(n))
        row.addWidget(button)
        col.addWidget(_wrap(row))
    return _wrap(col)
