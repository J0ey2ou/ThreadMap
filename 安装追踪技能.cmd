@echo off
setlocal
cd /d "%~dp0"
where python.exe >nul 2>nul
if not errorlevel 1 (
  python.exe -I -B -X utf8 launcher.py --wizard
) else (
  py.exe -3 -I -B -X utf8 launcher.py --wizard
)
pause
