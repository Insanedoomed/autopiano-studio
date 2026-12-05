# Install

## The easy way: download the .exe

1. Open the [Releases](https://github.com/Insanedoomed/autopiano-studio/releases/latest) page.
2. Download **`AutoPianoStudio.exe`** (one file, simplest) or **`AutoPianoStudio-portable.zip`**
   (a folder, starts faster; unzip it anywhere first).
3. If Windows says the file came from another computer: right-click > **Properties** > **Unblock** >
   **OK**. Or in PowerShell: `Unblock-File .\AutoPianoStudio.exe`.
4. Double-click `AutoPianoStudio.exe`.

That is the whole install. There is no installer, no service, no driver, no administrator prompt and no
internet access. Windows 10 or 11, 64-bit.

### SmartScreen and antivirus

The app is **not code-signed** (a certificate costs money), so the first launch may show
*Windows protected your PC*:

> **More info** > **Run anyway**

New unsigned executables also produce occasional false positives in antivirus products, usually because
the one-file build unpacks itself into `%TEMP%` at launch. If that happens:

* use **`AutoPianoStudio-portable.zip`** - a plain folder is much friendlier to scanners;
* or **Run anyway / Allow** in your antivirus, and report the false positive to Microsoft at
  <https://www.microsoft.com/en-us/wdsi/filesubmission> (choose *I believe this file is incorrectly
  detected*) so the signature is removed for everyone.

`SHA256SUMS.txt` in the release lists the SHA-256 of both files if you want to verify a download.

### Where it keeps your files

The app writes into `%LOCALAPPDATA%\AutoPianoStudio` (type `%LOCALAPPDATA%` in the Explorer address bar
to open it). The **About** card shows the exact path and opens it.

* Want everything next to the .exe (USB stick, portable drive)? Create an empty file called
  `portable.txt` in the .exe's folder.
* Want another folder? Set `AUTOPIANO_DATA_DIR` before launching:
  `set AUTOPIANO_DATA_DIR=D:\Piano && AutoPianoStudio.exe`.
* Do **not** put the .exe in `C:\Program Files`: Windows blocks unsigned writes there. If
  `%LOCALAPPDATA%` itself is not writable, the app falls back to `%TEMP%\AutoPianoStudio` and says so in
  the About card.

Uninstalling is deleting the .exe (or the unzipped folder) and, if you want, the data folder above.

### Updating

Download the new `AutoPianoStudio.exe` and replace the old one. Your songs and settings live in the data
folder, not in the .exe, so they stay. Keep `autopiano_settings.ini`, `autopiano_library.json`,
`autopiano_profiles.json`, `autopiano_games.json`, the song `.txt` files and the `Setlists/`,
`Custom_Themes/`, `.history/` and `Backup_Archive/` folders when you move a library by hand.

Upgrading from the old source version? The first launch **copies** songs and settings from the folder
that holds `main.py` into the new data folder (nothing is moved or deleted; name clashes become
`Name (2).txt`) and shows a notice with **Open songs folder**.

## From source (developers)

Python 3.13 (3.12 also works):

```bat
py -3.13 -m pip install -r requirements.txt
py -3.13 main.py
```

or double-click `Start AutoPiano.bat`, which installs PySide6 on the first run and then starts the app
with Python 3.13 (or another installed Python 3.11+).

PySide6 is the only runtime dependency. A source checkout keeps its data next to `main.py`, exactly as
before; `AUTOPIANO_DATA_DIR` overrides that.

To build the executables yourself:

```bat
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pyinstaller --noconfirm AutoPianoStudio.spec
pyinstaller --noconfirm AutoPianoStudio-portable.spec
dist\AutoPianoStudio.exe --selftest
```

## Troubleshooting

| Problem | Fix |
|---------|-----|
| SmartScreen / antivirus blocks it | See [SmartScreen and antivirus](#smartscreen-and-antivirus) above; the portable zip is the usual answer. |
| The app does not open | Run `AutoPianoStudio.exe --safe-mode` in a terminal. It starts without hotkeys and without the tray. If that works, a hotkey is owned by another app - change it on the Hotkeys page. |
| Another copy is already running | Only one instance may run (otherwise hotkeys would be registered twice). Close the one in the tray, or use **Quit** there. |
| Keys go nowhere in the game | Click **Pick window** and choose the game. If the game runs as administrator, start this app as administrator too. The HUD needs a windowed or borderless game. |
| A key stays held in the game | Press **F6** (Panic). It stops at once and releases every key. |
| Stuck settings / strange layout | Close the app, rename `autopiano_settings.ini` in the data folder; a fresh one with defaults is created next launch. |
| Where is the crash log? | `crash_log.txt` in the data folder (About card opens the folder). **Copy diagnostics** also copies the version and environment for a bug report. |
| The demo songs are missing | They are copied into the data folder on the first launch only. Open the data folder and check; to bring them back, delete `.demos-installed` there and restart. |

`AutoPianoStudio.exe --version` prints the version; `--selftest` runs a headless self check and exits
with 0 (used by CI).
