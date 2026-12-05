# Publishing a release

The repository is live at <https://github.com/Insanedoomed/autopiano-studio> and 3.0.0 is published at
<https://github.com/Insanedoomed/autopiano-studio/releases/tag/v3.0.0>. CI builds every `v*` tag into a
**draft** release with the files attached; a maintainer reviews it and publishes.

## 1. The repository and the version

`version.py` is the single source: `--version`, the About card, the .exe's Windows version resource
(the specs write `build/version_info.txt`) and the docs all use it. Bump `__version__` there for a new
release, and make sure `REPO_SLUG` still points at the right repository - it powers *Check for updates*.

For a fresh fork, use its URL instead:

```bash
git remote add origin https://github.com/<you>/<repo>.git
git push -u origin main
```

and replace `Insanedoomed/autopiano-studio` in `version.py`, `README.md`, `INSTALL.md`,
`docs/release-notes-v3.0.0.md` and `.github/ISSUE_TEMPLATE/config.yml`.

## 2. Build the files

CI does this on a tag (see the workflow's artifact list), but building locally first catches spec
problems:

```bat
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pyinstaller --noconfirm AutoPianoStudio.spec
pyinstaller --noconfirm AutoPianoStudio-portable.spec
dist\AutoPianoStudio.exe --selftest
dist\AutoPianoStudio-portable\AutoPianoStudio.exe --selftest
```

Then the zip and checksums (PowerShell):

```powershell
Compress-Archive -Path dist\AutoPianoStudio-portable\* -DestinationPath dist\AutoPianoStudio-portable.zip -Force
$files = @("dist\AutoPianoStudio.exe", "dist\AutoPianoStudio-portable.zip")
$lines = foreach ($f in $files) {
    $hash = (Get-FileHash $f -Algorithm SHA256).Hash.ToLower()
    "{0}  {1}" -f $hash, (Split-Path $f -Leaf)
}
$lines | Set-Content -Encoding ascii SHA256SUMS.txt
```

## 3. Test once on a clean Windows PC

No Python, no prior install. This is the only proof the .exe is "download and run". Do it before calling a
release final: 3.0.0 is published with the checklist still open, and its notes say so.

1. Copy `AutoPianoStudio.exe` to a fresh machine (or a new Windows sandbox/VM) and unblock it
   (Properties > Unblock).
2. Double-click. SmartScreen: **More info > Run anyway**.
3. The welcome opens. **Play the demo** makes sound and sends no keys.
4. **Pick your game window**, choose Notepad (type something in it first so it has a title).
5. Load `Demo Twinkle`, click into Notepad, press **F4**. Letters appear; **F5** stops; the last key
   is released.
6. Open the data folder from the About card: `%LOCALAPPDATA%\AutoPianoStudio` holds the six demo songs,
   `autopiano_settings.ini` and `autopiano.log`.
7. Change the theme, close, relaunch: the theme is remembered.
8. Stop the app while a song plays (close the window): no key stays held in Notepad.

Record the numbers for the release notes: file size, cold start (first launch after download) and warm
start (second launch), and the data folder path. A screen recording of steps 3-5 (30-60 s, ScreenToGif
or Xbox Game Bar `Win+G`) belongs in the release notes as `demo.gif`.

## 4. Tag and publish

```bash
git tag v3.0.0
git push origin v3.0.0
```

The **CI** workflow then runs the tests on 3.12 and 3.13, builds both executables, runs `--selftest` on
each, writes `SHA256SUMS.txt` and creates a **draft** release attached to the tag with the three files
(uploaded only after `gh release view --json tagName` confirms the right tag; needs
`permissions: contents: write`, already set). The checkout uses `fetch-depth: 0` so the tag exists for
`gh release create --verify-tag`.

Use `docs/release-notes-v3.0.0.md` as the notes for 3.0.0; a new tag without a matching file gets
GitHub's generated notes. Review the draft at *Releases*, replace the size/SHA-256 lines with the
attached files' values, add the screenshot and the GIF, then **Publish release**.

Without CI (or to upload by hand):

```powershell
gh release create v3.0.0 --draft --title "Auto Piano Studio 3.0.0" --notes-file docs/release-notes-v3.0.0.md `
  dist\AutoPianoStudio.exe dist\AutoPianoStudio-portable.zip SHA256SUMS.txt
```

`gh` may not be installed; the web UI works the same way (*Releases > Draft a new release*, choose the
tag, upload the three files).

## 5. What is intentionally not done

* **Code signing.** A certificate costs money and needs an identity check. Without it SmartScreen shows
  *More info > Run anyway* once per download; document it, do not hide it.
* **Auto-update.** The app only opens the Releases page from *Check for updates*. Silent self-updates
  need signing and a hosting story; they are out of scope and would contradict the local-first design.
* **An installer.** A single .exe and a portable zip cover the use case without services, registry
  entries or administrator rights.
* **A Mac/Linux build.** The input layer is Win32 `SendInput`; the rest is portable, but this release is
  Windows 10/11 x64 only.
