# Test the packaged app's own install/uninstall without touching the real
# Apps & Features entry, Start menu or Desktop: everything is redirected to
# %TEMP% and a throwaway HKCU key.
#
#   .\tools\test_self_install.ps1                                  # portable build
#   .\tools\test_self_install.ps1 -Exe dist\AutoPianoStudio.exe    # one-file build

param(
    [string]$Exe = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Exe) { $Exe = Join-Path $root "dist\AutoPianoStudio-portable\AutoPianoStudio.exe" }
if (-not (Test-Path $Exe)) { throw "missing $Exe" }

# A hosted runner's %TEMP% can carry an 8.3 short name ("RUNNER~1"), and a
# shortcut stores the long spelling, so a short install folder made the target
# checks fail. .NET resolves the name; install everything under the long path
# so the folder, the shortcuts and the Apps entry agree.
$tempRoot = ([System.IO.Path]::GetFullPath($env:TEMP)).TrimEnd("\")
if (-not $tempRoot -or -not (Test-Path $tempRoot)) { $tempRoot = $env:TEMP }
$e2e = Join-Path $tempRoot ("ap-self-install-" + $PID)
$key = "AutoPianoStudioSelfInstallTest$PID"
$regPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$key"
$installDir = Join-Path $e2e "program"
$menuDir = Join-Path $e2e "Start Menu\Programs"
$deskDir = Join-Path $e2e "Desktop"
$dataDir = Join-Path $e2e "data"
$menuLnk = Join-Path $menuDir "Auto Piano Studio.lnk"
$deskLnk = Join-Path $deskDir "Auto Piano Studio.lnk"
$installed = Join-Path $installDir "AutoPianoStudio.exe"

$env:AUTOPIANO_INSTALL_DIR = $installDir
$env:AUTOPIANO_INSTALL_KEY = $key
$env:AUTOPIANO_START_MENU_DIR = $menuDir
$env:AUTOPIANO_SHORTCUT_DESKTOP = $deskDir
$env:AUTOPIANO_DATA_DIR = $dataDir

function Assert($condition, $message) {
    if (-not $condition) { throw $message }
}

Remove-Item $e2e -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $e2e | Out-Null
New-Item -ItemType Directory -Force $dataDir | Out-Null
$song = Join-Path $dataDir "My Song.txt"
Set-Content -Path $song -Value "c d e f g"

$startedIds = @()
try {
    # ---- install ---------------------------------------------------------
    $out = Join-Path $e2e "install.out"
    $err = Join-Path $e2e "install.err"
    $p = Start-Process -FilePath $Exe -ArgumentList "--install" -PassThru -Wait `
        -RedirectStandardOutput $out -RedirectStandardError $err
    Get-Content $out, $err -ErrorAction SilentlyContinue | Where-Object { $_ }
    Assert ($p.ExitCode -eq 0) "install exited with $($p.ExitCode)"
    Assert (Test-Path $installed) "the install did not copy the app to $installed"
    if (Test-Path (Join-Path (Split-Path -Parent $Exe) "_internal")) {
        Assert (Test-Path (Join-Path $installDir "_internal")) "a folder build lost its _internal bundle"
    }
    Assert (Test-Path $menuLnk) "the Start menu shortcut is missing"
    Assert (Test-Path $deskLnk) "the Desktop shortcut is missing"

    # ---- the Apps & Features entry Windows reads -------------------------
    Assert (Test-Path $regPath) "no Apps & Features entry was written"
    $entry = Get-ItemProperty $regPath
    Write-Host "entry: $($entry.DisplayName) $($entry.DisplayVersion) -> $($entry.InstallLocation)"
    Assert ($entry.DisplayName -eq "Auto Piano Studio") "wrong DisplayName: $($entry.DisplayName)"
    Assert ($entry.InstallLocation -eq $installDir) "wrong InstallLocation: $($entry.InstallLocation)"
    Assert ($entry.UninstallString -like "*--uninstall*") "the UninstallString is not our uninstaller"
    Assert ($entry.DisplayIcon -like "$installed*") "the Apps icon does not point at the app"
    Assert ($entry.NoModify -eq 1) "NoModify is not set, so Settings would offer a broken Modify"
    Assert ($entry.EstimatedSize -gt 0) "EstimatedSize is empty"

    # ---- the shortcuts launch the installed copy -------------------------
    $shell = New-Object -ComObject WScript.Shell
    Assert ($shell.CreateShortcut($menuLnk).TargetPath -eq $installed) "wrong Start menu target"
    Assert ($shell.CreateShortcut($deskLnk).TargetPath -eq $installed) "wrong Desktop target"

    # ---- the installed copy runs -----------------------------------------
    $vout = Join-Path $e2e "version.txt"
    $v = Start-Process -FilePath $installed -ArgumentList "--version" -PassThru -Wait `
        -RedirectStandardOutput $vout
    Get-Content $vout -ErrorAction SilentlyContinue
    Assert ($v.ExitCode -eq 0) "--version failed in the installed copy"
    # A windowed .exe has no stdout of its own, so the resource is the reliable check.
    $fileVersion = (Get-Item $installed).VersionInfo.ProductVersion
    $expected = (Select-String -Path (Join-Path $root "version.py") -Pattern '__version__ = "V([0-9.]+)"').
        Matches[0].Groups[1].Value
    Write-Host "installed_product_version=$fileVersion expected=$expected"
    Assert ($fileVersion -like "*$expected*") "wrong product version: $fileVersion (expected $expected)"

    $selftest = Start-Process -FilePath $installed -ArgumentList "--selftest" -PassThru
    if (-not $selftest.WaitForExit(180000)) { $selftest.Kill(); throw "--selftest timed out" }
    Assert ($selftest.ExitCode -eq 0) "the installed copy failed --selftest"

    # Launch it from the Start menu shortcut itself, offscreen.
    $env:QT_QPA_PLATFORM = "offscreen"
    $before = @(Get-Process AutoPianoStudio -ErrorAction SilentlyContinue).Id
    Start-Process -FilePath $menuLnk
    Start-Sleep -Seconds 10
    $apps = @(Get-Process AutoPianoStudio -ErrorAction SilentlyContinue)
    $startedIds = @($apps | Where-Object { $before -notcontains $_.Id } | ForEach-Object { $_.Id })
    Assert ($startedIds.Count -gt 0) "the Start menu shortcut did not start the installed app"
    Write-Host "shortcut_launch=OK pids=$($startedIds -join ',')"
    Stop-Process -Id $startedIds -Force -ErrorAction SilentlyContinue
    $startedIds = @()
    # Stop-Process returns before Windows has dropped the app's single-instance
    # mutex, and the uninstall refuses while any copy holds it. Wait for ours to
    # leave (a copy from another folder is a real refusal, not a race).
    $end = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $end) {
        $left = @(Get-Process AutoPianoStudio -ErrorAction SilentlyContinue |
                  Where-Object { $_.Path -like "$installDir*" })
        if ($left.Count -eq 0) { break }
        $left | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 300
    }
    Start-Sleep -Seconds 1

    # ---- uninstall -------------------------------------------------------
    $uout = Join-Path $e2e "uninstall.out"
    $uerr = Join-Path $e2e "uninstall.err"
    $u = Start-Process -FilePath $installed -ArgumentList "--uninstall", "--quiet" -PassThru -Wait `
        -RedirectStandardOutput $uout -RedirectStandardError $uerr
    Get-Content $uout, $uerr -ErrorAction SilentlyContinue | Where-Object { $_ }
    Assert ($u.ExitCode -eq 0) "uninstall exited with $($u.ExitCode)"
    $end = (Get-Date).AddSeconds(30)
    while ((Test-Path $installDir) -and (Get-Date) -lt $end) { Start-Sleep -Milliseconds 500 }
    Assert (-not (Test-Path $installDir)) "the uninstaller left the program folder behind"
    Assert (-not (Test-Path $regPath)) "the uninstaller left the Apps & Features entry behind"
    Assert (-not (Test-Path $menuLnk)) "the uninstaller left the Start menu shortcut behind"
    Assert (-not (Test-Path $deskLnk)) "the uninstaller left the Desktop shortcut behind"
    Assert (Test-Path $song) "the uninstaller deleted the user's songs"
    Write-Host "user_data_preserved=OK"

    # ---- uninstalling when nothing is installed is a clear failure -------
    $again = Start-Process -FilePath $Exe -ArgumentList "--uninstall", "--quiet" -PassThru -Wait `
        -RedirectStandardOutput (Join-Path $e2e "again.out") `
        -RedirectStandardError (Join-Path $e2e "again.err")
    Assert ($again.ExitCode -ne 0) "a second uninstall should report that nothing is installed"

    Write-Host "SELF-INSTALL TEST PASSED ($Exe)"
} finally {
    if ($startedIds.Count -gt 0) {
        Stop-Process -Id $startedIds -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $regPath -Force -ErrorAction SilentlyContinue
    Remove-Item $e2e -Recurse -Force -ErrorAction SilentlyContinue
}
