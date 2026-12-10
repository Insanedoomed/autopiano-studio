## About this release

V1.5 adds **Practice**: paste a sheet and learn it one key at a time. Play still sends the sheet to
the game; Practice turns the same sheet into a lesson that waits for you. Everything from V1.4 is
still here. After installing, **Appearance → About** shows **Build 2026-12-10.10**, so you can
confirm you are running this build.

![Auto Piano Studio V1.5 in the Stealth theme: the whole window, the theme-coloured title bar and the F11 Full screen cap](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-window.png)

![Auto Piano Studio V1.5, the Practice page](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-practice.png)

![The Practice game HUD: C4 + G4 and its two key caps](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-practice-hud.png)

## Highlights

* **A sixth page, Practice.** Paste a sheet into its editor, press **Practice** on the Play page, or
  load a song from the Library. A 61-key piano lights the next key or chord. There is no timer: the
  app waits until you play the step. A chord is done when every key in it has been pressed once, in
  any order.
* **Load from the Library.** **Library** on the Practice page opens a searchable picker; the
  Practice button on the Library page and its context menu also open the selected song in Practice.
  No copy and paste, and the Play editor is not changed.
* **A clearer room to learn in.** A taller keyboard, a large next-note prompt, key caps for the keys
  to press, a compact sheet card and a side column for the score, range and aids.
* **Practice over a real game.** Pick the game window with **Game** (or Play's **Pick window**), then
  turn on **Practice over the game**. A small always-on-top HUD shows the next note, the remaining
  keys and the score while that window keeps the focus. The app reads the keys you press in the game
  only while it is in front; it sends nothing. Use windowed or borderless mode (exclusive fullscreen
  hides every overlay). If the game runs as administrator, start this app as administrator too.
  **Move HUD** lets you place the overlay; it is click-through otherwise.
* **A wrong key does not move on.** It turns red, sounds softer, and is counted, but the step stays
  until it is right, so a mistake cannot skip a note. The lesson says which key was wrong and which
  keys are still needed.
* **Learn the key, not only the song.** The prompt names every note (C4, E4, G4 ...) and the
  computer keys to press (t, o ...; a black key says Shift+C or Shift+1). A lit white key also writes
  its note name on the key. **Listen** plays the step through the Preview synth before you try it.
  Rests are skipped, so a site copy works as it is.
* **Practice one hard part.** Set a first and last practice step and repeat only that passage.
  **Skip step** moves on without a mistake; **Stop** ends the pass and unlocks the sheet;
  **Restart** begins the range again with a fresh score.
* **Progress.** Step, accuracy, current streak and best streak, plus the number of steps done,
  wrong keys and skipped steps. The end-of-pass summary puts it in one line.
* **Learning aids.** Every key you press sounds through the Preview synth, right or wrong; wrong
  and repeated keys are softer, so you hear what you played. The on-screen piano also plays any key
  before and after a pass, so you can use the app as an instrument. Click a key to play and score
  it. A **Volume** slider with a percentage and a **Test sound** button use the same level as
  Studio; there is no separate sound switch, and Volume 0 is silent. If Practice is silent, the
  aids card says when Volume is 0 or the audio output failed. **Test sound** raises a 0 Volume, then
  plays a chord; if you still hear nothing, check Windows volume, mute and the output device.
  Listen to each new step automatically, and show or hide the note names. The switches are
  remembered between launches.
* **Dashes are rests by default.** **Treat '-' as a rest** on the Play page now starts on and is
  remembered, so a dash waits for a step instead of pressing the `-` key. In free play, the key you
  pressed shows as a key cap right above the piano, and the on-screen key moves down and lights up
  while it sounds.
* **No key is sent to the game.** Practice is local to the window. Starting practice stops a run
  that is already playing, so no practice note can reach the game. The game HUD only reads the keys.
  The piano stays white and black in every theme, so its keys never disappear into a skin.
* **F2 Preview works from its header cap.** Every F-key cap is now a button; clicking F2 toggles
  Preview, just like pressing F2.
* **A finished window frame.** The title bar draws the app mark in the theme's colours, like the
  sidebar, so it changes with F9. On Windows 11 the caption follows the theme too, and the native
  frame keeps drag, resize, Aero Snap and Snap Layouts. The header strip ends with a clickable
  **F11 Full screen** cap. F11 works while this window has the focus, and plain F11 cannot be
  assigned to a global action, so the game's own F11 is not touched. **Esc** returns at the old
  size; a maximized window comes back maximized.

## More screenshots

<p>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot.png" width="49%" alt="The Play page: sheet editor, transport and Song card"></a>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-library.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-library.png" width="49%" alt="The Library page: songs, queue and setlists"></a>
</p>

<p>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-studio.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-studio.png" width="49%" alt="The Studio page: humanize, pitch, chords and Preview"></a>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-appearance.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-appearance.png" width="49%" alt="The Appearance page: themes, layout and the HUD"></a>
</p>

<p>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-hotkeys.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/v1.5/docs/screenshot-hotkeys.png" width="49%" alt="The Hotkeys page: every global hotkey and the safe preset"></a>
</p>

Older versions and their installers stay available in the
[version history](https://github.com/Insanedoomed/autopiano-studio/blob/main/docs/VERSIONS.md).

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

The full suite passes on Python 3.12. The release downloads are built by CI from the tag, as
before.
