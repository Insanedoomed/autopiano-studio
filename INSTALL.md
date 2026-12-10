# Install

## The easy way: download the installer

1. Open the [Releases](https://github.com/Insanedoomed/autopiano-studio/releases/latest) page.
2. Download **`AutoPianoStudio-Setup.exe`**.
3. If Windows says the file came from another computer: right-click > **Properties** > **Unblock** >
   **OK**. Or in PowerShell: `Unblock-File .\AutoPianoStudio-Setup.exe`.
4. Double-click the setup. Leave **Create a desktop shortcut** ticked and finish.
5. Double-click the new **Auto Piano Studio** shortcut on your Desktop. (The installer also adds a
   Start Menu entry and can launch the app for you.)

Every older version keeps its installers too. See [Version history](docs/VERSIONS.md).

The installer is **per-user**: it needs no administrator prompt and puts the program in
`%LOCALAPPDATA%\Programs\Auto Piano Studio`. Your songs and settings stay in
`%LOCALAPPDATA%\AutoPianoStudio`, so installing, updating or uninstalling the program never deletes
them. There is no service, driver or internet access. Windows 10 or 11, 64-bit.

### Standalone and portable alternatives

The installer is recommended, but the app still runs without one:

* **`AutoPianoStudio.exe`** - one file; download and double-click. The first launch offers to
  **install it for this PC**: it is copied to `%LOCALAPPDATA%\Programs\Auto Piano Studio` and gets a
  Start Menu entry, a Desktop shortcut and an entry in **Settings > Apps** with an **Uninstall**
  button. **Appearance > About and help** has the same **Install for this PC** / **Uninstall** buttons
  (and **Create desktop shortcut** recreates the Desktop one). `AutoPianoStudio.exe --install` does it
  from a terminal.
* **`AutoPianoStudio-portable.zip`** - unzip it anywhere and run `AutoPianoStudio.exe`; starts faster
  and antivirus products are friendlier to it. It offers the same install on first launch. Add an
  empty `portable.txt` next to the .exe to skip the offer and keep everything beside it.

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

`SHA256SUMS.txt` in the release lists the SHA-256 of all three downloads if you want to verify one.

### Where it keeps your files

The installed program lives in `%LOCALAPPDATA%\Programs\Auto Piano Studio`. Your songs, settings and
library live in `%LOCALAPPDATA%\AutoPianoStudio` (type `%LOCALAPPDATA%` in the Explorer address bar to
open it). The **About** card shows the exact data path and opens it.

* Using the standalone/portable build? Create an empty file called `portable.txt` next to the .exe to
  keep everything beside it (USB stick, portable drive).
* Want another folder? Set `AUTOPIANO_DATA_DIR` before launching:
  `set AUTOPIANO_DATA_DIR=D:\Piano && AutoPianoStudio.exe`.
* Do **not** put the standalone .exe in `C:\Program Files`: Windows blocks unsigned writes there. The
  installer never installs there. If `%LOCALAPPDATA%` itself is not writable, the app falls back to
  `%TEMP%\AutoPianoStudio` and says so in the About card.

### Updating

Run the new `AutoPianoStudio-Setup.exe` over the old install. It reuses the same per-user folder and
leaves the data folder alone. With the standalone build, replace the old `AutoPianoStudio.exe`. Your
songs and settings live in the data folder, not in the .exe, so they stay. Keep
`autopiano_settings.ini`, `autopiano_library.json`, `autopiano_profiles.json`, `autopiano_games.json`,
the song `.txt` files and the `Setlists/`, `Custom_Themes/`, `.history/` and `Backup_Archive/` folders
when you move a library by hand.

Upgrading from the old source version? The first launch **copies** songs and settings from the folder
that holds `main.py` into the new data folder (nothing is moved or deleted; name clashes become
`Name (2).txt`) and shows a notice with **Open songs folder**.

### Uninstalling

Open **Settings > Apps > Installed apps > Auto Piano Studio > Uninstall**, or right-click **Auto Piano
Studio** in Windows Search / the Start menu and choose **Uninstall**, or use **Appearance > About and
help > Uninstall** inside the app. The program, its Desktop and Start Menu shortcuts and its Apps
entry are removed; `%LOCALAPPDATA%\AutoPianoStudio` is deliberately left alone so your songs and
settings are not lost. Delete that folder yourself if you want a completely clean removal.

The standalone/portable build uninstalls the same way once you accepted **Install for this PC** on its
first launch; `AutoPianoStudio.exe --uninstall` does it from a terminal (`--uninstall --quiet` skips the
confirmation). If you never installed it, just delete the .exe (or the unzipped folder).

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
powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1
```

The installer build needs [Inno Setup 6](https://jrsoftware.org/isdl.php). `tools/build_installer.ps1`
finds `ISCC.exe` automatically, or pass `-Iscc <path>`. It writes
`dist\AutoPianoStudio-Setup.exe` and does not touch your data folder.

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
