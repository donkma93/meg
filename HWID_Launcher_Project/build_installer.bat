@echo off
setlocal
cd /d "%~dp0"

set "VER=%~1"
if "%VER%"=="" (
    echo Nhap version muon dong goi (VD: 1.0.0, 1.0.1, 1.1.0)
    echo Hoac nhan Enter de dung APP_VERSION hien tai trong hwid_launcher.py:
    set /p "VER=Version: "
)

if "%VER%"=="" (
    python build_release.py
) else (
    python build_release.py --version "%VER%"
)

if errorlevel 1 (
    echo [ERROR] Dong goi that bai!
    pause
    exit /b 1
)

echo [OK] Hoan tat dong goi ban cai HWID Launcher!
pause
