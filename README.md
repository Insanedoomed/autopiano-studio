# Auto Piano Studio

A Windows auto-piano player for games and virtual pianos: write or import a sheet, pick the game
window, press **Play**. Python + PySide6, Win32 `SendInput` scan codes, global hotkeys, a HUD overlay,
a preview synth, a practice mode that teaches the same sheet key by key, 36 themes, a command
palette, a library with setlists and version history, MIDI import and an editor.

[![CI](https://github.com/Insanedoomed/autopiano-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/Insanedoomed/autopiano-studio/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Insanedoomed/autopiano-studio/actions/workflows/codeql.yml/badge.svg)](https://github.com/Insanedoomed/autopiano-studio/actions/workflows/codeql.yml)
[![Latest release](https://img.shields.io/github/v/release/Insanedoomed/autopiano-studio)](https://github.com/Insanedoomed/autopiano-studio/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Security policy](https://img.shields.io/badge/security-policy-2ea043)](SECURITY.md)
![Windows 10 / 11, 64-bit](https://img.shields.io/badge/windows-10%20%7C%2011%20x64-0078d4)

<a href="docs/screenshot-window.png"><img src="docs/screenshot-window.png" alt="Auto Piano Studio V1.5 in the Stealth theme: the whole window, the theme-coloured title bar and the F11 Full screen cap"></a>

## Watch the walkthrough

▶ **[I Made an Auto Piano for Roblox (It Works)](https://www.youtube.com/watch?v=KmBkpFZTMXY)** -
12 minutes, recorded on v1.3.5: install, the Play page, MIDI import, Preview with the metronome,
themes and the HUD.

## Download and install (no Python needed)

[**Download AutoPianoStudio-Setup.exe**](https://github.com/Insanedoomed/autopiano-studio/releases/latest/download/AutoPianoStudio-Setup.exe)
(~40 MiB, Windows 10/11 x64) &nbsp;·&nbsp;
[portable zip](https://github.com/Insanedoomed/autopiano-studio/releases/latest/download/AutoPianoStudio-portable.zip)
&nbsp;·&nbsp;
[single .exe](https://github.com/Insanedoomed/autopiano-studio/releases/latest/download/AutoPianoStudio.exe)
&nbsp;·&nbsp;
[all releases](https://github.com/Insanedoomed/autopiano-studio/releases)

Every older version keeps its installers and source code. See **[Version history](docs/VERSIONS.md)**.

The installer is per-user: no administrator prompt. It installs the app under
`%LOCALAPPDATA%\Programs\Auto Piano Studio` and creates a **Desktop shortcut** and a **Start Menu**
entry. Keep *Create a desktop shortcut* ticked during setup, then just double-click the shortcut.

> **First launch:** the app is unsigned, so SmartScreen - and some antivirus products such as
> Norton - may block the installer or the app the first time. Choose *More info > Run anyway* /
> *Allow*, or download `AutoPianoStudio-portable.zip`: the same app in a folder, far less likely to
> be flagged.

| File | What it is |
|------|------------|
| `AutoPianoStudio-Setup.exe` | **Recommended.** Installs the app for you and creates Desktop + Start Menu shortcuts. No administrator rights. |
| `AutoPianoStudio.exe` | One file: download, double-click, done. It offers **Install for this PC** on first launch. |
| `AutoPianoStudio-portable.zip` | The same app as a folder: starts faster and antivirus products are friendlier to it. Unzip anywhere and run `AutoPianoStudio.exe`. |
| `SHA256SUMS.txt` | Checksums, if you want to verify the downloads. |

The standalone `.exe` and portable folder also offer **Install for this PC** on first launch: they
copy themselves to `%LOCALAPPDATA%\Programs\Auto Piano Studio` and get a **Start menu** entry, a
**Desktop** shortcut and an entry in **Settings > Apps**, so Windows Search lists the app and its
**Uninstall** button works exactly like a setup install. *Appearance > About and help* has the same
**Install for this PC** / **Uninstall** buttons, and never moves your songs or settings.

Windows 10 or 11, 64-bit. No administrator rights, no internet connection, no Python.

1. Download `AutoPianoStudio-Setup.exe` (or the single `.exe` if you prefer no install).
2. If Windows marked the file as coming from the internet, right-click it > **Properties** >
   tick **Unblock** > **OK**. (PowerShell: `Unblock-File .\AutoPianoStudio-Setup.exe`)
3. Run it. SmartScreen may say *Windows protected your PC* because the app is not code-signed:
   click **More info** > **Run anyway**. This is expected for a free unsigned app - see
   [INSTALL.md](INSTALL.md#smartscreen-and-antivirus).
4. Leave **Create a desktop shortcut** ticked, finish setup, then double-click the new **Auto Piano
   Studio** shortcut on your Desktop.
5. A three-step welcome opens: **Open songs folder**, **Play the demo**, **Pick your game window**.
   *Play the demo* only makes sound (Preview); it never sends a key to your own window.
6. Press **Play** (or F4) after clicking into your game. **Stop** is F5, **Panic** is F6.

## A look around

Six pages, one window. These captures use the Stealth theme.

<p>
  <a href="docs/screenshot.png"><img src="docs/screenshot.png" width="100%" alt="The Play page in V1.5: the sheet editor, the transport and the Song card"></a>
</p>

**Play**: paste or import a sheet, set the timing on the Song card, then press Play. The same sheet
can go to Practice, where the app waits for every key.

<p>
  <a href="docs/screenshot-practice.png"><img src="docs/screenshot-practice.png" width="100%" alt="The Practice page in V1.5: the sheet prompt, the on-screen piano, the You pressed row and the progress, range and Learning aids cards"></a>
</p>

**Practice** (V1.5): load a song from the Library or paste a sheet, press Start practice, and play
the lit keys. Click a key on the on-screen piano if you prefer the mouse. The app waits for every
note, so the same sheet that plays the game can teach it. Every key you press sounds through the
Preview synth, right or wrong; a wrong key is softer. Keys you press in the game stay silent here,
because the game plays them. Before a pass, the same piano plays any key you click or press, so you
can try the app on its own; a hint under the piano says so. A **Volume** slider with a percentage and a
**Test sound** button sit in Learning aids; there is no separate sound switch, and Volume 0 is
silent. **Test sound** raises a 0 Volume and plays a chord; if you still hear nothing, check Windows
volume, mute and the output device. **Piano sound** comes with **Legacy Grand Piano**: the app
installs its key samples into `Piano_Sound` on start and puts back any missing file, without
overwriting your files. It can also play your own recorded keys: put a folder of key samples (one
file per key, named like `A4vH.flac`) in the folder that **Folder** opens and click **Reload**.
Each piano key then plays the nearest recorded key, shifted to the right pitch. The
first start converts the keys once and saves them in a `.key-cache` folder next to the keys, so
later starts play them at once. Each folder in `Piano_Sound` is its own soundfont. A **SoundFont
file (`.sf2`)** or an **SFZ file (`.sfz`)** works too: put it in `Piano_Sound` (or a folder in
it; keep the SFZ samples where the file points to them) and click **Reload**; the app uses its
piano zones' loud and soft samples, and a new file is picked and loaded for you. The **Piano
sound** picker sits on the Play page's **Preview** card and in Practice; both pickers stay in
sync, and the choice is remembered on the next start. One
piano recording also works: the app copies its tone to the whole piano. Files stay on this PC and
are never uploaded.
**Practice over the game**
also shows the next note and keys in a small always-on-top HUD. Pick the game window with **Game**,
and it reads keys only while that window is in front. Practice still sends no key.

<p>
  <a href="docs/screenshot-practice-hud.png"><img src="docs/screenshot-practice-hud.png" width="46%" alt="The Practice game HUD: the next chord C4 + G4 and its t and o key caps"></a>
</p>

<p>
  <a href="docs/screenshot-library.png"><img src="docs/screenshot-library.png" width="49%" alt="The Library page, with songs, queue and setlists"></a>
  <a href="docs/screenshot-studio.png"><img src="docs/screenshot-studio.png" width="49%" alt="The Studio page, with humanize, pitch, chords and Preview"></a>
</p>

**Library** (left) and **Studio** (right): search, favorites, categories, queue and setlists; humanize,
pitch, chords and Preview.

<p>
  <a href="docs/screenshot-appearance.png"><img src="docs/screenshot-appearance.png" width="49%" alt="The Appearance page, with the built-in themes and the layout modes"></a>
  <a href="docs/screenshot-hotkeys.png"><img src="docs/screenshot-hotkeys.png" width="49%" alt="The Hotkeys page, with every hotkey and the safe preset"></a>
</p>

**Appearance** (left) and **Hotkeys** (right): 36 built-in themes plus your own, layout modes and the
HUD; every hotkey, including F2 Preview, the header's F11 Full screen cap and the safe
Ctrl+Alt+F2-F10 preset.

## 60-second quick start

1. **Open the songs folder** from the welcome (or the Song card) and drop your `.txt` sheets in.
   The app copies six tiny demo songs there on the first launch (from source they stay in
   `tests/songs`, which is what *Play the demo* uses).
2. Pick a song in the **Library** (or paste a sheet into the editor) and press **Load**. To add your
   own songs, click **Add songs…** on the Library page and select as many `.txt` sheets, `.json`
   projects or `.zip` packs as you like: every one is added to the Library. **Open song** in the Play
   tool row takes a whole selection too; a single sheet opens in the editor, where **Save** adds it.
   Dropping several files on the window adds them as well.
3. Click **Pick window** on the Game card and choose your game by part of its title.
4. Click into the game, then press **F4** (Play). A 3-2-1 count-in gives you time to switch windows.
5. **F5** stops; **F6** (Panic) stops instantly and releases every key.
6. **F2** turns Preview (the sheet through your speakers) on or off, **F7** shows the HUD overlay,
   **F9** cycles themes, **F10** moves the HUD. **Ctrl+K** searches every page, action and song.
7. Press **Save a copy** before editing a song you care about; the original is never touched.
8. Everything is stored in `%LOCALAPPDATA%\AutoPianoStudio` - the Song card opens it.

To learn a sheet instead of sending it, press **Practice** on the Play page (or open **Practice** in
the sidebar), load a song from the Library or paste the sheet, and play the lit keys. With **Practice
over the game** on, the same next note and keys follow you into a windowed or borderless game.
Nothing is sent to the game.

## Hotkeys

| Key | Action |
|-----|--------|
| F4 | Play |
| F5 | Stop |
| F3 | Pause / Resume |
| F2 | Preview through the speakers (no key is sent; stops a playing run first) |
| F6 | Panic stop (stops at once and releases every key) |
| F7 | Show / hide the HUD overlay |
| F8 | Suspend / resume all hotkeys (F8 itself stays active) |
| F9 | Cycle theme (all 36 themes plus your own) |
| F10 | HUD edit mode (drag to move, drag the corner to resize) |
| Ctrl+K | Command palette: search pages, actions and every Library song (window focus) |

Every hotkey can be changed on the **Hotkeys** page (press *Change*, then the new F-key). Hotkeys are
**F1-F24 only**, because the piano plays letters and digits as notes: a letter hotkey would take that
note from the game. Bindings are saved in `autopiano_settings.ini` and re-registered at once. If
another program owns a key, the app retries it for about a minute and says when it works again; the
same F-key also works in this window while it has the focus, even when the global key is taken.
**Ctrl+K** and **F11** are window-local shortcuts, so they never take a key from the game.

If a game uses F2-F10 itself, turn on the **Safe (Ctrl+Alt+F2-F10)** preset on the Hotkeys page. It is
opt-in and keeps its own bindings, so your F-key layout is never changed silently.

## Where your files live

The installer puts the program itself in `%LOCALAPPDATA%\Programs\Auto Piano Studio`; songs and
settings always live in the data folder below, so installing, updating or uninstalling the program
never touches your library. The app keeps its data in one folder:

| How you run it | Data folder |
|----------------|-------------|
| `AutoPianoStudio.exe` (normal) | `%LOCALAPPDATA%\AutoPianoStudio` |
| `portable.txt` next to the .exe | the folder that holds the .exe (USB stick friendly) |
| `set AUTOPIANO_DATA_DIR=D:\Piano` | `D:\Piano` |
| `python main.py` from a checkout | the checkout folder, exactly as before |

`%LOCALAPPDATA%` is used because Desktop, Documents and OneDrive are synced (and
Defender's Controlled Folder Access blocks unsigned writes there). If it is not writable, the app
falls back to `%TEMP%\AutoPianoStudio` and the About card says so. It never writes songs into
`C:\Program Files`.

Inside it:

* the song `.txt` files (the library only lists `*.txt` directly in this folder),
* `autopiano_settings.ini` - theme, layout, window sizes, hotkeys,
* `autopiano_library.json` - favorites, recents, setlists index,
* `practice_records.json` - best practice results per song,
* `autopiano_games.json` - your game profiles,
* `Setlists/`, `Custom_Themes/`, `.history/` (previous versions), `Backup_Archive/`,
* `Exports/` - the default place for exported files,
* `autopiano.log` and `crash_log.txt` - diagnostics.

Upgrading from the old source version? On first launch the app **copies** (never moves) the songs,
settings and library it finds next to `main.py` into the new folder. If a name already exists, both are
kept (`Name (2).txt`), and a notice offers **Open songs folder**.

## Saving and exporting

Everything is one click from the **Song card** and from the editor's right-click menu - there is no
menu bar.

| Action | What it does |
|--------|--------------|
| **Save** | Writes the editor into the song you loaded (asks before overwriting a different file). |
| **Save a copy** | Writes a new file next to the original and keeps editing the copy. The original is never touched. |
| **Export** | Sheet `.txt` (V1-compatible), project `.json` (every header setting and mark), song pack `.zip`, or `.mid`. |
| **Copy** | The sheet text or the V1 header text, ready to paste into a sheet site. |
| **New / Open song / Import** | A blank song; one `.txt`/`.json`/`.zip`/`.mid` for editing, or a multi-file selection added to the Library; a pack, the clipboard, or files dropped on the window. **Add songs…** on the Library page always adds. **Open song** is also in the Play tool row. |

* Writes are atomic (temporary file, then replace) and the previous version is kept in `.history/`.
* Overwriting asks first, and exported file names are sanitised.
* Unsaved editor text is never dropped silently: loading another song, pasting over it, playing the
  demo or closing the window asks **Save / Discard / Cancel** first.
* Exporting while a song plays always uses the **saved** song, never half-typed editor text.
* The Library can export several selected songs at once into `Exports/`.
* Default export folder is `Exports/` in the data folder; the last folder you picked is remembered.
* A legacy song stays byte-for-byte identical on disk until *you* save it.

## Playback that cannot leave a key stuck

Stop, Panic, closing the window, quitting from the tray, a normal Qt quit, `atexit`, an uncaught
exception, a crash in a worker thread and a **stalled player thread** all release every held key.

* A watchdog notices when the player thread stops advancing and lets go of the keys. Its timeout is at
  least twice the longest chord, so a slow, deliberate passage is never cut.
* An uncaught exception writes a readable `crash_log.txt` (version, system, traceback, last lines of
  `autopiano.log`) and releases the keys before the window closes.
* **About and help > Copy diagnostics** puts the version, the data folder, the song count, the release
  count and the last crash on the clipboard for a bug report.
* If the global hotkey thread dies, it is restarted once and a banner says what happened.
* `AutoPianoStudio.exe --safe-mode` always opens with no hotkeys and no tray, so a hotkey conflict can
  never lock you out.

## Games

* **Game focus:** pick the game window by part of its title. Until you do, a run pauses instead of
  typing into whatever has the focus. It is checked before every key, so after it notices the game
  lost focus no further key is sent (the held note is released) and playback pauses; it resumes when
  you click back. Preview is sound-only and ignores focus.
* **Game profiles** save a name + window-title fragment + transpose + delay + speed (+ a theme) in
  `autopiano_games.json`. They apply at the start of a run, never in the middle of one.
* **Elevated games:** Windows ignores input injected by a normal process into an elevated window.
  If the game runs as administrator, start this app as administrator too (right-click > Run as
  administrator). The app never elevates itself; it explains what to do.
* **HUD and fullscreen:** the HUD is a normal always-on-top window, so the game must be windowed or
  borderless. Exclusive fullscreen hides every overlay. The Practice HUD follows the same rule: pick
  the game window with **Game**, and it reads only while that window has the focus; it sends nothing.

## Features

* **Sidebar pages:** Play, Practice, Library, Studio (humanize + DSP rack), Appearance, Hotkeys.
  Each page states what it is for under its title, and the hotkey hints sit in one compact header
  strip. Its **F11 Full screen** cap works like the key while the window has the focus; **Esc**
  returns. The title bar follows the theme on Windows 11 and shows the theme-coloured app mark.
* **Practice mode (V1.5):** load a song from the Library with **Library** (or the Practice button on
the Library page), send the Play sheet, or paste a sheet. A 61-key piano lights the next key (or
  chord), the app waits without a timer, and a wrong key only turns red and sounds softer: the step
  stays until it is right. Every key sounds through the Preview synth, right or wrong; click a key
  on the on-screen piano, play the same piano freely before a pass, set the **Volume** on the page,
  play a **Test sound** chord, listen to the step, skip it, restart, practice a step range, and
  watch the step, accuracy, streak and best streak. **Practice over the
  game** adds
  an always-on-top HUD with the next note and the keys to press. Pick the game window with **Game**;
  keys are read only while that window is in front. It sends no key and stops a run that is already
  playing.
* **Layout modes** (Appearance > Layout): *Full Studio*, *Compact* (icon rail, the Tune button slides
  the Song/Tempo/Loop panel in) and a tiny always-on-top *Mini Player*.
* **UI scale:** Auto, or 75 % - 200 %. Applies live.
* **36 themes** (the original nine unchanged), a theme editor with live preview and JSON
  import/export. Custom themes are saved as `Custom_Themes/<name>.json`. V1.4 adds Cobalt, Sakura
  Night, Copper, Abyss, Porcelain and Cloud; V1.6 adds Lavender, Citrine and Rose Gold, each with
  its own HUD skin. The theme chip in the header shows the live skin and opens the Theme card from
  any page; a stock V1.3.6 profile gets Cobalt once on the first V1.4 run, and F9 always cycles
  them all.
* **HUD 2.0:** Full, Bar, Keys and Roll styles, S/M/L/XL presets, per-theme key colours and
  note-block styles.
* **Library:** search, *All / Favorites / Recent / Variants*, grouping by category, sortable columns,
  favorites, multi-select (Load, Queue, Favorite, Rename, Version history, Delete, Export). Variants
  are songs whose names say so or whose notes overlap; they get a x2 badge.
* **Command palette (V1.6):** press **Ctrl+K**, or click the search icon beside the theme chip, for
  one search box over every page, the main actions and every Library song. Type a few letters, move
  with Up/Down and press Enter. It is window-local, so it needs no global hotkey and never takes a
  key from the game.
* **Song notes (V1.6):** the Song card's **Note** line is saved in the song header as `note:` and
  comes back on load, per track. Use it for a game's octave, a hard intro or a reminder. V1 ignores
  the line.
* **Your own piano keys (V1.6):** **Piano sound** in Learning aids has **Folder**, **Reload**, a
  **Piano sound** picker and **Retro** (the built-in piano). The app includes **Legacy Grand
  Piano** and installs it in `Piano_Sound` on start, so a new install can switch between it and
  Retro at once. It only adds missing files and never overwrites your own. Put a folder of
  recorded keys in `Piano_Sound` (one file per key, named like `A4vH.flac`; H is loud, L is
  soft). The folder `Legacy Grand Piano` is the main soundfont and the default choice. Each
  folder is its own soundfont; the picker on the Preview card (Play page) and in Practice
  switches between them and
  Retro, stays in sync, and remembers the choice. The app reads
  the files on this PC, gives every key the nearest recorded key and shifts it to the right pitch,
  then uses that sample for the key. Preview plays the H recording for every note, the same one a
  Practice key press plays, so both tabs sound like one piano; in Practice, a chord that follows the
  keys and a wrong or repeated key play the quieter L recording, so the piano has dynamics. A
  Preview key rings about 0.85 s, like a Practice press, instead of stopping at the step (a fast step
  gets a shorter ring, so 16th notes stay clear). **Test** beside the picker plays a short C E G
  chord through the same path and names the key sample it used. The first start converts
  the keys once and saves them, so a later start plays them at once. Preview and Practice both use
  the chosen sound. A single MP3,
  WAV, OGG, FLAC, M4A, AAC or OPUS recording also works: the app copies its piano tone to its own
  notes. A **SoundFont file (`.sf2`)** or an **SFZ file (`.sfz`)** in `Piano_Sound` is its own
  sound: click **Reload** (or pick it in **Piano sound**) and the app plays its loud and soft
  piano samples on every key. The Preview card has the same **Folder** and **Reload** buttons.
  Switching sound loads the new keys first, swaps the whole bank in one step and waits a moment
  before **Test** or Play, so the switch is smooth and never mixes two sounds.
* **Practice records (V1.6):** a finished **whole-song** Library pass with at least one key press
  and **no skipped steps** saves its best accuracy, best streak, pass count and date in
  `practice_records.json`; the Practice records card shows them and can clear one song's record.
  Stopping early, skipping any step or practicing only a range writes nothing, and the end message
  says why. A rename carries the record and a delete removes it.
* **Beats per bar (V1.6):** the metronome counts 1-12 beats in a bar and accents beat 1, so 3/4 and
  6/8 songs click correctly. The value is saved.
* **F2 that recovers (V1.6):** when another program owns an F-key, the app retries it, says when it
  works again, and still runs the key while this window has the focus. After the first minute,
  **Retry keys** on the Hotkeys page tries again without a restart. Preview left on also comes
  back as the real audio route, so the first run does not send keys while the switch says on. The
  header says **Preview on** while Preview is on.
* **Admin warning at the right time (V1.6):** if the picked game runs as administrator and the app
  does not, the warning appears when you pick the game or press Play, even when the app is in
  front. Windows ignores keys from a normal program in that case.
* **Browse sheets (V1.6):** **Browse** on the Play page opens
  [SheetMusicGo's Roblox piano library](https://www.sheetmusicgo.com/en/robloxpiano) in your browser.
  Press **Copy** on a song there, then **Paste** to load it into the current track. The sheet
  is read like a site copy, so dots and brackets work, even for a short song; a new sheet clears
  the old link and Match length. The browser does the browsing; the app reads only the text you
  copied. Paste a link to one song in the new link box and press **Open** to open that page
  directly; the link is saved with the song.
* **Paste timing (V1.6):** the site's **Copy** button copies the sheet only. Select and
  copy the time and BPM line (for example `01:29 · 120 BPM`), then press **Paste timing** in the
  Tempo card. The app fills Target BPM and Match length. A real length sets the exact BPM; a
  `00:00` length is ignored. **Undo** puts the previous tempo and length back.
* **Saved source and length:** a saved song keeps the song link and Match length in its header.
  They come back when you load it; old song files load exactly as before.
* **Categories:** pick or type a category on the Song card. Changing a song's category rewrites only
  that one line, asks first, and keeps the old file in version history.
* **Queue and setlists:** drag to reorder, shuffle, total time; setlists save to `Setlists/*.json`.
* **Editor:** parser-aware colours, find/replace (Ctrl+F), transpose (-12/-1/+1/+12), Format,
  *From cursor*, *Selection* and *Loop A-B* playback.
* **Version history:** the previous file is copied byte for byte into `.history/<song>/` before a
  save; *Restore* puts a version in the editor and writes nothing until you press Save.
* **Preview mode:** plays the sheet through a small built-in synth with the HUD and sends **no** key.
  Turn it on in **Studio > Preview & metronome**; the metronome follows the song's tempo changes and
  both need Preview.
* **3-2-1 count-in** before the first key, so you can click into the game. Stop or Panic cancels it.
* **MIDI import:** `.mid` is quantized to a step grid, fitted to the 61 keys, grouped into chords,
  and shown as a preview (notes/chords/steps) before *Insert*; nothing is saved until you do.
* **Tempo changes and bookmarks** are stored in the song header's `marks:` line, which V1 ignores.
  Add a tempo change at the text cursor from the Tempo card (or the sheet's right-click menu), then
  jump to it, retune it, or remove it from the same card; named bookmarks are in the Play drawer's
  **Bookmarks** card.
* **Tap tempo and swing:** press **Tap** beside Target BPM (or Ctrl+T) to the beat; the median of up
  to eight taps sets the BPM after the second. **Swing** (0-60 %) lengthens the first step of every
  pair and shortens the second in ms mode, so a straight sheet can groove; BPM mode stays exact.
  The swing amount is saved in the song's `swing:` header, which V1 ignores. BPM, delay, division
  and swing are kept per track, so each tab remembers its own tempo.
* **Humanize profiles** save the current humanize/strum values under a name
  (`autopiano_profiles.json`); a song's `profile:` line restores them.
* **Song analysis:** difficulty (0-100), peak notes/second, key range and estimated key.
* **System tray:** Show window, Play/pause, Preview, Stop, Open songs folder, Quit (skipped when
  there is no tray).
* **Check for updates** (About card) opens the Releases page - the app never checks on its own and
  never updates itself. **Create desktop shortcut** (same card) works in the standalone and portable
  builds too.

Module map: `paths.py` (the one owner of every file location), `safety.py` (key release + crash log),
`song_export.py` (sheet/project/pack export), `midi_export.py` / `midi_import.py`, `game_profiles.py`,
`single_instance.py`, `shortcut.py`, `welcome.py`, `selftest.py`, `version.py`; `tokens.py`, `themes.py`, `qss.py` +
`style.py`, `icons.py`, `widgets.py` + `containers.py`, `pages.py`, `ui.py`, `hud.py` + `hud_layout.py`,
`miniplayer.py`, `theme_editor.py`, `layout_modes.py`, `prefs.py`; `practice.py` (the lesson model),
`practice_ui.py` (the Practice page), `practice_global.py` (game key reader), `practice_hud.py`
(the game overlay); `library.py`, `library_ui.py`,
`history.py`, `sheet_tools.py`, `categories.py`, `editor_tools.py`; `phase3.py`, `phase3_ui.py`,
`hotkey_ui.py`, `marks.py`, `profiles.py`, `song_stats.py`, `focus_guard.py`, `audio.py`, `tray.py`;
`command_palette.py` (Ctrl+K), `practice_records.py` (best practice passes);
`engine.py` (parser, plans, sender) and `storage.py` (song IO).

## Song files

One `.txt` per song. Line 1 is the delay in milliseconds, exactly like the AHK original. New saves add
`key: value` header lines and `---MUSIC---`, then the sheet:

```
205
format: 2
category: General
bpm: 292.68
beat_div: 4
mode: ms          (ms | bpm; in bpm mode, bpm + beat_div are the source of truth)
speed: 1.0
transpose: 0      (octaves, -3..3)
humanize: 15
strum: 10
profile: Concert Pianist     (optional: a saved humanize profile's switches)
marks: t@0=150;b@2=Bridge    (optional: tempo changes and bookmarks; V1 ignores this line)
source: https://www.sheetmusicgo.com/en/robloxpiano/...   (optional: the song link)
length: 1:29                 (optional: the saved Match length)
note: this game needs +1 octave   (optional: your own note; V1 ignores it)
---MUSIC---
<sheet>
```

If line 2 is not a `key: value` line the file is **legacy** (`delay / category / None / ---MUSIC--- /
sheet`): it is read exactly as V1 did and is never rewritten unless you save. Files are written
atomically as UTF-8 with CRLF newlines.

In **ms** mode each step lasts the 35 ms key hold plus the delay, like V1. In **BPM** mode a step lasts
exactly one division of the beat (Division 4 = quarter notes, 8 = eighths, 16 = sixteenths), so a sheet
site's BPM plays at that tempo. Typing a BPM in **Target BPM** switches the mode by itself. Sheets from
sites like sheetmusicgo.com write `3.0.W.r.`; a dot only separates notes, and the site's **Copy** turns
dots into spaces, so **Spaces separate notes** (Tempo card) decides whether a space is a rest or a gap.
**Treat '-' as a rest** (on by default) makes a dash a rest step instead of the `-` key.
**Match length** (`3:06`) sets the BPM so the sheet plays for exactly that long. The switch is
remembered and saved with the song; BPM mode skips Humanize and Fatigue so the grid stays even.
Speed is saved with a V1.4 song, so it opens at that speed. A V1 file has no speed line and always
opens at 1.0x - it never inherits the speed left on from another song.

A file saved with the wrong **Division** shows its step rate as the BPM: Rush E's 95 ms step reads
632 BPM at 1/4 notes but 158 at 1/16. Loading such a song reads it at the division that gives a
real tempo, and the Library's BPM column shows the same number. A legacy file never had a division,
so it is always read at the musical one; a BPM-mode file whose BPM is really a step rate is
relabelled the same way, and a tempo change is rescaled with the song so it still lands on the same
step. A saved division that already reads a real tempo is kept. The step length never changes.

A partial **Loop range** shows both lengths in *Est. duration*: the loop and the whole sheet
("0:50 of 1:38").

The Library lists the song itself at 1.0x speed, with its tempo changes: the BPM column shows the
BPM in effect at the first step and the time includes every later change. When a tempo change sits
on the first step, the Tempo card says so under Target BPM ("Starts at 106 BPM: the tempo change at
the first step overrides Target BPM."). When **Speed** is not
1.0x, the Tempo card says what the playback actually does ("1.0x: 106 BPM. At 2x: about 212 BPM
and 0:50."), so a faster or slower run is never mistaken for the sheet's own tempo.

## If something goes wrong

* **Nothing happens when I press Play:** pick the game window first; until you do, a run pauses. Also
  check the game is not running as administrator (see above).
* **A key is stuck:** press **F6** (Panic). It releases every key.
* **The app will not start / hotkeys do not work:** run `AutoPianoStudio.exe --safe-mode` (no hotkeys,
  no tray), then change the hotkeys or close whatever owns the key.
* **Weird settings:** close the app and rename `autopiano_settings.ini` in the data folder; a fresh one
  with V1 defaults is created. Corrupt settings are also recovered automatically (a `.bak` is kept).
* **A crash:** `crash_log.txt` in the data folder has the traceback; **Copy diagnostics** adds the
  version and environment. Please attach both to an issue.

## Run from source (contributors)

With Python 3.13 (3.12 works too):

```bat
py -3.13 -m pip install -r requirements.txt
py -3.13 main.py
```

or double-click `Start AutoPiano.bat` (it installs PySide6 the first time). A source checkout keeps its
data in the checkout folder, as it always did; set `AUTOPIANO_DATA_DIR` to use another folder.

## Build the .exe

```bat
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pyinstaller --noconfirm AutoPianoStudio.spec
pyinstaller --noconfirm AutoPianoStudio-portable.spec
dist\AutoPianoStudio.exe --selftest
powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1
```

`requirements-dev.txt` pins PyInstaller, `pyinstaller-hooks-contrib` and PySide6 exactly. The icon is
generated by `py -3.13 tools/make_icons.py` (the `.ico` has 16-256 px entries used by the exe and the
installer); the Windows version resource is generated from `version.py` at build time, so the .exe's
Properties always match `--version`. The installer build needs [Inno Setup 6](https://jrsoftware.org/isdl.php);
the installed app does not. `tools/build_installer.ps1` finds `ISCC.exe` automatically, or pass
`-Iscc <path>`.

## Tests

```bat
py -3.13 -m unittest discover -v
```

(use the Python you have; CI runs 3.12 and 3.13). The Qt tests run offscreen, show no window and send
no key (`engine.RecordingInput`). They use the six tiny original songs in `tests/songs`, so a fresh
checkout with no personal songs is green. Set `AUTOPIANO_SONG_DIR` to your song folder to opt into the
extra tests against real files (they are skipped otherwise).

## Security

Please report vulnerabilities privately through **[SECURITY.md](SECURITY.md)**, not in a public issue.
Releases are built by CI from a tag, every download has a SHA-256 checksum, and the workflows use
pinned actions and a read-only default token. Secret scanning and push protection are enabled.

## License

MIT - see [LICENSE](LICENSE). The six demo songs in `tests/songs` are original and may be redistributed
with the app; your own songs stay yours and are never committed (`.gitignore` blocks `*.txt` at the
repository root).
