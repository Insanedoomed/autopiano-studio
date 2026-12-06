# Auto Piano Studio V1.2

V1.2 makes Auto Piano Studio behave like a normal Windows program when you use the single `.exe` or
the portable folder, and fixes the About card so its buttons and text are actually reachable.

## Highlights

* **Install for this PC.** The downloaded `.exe` and the portable folder now ask once, on first launch,
  whether to install themselves. Accept, and the app is copied to
  `%LOCALAPPDATA%\Programs\Auto Piano Studio` and gets:
  * a **Start menu** entry, so Windows Search finds **Auto Piano Studio** as an app;
  * a **Desktop** shortcut;
  * an entry in **Settings > Apps** with a working **Uninstall** button, and an **Uninstall** action
    when you right-click the app in Search or the Start menu.

  *Appearance > About and help* has the same **Install for this PC** and **Uninstall** buttons, plus a
  line saying whether this copy is installed. `AutoPianoStudio.exe --install` does it from a terminal.
* **Uninstall keeps your songs.** Removing the app deletes the program, both shortcuts and the Apps
  entry, and deliberately leaves `%LOCALAPPDATA%\AutoPianoStudio` alone, so your songs, setlists and
  settings are waiting after a reinstall. `AutoPianoStudio.exe --uninstall` does it from a terminal
  (`--quiet` skips the question).
* **Uninstalling from Settings > Apps while the app is open tells you to close it** instead of
  removing the Apps entry and leaving an orphaned program folder behind. The in-app **Uninstall**
  button works while the app is open, because that window is the copy being removed.
* **Installing from the setup and installing from the `.exe` are the same app.** Both use the setup's
  own Apps & Features entry, so an upgrade replaces the entry instead of listing the app twice.
* **Portable mode stays portable.** A `portable.txt` next to the `.exe` is never installed, never
  offered, and keeps everything beside the app.
* **About and help is readable again.** Its actions are stacked in one column, and its text follows
  the visible page width, so no button or explanation sits off the right edge at the default window
  size. The page can also scroll sideways when it is wider than the window.

Everything from V1.1 remains: the Play drawer layout, the automatic Desktop shortcut, **Open song**,
opening a song from the command line, the installer, themes, HUD, game profiles, MIDI import/export
and the release-on-stop safety net.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,653,823 bytes (39.7 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 62,472,637 bytes (59.6 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | 60,579,908 bytes (57.8 MiB) | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `d0516cfe19b4443ee0697db6ce32e8db81ce8da748710a3c5fea957df81f41d6`
* `AutoPianoStudio-portable.zip` `7a1f408b705f787e9e06d4cb58ec4dc6ed76114db29d1ff6e9320ea3c1257a84`
* `AutoPianoStudio.exe` `6f435f08e6888db9e7caf620d038ab34250356a984d2c5fea9914ece41eee22d`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once.

## Uninstalling

Open **Settings > Apps > Installed apps > Auto Piano Studio > Uninstall**, or right-click **Auto Piano
Studio** in Windows Search / the Start menu and choose **Uninstall**, or use **Appearance > About and
help > Uninstall** inside the app. Your songs and settings stay in `%LOCALAPPDATA%\AutoPianoStudio`;
delete that folder yourself for a completely clean removal.

## Checks

* **544 tests passed** (7 skipped) in the headless suite, including the new install/uninstall tests.
* The packaged **one-file and portable builds** each passed an end-to-end self-install test in a temp
  folder: install, Apps & Features values, Start menu and Desktop shortcuts, launch from the Start menu
  shortcut, uninstall, program folder removed, songs preserved, and a second uninstall failing cleanly.
* The real per-user install was exercised on Windows 11: **Auto Piano Studio** appears in
  `Get-StartApps` / `shell:AppsFolder` with an **Uninstall** verb, launches from the Start menu
  shortcut, and `--selftest` passes.
* With the installed app running, `AutoPianoStudio.exe --uninstall --quiet` exits with an error and
  removes nothing; the Apps entry and program stay.
* The About card's seven actions fit inside the 800 px window, and every one of its text lines wraps
  to the visible width there, so the install explanation needs no scrolling.
* `--selftest` is run on both builds in CI; the installer smoke test and the new self-install tests run
  in CI too.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
