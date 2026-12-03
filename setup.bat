@echo off
rem First-time setup on Windows: double-click in Explorer, or  setup.bat [--init] [--config FILE] [options of photolib.install]
rem The same steps as setup.command on macOS/Linux:
rem   0. layout   the app must be in <folder>\photolib\app (the data lives next to it in <folder>\photolib)
rem   1. Python   photolib\runtime\windows-<arch> (3.12+): a venv of an installed Python (py -3.12, py -3.13, or
rem               python.exe on PATH, never the Microsoft Store stub), else a standalone Python via uv. No admin.
rem   2-4 in Python (photolib.launch setup): packages into vendor\windows-<arch>, ffmpeg check, photolib.install.
rem Safe to run again: every step skips what is already done.
setlocal EnableExtensions
for %%I in ("%~dp0.") do set "APP=%%~fI"
for %%I in ("%APP%\..") do set "BASE=%%~fI"
set "STOP_AFTER=%PHOTOLIB_SETUP_STOP_AFTER%"

rem ---------- 0. layout ----------
rem Cloned straight into ...\photolib? cmd reads this file while it runs, so it can't move its own folder: say how.
for %%I in ("%APP%") do set "APPNAME=%%~nxI"
if /i not "%APPNAME%"=="photolib" goto :layout_ok
if not exist "%APP%\photolib\install.py" goto :layout_ok
echo photolib setup: the repository is in %APP%, but it belongs in %APP%\app
echo   (the data lives next to it, in %APP%). Rename the folder and run setup again, e.g.:
echo     ren "%APP%" app ^&^& mkdir "%APP%" ^&^& move "%BASE%\app" "%APP%\app"
echo     "%APP%\app\setup.bat"
goto :fail
:layout_ok
echo Layout: app %APP%, data folder %BASE%
if /i "%STOP_AFTER%"=="layout" exit /b 0

rem ---------- --init: no Python needed ----------
for %%A in (%*) do if /i "%%~A"=="--init" goto :init

rem ---------- 1. Python in photolib\runtime\windows-<arch> ----------
set "ARCH=x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "ARCH=arm64"
if /i "%PROCESSOR_ARCHITEW6432%"=="ARM64" set "ARCH=arm64"
set "TAG=windows-%ARCH%"
set "RT=%BASE%\runtime\%TAG%"

call :runtime_python
if not defined PY goto :no_runtime
echo Python: kept, in %RT%
goto :python_ready
:no_runtime
if not exist "%RT%" goto :make_runtime
set "OLD=%RT%.old-%RANDOM%%RANDOM%"
echo Python: %RT% is not a working Python 3.12+; moved aside to %OLD%
move "%RT%" "%OLD%" >NUL || goto :fail
:make_runtime
if not exist "%BASE%\runtime" mkdir "%BASE%\runtime"
call :from_installed && goto :python_made
call :from_uv && goto :python_made
echo photolib setup: could not make %RT%.
echo   Install Python 3.12+ from python.org (or: winget install Python.Python.3.12) and run setup again.
goto :fail
:python_made
call :runtime_python
if not defined PY goto :fail
:python_ready
"%PY%" -m pip --version >NUL 2>&1 || "%PY%" -m ensurepip --default-pip >NUL 2>&1
if /i "%STOP_AFTER%"=="runtime" exit /b 0

rem ---------- 2-4. packages, ffmpeg, photolib.install: in Python, the same on every OS ----------
set "PYTHONPATH=%APP%"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
"%PY%" -m photolib.launch setup %*
if errorlevel 1 goto :fail
echo.
echo Done. Start the app with run.bat (in %APP%).
if "%PHOTOLIB_SETUP_NO_PAUSE%"=="" pause
exit /b 0

rem ======================================================================

:init
if not exist "%BASE%\setup.json" goto :init_write
echo setup.json already there, kept: %BASE%\setup.json
exit /b 0
:init_write
copy /y "%APP%\setup.example.json" "%BASE%\setup.json" >NUL || goto :fail
echo wrote %BASE%\setup.json
echo Edit it (README "Setup"), then run setup.bat again.
exit /b 0

:runtime_python
rem PY = the runtime's python.exe if it is a working 3.12+, else empty.
set "PY="
call :try_py "%RT%\Scripts\python.exe"
if not defined PY call :try_py "%RT%\python.exe"
exit /b 0

:try_py
if not exist "%~1" exit /b 1
"%~1" -c "import sys; sys.exit(sys.version_info < (3, 12))" >NUL 2>&1 || exit /b 1
set "PY=%~1"
exit /b 0

:from_installed
rem An installed Python 3.12+: the py launcher first, then python.exe on PATH (not the Store's WindowsApps stub).
set "BASEPY="
for %%V in (3.12 3.13) do if not defined BASEPY call :ask_py_launcher %%V
if not defined BASEPY for /f "delims=" %%P in ('where python.exe 2^>NUL') do if not defined BASEPY call :check_path_python "%%P"
if not defined BASEPY exit /b 1
echo Python: making %RT% from %BASEPY%
"%BASEPY%" -m venv "%RT%" >NUL 2>&1 && exit /b 0
if exist "%RT%" rmdir /s /q "%RT%"
echo   %BASEPY% can't make a venv here; trying the next way
exit /b 1

:ask_py_launcher
for /f "delims=" %%E in ('py -%1 -c "import sys; print(sys.executable)" 2^>NUL') do call :check_path_python "%%E"
exit /b 0

:check_path_python
echo %~1 | find /i "\WindowsApps\" >NUL && exit /b 1
"%~1" -c "import sys; sys.exit(sys.version_info < (3, 12))" >NUL 2>&1 || exit /b 1
set "BASEPY=%~1"
exit /b 0

:from_uv
set "UV="
for /f "delims=" %%U in ('where uv.exe 2^>NUL') do if not defined UV set "UV=%%U"
if not defined UV if exist "%BASE%\tools\uv\uv.exe" set "UV=%BASE%\tools\uv\uv.exe"
if defined UV goto :have_uv
echo Python: getting uv (a single program, into %BASE%\tools\uv; no admin, PATH untouched)
rem UV_UNMANAGED_INSTALL: just the binary into that folder (no receipt, no PATH changes)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$env:UV_UNMANAGED_INSTALL='%BASE%\tools\uv'; $env:UV_NO_MODIFY_PATH='1'; irm https://astral.sh/uv/install.ps1 | iex" >NUL || exit /b 1
if not exist "%BASE%\tools\uv\uv.exe" exit /b 1
set "UV=%BASE%\tools\uv\uv.exe"
:have_uv
echo Python: downloading a standalone Python 3.12 with %UV%
rem Download into %TEMP% (NTFS), not the library drive: uv makes junctions there, which exFAT/FAT32 can't hold.
rem Then copy the real folder to %RT% (robocopy: works across drives, where move of a folder does not).
set "INST=%TEMP%\photolib-runtime-download.%RANDOM%"
if exist "%INST%" rmdir /s /q "%INST%"
set "UV_PYTHON_INSTALL_DIR=%INST%"
set "UV_PYTHON_BIN_DIR=%INST%\bin"
set "UV_CACHE_DIR=%INST%\.cache"
set "UV_NO_CONFIG=1"
"%UV%" python install 3.12 || (echo   uv could not download Python ^(see above^). & goto :uv_failed)
set "FOUND="
rem uv may add a cpython-3.12-<platform> junction to the real folder: only a real folder with python.exe counts.
for /d %%D in ("%INST%\cpython-3.12*") do if not defined FOUND call :check_uv_dir "%%~fD"
if not defined FOUND (echo   uv finished but no python.exe was found in %INST%. & goto :uv_failed)
echo Python: copying it to %RT%
robocopy "%FOUND%" "%RT%" /E /NFL /NDL /NJH /NJS /NP >NUL
if errorlevel 8 (echo   could not copy Python to %RT%. & goto :uv_failed)
if not exist "%RT%\python.exe" (echo   copy to %RT% has no python.exe. & goto :uv_failed)
rmdir /s /q "%INST%"
set "UV_PYTHON_INSTALL_DIR=" & set "UV_PYTHON_BIN_DIR=" & set "UV_CACHE_DIR=" & set "UV_NO_CONFIG="
exit /b 0
:uv_failed
if exist "%INST%" rmdir /s /q "%INST%"
exit /b 1

:check_uv_dir
dir /al /b "%~dp1" 2>NUL | find /i "%~nx1" >NUL && exit /b 1
if exist "%~1\python.exe" set "FOUND=%~1"
exit /b 0

:fail
echo.
echo photolib setup did not finish (see above).
if "%PHOTOLIB_SETUP_NO_PAUSE%"=="" pause
exit /b 1
