# Auto Piano Studio V1.3

V1.3 fixes adding a folder of songs: **Open** only took one file at a time, and a `.txt` went into the
editor instead of the Library, so a selection of 30 songs left the Library empty.

## Highlights

* **Select all your songs at once.** **Open songs or packs** now accepts a multi-file selection. Pick
  any number of `.txt` sheets, `.json` projects or `.zip` packs and every readable song is copied into
  your Library and selected, ready to play.
* **Add songs… on the Library page.** A new button next to the song count always adds what you choose
  to the Library, even a single file, so the songs appear in the list you are looking at.
* **No duplicates.** A song that is already in the Library is selected instead of being imported again
  as `Name (2)`.
* **One bad file does not hide the rest.** Unreadable files are reported together after the good ones
  have been added.
* **Dropping several files** on the window adds them all. A single sheet still opens in the editor,
  where **Save** keeps it.
* The Library count says "1 song" rather than "1 songs".

Everything from V1.2 remains: self-install, the Apps & Features entry with Uninstall, songs kept on
uninstall, portable mode, and the About layout.

## Download

| File | What it is |
|------|------------|
| `AutoPianoStudio-Setup.exe` | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | SHA-256 of all three downloads. |

Sizes are shown on the release page. Windows 10 / 11, 64-bit. No Python, no administrator rights, no
internet connection. The app is not code-signed, so SmartScreen may show **More info > Run anyway**
once.

## Adding a folder of songs

1. Open **Library** and click **Add songs…** next to the song count.
2. Select all your `.txt` files (Ctrl+A) and choose **Open**.
3. Every song appears in the list, selected; click **Load** to play one.

The same selection works from **Open song** in the Play tool row, and dropping the files on the window
does it too. If a file is not a readable sheet, it is named in one message after the others are added.

## Checks

* **551 tests passed** (7 skipped) in the headless suite, including new tests for a multi-file
  selection, the Library button, duplicates, a bad sheet and a multi-file drop.
* Importing the 58 real `.txt` songs from this project's folder into an empty library adds all 58 and
  selects them, with no warnings.
* Both packaged builds pass the end-to-end self-install test; CI runs the suite on 3.12 and 3.13, the
  installer test and both self-install tests.
* The Library's new button is inside the panel at 800 px and at 1600x900.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
