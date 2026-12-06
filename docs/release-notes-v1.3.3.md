# Auto Piano Studio V1.3.3

V1.3.3 moves the sound settings out of the Play drawer and into **Studio**, where they sit with
Humanize and the rest of the instrument settings.

## Highlights

* **Preview through the speakers, the metronome, the 3-2-1 count-in and the volume now live in
  Studio**, directly under Humanize. They used to be at the bottom of the Play drawer, where they
  were easy to miss and needed scrolling.
* The controls and their saved settings are unchanged; only the location moved.
* The Play drawer keeps its width fix: the Song and Tempo cards fit at 1280-1600 px windows and at
  90% and 100% UI scale, so their right edge is no longer cut off.
* **Studio stacks its two columns on a narrow window**, so Pitch, Chords and Notation stay reachable
  at the smallest supported 1040 px window instead of being cut off on the right.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,156,737 bytes (39.2 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 59,241,918 bytes (56.5 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | 59,138,831 bytes (56.4 MiB) | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `619bd0bbec48476f0fa2f3518e191c8e578c8e7e659f33f3960c8ffd835959dc`
* `AutoPianoStudio-portable.zip` `7e9085c4c171837ce9b0b49a3ae7ba658c44b54d0d642f11eeee658bd4c2c125`
* `AutoPianoStudio.exe` `6fc3126bcb25f97d2cb39d774d0f276947a2e4edde5d54bccf9c9d9c29fef9ea`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once. If Windows or your antivirus
blocks the downloaded Setup, right-click it > **Properties** > **Unblock** (or run
`Unblock-File .\AutoPianoStudio-Setup.exe` in PowerShell), then open it. The SHA-256 above confirms
the download before you run it.

## Where the preview controls are

1. Open **Studio** in the left sidebar.
2. Find **Preview & metronome** under **Humanize**.
3. Turn on **Preview through the speakers**, and optionally the metronome and the 3-2-1 count-in.

Existing settings are kept: installing over V1.3.2 does not reset the preview, metronome, count-in or
volume choices, and your songs stay in `%LOCALAPPDATA%\AutoPianoStudio`.

## Checks

* **558 tests passed** (7 skipped) in the headless suite, including checks that the preview controls
  are inside Studio and visible, that Studio stacks at the 1040 px minimum width, and the Play
  drawer card-width checks at 90% and 100% UI scale and at 1280 and 1600 px.
* Both packaged builds pass `--selftest` and the end-to-end self-install/uninstall test in a temporary
  folder; the installer/shortcut/uninstaller test runs in CI.
* Measured layout at 1040x680, 1240x800, 1280x800 and 1600x900: no clipped buttons or segmented
  controls in the Play drawer or Studio, and no Studio card past the page edge.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
