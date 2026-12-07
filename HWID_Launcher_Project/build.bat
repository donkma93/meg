@echo off
setlocal
cd /d "%~dp0"

where g++ >nul 2>&1
if errorlevel 1 (
    for %%D in (
        "C:\msys64\ucrt64\bin"
        "C:\msys64\mingw64\bin"
        "C:\msys64\clang64\bin"
        "C:\mingw64\bin"
        "C:\MinGW\bin"
    ) do (
        if exist "%%~D\g++.exe" (
            set "PATH=%%~D;%PATH%"
            goto :found_gpp
        )
    )
    echo [ERROR] Khong tim thay g++ trong PATH hoac cac thu muc MSYS2/MinGW mac dinh!
    pause
    exit /b 1
)

:found_gpp
if not exist "bin" mkdir "bin"
echo Dang bien dich src\hihi.cpp -^> bin\HWIDTool.exe ...
g++ -std=c++17 -O2 -Wall -Wextra -static src\hihi.cpp -o bin\HWIDTool.exe
if %ERRORLEVEL% EQU 0 (
    echo [OK] Bien dich thanh cong: bin\HWIDTool.exe
) else (
    echo [ERROR] Bien dich that bai!
)
pause
