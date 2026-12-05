# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile spec: ``dist\\AutoPianoStudio.exe``.

Build with ``pyinstaller --noconfirm AutoPianoStudio.spec`` (Python 3.13 on Windows).

The official PySide6 hooks collect the Qt plugins themselves (qwindows and the
offscreen plugin), so nothing is hand-added here. The six demo songs are bundled
as ``demos/``; ``paths.demo_dir()`` finds them in the onefile unpack folder
(``sys._MEIPASS``) and ``install_demos`` copies them into the data folder once.
"""

import sys
from pathlib import Path

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT))
import version                                    # noqa: E402  (the one version source)

VERSION_FILE = ROOT / "build" / "version_info.txt"
VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
VERSION_FILE.write_text(version.win_version_info(), encoding="utf-8")

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "tests" / "songs" / "*.txt"), "demos")],
    hiddenimports=["PySide6.QtMultimedia"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AutoPianoStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "AutoPianoStudio.ico"),
    version=str(VERSION_FILE),
)
