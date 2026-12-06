# Auto Piano Studio V1.1

A small follow-up to V1 for the two things that were still getting in the way: the right side of the
Play page, and getting a desktop icon and a song file into the app.

## Highlights

* **The Play side panel now has room to breathe.** It is 16 px wider, and its contents use the
  drawer's real width rather than its target width. At a 1600x900 window and a 90% UI scale the cards
  previously had only a 1 px margin and could lose their right edge; they now have proper space. The
  main column shrinks first, so the drawer is never pushed past the window edge.
* **A Desktop shortcut is created on first launch.** The installed copy already gets one from setup;
  the standalone `.exe` and portable folder now create **Auto Piano Studio** on the Desktop too, so
  there is always an icon to double-click. The first-run check is remembered, so deleting the
  shortcut later keeps it deleted. *Appearance > About and help > Create desktop shortcut* recreates
  it at any time.
* **Open song is in the Play editor's tool row**, next to Find / Chord quantizer / Format. Use it to
  open a `.txt` sheet, `.json` project, `.zip` song pack or `.mid` file without hunting through the
  side panel. Dragging a file onto the window and the Song card's **Open** button still work too.
* **Launch with a song file:** `AutoPianoStudio.exe "My Song.txt"` opens or imports it at startup.
  This also makes dropping a file onto the desktop shortcut useful.
* Everything from V1 remains: installer and portable builds, five-key icon, six demo songs, theme
  editor, HUD, game profiles, MIDI import/export, version history, hotkeys and the release-on-stop
  safety net.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,634,477 bytes (39.7 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 62,450,580 bytes (59.6 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. Unzip and run `AutoPianoStudio.exe`. |
| `AutoPianoStudio.exe` | 60,556,449 bytes (57.8 MiB) | One file; download and double-click. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `3aa006d8cf9659ec79a3b819f5fb64dae37a1d46eee237499864c239972e6e13`
* `AutoPianoStudio-portable.zip` `356f22c14b8c268f7dd3ce7b980461ece6575940711b4d85d8ad9cd4aff4a656`
* `AutoPianoStudio.exe` `a890f4bd2a19479d05092f942736dc99053d0fbcae5c3eca2081436fab54ca24`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection.

The app is not code-signed, so SmartScreen - and some antivirus products such as Norton - may show a
warning on first launch. Choose **More info > Run anyway** / **Allow**. The portable zip is the same app
in a folder and is far less likely to be flagged.

## Installation

1. Run `AutoPianoStudio-Setup.exe`.
2. If Windows marked the download as coming from the internet, choose **More info > Run anyway** once.
3. Leave **Create a desktop shortcut** ticked and finish setup.
4. Double-click **Auto Piano Studio** on the Desktop.

If you prefer no installer, download the single `.exe` or unzip the portable folder and run it. Its
first launch creates the Desktop shortcut for you. There is no service, driver, administrator prompt or
startup network access.

## Opening a song

* Click **Open song** in the Play page's tool row.
* Or click **Open** in the Song card.
* Or drag a `.txt` / `.json` / `.zip` / `.mid` file onto the app window.
* Or run `AutoPianoStudio.exe "C:\path\My Song.txt"`.

A `.txt` sheet opens in the editor; **Save** adds it to your library. Packs are imported into the
library directly. Nothing is written over the original file.

## Checks

* **522 tests passed** (7 skipped) in the headless suite, including the start-up prelude.
* Play drawer checked at **90%, 100% and 125%** UI scale at 1280 px and 1600 px wide, including the
  actual drawer edge inside the page and every card's right edge.
* The first-run desktop-shortcut marker is unit-tested, and shortcut creation was exercised against
  the packaged app's helper with a temporary Desktop.
* CI runs the suite, both `--selftest`s, the one-file launch check and the installer smoke test in a
  clean runner; the installer test covers setup-created Desktop and Start Menu shortcuts.
* `--selftest` is run on both the one-file and portable builds in CI.
* `SHA256SUMS.txt` is written with LF endings and verified after upload.
* Installer metadata: `V1.1`, Windows resource `1.1.0.0`.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
