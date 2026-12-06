# Auto Piano Studio V1.3.2

V1.3.2 is a small follow-up to the V1.3 import fix. Songs added with **Add songs…**, a multi-file
**Open song**, a song pack or a new **Save** now always appear in the Library even when a
**Favorites**/**Recent** filter or a search was active (V1.3.1). This build also makes the
**Add songs…** button itself readable at every window size.

## Highlights

* **Newly added songs are always shown.** The Library clears its search and returns to **All** before
  selecting the new rows, so an old filter can no longer hide an import.
* **The Add songs… button is never clipped.** It shows the full label where the row has room and the
  icon alone (with its tooltip) in a narrow panel, instead of half a word at the default window size.
* Multi-file open, batch drops, duplicate-free imports, one message that names unreadable files, and
  the "1 song" count all work as in V1.3.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | SIZE_SETUP | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | SIZE_PORTABLE | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | SIZE_EXE | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `HASH_SETUP`
* `AutoPianoStudio-portable.zip` `HASH_PORTABLE`
* `AutoPianoStudio.exe` `HASH_EXE`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once.

## Adding a folder of songs

1. Open **Library** and click **Add songs…** next to the song count (the icon-only button in a narrow
   window shows the same tooltip).
2. Select all your `.txt` files (Ctrl+A) and choose **Open**.
3. Every song appears in the list, selected; click **Load** to play one.

The same multi-file selection works from **Open song** in the Play tool row, and dropping the files on
the window does it too. If a file is not a readable sheet, it is named in one message after the others
are added.

## Checks

* **555 tests passed** (7 skipped) in the headless suite, including imports while Favorites and a
  search are active, a pack opened under a filter, a new song saved under a filter, and the button's
  label at 800, 1000, 1200 and 1600 px.
* Both packaged builds pass the end-to-end self-install test; CI runs the suite on 3.12 and 3.13, the
  installer test and both self-install tests.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
