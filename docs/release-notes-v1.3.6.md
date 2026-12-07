# Auto Piano Studio V1.3.6

V1.3.6 fixes notes being cut short in Preview, stops accidental scrolling from changing
settings, and keeps the Play drawer's buttons inside the window.

## Highlights

* **Notes ring to the next step, not an arbitrary cap.** The 1.25 s note cap from V1.3.5 is gone.
  A long note now keeps its body until the next step's deadline and then gets the damper fade, so
  slow passages are no longer chopped off. Every key now has the full 2.4 s of cached sample, and a
  longer sample is rendered on demand when a step needs one, so a high note or a very slow passage
  cannot run out of audio early. The deadline still keeps every note from bleeding into the next
  chord.
* **The wheel scrolls the page instead of editing a value.** Hovering over Speed, Corner rounding,
  Opacity, Volume, the UI-scale combo, BPM/Delay fields or another value control and scrolling now
  moves the page. It no longer nudges the control. Click and drag a slider, click a dropdown, or
  use the keyboard to change a value.
* **Action buttons fit at every UI scale.** Save / Save a copy, Export / Copy and New / Open /
  Import are full-width single-column rows, so no right-hand button can run past the card.
* The piano from V1.3.4 and the no-overlap step deadline from V1.3.5 are unchanged.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,173,213 bytes (39.3 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 59,247,903 bytes (56.5 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | 59,146,688 bytes (56.4 MiB) | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `4e61f78b7e88ebaca9749e50f1703ce3855d1007a65d7c6cf7f942e5f41dfd8f`
* `AutoPianoStudio-portable.zip` `ff8fb4288c0730d2d21cd6ef0184bff871b445b317ea2c0afd986d5d5b6de08f`
* `AutoPianoStudio.exe` `91dbf2c1c85d927c8e9ac7d020fb7276169acf169155d99205d64481fca64f5c`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once. If Windows or your antivirus
blocks the downloaded Setup, right-click it > **Properties** > **Unblock** (or run
`Unblock-File .\AutoPianoStudio-Setup.exe` in PowerShell), then open it. The SHA-256 above confirms
the download before you run it.

## How to hear it

1. Open **Studio** in the left sidebar.
2. Under **Humanize**, turn on **Preview through the speakers**.
3. Open a slow or chord-heavy song and press **F4** (or **Play**).

The Preview settings and your songs stay in `%LOCALAPPDATA%\AutoPianoStudio`; installing over V1.3.5
keeps them.

## Checks

* **581 tests passed** (7 skipped) in the headless suite, including long notes and high keys still
  audible 1.5 s into a 2 s step, a 3 s step that extends its sample, an exact 2 s deadline,
  wheel-safe sliders/combos/spinners, page scrolling, and drawer action rows.
* Both packaged builds pass `--selftest` and the end-to-end self-install/uninstall test in a
  temporary folder.
* The audio was checked by waveform and timing analysis, not auditioned on speakers in the build
  environment; the download is the listening test.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
