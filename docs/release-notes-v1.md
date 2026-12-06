# Auto Piano Studio V1

The first public build of Auto Piano Studio: a normal Windows installer with a Desktop shortcut,
a new app icon, and a Play page that stays usable on smaller windows.

## Highlights

* **`AutoPianoStudio-Setup.exe`** installs per-user - no administrator prompt - under
  `%LOCALAPPDATA%\Programs\Auto Piano Studio`. It creates a **Desktop shortcut** (checked by default)
  and a **Start Menu** entry. Double-click the shortcut to start the app.
* The uninstaller removes the program and shortcuts, but leaves songs and settings in
  `%LOCALAPPDATA%\AutoPianoStudio`.
* **Create desktop shortcut** in *Appearance > About and help* also works in the standalone `.exe` and
  the portable folder.
* A new five-key piano icon, with dedicated artwork at 16, 24, 32, 48, 64, 128 and 256 px, is embedded
  in the app, installer and shortcuts.
* The Play side panel no longer cuts off its right edge: setting titles and values wrap, the Tempo fields
  use one column, and narrow button rows stack. The drawer content now fits its viewport at 1280 px and
  wider, with a horizontal fallback for larger UI scales.
* The editor tool bar is split into compact rows, and the main column scrolls instead of hiding the
  bottom transport on a 1280x720 window.
* Everything from 3.0.1 remains: six demo songs, preview/metronome, HUD overlay, game profiles,
  MIDI import/export, version history, themes, hotkeys, and release-on-stop/panic safety.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,131,291 bytes (39.2 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 59,215,448 bytes (56.5 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. Unzip and run `AutoPianoStudio.exe`. |
| `AutoPianoStudio.exe` | 59,111,429 bytes (56.4 MiB) | One file; download and double-click. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `dc0af85b64107538f850ad12bccb62142b6e50527ad606b3d00c917dffd1bf3d`
* `AutoPianoStudio-portable.zip` `e558a6bbad48d93c4d33c5a9ba7e1e3936bd8d7fdbbc2379fd87d30e6ff3fe42`
* `AutoPianoStudio.exe` `ac49c175ec1af592145407acd2cf0ca36a366372168c19ccf612cf5bb457feef`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection.

The app is not code-signed, so SmartScreen - and some antivirus products such as Norton - may show a
warning on first launch. Choose **More info > Run anyway** / **Allow**. The portable zip is the same app
in a folder and is far less likely to be flagged.

## Installation

1. Run `AutoPianoStudio-Setup.exe`.
2. If Windows marked the download as coming from the internet, choose **More info > Run anyway** once.
3. Leave **Create a desktop shortcut** ticked and finish setup.
4. Double-click **Auto Piano Studio** on the Desktop.

The setup is per-user and installs to `%LOCALAPPDATA%\Programs\Auto Piano Studio`. There is no service,
driver, administrator prompt or startup network access.

## Checks

* **520 tests passed** (7 skipped) in the headless test suite, including the start-up prelude and the
  layout regressions above.
* `--selftest` passed for both the one-file and portable builds.
* The installer was exercised at its temporary and real default per-user paths: Desktop and Start Menu
  targets, launching the Desktop shortcut, `--selftest`, uninstall, and a sentinel file proving the
  uninstaller leaves user data alone.
* The Play side panel is checked at 1280 and 1600 px wide, and at 125% UI scale; the bottom transport is
  reachable by scrolling at 1280x720.
* `SHA256SUMS.txt` is written with LF line endings and verifies with `sha256sum -c`.
* Installer metadata: `V1`, Windows resource `1.0.0.0`.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
