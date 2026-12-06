@echo off
cd /d "%~dp0"
echo Dang bien dich src\hihi.cpp -> bin\HWIDTool.exe ...
g++ -std=c++17 -O2 -Wall -Wextra -static src\hihi.cpp -o bin\HWIDTool.exe
if %ERRORLEVEL% EQU 0 (
    echo [OK] Bien dich thanh cong: bin\HWIDTool.exe
) else (
    echo [ERROR] Bien dich that bai!
)
pause
