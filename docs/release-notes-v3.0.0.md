# Auto Piano Studio 3.0.0

The first release you can hand to someone who does not have Python: download one file, double-click,
play.

![The Play page](https://github.com/Insanedoomed/autopiano-studio/raw/main/docs/screenshot.png)

## Download

| File | Size | What it is |
|------|------|------------|
| `AutoPianoStudio.exe` | 59,077,361 bytes (56.3 MiB) | One file. Double-click it. |
| `AutoPianoStudio-portable.zip` | 59,180,803 bytes (56.4 MiB) | The same app as a folder: starts faster, friendlier to antivirus. Unzip and run `AutoPianoStudio.exe`. |
| `SHA256SUMS.txt` | - | SHA-256 of both files. |

Windows 10 / 11, 64-bit. **No Python, no installer, no administrator rights, no internet connection.**

The app is not code-signed, so SmartScreen says *Windows protected your PC* on the first launch:
**More info > Run anyway**. If your antivirus flags the one-file build (it unpacks itself at launch),
use the portable zip instead.

## What is new

* **One-click .exe** with a three-step welcome: open the songs folder, play the demo (sound only),
  pick your game window. Six demo songs are included.
* **Your data lives in `%LOCALAPPDATA%\AutoPianoStudio`** - not next to the .exe - so it works from
  Downloads, OneDrive or a read-only folder. `portable.txt` keeps everything next to the .exe;
  `AUTOPIANO_DATA_DIR` picks any folder. Upgrades from the source version copy their songs and settings
  over on first launch (nothing is moved or deleted).
* **Saving is obvious:** Save, Save a copy, Export and Copy are one click from the Song card and the
  editor's right-click menu. Export a sheet, a full project, a `.zip` song pack or a `.mid`; import
  `.txt`/`.json`/`.zip`/`.mid`, the clipboard or a dropped file. Writes are atomic, keep a backup in
  `.history/`, confirm before overwriting and never touch the original when you save a copy.
* **A key can no longer get stuck:** Stop, Panic, close, tray quit, crashes, uncaught exceptions,
  a dead hotkey thread and a stalled player all release every held key. `crash_log.txt` and
  **Copy diagnostics** make bug reports useful. `--safe-mode` always opens (no hotkeys, no tray).
* **Game profiles** (`autopiano_games.json`): name + window title + transpose + delay + speed + theme,
  applied at the start of a run.
* **Safe hotkey preset** (opt-in `Ctrl+Alt+F3-F10`) for games that use the F-keys. Saved F-key bindings
  are never changed silently.
* **Check for updates** in the About card opens this page. No telemetry, no network on startup,
  no self-update.

## Measured on the build machine (Windows 11 x64)

* `AutoPianoStudio.exe --selftest` on the packaged one-file build: **exit 0**, frozen build, all checks
  passed (data folder, song round trip, sheet/project/pack/MIDI export, key press/release, six bundled
  demos, demo install, offscreen window, diagnostics).
* `AutoPianoStudio.exe --version`: **~2.2 s** per launch (one-file unpack + start). The portable folder takes **~1.0 s**.
* The portable build's `--selftest`: **exit 0** in 7.7 s; its folder is 141 MiB before zipping.
* Built with Python 3.12.10 and PyInstaller 6.22.3 on this machine; CI rebuilds the same specs with Python 3.13 for the attached files. **The sizes and SHA-256 above come from the local build, so replace them (and `SHA256SUMS.txt`) with the CI files' values if they differ before publishing.**
* Test suite: see the CI badge. It runs on Python 3.12 and 3.13 from a checkout with no personal songs.
* **Not measured here:** a clean-PC cold/warm launch and the 30-60 s demo GIF. Follow the checklist in
  `docs/RELEASE.md` before publishing, or treat this release as a draft until you have.

## Known limitations

* Windows only (Win32 `SendInput`). The rest of the app is portable, but this release targets Windows
  10/11 x64.
* Elevated games: Windows ignores input from a non-elevated process. Start this app as administrator
  too if the game runs elevated; it never elevates itself.
* Exclusive fullscreen hides the HUD (use windowed or borderless).
* Unsigned and no auto-update, on purpose: no certificate, no silent update channel.
