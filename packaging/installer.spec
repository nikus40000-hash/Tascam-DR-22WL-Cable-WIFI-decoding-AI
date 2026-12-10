# -*- mode: python ; coding: utf-8 -*-
"""Установщик Tascam Notes: один exe, внутри — собранное приложение."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
PAYLOAD = ROOT / "dist" / "TascamNotes"

if not (PAYLOAD / "TascamNotes.exe").is_file():
    raise SystemExit(
        "Сначала соберите приложение: python -m PyInstaller packaging\\tascam-notes.spec"
    )

a = Analysis(
    [str(ROOT / "packaging" / "installer.py")],
    pathex=[],
    binaries=[],
    datas=[(str(PAYLOAD), "payload")],
    hiddenimports=["tkinter", "tkinter.ttk", "tkinter.messagebox"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "unittest", "numpy", "torch"],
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
    name="TascamNotesSetup",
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
    icon=str(ROOT / "assets" / "tascam-notes.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
)
