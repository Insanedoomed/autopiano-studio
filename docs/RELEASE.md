# Publishing a release

The repository is live at <https://github.com/Insanedoomed/autopiano-studio>. V1.6 (tag `v1.6`)
is published. V1.6 is the current latest release, so `/releases/latest` opens it. CI builds every
`v*` tag into a published release with the files attached; review it afterwards and edit the page
if something is off.

## 1. The repository and the version

`version.py` is the single source: `--version`, the About card, the .exe's Windows version resource
(the specs write `build/version_info.txt`) and the docs all use it. Bump `__version__` there for a new
release, and make sure `REPO_SLUG` still points at the right repository - it powers *Check for updates*.
For V1.6 the display string is `V1.6` and the tag is `v1.6`; the Windows resource is `1.6.0.0`.

For a fresh fork, use its URL instead:

```bash
git remote add origin https://github.com/<you>/<repo>.git
git push -u origin main
```

and replace `Insanedoomed/autopiano-studio` in `version.py`, `README.md`, `INSTALL.md`,
`docs/release-notes-v1.6.md` and `.github/ISSUE_TEMPLATE/config.yml`.

The README screenshots in `docs/` use the Stealth theme. Play, Practice, Library, Studio,
Appearance and Hotkeys are real V1.6 captures (about 1600 x 870); `screenshot-window.png` is the
Play capture, which shows the title bar and the F11 Full screen cap. The Practice HUD is an
offscreen render (468 x 158). Replace them after a visible UI change.
`tools/make_screenshots.py` renders Play and Library offscreen for a quick check, but offscreen
text can miss the real font unless the Windows fonts are registered first.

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
powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1
```

The local `dist-v16` handoff is built with Python 3.12.10. The V1.6 release assets came from
`dist-v16`, not from CI: the CI run for tag `v1.6` passed its tests and build, but its `release`
job was cancelled, so it did not upload files. The assets were uploaded by hand. A CI-built
release uses Python 3.13 and produces the files in `dist/`.

The installer build needs Inno Setup 6 (install it from <https://jrsoftware.org/isdl.php>); the app
itself does not. Then the zip and checksums (PowerShell):

```powershell
Compress-Archive -Path dist\AutoPianoStudio-portable\* -DestinationPath dist\AutoPianoStudio-portable.zip -Force
$files = @("dist\AutoPianoStudio.exe", "dist\AutoPianoStudio-portable.zip", "dist\AutoPianoStudio-Setup.exe")
$lines = foreach ($f in $files) {
    $hash = (Get-FileHash $f -Algorithm SHA256).Hash.ToLower()
    "{0}  {1}" -f $hash, (Split-Path $f -Leaf)
}
# LF endings so the checksums also verify with sha256sum on Linux/macOS.
[IO.File]::WriteAllText((Join-Path (Get-Location) "SHA256SUMS.txt"), (($lines -join "`n") + "`n"), [Text.Encoding]::ASCII)
```

Before tagging, run the packaged builds' own install/uninstall test (it redirects everything to a
temp folder, a throwaway registry key and a temp Desktop, so it never touches a real install):

```powershell
powershell -ExecutionPolicy Bypass -File tools\test_self_install.ps1
powershell -ExecutionPolicy Bypass -File tools\test_self_install.ps1 -Exe dist\AutoPianoStudio.exe
```

## 3. Test once on a clean Windows PC

No Python, no prior install. This is the only proof the installer and the .exe are "download and run".
Do it before calling a release final: V1.6 should be installed on a clean PC before it is called final.

1. Copy `AutoPianoStudio-Setup.exe` to a fresh machine (or a new Windows sandbox/VM) and unblock it
   (Properties > Unblock).
2. Double-click. SmartScreen: **More info > Run anyway**. Finish setup with **Create a desktop
   shortcut** ticked; no administrator prompt appears.
3. Double-click the new **Auto Piano Studio** desktop shortcut. The welcome opens. **Play the demo**
   makes sound and sends no keys.
4. **Pick your game window**, choose Notepad (type something in it first so it has a title).
5. Load `Demo Twinkle`, click into Notepad, press **F4**. Letters appear; **F5** stops; the last key
   is released.
6. Open the data folder from the About card: `%LOCALAPPDATA%\AutoPianoStudio` holds the six demo songs,
   `autopiano_settings.ini` and `autopiano.log`. The program itself is in
   `%LOCALAPPDATA%\Programs\Auto Piano Studio`.
7. Change the theme, close, relaunch: the theme is remembered.
8. Stop the app while a song plays (close the window): no key stays held in Notepad.
9. Uninstall from **Settings > Apps**; both shortcuts and the program go, while
   `%LOCALAPPDATA%\AutoPianoStudio` keeps your songs and settings.

Also install a downloaded one-file `.exe` with **Appearance > About and help > Install for this PC**
and uninstall it from there, to check the self-install on the real shell.

## 4. Tag and publish

> **Tag only a clean tree.** A tag names a commit, not the files on disk. Commit every V1.6 file,
> then run `git status --short`; the output must be empty. A tag on a dirty tree publishes the old
> code with a new version number.

```bash
git tag v1.6
git push origin v1.6
```

The **CI** workflow then runs the tests on 3.12 and 3.13, builds both executables and the installer,
runs `--selftest` plus a ten-second launch, tests the installer end to end and both packaged builds'
own install/uninstall in a temp folder, writes `SHA256SUMS.txt` and creates the release attached to
the tag with all four files (needs `permissions: contents: write`, already set). The `release` job runs `gh release create --verify-tag`, which checks that the tag exists on GitHub.

The `release` job waits for approval in the `release` environment; approve it in **Actions** so the
upload can start. For V1.6, CI did not upload the files: the `release` job was cancelled and the
assets were uploaded by hand; see the `dist-v16` note in section 2.

Use `docs/release-notes-v1.6.md` as the notes for V1.6; a new tag without a matching file gets GitHub's
generated notes. Review the release at *Releases* afterwards; the attached `SHA256SUMS.txt` has the
final checksums. Then add the new version to `docs/VERSIONS.md` and commit it. Never delete an older
release, tag or asset: every previous version must stay downloadable.

The release is published directly, not saved as a draft: a `--draft` release for an existing tag can come
back internally untagged, and publishing it later invents a second tag (that is how 3.0.0 and 3.0.1 both
came out as `untagged-...`). `gh release view --json tagName` is checked before the upload, and the job
fails if it does not match the tag.

Without CI (or to upload by hand):

```powershell
gh release create v1.6 --verify-tag --title "Auto Piano Studio V1.6" --notes-file docs/release-notes-v1.6.md `
  dist\AutoPianoStudio.exe dist\AutoPianoStudio-portable.zip dist\AutoPianoStudio-Setup.exe SHA256SUMS.txt
```

`gh` may not be installed; the web UI works the same way (*Releases > Draft a new release*, choose the
tag, upload the four files).

## 5. What is intentionally not done

* **Code signing.** A certificate costs money and needs an identity check. Without it SmartScreen shows
  *More info > Run anyway* once per download; document it, do not hide it.
* **Auto-update.** The app only opens the Releases page from *Check for updates*. Silent self-updates
  need signing and a hosting story; they are out of scope and would contradict the local-first design.
* **An all-users install.** The installer is deliberately per-user (`%LOCALAPPDATA%\Programs`) so it
  never needs an administrator prompt; `C:\Program Files` is not used.
* **A Mac/Linux build.** The input layer is Win32 `SendInput`; the rest is portable, but this release is
  Windows 10/11 x64 only.
