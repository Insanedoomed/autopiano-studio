# Auto Piano Studio V1.3.5

V1.3.5 fixes the remaining Preview overlap: notes no longer keep sounding into the next chord,
including notes that start later in a strummed chord.

## Highlights

* **Every chord ends at the next step's exact deadline.** Preview passes the absolute step deadline
  to the synth. Each note computes its remaining tone and damper from that deadline, so a strummed
  chord cannot leave its last note hanging into the next chord. A note that arrives after its
  deadline is dropped instead of smearing.
* **Very long steps are capped** at 1.25 s of tone (plus the short damper). A slow sheet no longer
  holds every note for most of a bar, which was the remaining source of the "jumble".
* **A drier, shorter room and 32 voices.** Reverb wetness is down from 18% to 12%, its tail from
  0.8 s to 0.6 s, and the voice pool grew from 24 to 32, so dense chords stay clear.
* The rebuilt piano from V1.3.4 is unchanged: detuned strings, inharmonic partials, a felt-hammer
  attack, random phases and subtle chord dynamics.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,179,324 bytes (39.3 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 59,249,361 bytes (56.5 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | 59,145,551 bytes (56.4 MiB) | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `bd29721f7bc3ccd6408cf0218c1474c15113aeadfb02df72d7d5c6dbaac00763`
* `AutoPianoStudio-portable.zip` `e3dca0b61f8010098b3e027daf158b0795f38b562d5e3796743ae419f3041471`
* `AutoPianoStudio.exe` `c9ffec4414d7807cc2304c1a73ef00ecd1ace55f368710af91a1133f2a44d35e`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once. If Windows or your antivirus
blocks the downloaded Setup, right-click it > **Properties** > **Unblock** (or run
`Unblock-File .\AutoPianoStudio-Setup.exe` in PowerShell), then open it. The SHA-256 above confirms
the download before you run it.

## How to hear it

1. Open **Studio** in the left sidebar.
2. Under **Humanize**, turn on **Preview through the speakers**.
3. Open a slow or chord-heavy song and press **F4** (or **Play**).

The Preview settings and your songs stay in `%LOCALAPPDATA%\AutoPianoStudio`; installing over V1.3.4
keeps them.

## Checks

* **575 tests passed** (7 skipped) in the headless suite, including strummed-chord deadline, late-note
  drop, long-step cap, gate/release end-time and damper-to-silence checks.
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
