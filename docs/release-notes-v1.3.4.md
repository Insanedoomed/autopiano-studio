# Auto Piano Studio V1.3.4

V1.3.4 rebuilds the Preview piano and fixes its tempo. It should now sound like a piano and play
fast songs at the tempo shown, instead of turning them into a wash.

## Highlights

* **A real piano voice.** Each note is built from a detuned string pair through the middle of the
  piano (or one rich string in the bass and treble), inharmonic partials with random starting
  phases, a short felt-hammer knock, a bright attack that settles into a natural decay, and a small
  room reverb. Bass and treble notes carry 20 partials, so low notes keep their body and high notes
  keep their sparkle.
* **The tempo is the tempo you see.** Preview used to include the 35 ms keyboard key-hold in every
  ms-mode step, so a displayed 504 BPM played at about 389. Preview sends no keys, so it now uses
  the delay exactly; BPM-mode playback remains exact.
* **Notes are gated to their step.** Fast passages are articulated with a short damper fade instead
  of every note ringing for two seconds and blurring the rhythm. Slow passages still ring.
* **Every key is prepared before playback starts**, and the audio device is fed small chunks
  (128 frames), so a note starts on its step instead of waiting for a 371 ms block, bunching with
  the next notes, or stalling while a cold note is synthesized.
* **Repeated notes are re-struck cleanly.** The previous string is damped before the new attack, so
  repeated notes no longer pile up into a phasey thump.
* **Subtle dynamics.** The first note of each step leads, chord notes sit slightly back, and the
  step-to-step level varies a few percent, so repeated chords are not mechanically identical.
* 24 voices for big chords, a larger audio buffer for smoother playback, and a warmer woodblock
  metronome click.

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio-Setup.exe` | 41,171,471 bytes (39.3 MiB) | **Recommended.** Per-user installer with Desktop and Start Menu shortcuts. |
| `AutoPianoStudio-portable.zip` | 59,246,593 bytes (56.5 MiB) | The same app as a folder; starts faster and is friendlier to antivirus. |
| `AutoPianoStudio.exe` | 59,142,749 bytes (56.4 MiB) | One file; download, double-click, and accept **Install for this PC**. |
| `SHA256SUMS.txt` | - | SHA-256 of all three downloads. |

SHA-256:

* `AutoPianoStudio-Setup.exe` `8c355d94ee4b845c322c5704283bdf86100c29a1c70a94ef3adcbaee690d980d`
* `AutoPianoStudio-portable.zip` `daaecb1e1af5f95f82ff66c0abd8f47781d6fa971ea4ac6aa87124e9756d9c85`
* `AutoPianoStudio.exe` `83118e1f1479052bcc0a7effbde6913ca49e0d64f49e90f9d53bf655b74cfacd`

Windows 10 / 11, 64-bit. No Python, no administrator rights, no internet connection. The app is not
code-signed, so SmartScreen may show **More info > Run anyway** once. If Windows or your antivirus
blocks the downloaded Setup, right-click it > **Properties** > **Unblock** (or run
`Unblock-File .\AutoPianoStudio-Setup.exe` in PowerShell), then open it. The SHA-256 above confirms
the download before you run it.

## How to hear it

1. Open **Studio** in the left sidebar.
2. Under **Humanize**, turn on **Preview through the speakers**.
3. Open a song and press **F4** (or **Play**). The same button works for the demo.

The Preview settings and your songs stay in `%LOCALAPPDATA%\AutoPianoStudio`; installing over an
earlier version does not reset them.

## Checks

* **568 tests passed** (7 skipped) in the headless suite, including new checks for the zero-hold
  preview grid, per-step note gating, repeated-note damping, rendered pitch/headroom, the audio pull
  size, pre-warming every transformed key before the engine starts, and chord dynamics.
* Both packaged builds pass `--selftest` and the end-to-end self-install/uninstall test in a
  temporary folder.
* The audio itself was checked by waveform and spectrum analysis (fundamental/harmonic balance,
  attack and decay, limiter behaviour). It was not auditioned on speakers in the build environment;
  the download is the listening test.

## Known limitations

* Windows only: the input layer uses Win32 `SendInput`.
* Elevated games ignore input from a non-elevated app. Start Auto Piano Studio as administrator too if
  the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD; use windowed or borderless mode.
* The app is unsigned and does not auto-update. *Check for updates* only opens the Releases page.
