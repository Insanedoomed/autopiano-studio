@echo off
setlocal
cd /d "%~dp0"
title AutoPiano Studio 3.0

where py >nul 2>nul
if errorlevel 1 (
    echo The Python launcher "py" was not found.
    echo No Python? Download AutoPianoStudio.exe from the Releases page instead - it needs none.
    echo Otherwise install Python 3.13 from python.org ^(keep the py launcher^), then try again.
    pause
    exit /b 1
)

rem Use Python 3.13 when it can run the app (the version this project targets), otherwise
rem another installed 3.11+ (3.12 also passes the tests). A version that already has
rem PySide6 wins first, so a ready install never needs a download.
set "PY="
for %%V in (3.13 3.12 3.11) do (
    if not defined PY (
        py -%%V -c "import PySide6" >nul 2>nul
        if not errorlevel 1 set "PY=py -%%V"
    )
)
if not defined PY (
    for %%V in (3.13 3.12 3.11) do (
        if not defined PY (
            py -%%V -c "import sys" >nul 2>nul
            if not errorlevel 1 set "PY=py -%%V"
        )
    )
)
if not defined PY (
    echo No Python 3.11, 3.12 or 3.13 was found.
    echo Install Python 3.13 from python.org ^(keep the py launcher^), then try again.
    pause
    exit /b 1
)

%PY% -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages into %PY% ...
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Package installation failed. Check your Python installation and internet connection.
        pause
        exit /b 1
    )
)

echo Starting AutoPiano Studio...
%PY% main.py
if errorlevel 1 (
    echo.
    echo AutoPiano closed with an error.
    pause
)
endlocal
