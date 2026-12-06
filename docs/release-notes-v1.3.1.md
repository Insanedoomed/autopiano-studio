# Auto Piano Studio V1.3.1

V1.3 made **Open songs or packs** and **Add songs…** take a whole folder of songs. V1.3.1 closes the
last way those songs could still look missing: the Library remembers your last filter and search, so a
successful import could land outside the rows you were looking at.

## Highlights

* **Newly added songs are always shown.** After **Add songs…**, a multi-file **Open song**, a `.zip`
  song pack, or a **Save** that creates a song, the Library clears its search box and switches back to
  **All**, then selects the new songs. A saved **Favorites**/**Recent** filter or an old search can no
  longer hide them.
* Everything in V1.3 remains: multi-file open, the Library's **Add songs…** button, no duplicate
  `Name (2)` copies, one message for unreadable files, batch drops and the "1 song" count.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,657,596 bytes (39.7 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 62,475,324 bytes (59.6 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | 60,582,173 bytes (57.8 MiB) | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `88f4f425fba549e6905300faa93e19476259b7034016ccd13e5487292833af8a`
* `AutoPianoStudio-portable.zip` `9691ee075f511b9e0bac788f415782d28abcbb9d75a0ec0b20006271d85b74d3`
* `AutoPianoStudio.exe` `2c81f2b4f7256f28b07a6aacff5629ccb6333506c454b5a965fbc91e14d3bcbc`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once.

## Adding a folder of songs

1. Open **Library** and click **Add songs…** next to the song count.
2. Select all your `.txt` files (Ctrl+A) and choose **Open**.
3. Every song appears in the list, selected; click **Load** to play one.

The same multi-file selection works from **Open song** in the Play tool row, and dropping the files on
the window does it too. If a file is not a readable sheet, it is named in one message after the others
are added.

## Checks

* **554 tests passed** (7 skipped) in the headless suite, including imports while Favorites and a
  search are active, a pack opened under a filter, and a new song saved under a filter.
* Both packaged builds pass the end-to-end self-install test; CI runs the suite on 3.12 and 3.13, the
  installer test and both self-install tests.
* The Library's **Add songs…** button is inside the panel at 800 px and at 1600x900.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
