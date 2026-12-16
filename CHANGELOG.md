# Changelog

## V1.6 - 2026-12-12 (local build; not published)

### More ways to find, shape and learn a song

* **Ctrl+K command palette.** One search box for every page, the main actions (Play, Stop,
  Preview, HUD, themes, Save, Open, MIDI, Practice, backup, the Mini Player and more) and every
  Library song. The search icon beside the theme chip opens it too. Type a few letters, move with
  Up/Down, press Enter. It is window-local, so it needs no global hotkey and always works while the
  app has the focus.
* **Song notes.** The Song card has a **Note** line. It is saved in the song header as `note:`,
  returns when the song loads, and is kept per track. V1 ignores the line and plays the file
  exactly as before.
* **Practice records.** Finishing a whole Library song now saves its best accuracy, best streak,
  pass count and date in `practice_records.json`. Only a clean whole-song pass with at least one key
  press counts: stopping early, skipping any step or practicing a range writes nothing. A skipped
  step still shows in the pass summary, and the end message says why no record was set. The card can
  clear one record; a song rename carries it and a delete removes it.
* **Beats per bar.** The metronome counts 1-12 beats in a bar and accents beat 1, so 3/4, 6/8 and
  other bars click correctly. The value is saved and follows a tempo change.
* **In-game practice stays quiet in the app.** A key you press in the game no longer sounds
  through the app as well: the game plays it. Keys pressed or clicked in the app still sound,
  **Listen** still plays a step, the automatic step aid pauses in game mode, and a wrong key still
  flashes red on the HUD.
* **Three more themes.** Lavender, Citrine and Rose Gold each carry their own HUD palette, for
  **36 built-in themes**. F9, the theme chip and the theme card all see them.
* **Smooth page switches.** A page change now fades a snapshot of the old page over the new one, so
  the new page stays fully live and typing or scrolling never runs through a blur. A second switch
  during that fade starts from the mixed picture on screen, so quick clicks do not jump to the page
  in between. The sidebar pill and the fade start together, and the Library table is not rebuilt
  again on every visit, so the switch starts at once.
* **Practice says how to play.** A hint under the piano says to click any key to play and hear it.
  It hides during a lesson, when the next note is the prompt.
* **Your own piano keys.** Put a folder of recorded keys in **Piano_Sound** (one file per key,
  named like `A4vH.flac`; H is loud, L is soft), then click **Piano sound > Reload** in Learning
  aids. The app reads the files on this PC, gives every key the nearest recorded key and shifts it
  to the right pitch, so the piano plays your samples. The first start converts the keys once and
  saves the bank in a `.key-cache` folder next to the keys, so later starts play them at once
  instead of waiting.
* **SoundFont (SF2) files.** Put a `.sf2` file in **Piano_Sound** (for example
  `YDP Grand Piano.sf2`) and click **Piano sound > Reload**. A new SoundFont is picked and
  loaded for you. The app reads the piano preset (bank 0, or the first piano preset), uses its
  loud and soft velocity layers, gives every key C2-C7 the nearest sample and shifts it to the
  right pitch. The first load converts the keys once into a `.key-cache` bank next to the file,
  so later starts are instant. A file that is not a valid SoundFont is named with the reason.
* **SFZ files.** Put an `.sfz` file with its samples in **Piano_Sound** (or in a folder in it)
  and click **Piano sound > Reload**. The app reads the regions, includes and groups, uses the
  loud and soft velocity layers and gives every key C2-C7 the nearest sample, shifted to the right
  pitch. The first load converts the keys once into `.key-cache`, so later starts are instant. A
  file that is not a valid SFZ file is named with the reason.
* **Smooth sound switches.** Switching a sound no longer clears the old keys first: the app
  reads every new key, swaps the whole bank in one step and fades notes still ringing, so no key
  plays a mix of two sounds or falls back to Retro while a set loads. Test and Play wait a
  moment after a switch (and while a sound loads), and the button says **Wait** until it is
  ready. After a switch to Retro, its Test chord and the open sheets are built gently in the
  background, so Test answers at once and a short song starts with no pause. A longer sheet says
  **Preparing Retro...** and starts as soon as its keys are ready while the window stays live.
  The synth warmup also gives the window and audio thread a turn between notes.
* **Sound fonts inside the app.** The **Legacy Grand Piano** key samples now ship inside the app.
  On start the app installs them in `Piano_Sound` and puts back any missing file, so a new install
  can switch between it and Retro at once. It never overwrites your own files. Add your own `.sf2`,
  `.sfz` or sample folder to `Piano_Sound`, click **Folder** and **Reload** on the Preview card or
  in Learning aids, and pick it in either **Piano sound** picker.
* **Dynamics from the H and L recordings.** Every recorded note can have a loud `vH` file and a
  soft `vL` file. Preview plays the loud H file for every note, the same one a Practice key press
  plays, so the two tabs sound like one piano. Practice plays the quieter L for a chord that follows
  the keys and for a wrong or repeated key, so it is not one flat level. A soft recording is mixed
  about 30% below the loud one, and a note without an L file still uses its H file.
* **Preview sounds like a piano, not a plink.** A recorded key now rings for about 0.85 s, like a
  press on the Practice tab, instead of stopping dead at the end of a short step. A fast step gets
  a shorter ring, so 16th notes do not pile up to the voice limit and turn muddy; a Retro (synth)
  key still ends exactly at its step.
* **A Test button beside the Preview piano sound picker.** It plays a short C E G chord through
  the same path as a Preview run and says which key sample it used, for example "Legacy Grand
  Piano, loud (H) key B3vH.flac", so you can hear the sound without starting a song. If the key
  set is not fully loaded, it says that instead and asks for Reload; pressing Test during a run
  stops that run first.
* **Legacy Grand Piano is the main sound.** The sample folder is now
  `Piano_Sound/Legacy Grand Piano`. The first start with it makes it the saved sound once, even
  over an older Retro choice; after that the picker choice is kept. A Preview run will not start
  on Retro while a key set is chosen but not loaded: it waits for the keys or says what to do. The
  built-in sound is named **Retro** in both pickers instead of Studio piano. The Practice button
  that switches back to it says **Use Retro**, so it no longer looks like the sound that is playing.
  Each folder in `Piano_Sound` is its own soundfont; a **Piano sound** picker on the Preview card
  (Play page) and in Practice switches between them and Retro, keeps both pickers in
  sync, and saves the choice. Preview and Practice use the same sound.
  One MP3, WAV, OGG, FLAC, M4A, AAC or OPUS recording also works: the app copies the recording's
  piano tone onto its own notes, and keeps that match until the file changes.
* **A random pick and a fuller tray.** The palette has **Load a random song**, and the tray menu
  adds **Stop** and **Open songs folder**.

### F2 and the other F-keys stay reliable

* **F2 Preview now recovers its key.** If another program owns F2 at launch, the app says so and
  retries the failed keys every few seconds for about a minute, then reports when they work again,
  instead of leaving Preview dead for the whole session.
* **The F-keys work while the window has the focus, even when they cannot be global.** A key that
  another app owns (or a suspended hotkey) still runs its action in this window, so F2 Preview is
  always reachable. Holding a key does not repeat the toggle, and the safe preset needs Ctrl+Alt
  exactly as before.
* **A saved Preview switch also sets the audio route at launch.** The switch used to come back on
  screen while the first run still sent keys to the game, so the first F2 press looked broken; the
  card, the first run and the key now agree.
* **Preview says it is on.** The header label changes from **Preview** to **Preview on** on every
  page, not only in the Studio card.

### The picked game and its keys

* **The administrator warning checks the picked game.** If the game runs as administrator and this
  app does not, the warning now appears when you pick the window and when you click Play, even when
  this app is in front. Windows ignores keys from a normal program in that case.
* **Retry keys.** A key another program owns is retried for about a minute, then the app says it
  stopped. The Hotkeys page now has **Retry keys**, which tries again for another minute without a
  restart.

### Browse SheetMusicGo from the track tab

* **Browse and paste a sheet.** **Browse** on the Play page opens
  <https://www.sheetmusicgo.com/en/robloxpiano> in the browser. Press **Copy** on a song there,
  then **Paste**; the sheet lands in the current track. The site copy is read as it was
  written, so dots and brackets keep their meaning, even when the song is short. A new sheet
  clears the old song link and Match length. The browser does the browsing; the app reads only
  the copied text.
* **Open one song link.** Paste a link to a SheetMusicGo song in the new link box and press
  **Open**. The app opens that page in your browser; another site is refused.
* **Paste timing.** Select a site line like `01:29 · 120 BPM` and press **Paste timing** in the
  Tempo card. The app fills Target BPM and Match length; the length sets the exact BPM, and
  `00:00` is ignored. The site's **Copy** button copies only the sheet, so select the timing line
  itself; a page-wide copy is rejected instead of using the wrong time. **Undo** restores the
  tempo and length from before the paste.
* **Keep the source and length.** The song link and Match length are saved in the song header
  and come back when the song loads. Older files keep loading exactly as before.

## V1.5 - 2026-12-10

### Practice mode: the sheet becomes a lesson

* **A sixth page, Practice.** Paste a sheet into its editor, press **Practice** on the Play page to
  send the active sheet there, or load a song from the Library. A 61-key piano shows the next key or
  chord, and the app waits for you: there is no timer and no rush. A chord is done when every key in
  it has been pressed once, in any order. A wrong key turns red and is counted, but the cursor stays
  on the step until it is right.
* **Practice is easier to read.** The keyboard is taller, the current note is a large prompt, and
  the keys to press sit beside it as key caps. The sheet card is compact and the score, range and aid
  cards form a side column, so the whole lesson fits one screen on a normal window.
* **Load a Library song without pasting.** **Library** on the Practice page opens a searchable
  picker; the Practice button on the Library page, and **Practice** in its context menu, do the same
  for the selected song. The source line names the song, and the Play editor is not changed.
* **Practice over a real game.** Turn on **Practice over the game** to show a small always-on-top
  Practice HUD with the next note, the remaining keys and the score. The app reads the physical keys
  with `GetAsyncKeyState` through `practice_global.py`, so the game keeps the focus and the HUD can
  sit over Roblox; no key is sent. Pick the game window on Practice with **Game** (or on Play with
  **Pick window**); keys are read only while that window is in front, so typing in another app does
  not score. Use windowed or borderless mode (exclusive fullscreen hides every overlay), and start the
  app as administrator if the game runs elevated. The overlay is click-through until **Move HUD** is
  pressed, and its position is remembered.
* **It teaches the key, not only the song.** The prompt names every note (C4, E4, G4 ...) and the
  computer keys to press (t, o ...; a black key says Shift+C or Shift+1). A lit white key also writes
  its note name on the key. **Listen** plays the step through the Preview synth, so the learner hears
  the target before playing it. Rests are skipped, so a sheet pasted from a site works as it is, and
  `/` bar lines are ignored like everywhere else.
* **Practice is audible.** Every key you press sounds through the Preview synth, not only the right
  ones; a wrong or repeated key is softer, so you hear what you played. In free play, the computer
  key you pressed shows as a key cap right above the piano, and the key on screen moves down and
  lights up while it sounds. The same piano also plays any key before a pass
  starts or after it ends, so the page works as an instrument on its own. You
  can click a key on the on-screen piano to play and score it. There is no separate sound switch:
  Volume 0 is silent. The audio output opens when the pass starts. A **Volume** slider with a
  percentage and a **Test sound** button sit in Learning aids, and the slider uses the same level as
  Studio. If Practice is silent, the aids card says when Volume is 0 or the audio output failed. It
  cannot detect a Windows mute or a wrong output device, so its test message also says to check
  those.
* **Practice one hard part.** **Practice range** takes a first and last practice step. Step numbers
  count notes only (rests are not steps), so the same passage can repeat on its own without
  restarting the whole song. **Skip step** moves on without counting a mistake; **Restart** starts
  the range again and clears the score.
* **Progress you can read.** The page shows the step, accuracy, current streak and best streak, plus
  how many steps are done, how many keys were wrong and how many steps were skipped. The summary at
  the end repeats the pass in one line.
* **Learning aids, remembered between launches.** Listen to each new step automatically, and show
  or hide the note names. The switches live in
  `autopiano_settings.ini` under `practice/`; the volume uses `audio/volume`, the same key as Studio.
* **Nothing is sent to the game.** Every practice key is local to the Practice page; it never uses
  `SendInput`. In game mode the app only reads the keys. Starting practice stops a run that is already
  playing, so the game cannot receive practice notes. The piano stays white and black in every theme,
  so the keys never disappear into a skin.
* **Every header key is a button.** Clicking an F-key cap in the header strip now does the same as
  the key itself. This fixes **F2** Preview: the cap used to be a hint only, so clicking it did
  nothing.
* **A dash is a rest by default.** **Treat '-' as a rest** now starts on and is remembered, so a dash
  waits for a step instead of pressing the `-` key. Turn it off on the Play page if a sheet really
  needs that key.
* **A finished window frame.** The title bar draws the app mark in the active theme's colours,
  so it matches the sidebar and changes with F9; on Windows 11 the caption follows the theme
  too. The native frame stays: dragging, resizing, Aero Snap, Snap Layouts and the window menu
  keep working. The header strip now ends with a clickable **F11 Full screen** cap. The key
  works while this window has the focus, and plain F11 cannot be assigned to a global action, so
  the game's own F11 is not touched. **Esc** returns the window at its old size; a maximized
  window comes back maximized.
* **Smaller fixes.** Practice keeps its sheet text when a Library song is loaded, the picker filters
  as you type, the game HUD hides when the pass stops or the page is left, and the practice overlay
  is closed with the window.
* **New screenshots.** The README and the V1.5 release notes show real captures of all six pages
  and the whole window in the Stealth theme, with the theme-coloured title-bar icon and F11 cap.
* **One model, one page, one test file.** `practice.py` holds the lesson (steps, ranges, chords,
  score) with no Qt, and `practice_ui.py` holds the page and the painted keyboard. The game HUD lives
  in `practice_hud.py` and its key reader in `practice_global.py`. `test_practice.py` covers the
  model, keyboard and key reader; the window tests drive a whole pass and the overlay.
* **Every old version stays downloadable.** `docs/VERSIONS.md` lists every published release with
  its setup, portable zip, single file, SHA-256 and source. The README, `INSTALL.md` and the V1.5
  release notes link to it.

## V1.4 - 2026-12-09

### A calmer, sharper studio, and six new themes

* **The whole window no longer flashes white.** Two causes are fixed. Flipping Animations used
  to re-lay out every page and repaint the whole window; it now changes only the motion flag,
  snaps its knob at once, and lands a running page fade or theme crossfade. And the window had
  no dark palette of its own, so a full repaint could show the default near-white window colour:
  the app palette now follows the theme, and the window background, main page area and sidebar
  paint their own background. A page switch, or the switch landing a running fade, no longer
  repaints the whole window. A theme, scale or rounding change still repaints the app as before.
* **The "Keep window on top" button no longer flashes.** It changed a Qt window flag and called
  `show()`, which destroyed and recreated the native window (a white flash when it went on and
  again when it went off). On Windows it now changes only the z-order of the window that is already
  there, applies it again after the Mini Player, and does not take the focus from the game. The Qt
  fallback is used only if that call fails.
* **Preview recovers when Windows stops the audio output.** A device change, sleep or wake can
  stop the audio sink. The old check asked only whether a sink existed, so Preview still showed
  on but made no sound until it was switched off and on. A stopped sink now counts as stopped,
  starting again opens a fresh one, and a 3 s watchdog reopens it while Preview or the metronome
  needs sound.
* **F2 toggles Preview through the speakers.** The header strip, the Hotkeys page and the safe
  preset (Ctrl+Alt+F2) all show it. It can be rebound like every other key, and the tray uses the
  same toggle. The strip wraps to a second row (or more at a large UI scale) instead of squeezing
  the labels, and it shows the keys that are in use now, not only the defaults. Turning Preview
  while a run is playing now stops that run once and switches when its keys are released,
  instead of asking for the off/on/off dance.
* **The Mini Player gives the window back properly.** Leaving it used to restore a stale size: a
  maximized window came back as a small window in the corner with the rest of the screen blank.
  The window now returns at the size and position it had, stays maximized when it was maximized,
  and the whole shell is laid out again before it is painted. Maximized windows also reopen
  maximized after a restart.
* **The sheet follows the playing line instead of fighting it.** The playing highlight scrolled by
  a third of a page and could be yanked back to the top on the next step, which read as rapid
  back-and-forth jumps near the bottom of a long sheet. It now scrolls a line at a time, never
  moves a line that is already comfortably visible, catches up in one move after another page or
  tab was showing, never chases stale geometry, and never scrolls a hidden tab.
* **Themes are one click away.** A theme chip in the header (four palette dots, the skin's name)
  opens the Theme card from any page. A stock V1.3.6 profile gets the new Cobalt skin once on the
  first V1.4 run - F9 still cycles all 33 - the Theme card and the status line say how many skins
  there are, and the HUD card names the current theme's HUD skin.
* **The BPM is read at the note value the sheet actually uses.** A sheet copied from a site
  carries a step length but not the note value one step stands for; saved with the default 1/4
  division it printed its step rate as the BPM - Rush E showed 632 BPM instead of 158. A song
  whose reading is outside any piece's tempo now opens at the division that reads a real tempo
  (Rush E: 1/16 notes, 158 BPM); legacy files, which never had a division, are read that way even
  when the default 1/4 happens to give a plausible number, and a BPM-mode file whose BPM is
  really a step rate is relabelled at the musical division (it plays the same step). Tempo
  changes move to the new division too, so each change still lands on exactly the same step.
  The Library's BPM column shows the same number, and the status line says which reading it
  used. A saved division that already reads a real tempo keeps its own; the step length and
  the playback are unchanged.
* **A song without a saved speed starts at 1.0x.** Speed is saved with each V1.4 song, but a V1
  file has no speed line; loading one kept whatever the Speed slider was set to for the last
  song, so a 1:38 sheet could play in 0:50 while its BPM label stayed the same. A V1 file now
  opens at 1.0x, a V1.4 song still opens at its own saved speed, and the Tempo card says what a
  non-1.0x speed does to the played tempo and length.
* **A partial loop shows the whole song's length too.** With Loop End at 50%, the Play page's
  duration said "0:50" for a 1:38 song and hid the other half. It now says "0:50 of 1:38", so a
  short reading from a loop can never be mistaken for the song's own length.
* **A song's own tempo map sets its Library BPM and length.** The Library listed the base tempo
  and the length before any tempo change, so a song whose first step comes from a tempo change
  (106 BPM on a 212 BPM base) read 212 BPM and a short length instead of the song's own. It now
  reads the saved tempo changes and shows the BPM in effect at the first step. When a change sits
  on the first step, the Tempo card says "Starts at 106 BPM: the tempo change at the first step
  overrides Target BPM." The Tempo card also says what the Speed slider does: at 2x it shows
  "1.0x: 106 BPM. At 2x: about 212 BPM and 0:50.", so a fast playback can never be mistaken
  for the song's own tempo.
* **A V1.4 signature.** A hairline of the theme's accent runs across the top of the window, and
  every card header icon sits in a soft accent chip, so a theme switch is visible at a glance.

* **Six new themes:** Cobalt (deep blue with a cyan edge), Sakura Night (plum and pink),
  Copper (warm brown and gold), Abyss (deep teal), Porcelain (warm light) and Cloud (cool light).
  Each carries its own HUD key colours and note style, so F9 changes the overlay too. That makes
  **33 built-in themes**.
* **Each page now says what it is for.** A quiet line under the page title ("Load a sheet, set the
  timing, then press F4 to play.") replaces the guesswork, and the nine hotkey hints (now with
  F2 Preview) sit together in one compact strip instead of floating loose in the header.
* **Softer surfaces, clearer cards.** Cards and the sidebar pick up a barely-there top-to-bottom
  wash and a hairline highlight; cards with a title get a thin divider under the header. Nothing
  moved, so every existing layout still fits.
* **The HUD looks like an instrument now.** The panel has a gentle top light and a thin accent
  hairline, the progress bar ends in a round playhead, the state chip has a status dot, black keys
  have a soft bevel, the note lane has faint row banding, and held keys keep their printed label
  instead of losing it under the highlight. Edit mode also shows the panel's exact pixel size.
* **The 3-2-1 count-in is a badge, not a floating digit.** It is centred over the overlay, drawn in
  a translucent disc with an accent ring, and it shrinks to fit the slim Bar style instead of being
  clipped.
* **Tempo changes live in the Tempo card now.** Put the cursor in the sheet, set *BPM at the cursor*,
  and press *Add at cursor*; the change is saved in the song header and the player follows it. The
  card lists every tempo change with its step, and a selected one can be retuned, jumped to, or
  removed. Useful for songs like Rush E that change tempo mid-piece; right-clicking the sheet also
  offers *Add tempo change at cursor*. Each of the three tracks keeps its own tempo map and file
  target, and the Tempo card follows the active track. The Play drawer's **Bookmarks** card lists
  only bookmarks, so tempo changes have one home and the two lists cannot disagree.
* **Marks stay on their note, and unsaved marks are never lost silently.** Typing or deleting text
  before a tempo change or bookmark moves it with the note, and adding, retuning or removing a mark
  asks to save before the song is closed or another one is opened.
* **Tap tempo.** Press *Tap* beside Target BPM (or Ctrl+T) to the beat; the median of up to eight
  taps sets the BPM after the second tap, and a pause over two seconds starts a new attempt.
* **Swing.** A 0-60 % control in the Tempo card lengthens the first step of every pair and shortens
  the second, keeping the pair's total length where the 25 ms engine floor allows. It applies in
  ms mode only, is saved in the song's `swing:` header (ignored by V1), and leaves a 0 % song
  byte-identical to before. BPM, delay, division and swing are kept per track, so switching tracks
  restores each song's own tempo.
* **New README screenshots.** The README and the release notes show real V1.4 captures of Play,
  Library, Studio, Appearance and Hotkeys, in the Stealth theme.
* V1 song files still open and play unchanged. This is the V1.4 release.

## V1.3.6 - 2026-12-06

### Notes ring out, and values only move on purpose

* **No more artificial note cutoff.** The 1.25 s cap is gone; a note now rings until the next
  step's deadline and then gets its damper fade, so slow passages are not chopped short. Every key's
  cached sample spans the full 2.4 s, and the mixer renders a longer sample on demand when a step
  needs one, so high notes and very slow passages no longer run out of audio early. The absolute
  deadline still prevents a note from bleeding into the next chord.
* **The mouse wheel no longer edits values.** Scrolling over Speed, Corner rounding, Opacity,
  Volume, the UI-scale combo, BPM/Delay fields or any other value control scrolls the page
  instead of changing the value. Click, drag or the keyboard still adjusts them normally.
* **The Play drawer can no longer clip sideways.** The panel keeps its original 360 px width,
  but its content is capped to the visible width, so no card can sit past the right edge at small
  UI scales or with Windows font scaling. The drawer no longer scrolls horizontally, and the
  action buttons keep their original side-by-side layout.

## V1.3.5 - 2026-12-06

### Preview notes stop before the next chord

* **No more bleed between steps.** Preview now passes an absolute step deadline to the synth; a
  chord's notes and their damper end exactly when the next step starts, including strummed and
  arpeggiated notes that start later in the chord. Notes arriving after the deadline are dropped
  instead of smearing into the next step.
* **Very long steps are capped** at 1.25 s of tone (plus the short damper), so a slow sheet no longer
  holds every note for most of a bar and turns successive chords into a wash.
* A drier, shorter room and 32 voices keep dense chords clear instead of accumulating.

## V1.3.4 - 2026-12-06

### A real piano in Preview, at the right tempo

* **Preview now sounds like a piano, not a stack of sine waves.** Each note is built from a detuned
  string pair through the middle of the piano (or one rich string in the bass and treble),
  inharmonic partials with random starting phases, a short felt-hammer knock, a bright attack that
  settles into a long decay, and a small room reverb. Bass and treble notes carry 20 partials, so
  low notes keep their body and high notes keep their sparkle.
* **Notes follow the song's tempo instead of washing together.** Preview no longer inherits the
  35 ms keyboard key-hold (nothing is being typed), so an ms-mode step is exactly the delay and BPM
  you set - the displayed 504 BPM now plays at 504, not about 389. Each note is also gated to its
  step and released with a short damper fade, so fast passages stay articulated and slow ones ring.
  The audio device is fed 128-frame chunks, and every key in the run is rendered before playback
  starts, so notes start on their step instead of bunching or stalling on a cold note.
* **Repeated notes are re-struck cleanly:** the old string is damped before the new attack, instead
  of two copies of the same note piling up.
* **Subtle dynamics:** the first note of each step leads, chord notes sit slightly back, and the
  step-to-step level varies a few percent, so repeated chords are not mechanically identical.
* More headroom for big chords (24 voices), a larger audio buffer for smoother playback, and a
  warmer woodblock metronome click.

## V1.3.3 - 2026-12-06

### Preview moved to Studio

* **Preview through the speakers**, the metronome, the 3-2-1 count-in and the volume now live in
  **Studio**, under Humanize, instead of at the bottom of the Play drawer where they were easy to
  miss. The controls and their saved settings are unchanged; only the location moved.
* The Play drawer keeps the width fix that stops the Song and Tempo cards from losing their right
  edge at a 90% UI scale and at 1280-1600 px window widths.
* **Studio stacks its two columns on a narrow window**, so Pitch, Chords and Notation stay reachable
  at the smallest supported 1040 px window instead of sitting past the right edge.

## V1.3.2 - 2026-12-06

* The Library's **Add songs…** button shows its full label where the row has room and the icon alone
  (with its tooltip) in a narrow panel. At the default window size the text was clipped to half a
  word; it is never cut off now.

## V1.3.1 - 2026-12-06

### Added songs stay visible

* After **Add songs…**, a multi-file **Open song**, a song pack or a **Save** that creates a song, the
  Library now clears its search and switches back to **All** before selecting the new rows. A saved
  Favorites/Recent filter or an old search could otherwise leave freshly added songs out of sight,
  which looked exactly like an import that did nothing.

## V1.3 - 2026-12-06

### Adding all your songs at once

* **Open songs or packs can select many files at once.** Choosing several `.txt` sheets, `.json`
  projects or `.zip` packs now adds every readable song to the Library and selects the new rows,
  instead of loading only the first one into the editor.
* **Add songs… on the Library page** does the same for one file or many: everything chosen is copied
  into your library, so it appears in the list you are looking at. A song that is already there is
  selected instead of duplicated under a `Name (2)` file.
* A batch import reports unreadable files together after adding the good ones, so one bad sheet does
  not hide the rest.
* Dropping several files on the window adds them all; a single sheet still opens in the editor, and
  **Save** keeps it.
* The Library count says "1 song" instead of "1 songs".

## V1.2 - 2026-12-06

### A real installed app (and a real uninstall)

* **Install for this PC** turns a downloaded `.exe` or portable folder into a normal per-user
  Windows app: it is copied to `%LOCALAPPDATA%\Programs\Auto Piano Studio` and gets a **Start menu**
  entry (so Windows Search lists it as an app), a **Desktop** shortcut, and an entry in
  **Settings > Apps** with an **Uninstall** button. The first launch offers it once;
  *Appearance > About and help* has the same **Install for this PC** / **Uninstall** buttons.
* **Uninstall** removes the program, both shortcuts and the Apps entry, and deliberately keeps every
  song and setting in `%LOCALAPPDATA%\AutoPianoStudio`. It is also the command Windows runs from
  Settings > Apps, Start menu search or Control Panel: `AutoPianoStudio.exe --uninstall`
  (`--quiet` skips the question).
* Installing and uninstalling are per-user - no administrator prompt - and use the setup's own
  Apps & Features entry, so an install made with `AutoPianoStudio-Setup.exe` and one made from the
  single `.exe` are the same app and upgrade in place instead of being listed twice.
* Portable mode stays portable: a `portable.txt` next to the .exe is never installed, never offered,
  and keeps its data beside the app.
* Uninstalling from **Settings > Apps** (or `--uninstall`) while Auto Piano Studio is open now says
  so and removes nothing, instead of deleting the entry and leaving a 58 MB program folder behind.
  The in-app **Uninstall** button still works, because that window is the copy being removed.
* *Appearance > About and help* stacks its actions in one column, so every button (including the new
  **Install for this PC** / **Uninstall**) is reachable at the default 800 px window.

## V1.1 - 2026-12-06

### Desktop and opening songs

* **A Desktop shortcut is now created on first launch** when a copied build has none - including the
  portable folder and the single `.exe`. The start menu/installer shortcut is still there; the app
  just no longer depends on the setup having created one. The first-run check is remembered, so a
  shortcut you delete later stays deleted. *Appearance > About and help > Create desktop shortcut*
  remains available.
* **Open song** is now a button in the Play editor's tool row, next to Find / Chord quantizer /
  Format, so a song file can be opened without hunting through the Song card. The Song card's
  **Open** button and drag-and-drop onto the window all use the same dialog.
* `AutoPianoStudio.exe "My Song.txt"` opens or imports the file on launch, so dropping a song onto a
  desktop shortcut works. It accepts `.txt`, `.json`, `.zip`, `.mid` and `.midi`.

### Play layout

* The Play drawer is 16 px wider and lays its content out at the drawer's **actual** width instead of
  the target width. The cards now have real breathing room at 1600 px and at a 90% UI scale, where
  they previously had only a 1 px margin and could lose their right edge.
* The main column can shrink to make room for the drawer instead of pushing it past the window edge.
* Added layout coverage at 90%, 100% and 125% UI scale, 1280 and 1600 px wide, including a check that
  the drawer itself ends inside the page.

## V1 - 2026-12-06

### Play layout

* The Play side panel no longer cuts off the right side of the Song, Tempo, Preview, Game focus,
  analysis, marks and game-profile cards. Long setting titles and values wrap, the Tempo fields use
  one column, and narrow button rows stack, so everything stays inside the drawer at 1280 px and up.
* The editor tool bar is split into compact rows, so Find / Chord quantizer / Format / Import MIDI
  and Transpose no longer push their right edge out of view.

### Installer and icon

* **`AutoPianoStudio-Setup.exe`** - a per-user Windows installer (no administrator prompt) that
  installs under `%LOCALAPPDATA%\Programs\Auto Piano Studio` and creates a **Desktop shortcut** and a
  **Start Menu** entry. Keep *Create a desktop shortcut* ticked, install, then double-click the new
  shortcut. The uninstaller removes the program and shortcuts but leaves your songs and settings in
  `%LOCALAPPDATA%\AutoPianoStudio`.
* The installer is built from the onedir app folder, so the installed copy starts faster than the
  one-file build and is friendlier to antivirus products. The standalone `.exe` and portable zip are
  still available.
* **Create desktop shortcut** in *Appearance > About and help* works in the standalone `.exe` and the
  portable folder too, using the current executable and icon.
* A new five-key piano icon at 16-256 px, embedded in both executables, the installer and every
  shortcut.
* CI builds and smoke-tests the installer (install, Desktop/Start Menu targets, `--selftest`,
  uninstall) and publishes it beside the existing downloads.

## 3.0.1 - 2026

**Fixed: the app did not start.** The windowed 3.0.0 .exe closed before showing a window because
`main.py` called `safety.attach_log()`, a helper that only existed on the internal `Safety` class; the
same crash happened from source. Every check missed it because `--selftest` and the tests all returned
before that line. The module-level wrapper is back, a test now runs the start-up prelude, and CI
launches the built .exe for ten seconds and fails if it exits on its own.

## 3.0.0 - 2026

The release that makes Auto Piano Studio something you can hand to someone: one .exe, obvious saving,
and playback that cannot leave a key held.

### Download and run

* **`AutoPianoStudio.exe`** - one file, no Python, no installer, no administrator rights, no internet.
* **`AutoPianoStudio-portable.zip`** - the same app as a folder for people whose antivirus dislikes
  one-file executables.
* A three-step welcome on first launch: open the songs folder, play the demo (sound only), pick your
  game window. The six small demo songs ship with the app.
* **One instance only:** a second launch says the app is already running, so hotkeys are never
  registered twice.

### Where your files live

* The .exe writes to `%LOCALAPPDATA%\AutoPianoStudio` instead of next to itself, so it works from
  Downloads, a read-only folder or a synced OneDrive path.
* `portable.txt` next to the .exe keeps everything beside the .exe (USB sticks).
* `AUTOPIANO_DATA_DIR` points the app at any folder.
* Upgrading from the source version **copies** songs, settings and library into the new folder on first
  launch (nothing is moved or deleted; name clashes keep both files).
* If `%LOCALAPPDATA%` is not writable the app falls back to `%TEMP%` and says so. It never writes into
  `C:\Program Files`.

### Saving and exporting

* **Save**, **Save a copy**, **Export** and **Copy** are one click from the Song card and the editor's
  right-click menu. No menu bar was added.
* Export a V1-compatible sheet `.txt`, a project `.json` (every header setting and mark), a `.zip` song
  pack with a manifest, or a Standard MIDI File.
* Import `.txt`, `.json`, `.zip`, `.mid`, the clipboard, or drag a file onto the window.
* Every write is atomic, keeps the previous version in `.history/`, confirms before overwriting and
  never edits the original when you save a copy or export. Exports default to `Exports/` and remember
  the last folder. The Library can batch-export a selection.
* Unsaved editor text is never discarded silently: loading another song, pasting, playing the demo or
  closing the window offers Save / Discard / Cancel first.
* Legacy songs stay byte-for-byte identical until you save them.

### Playback safety

* One owner (`safety.py`) releases every held key on Stop, Panic, window close, tray quit, Qt quit,
  `atexit`, uncaught exceptions, worker-thread crashes and a stalled player thread.
* A watchdog releases the keys when the player stops advancing; its timeout is at least twice the
  longest chord, so long notes are not cut.
* `crash_log.txt` with a readable traceback, plus **Copy diagnostics** (version, data folder, song count,
  releases, last crash).
* The hotkey thread restarts once on failure with a banner; `--safe-mode` always opens with no hotkeys
  and no tray.

### Extras

* **Game profiles** (`autopiano_games.json`): name + window title + transpose + delay + speed (+ theme),
  applied only at the start of a run.
* **Safe hotkey preset** (opt-in Ctrl+Alt+F3-F10) for games that use F-keys; saved F-key bindings are
  never changed silently.
* Corrupt `autopiano_settings.ini` is recovered automatically (the bad file is kept aside, a `.bak` of
  the good one remains).
* **Check for updates** (About card) opens the Releases page. No telemetry, no startup network access,
  no self-update.
* `--version` and `--selftest` for scripts and CI.

### Build and tests

* PyInstaller 6.22.3 + `pyinstaller-hooks-contrib` 2026.10, pinned in `requirements-dev.txt`, with
  committed onefile and onedir specs, an icon and a Windows version resource.
* The suite runs from a checkout with **no personal songs**: six tiny original songs in `tests/songs`
  are the fixtures (and the app demos). Real-library tests are opt-in via `AUTOPIANO_SONG_DIR`.
* CI (GitHub Actions, `windows-latest`) runs the suite on Python 3.12 and 3.13, builds both executables,
  runs `--selftest` on each and attaches the files plus `SHA256SUMS.txt` to a draft release for tags.
* Fixed the two long-standing test failures: `relative_time` no longer raises on pre-1970 timestamps
  Windows cannot format, and the every-song test accepts both legacy and format 2 files.
* `style.StyleManager.apply_stylesheet` skips an identical stylesheet, which makes window creation and
  startup about three times faster.

## 2.0.0

The V2 release: sidebar UI, 27 themes, HUD 2.0, layout modes (Full, Compact, Mini Player), the library
with setlists and version history, the editor, preview synth, count-in, MIDI import, tempo marks,
bookmarks, humanize profiles and the game focus guard. See the README sections.

## 1.0.0

Python port of the AHK AutoPiano_Ultimate v18: the same songs, timing, hotkeys and HUD.
