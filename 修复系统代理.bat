@echo off
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
"C:\Users\zijia\.workbuddy\binaries\python\versions\3.13.12\python.exe" proxy_guard.py
echo.
pause
