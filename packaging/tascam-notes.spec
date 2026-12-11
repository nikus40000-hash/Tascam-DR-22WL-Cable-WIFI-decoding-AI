# -*- mode: python ; coding: utf-8 -*-
"""Спецификация PyInstaller для Tascam Notes (onedir, без консоли).

Сборка:
    .venv313\\Scripts\\python.exe -m PyInstaller packaging\\tascam-notes.spec --noconfirm

Результат: dist\\TascamNotes\\TascamNotes.exe
"""

from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

ROOT = Path(SPECPATH).resolve().parent

datas = []
datas += collect_data_files("imageio_ffmpeg")
datas += collect_data_files("whisper")
datas += collect_data_files("faster_whisper")
datas += collect_data_files("pystray")
datas.append((str(ROOT / "assets" / "tascam-notes.ico"), "assets"))
# Лицензии и уведомления кладём рядом с приложением: этого требуют GPL/LGPL.
datas.append((str(ROOT / "licenses"), "licenses"))
datas.append((str(ROOT / "THIRD_PARTY_NOTICES.md"), "."))
datas.append((str(ROOT / "LICENSE"), "."))

binaries = []
binaries += collect_dynamic_libs("ctranslate2")
binaries += collect_dynamic_libs("onnxruntime")

hiddenimports = []
hiddenimports += collect_submodules("whisper")
hiddenimports += collect_submodules("faster_whisper")
hiddenimports += collect_submodules("pystray")
hiddenimports += [
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL._tkinter_finder",
    "tkinter",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "tkinter.ttk",
    "tascam_notes.gui",
    "tascam_notes.cli",
    "tascam_notes.transcribe.local",
    "tascam_notes.transcribe.openai_api",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "unittest",
        "matplotlib",
        "pandas",
        "IPython",
        "notebook",
        "sphinx",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TascamNotes",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "tascam-notes.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TascamNotes",
)
