@echo off
rem Double-click to review an NSTC proposal draft.
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
python -m reviewer wizard
echo.
pause
