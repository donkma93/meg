# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

spec_dir = Path(SPECPATH).resolve()
icon_cand = spec_dir.parent / "megamu_dashboard_icon.ico"
icon_path = str(icon_cand) if icon_cand.is_file() else None

excludes = [
    "tkinter",
    "_tkinter",
    "customtkinter",
    "PyQt5",
    "PyQt6",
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
    pathex=[str(spec_dir), str(spec_dir.parent)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "PySide6",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "shiboken6",
        "winreg",
        "frida",
        "psutil",
        "meg_account_manager",
        "meg_direct_engine",
        "meg_auto_worker",
        "meg_pk_reporter",
        "updater",
        "ui_qt",
        "ui_qt.dialogs",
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
