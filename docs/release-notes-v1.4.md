## About this release

V1.4 is a calmer, sharper studio. It adds six themes (33 in total), tempo changes, tap tempo and
swing, F2 Preview, and fixes white flashes, audio recovery, the Mini Player, and the sheet
follow-scroll. After installing, **Appearance → About** shows **Build 2026-12-09.6**, so you can
confirm you are running this build.

![Auto Piano Studio V1.4, the Play page](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.4/docs/screenshot.png)

## Highlights

* **A calmer window.** The whole window no longer flashes white when Animations is switched, a page
  fades, or the theme changes. The app palette now follows the theme, and the window background, main
  page area and sidebar paint their own background. On Windows, the **Keep window on top** button
  changes only the z-order, so the normal path no longer flashes or takes the focus from the game.
* **Six new themes.** Cobalt, Sakura Night, Copper, Abyss, Porcelain and Cloud join the set. Each has
  its own HUD key colours and note style, so F9 changes the overlay too. That makes **33 built-in
  themes**.
* **Tempo changes, tap tempo and swing.** Put the cursor in the sheet, set *BPM at the cursor*, and
  press *Add at cursor*; the change is saved in the song header and the player follows it. Each of the
  three tracks keeps its own tempo map. *Tap* (or Ctrl+T) sets the BPM from the median of up to eight
  taps. A 0-60 % **Swing** control lengthens the first step of every pair and shortens the second.
* **F2 Preview.** The header strip, the Hotkeys page and the safe preset (Ctrl+Alt+F2) all show it.
  It can be rebound like every other key, and the tray uses the same toggle. Turning Preview while a
  run is playing stops that run once and switches when its keys are released.
* **Preview recovers when Windows stops the audio output.** A device change, sleep or wake can stop
  the audio sink. A stopped sink now counts as stopped, starting again opens a fresh one, and a 3 s
  watchdog reopens it while Preview or the metronome needs sound.
* **The Mini Player gives the window back properly.** Leaving it returns the size and position the
  window had, stays maximized when it was maximized, and reopens maximized after a restart.
* **The sheet follows the playing line.** It scrolls a line at a time, never moves a line that is
  already visible, and never chases stale geometry or scrolls a hidden tab.
* **The BPM is read at the note value the sheet uses.** A sheet copied from a site now opens at the
  division that reads a real tempo (Rush E: 1/16 notes, 158 BPM). The Library's BPM column shows the
  same number, and the status line says which reading it used.
* **A V1 song starts at 1.0x.** A V1 file has no saved speed; it now opens at 1.0x instead of keeping
  the last song's slider. A V1.4 song still opens at its own saved speed, and the Tempo card says what
  a non-1.0x speed does to the played tempo and length.
* **A partial loop shows the whole song's length too.** With Loop End at 50%, the duration says
  "0:50 of 1:38", so a short reading from a loop cannot be mistaken for the song's own length.
* **A song's own tempo map sets its Library BPM and length.** The Library reads the saved tempo
  changes and shows the BPM in effect at the first step. The Tempo card also says what the Speed
  slider does at 2x.
* **More polish.** Each page has a quiet line that says what it is for. Cards and the sidebar have
  softer surfaces and a hairline highlight. The HUD has a top light, an accent hairline, a round
  playhead and a status dot. The 3-2-1 count-in is a badge that fits the slim Bar style. A hairline of
  the theme's accent runs across the top of the window, and every card header icon sits in a soft
  accent chip.

## Download

| File | What it is |
|------|------------|
| `AutoPianoStudio-Setup.exe` | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | SHA-256 of all three downloads. |

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once. If Windows or your antivirus
blocks the download, right-click it > **Properties** > **Unblock** (or run
`Unblock-File .\AutoPianoStudio-Setup.exe` in PowerShell), then open it. The attached
`SHA256SUMS.txt` confirms the download before you run it.

## Upgrade

Your songs and settings stay in `%LOCALAPPDATA%\AutoPianoStudio`; installing over V1.3.6 keeps them.
V1 song files still open and play unchanged. V1.4 adds optional `speed:`, `swing:` and tempo marks to
its own song header.

## Checks

* **665 tests passed** (8 skipped) in the headless suite.
* Both packaged builds pass `--selftest`.
* CI builds and tests the installer end to end.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
