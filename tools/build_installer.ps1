# Build dist\AutoPianoStudio-Setup.exe from the already-built portable folder.
#
# Usage (from PowerShell, after building AutoPianoStudio-portable.spec):
#   .\tools\build_installer.ps1
#   .\tools\build_installer.ps1 -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
#
# Inno Setup 6 is a build tool only; the installed app does not need it.

param(
    [string]$Iscc = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$portable = Join-Path $root "dist\AutoPianoStudio-portable\AutoPianoStudio.exe"
$script = Join-Path $root "installer\AutoPianoStudio.iss"
$setup = Join-Path $root "dist\AutoPianoStudio-Setup.exe"

if (-not (Test-Path $portable)) {
    throw "Build the portable app first: pyinstaller --noconfirm AutoPianoStudio-portable.spec"
}
if (-not (Test-Path $script)) {
    throw "Missing installer script: $script"
}
if (-not (Test-Path (Join-Path $root "assets\AutoPianoStudio.ico"))) {
    throw "Missing icon: assets\AutoPianoStudio.ico (run py tools\make_icons.py)"
}

# Read the one version source (version.py) so the installer cannot drift from
# the app. Fall back to the documented defaults only if no Python is available.
$python = Join-Path $root ".venv\Scripts\python.exe"
$pyArgs = @()
if (-not (Test-Path $python)) {
    $python = $null
    $found = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($found) {
        $python = $found.Source
    } else {
        $found = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($found) {
            $python = $found.Source
            $pyArgs = @("-3")
        }
    }
}
if (-not $python -or -not (Test-Path $python)) {
    throw "Python was not found; build the app with its .venv or install Python 3.13."
}
Push-Location $root
try {
    $displayVersion = (& $python @pyArgs -c "import version; print(version.__version__)").Trim()
    $numericVersion = (& $python @pyArgs -c "import version; print('.'.join(map(str, version.version_tuple())) + '.0')").Trim()
} finally {
    Pop-Location
}
if (-not $displayVersion -or $numericVersion -notmatch '^\d+\.\d+\.\d+\.\d+$') {
    throw "Could not read the version from version.py (got '$displayVersion' / '$numericVersion')."
}

if (-not $Iscc) {
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe")
    )
    $Iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $Iscc) {
        $found = Get-Command iscc.exe -ErrorAction SilentlyContinue
        if ($found) { $Iscc = $found.Source }
    }
}
if (-not $Iscc -or -not (Test-Path $Iscc)) {
    throw "Inno Setup 6 was not found. Install it from https://jrsoftware.org/isdl.php, or pass -Iscc <path to ISCC.exe>."
}

Write-Host "Building $setup (version $displayVersion)"
& $Iscc "/DMyAppVersion=$displayVersion" "/DMyAppVersionNumeric=$numericVersion" $script
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup failed with exit code $LASTEXITCODE"
}
if (-not (Test-Path $setup)) {
    throw "Inno Setup finished but did not produce $setup"
}
Get-Item $setup | Select-Object FullName, Length, LastWriteTime
