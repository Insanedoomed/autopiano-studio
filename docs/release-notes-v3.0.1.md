# Auto Piano Studio 3.0.1

**Fixed: 3.0.0 did not start.** The windowed 3.0.0 .exe closed immediately ("Failed to execute
script") because the start-up code called a log helper that only existed on the internal `Safety`
class, so it crashed before the first window. Every check passed because all of them returned before
that line. The helper is back, a test now runs the start-up prelude, and CI launches the built .exe
for ten seconds and fails if it exits on its own. If you downloaded 3.0.0, replace it with 3.0.1.

Everything else is 3.0.0; the full feature list is in the [3.0.0 notes](https://github.com/Insanedoomed/autopiano-studio/releases/tag/v3.0.0).

![The Play page](https://raw.githubusercontent.com/Insanedoomed/autopiano-studio/main/docs/screenshot.png)

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio.exe` | 60,521,230 bytes (57.7 MiB) | One file. Double-click it. |
| `AutoPianoStudio-portable.zip` | 62,414,914 bytes (59.5 MiB) | The same app as a folder: starts faster, friendlier to antivirus. Unzip and run `AutoPianoStudio.exe`. |
| `SHA256SUMS.txt` | 183 bytes | SHA-256 of both files. |

SHA-256: `AutoPianoStudio.exe` aa6ba2f9…195e, `AutoPianoStudio-portable.zip` 540fe569…ef4f;
`SHA256SUMS.txt` has the full values.

Windows 10 / 11, 64-bit. **No Python, no installer, no administrator rights, no internet connection.**

The app is not code-signed, so Windows SmartScreen - and some antivirus products such as Norton - may
block the one-file .exe on the first launch: choose **More info > Run anyway** / **Allow**, or use
`AutoPianoStudio-portable.zip`, which is the same app in a folder and far less likely to be flagged.

## Checks

* `--selftest` (exit 0) on both attached builds before upload: data folder, song round trip,
  sheet/project/pack/MIDI export, key press/release, six bundled demos, demo install, offscreen window,
  diagnostics.
* CI launches the built one-file .exe for ten seconds and fails if it exits on its own - the check that
  would have caught 3.0.0.
* The 506-test suite runs on Python 3.12 and 3.13 from a checkout with no personal songs, including the
  start-up prelude.
* **Still to do on a clean PC:** the cold/warm launch numbers and a 30-60 s demo GIF; the checklist is in
  `docs/RELEASE.md`.

## Known limitations

* Windows only (Win32 `SendInput`). The rest of the app is portable, but this release targets Windows
  10/11 x64.
* Elevated games: Windows ignores input from a non-elevated process. Start this app as administrator
  too if the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD (use windowed or borderless).
* Unsigned and no auto-update, on purpose: no certificate, no silent update channel.
