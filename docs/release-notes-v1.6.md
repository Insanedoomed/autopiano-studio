## About this release

V1.6 adds a faster way to find things, a piano sound that ships inside the app, and more ways to shape and learn a song. Everything from V1.5 is still here.

![Auto Piano Studio V1.6 in the Stealth theme: the whole window, the theme-coloured title bar and the F11 Full screen cap](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-window.png)

![Auto Piano Studio V1.6, the Practice page](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-practice.png)

![The Practice game HUD: C4 + G4 and its two key caps](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-practice-hud.png)

## Highlights

* **Ctrl+K command palette.** One search box for every page, the main actions and every Library song. Type a few letters, use Up/Down, press Enter. The search icon beside the theme chip opens it too.
* **Legacy Grand Piano ships inside the app.** On start the app installs the keys in `Piano_Sound` and puts back any missing file without overwriting yours. It becomes the saved sound once; after that the sound picker keeps your choice. **Retro** is the built-in synth in both pickers.
* **Your own piano keys and soundfonts.** Put a folder of recorded keys (one file per key, like `A4vH.flac`; H is loud, L is soft), a `.sf2`, an `.sfz` or one recording in `Piano_Sound`, click **Reload**, and pick it in the **Piano sound** picker on the Preview card or in Practice. The app gives every key the nearest sample, shifts it to the right pitch and saves a key bank in `.key-cache`, so later starts are instant. A file that is not valid is named with the reason.
* **A piano that sounds like one.** Preview plays the loud H keys and rings for about 0.85 s; Practice uses soft L keys for chords and for wrong or repeated keys. A new **Test** button plays a C E G chord and names the key sample it used. A sound switch swaps the whole bank in one step, fades notes still ringing, and the button says **Wait** until the keys are ready.
* **Practice records.** A clean whole-song Library pass saves the best accuracy, best streak, pass count and date. A pass that stops early or skips a step writes nothing.
* **Beats per bar.** The metronome counts 1-12 beats in a bar and accents beat 1, so 3/4 and 6/8 click correctly. The value is saved and follows a tempo change.
* **Practice stays quiet in the game.** A key you press in the game no longer sounds through the app too. Keys pressed or clicked in the app, and **Listen**, still sound, and a wrong key still flashes red on the HUD.
* **Three more themes.** Lavender, Citrine and Rose Gold bring **36 built-in themes**, each with its own HUD palette.
* **Smooth page switches.** A page change fades a snapshot of the old page over the live new page, so typing and scrolling never run through a blur.
* **Song notes.** The Song card has a **Note** line, saved in the song header as `note:` and kept per track. Older versions ignore the line.
* **Browse SheetMusicGo.** **Browse** opens the site, **Paste** reads its Copy text as written, and **Open** opens one song link. **Paste timing** fills Target BPM and Match length, with **Undo** to restore them. The link and length are saved in the song header.
* **F2 and the F-keys stay reliable.** A key another program owns is retried for about a minute and reports when it works again, and **Retry keys** on the Hotkeys page tries again. F-keys also work while the window has the focus. Preview says **Preview on** on every page, and the administrator warning checks the picked game.
* **Smaller helpers.** **Load a random song** in the palette; **Stop** and **Open songs folder** in the tray menu; a click-to-play hint under the Practice piano.

## More screenshots

<p>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot.png" width="49%" alt="The Play page: sheet editor, transport and Song card"></a>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-library.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-library.png" width="49%" alt="The Library page: songs, queue and setlists"></a>
</p>

<p>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-studio.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-studio.png" width="49%" alt="The Studio page: humanize, pitch, chords and Preview"></a>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-appearance.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-appearance.png" width="49%" alt="The Appearance page: themes, layout and the HUD"></a>
</p>

<p>
  <a href="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-hotkeys.png"><img src="https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/445e521c2601d45a804e2f31d20f3b20bd41eff6/docs/screenshot-hotkeys.png" width="49%" alt="The Hotkeys page: every global hotkey and the safe preset"></a>
</p>

Older versions and their installers stay available in the
[version history](https://github.com/Insanedoomed/autopiano-studio/blob/main/docs/VERSIONS.md).

## Download

| File | What it is |
|------|------------|
| `AutoPianoStudio-Setup.exe` | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. Installs the same V1.6 app as the portable zip. |
| `AutoPianoStudio-portable.zip` | The app as a folder; starts faster and is friendlier to antivirus. Unzip it and run `AutoPianoStudio.exe`. |
| `AutoPianoStudio.exe` | One file; download, double-click and accept **Install for this PC**. |
| `SHA256SUMS.txt` | SHA-256 of all three downloads. |

Windows 10 / 11, 64-bit. No Python and no administrator rights. The app is not code-signed, so SmartScreen may show **More info > Run anyway** once. If Windows or your antivirus blocks the download, right-click it > **Properties** > **Unblock**, then open it. The attached `SHA256SUMS.txt` lists the same SHA-256 values.

SHA-256:

* `AutoPianoStudio-Setup.exe` — `48265e41e84112d9a1d582cbc1282c44ae08fece4ee640fbbcbebb0c98034445`
* `AutoPianoStudio-portable.zip` — `0febd9e139c3bd185049a5dd0b57cb89e4d60b932c8f6347b4964a44932266b7`
* `AutoPianoStudio.exe` — `3f2340dced8c29781f45f53a0d9af45fba08cec0bc208deb2f539ec0ec7a5e03`
