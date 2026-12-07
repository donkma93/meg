# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

spec_dir = Path(SPECPATH).resolve()
icon_cand = spec_dir.parent / "megamu_dashboard_icon.ico"
icon_path = str(icon_cand) if icon_cand.is_file() else None

excludes = [
    "PySide6",
    "PyQt5",
    "PyQt6",
    "shiboken6",
    "frida",
    "psutil",
    "customtkinter",
    "matplotlib",
    "numpy",
    "scipy",
    "pandas",
    "cv2",
    "PIL",
    "torch",
    "unittest",
    "pytest",
    "pydoc",
]

a = Analysis(
    ["hwid_launcher.py"],
    pathex=[str(spec_dir)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "tkinter",
        "tkinter.ttk",
        "tkinter.filedialog",
        "tkinter.messagebox",
        "tkinter.scrolledtext",
        "tkinter.simpledialog",
        "winreg",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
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
    name="HWID_Launcher",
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
    uac_admin=True,
    icon=icon_path,
)
