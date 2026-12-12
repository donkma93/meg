# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [
    ('megamu_dashboard_icon.ico', '.'),
    ('config\\megamu_offsets.json', 'config'),
]
binaries = []
hiddenimports = [
    'frida',
    'psutil',
    'updater',
    'ui_qt',
    'ui_qt.theme',
    'ui_qt.dialogs',
    'PySide6.QtCore',
    'PySide6.QtGui',
    'PySide6.QtWidgets',
]

frida_datas, frida_binaries, frida_hidden = collect_all('frida')
datas += frida_datas
binaries += frida_binaries
hiddenimports += frida_hidden

excludes = [
    'PyQt5',
    'PyQt6',
    'tkinter',
    '_tkinter',
    'customtkinter',
    'matplotlib',
    'numpy',
    'scipy',
    'pandas',
    'cv2',
    'PIL',
    'torch',
    'PySide6.QtWebEngine',
    'PySide6.QtWebEngineCore',
    'PySide6.QtWebEngineWidgets',
    'PySide6.QtQuick',
    'PySide6.QtQml',
    'PySide6.Qt3DCore',
    'PySide6.Qt3DRender',
    'PySide6.QtMultimedia',
    'PySide6.QtCharts',
    'PySide6.QtGraphs',
    'PySide6.QtPdf',
    'PySide6.QtSvg',
    'PySide6.QtSql',
    'PySide6.QtNetwork',
    'PySide6.QtBluetooth',
    'PySide6.QtPositioning',
    'PySide6.QtLocation',
    'PySide6.QtSensors',
    'PySide6.QtSerialPort',
    'PySide6.QtTest',
]

a = Analysis(
    ['meg_santa_rea_gui.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
    name='MEGAMU_Santa_Auto',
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
    icon='megamu_dashboard_icon.ico',
)
