@echo off
setlocal
cd /d "%~dp0"
set "tmroot=%~dp0."
if not "%~1"=="" set "tmroot=%~f1"
where python.exe >nul 2>nul
if not errorlevel 1 (
  python.exe -B -X utf8 threadmap.py --project "%tmroot%"
) else (
  py.exe -3 -B -X utf8 threadmap.py --project "%tmroot%"
)
if errorlevel 1 pause
