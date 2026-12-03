@echo off
rem The only entry point on Windows. Double-click in Explorer, or:  run.bat [module] [args]
rem The same as run.command on macOS/Linux. Python comes from runtime\windows-<arch> + vendor\windows-<arch> next to
rem the app\ folder (made by setup.bat). The data is found by photolib\db.py.
setlocal EnableExtensions
for %%I in ("%~dp0.") do set "APP=%%~fI"
for %%I in ("%APP%\..") do set "BASE=%%~fI"

set "ARCH=x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "ARCH=arm64"
if /i "%PROCESSOR_ARCHITEW6432%"=="ARM64" set "ARCH=arm64"
set "TAG=windows-%ARCH%"

rem A venv keeps python.exe in Scripts\; a standalone Python (uv) at the top of its folder.
set "PY=%BASE%\runtime\%TAG%\Scripts\python.exe"
if not exist "%PY%" set "PY=%BASE%\runtime\%TAG%\python.exe"
if not exist "%PY%" goto :nopython

set "VENDOR=%BASE%\vendor\%TAG%"
if not exist "%VENDOR%\" set "VENDOR=%BASE%\vendor"
set "PYTHONPATH=%APP%;%VENDOR%"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
cd /d "%BASE%"

if not "%~1"=="" (
  "%PY%" -m %*
  exit /b
)

rem Already running? Just open the browser (idempotent double-click).
if "%PHOTOLIB_PORT%"=="" (set "PORT=8765") else set "PORT=%PHOTOLIB_PORT%"
curl -s -o NUL -m 1 "http://127.0.0.1:%PORT%/api/storage" >NUL 2>&1
if not errorlevel 1 (
  start "" "http://127.0.0.1:%PORT%/"
  exit /b 0
)

"%PY%" -m photolib.launch
if errorlevel 1 pause
exit /b

:nopython
echo photolib: no Python in %BASE%\runtime\%TAG%. Run setup.bat first (README "Windows").
pause
exit /b 1
