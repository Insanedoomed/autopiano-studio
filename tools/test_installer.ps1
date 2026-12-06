param(
    [switch]$UseDefaults,       # CI: install to the real default %LOCALAPPDATA% path
    [switch]$LaunchShortcut     # CI: launch the Desktop shortcut itself, offscreen
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$setup = Join-Path $root "dist\AutoPianoStudio-Setup.exe"
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = [Environment]::GetFolderPath("Programs")
$deskLnk = Join-Path $desktop "Auto Piano Studio.lnk"
$menuLnk = Join-Path $programs "Auto Piano Studio.lnk"
$backup = Join-Path $env:TEMP "ap-shortcut-backup"
$log = Join-Path $env:TEMP "ap-install-test.log"
$dataDir = Join-Path $env:TEMP "ap-install-data"

if ($UseDefaults) {
    $installDir = Join-Path $env:LOCALAPPDATA "Programs\Auto Piano Studio"
} else {
    $installDir = Join-Path $env:TEMP "ap-install-test"
}

Write-Host "setup=$setup"
Write-Host "install_dir=$installDir"
if (-not (Test-Path $setup)) { throw "missing setup" }
if (@(Get-Process AutoPianoStudio -ErrorAction SilentlyContinue).Count -ne 0) {
    throw "close the running Auto Piano Studio before this test"
}
if ($UseDefaults -and (Test-Path $installDir)) {
    throw "an app is already installed at $installDir; uninstall it before -UseDefaults"
}

$installArgs = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
if (-not $UseDefaults) {
    $installArgs += "/DIR=$installDir"
    # No /TASKS: this checks the product default (desktop shortcut checked).
}
$installArgs += "/LOG=$log"

if (-not $UseDefaults) {
    Remove-Item -Recurse -Force $installDir -ErrorAction SilentlyContinue
}
Remove-Item -Recurse -Force $backup -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $backup | Out-Null
if (Test-Path $deskLnk) { Copy-Item $deskLnk (Join-Path $backup "desktop.lnk") }
if (Test-Path $menuLnk) { Copy-Item $menuLnk (Join-Path $backup "menu.lnk") }

# A unique sentinel proves uninstalling the program never removes the user's
# songs/settings folder. Only this file is removed in cleanup.
$userData = Join-Path $env:LOCALAPPDATA "AutoPianoStudio"
$sentinel = Join-Path $userData ("installer-test-" + $PID + ".txt")
New-Item -ItemType Directory -Force -Path $userData | Out-Null
Set-Content -Path $sentinel -Value "uninstaller must keep user data"

$installed = $false
$startedIds = @()
try {
    $p = Start-Process -FilePath $setup -ArgumentList $installArgs -Wait -PassThru
    Write-Host "install_exit=$($p.ExitCode)"
    if ($p.ExitCode -ne 0) { throw "installer failed; see $log" }
    $installed = $true

    $exe = Join-Path $installDir "AutoPianoStudio.exe"
    $unins = Join-Path $installDir "unins000.exe"
    if (-not (Test-Path $exe)) { throw "installed exe missing" }
    if (-not (Test-Path $unins)) { throw "uninstaller missing" }
    if (-not (Test-Path $deskLnk)) { throw "desktop shortcut missing" }
    if (-not (Test-Path $menuLnk)) { throw "Start Menu shortcut missing" }

    $shell = New-Object -ComObject WScript.Shell
    $desk = $shell.CreateShortcut($deskLnk)
    $menu = $shell.CreateShortcut($menuLnk)
    Write-Host "desktop_target=$($desk.TargetPath)"
    Write-Host "desktop_icon=$($desk.IconLocation)"
    Write-Host "menu_target=$($menu.TargetPath)"
    if ($desk.TargetPath -ne $exe) { throw "desktop shortcut has the wrong target" }
    if ($menu.TargetPath -ne $exe) { throw "Start Menu shortcut has the wrong target" }
    if (-not $desk.IconLocation.StartsWith($exe, [StringComparison]::OrdinalIgnoreCase)) {
        throw "desktop shortcut has the wrong icon"
    }

    # Windows Search and the Start menu read shell:AppsFolder, and their Uninstall
    # action comes from the Apps & Features entry above. Skip (do not fail) when
    # the runner has no shell to ask.
    try {
        $appsFolder = (New-Object -ComObject Shell.Application).Namespace("shell:AppsFolder")
        $items = @($appsFolder.Items())
    } catch {
        $items = @()
        Write-Warning "shell:AppsFolder is unavailable here; skipping the Start menu check"
    }
    if ($items.Count -gt 0) {
        # The shell indexes a new Start menu shortcut asynchronously; give it a
        # few seconds, then fail: this is the surface the user actually sees.
        $shellItem = $null
        for ($i = 0; $i -lt 20 -and -not $shellItem; $i++) {
            try {
                $appsFolder = (New-Object -ComObject Shell.Application).Namespace("shell:AppsFolder")
                $shellItem = @($appsFolder.Items() | Where-Object { $_.Path -eq $exe }) |
                    Select-Object -First 1
            } catch {
                Write-Warning "shell:AppsFolder stopped answering; skipping the Start menu check"
                break
            }
            if (-not $shellItem) { Start-Sleep -Milliseconds 500 }
        }
        if ($shellItem) {
            $verbs = @($shellItem.Verbs() | ForEach-Object { $_.Name })
            Write-Host "shell_verbs=$($verbs -join ', ')"
            if (($verbs -join "|") -notmatch "Uninstall") {
                throw "the Start menu entry has no Uninstall action"
            }
        } elseif ($env:GITHUB_ACTIONS -eq "true") {
            # A hosted runner has no interactive Explorer session, so its app
            # database is not the one the user sees. Everywhere else this is a
            # real failure: Search must be able to find the app it installed.
            Write-Warning "the runner has no shell app database; skipping the Search entry check"
        } else {
            throw "the app never appeared in shell:AppsFolder (Windows Search / the Start menu)"
        }
    }

    $versionFile = Join-Path $env:TEMP "ap-installed-version.txt"
    $v = Start-Process -FilePath $exe -ArgumentList "--version" -Wait -PassThru -RedirectStandardOutput $versionFile
    Get-Content $versionFile
    if ($v.ExitCode -ne 0) { throw "installed --version failed: $($v.ExitCode)" }
    $t = Start-Process -FilePath $exe -ArgumentList "--selftest" -PassThru
    if (-not $t.WaitForExit(180000)) { $t.Kill(); throw "installed --selftest timed out" }
    if ($t.ExitCode -ne 0) { throw "installed --selftest failed: $($t.ExitCode)" }
    Write-Host "installed_selftest=OK"

    if ($LaunchShortcut) {
        # The exact user path: double-click the Desktop shortcut, not the exe.
        $before = @(Get-Process AutoPianoStudio -ErrorAction SilentlyContinue).Id
        $env:QT_QPA_PLATFORM = "offscreen"
        $env:AUTOPIANO_DATA_DIR = $dataDir
        Start-Process -FilePath $deskLnk
        Start-Sleep -Seconds 4
        $apps = @(Get-Process AutoPianoStudio -ErrorAction SilentlyContinue)
        $startedIds = @($apps | Where-Object { $before -notcontains $_.Id } | ForEach-Object { $_.Id })
        if ($startedIds.Count -eq 0) { throw "the Desktop shortcut did not start AutoPianoStudio" }
        Write-Host "shortcut_launch=OK pids=$($startedIds -join ',')"
        Stop-Process -Id $startedIds -Force -ErrorAction SilentlyContinue
        $startedIds = @()
        Start-Sleep -Seconds 1
    }

    $u = Start-Process -FilePath $unins -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
    ) -Wait -PassThru
    Write-Host "uninstall_exit=$($u.ExitCode)"
    if ($u.ExitCode -ne 0) { throw "uninstaller failed" }
    Start-Sleep -Seconds 1
    if (Test-Path $exe) { throw "exe still present after uninstall" }
    if (Test-Path $deskLnk) { throw "desktop shortcut still present after uninstall" }
    if (Test-Path $menuLnk) { throw "Start Menu shortcut still present after uninstall" }
    if (Test-Path $installDir) { throw "install folder still present after uninstall: $installDir" }
    if (-not (Test-Path $sentinel)) { throw "the uninstaller removed the user data folder" }
    $installed = $false
    Write-Host "user_data_preserved=OK"
    Write-Host "INSTALLER SMOKE TEST PASSED"
} finally {
    if ($startedIds.Count -gt 0) {
        Stop-Process -Id $startedIds -Force -ErrorAction SilentlyContinue
    }
    if ($installed -and (Test-Path (Join-Path $installDir "unins000.exe"))) {
        Start-Process -FilePath (Join-Path $installDir "unins000.exe") -ArgumentList @(
            "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
        ) -Wait | Out-Null
    }
    # Put back a pre-existing shortcut, unless it pointed into the test install
    # (restoring that would leave a shortcut to a folder we just removed).
    $shell = New-Object -ComObject WScript.Shell
    foreach ($pair in @(@((Join-Path $backup "desktop.lnk"), $deskLnk),
                        @((Join-Path $backup "menu.lnk"), $menuLnk))) {
        if (Test-Path $pair[0]) {
            $old = $shell.CreateShortcut($pair[0])
            if ($old.TargetPath -notlike "$installDir*") {
                Copy-Item $pair[0] $pair[1] -Force
            }
        }
    }
    Remove-Item $sentinel -Force -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $dataDir -ErrorAction SilentlyContinue
}
