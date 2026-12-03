@echo off
rem First-time setup on Windows: double-click in Explorer, or  setup.bat [--init] [--config FILE] [options of photolib.install]
rem   --data PATH  the photolib data folder lives elsewhere (another drive, a local folder): sets PHOTOLIB_DATA.
rem   --remember   with --data (or PHOTOLIB_DATA): also write library-location.json next to app\, so a plain run.bat
rem                finds that library afterwards. runtime\ and vendor\ always stay next to app\.
rem The same steps as setup.command on macOS/Linux:
rem   0. layout   the app must be in <folder>\photolib\app (the data lives next to it in <folder>\photolib)
rem   1. Python   photolib\runtime\windows-<arch> (3.12+): from a runtime zip (runtime-zips\, else the published
rem               one: Python + packages + the VC++ DLLs, no internet needed when it is on the drive), else a venv of
rem               an installed Python (py -3.12, py -3.13, or python.exe on PATH, never the Microsoft Store stub), else
rem               a standalone Python via uv. No admin.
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

rem ---------- --data PATH, --remember: taken out here; the rest goes to photolib.launch setup ----------
rem cmd splits --data=PATH at the "=", so both spellings arrive as two arguments. %~f2 is the full path.
set "DATA=%PHOTOLIB_DATA%"
set "REMEMBER="
set "INIT="
set "PASS="
:args
if "%~1"=="" goto :args_done
if /i "%~1"=="--data" goto :arg_data
if /i "%~1"=="--remember" (set "REMEMBER=1" & shift & goto :args)
if /i "%~1"=="--init" set "INIT=1"
set PASS=%PASS% %1
shift
goto :args
:arg_data
if "%~2"=="" (echo photolib setup: --data needs a folder & goto :fail)
set "DATA=%~f2"
shift
shift
goto :args
:args_done
if not defined DATA goto :data_done
rem No ( ) blocks around messages that hold a path: a ")" in it, like "Program Files (x86)", would end the block.
for %%I in ("%DATA%") do set "DATA=%%~fI"
for %%I in ("%DATA%\..") do set "DATA_PARENT=%%~fI"
if exist "%DATA_PARENT%\" goto :data_parent_ok
echo photolib setup: --data %DATA%: the folder holding it doesn't exist
goto :fail
:data_parent_ok
set "PHOTOLIB_DATA=%DATA%"
echo Data folder: %DATA% ^(PHOTOLIB_DATA^)
:data_done
if not defined REMEMBER goto :remember_args_ok
if defined DATA goto :remember_args_ok
echo photolib setup: --remember needs --data PATH ^(or PHOTOLIB_DATA^)
goto :fail
:remember_args_ok

rem ---------- --init: no Python needed ----------
if defined INIT goto :init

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
call :from_zip && call :runtime_python
if defined PY goto :python_ready
if exist "%RT%" rmdir /s /q "%RT%"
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

rem ---------- --remember: library-location.json next to app\ ----------
set "REMEMBERED="
if not defined REMEMBER goto :remember_done
if /i not "%DATA%"=="%BASE%" goto :remember_write
echo Remember: %DATA% is next to app\ already; nothing to write
goto :remember_done
:remember_write
rem db.remember refuses under PHOTOLIB_DATA (side servers, tests), so it is cleared for this one call.
set "PHOTOLIB_DATA="
set "PYTHONPATH=%APP%"
"%PY%" -c "import sys; from photolib import db; sys.exit(0 if db.remember(sys.argv[1], force=True) else 1)" "%DATA%"
set "RC=%ERRORLEVEL%"
set "PHOTOLIB_DATA=%DATA%"
if "%RC%"=="0" goto :remember_written
echo photolib setup: could not write %BASE%\library-location.json
goto :fail
:remember_written
echo Remember: wrote %BASE%\library-location.json -^> %DATA%
set "REMEMBERED=1"
:remember_done
if /i "%STOP_AFTER%"=="runtime" exit /b 0

rem ---------- 2-4. packages, ffmpeg, photolib.install: in Python, the same on every OS ----------
set "PYTHONPATH=%APP%"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
"%PY%" -m photolib.launch setup %PASS%
if errorlevel 1 goto :fail
echo.
if defined DATA goto :done_data
echo Done. Start the app with run.bat ^(in %APP%^).
goto :done
:done_data
if not defined REMEMBERED goto :done_env
echo Done. Start the app with run.bat ^(in %APP%^); it finds %DATA% by itself.
goto :done
:done_env
echo Done. Start the app with:  set "PHOTOLIB_DATA=%DATA%" ^& "%APP%\run.bat"
echo   (or run setup again with --data "%DATA%" --remember, then run.bat needs nothing)
:done
if "%PHOTOLIB_SETUP_NO_PAUSE%"=="" pause
exit /b 0

rem ======================================================================

:init
set "SJDIR=%BASE%"
if defined DATA set "SJDIR=%DATA%"
if not exist "%SJDIR%\setup.json" goto :init_write
echo setup.json already there, kept: %SJDIR%\setup.json
exit /b 0
:init_write
if not exist "%SJDIR%" mkdir "%SJDIR%" || goto :fail
copy /y "%APP%\setup.example.json" "%SJDIR%\setup.json" >NUL || goto :fail
echo wrote %SJDIR%\setup.json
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

:from_zip
rem A runtime zip (photolib.runtimezip): runtime\%TAG% + vendor\%TAG%, made by CI. First the one kept in
rem runtime-zips\ (offline), else the release for these requirements (then kept in runtime-zips\ for next time).
rem System32's tar and curl by name: a Git Bash PATH puts GNU tar first, which can't read zips.
set "REQ_ID="
for /f "skip=1 delims=" %%H in ('certutil -hashfile "%APP%\requirements.txt" SHA256') do if not defined REQ_ID set "REQ_ID=%%H"
if not defined REQ_ID exit /b 1
set "REQ_ID=%REQ_ID: =%"
set "REQ_ID=%REQ_ID:~0,12%"
set "ZIPNAME=photolib-runtime-%TAG%-%REQ_ID%.zip"
set "ZIP=%BASE%\runtime-zips\%ZIPNAME%"
if exist "%ZIP%" goto :zip_have
if defined PHOTOLIB_NO_RUNTIME_DOWNLOAD exit /b 1
set "RURL=%PHOTOLIB_RUNTIME_URL%"
if not defined RURL set "RURL=https://github.com/nirajkoirala1997/mediaLib/releases/download"
echo Python: no %ZIP%; trying the published one (about 100-200 MB)
if not exist "%BASE%\runtime-zips" mkdir "%BASE%\runtime-zips"
"%SystemRoot%\System32\curl.exe" -fsSL --retry 2 -o "%ZIP%.part" "%RURL%/runtime-%REQ_ID%/%ZIPNAME%" >NUL 2>&1
if errorlevel 1 goto :zip_none
move /y "%ZIP%.part" "%ZIP%" >NUL || goto :zip_none
:zip_have
echo Python: unpacking %ZIP%
set "UNZ=%BASE%\runtime\.unzip.%RANDOM%%RANDOM%"
mkdir "%UNZ%" || exit /b 1
"%SystemRoot%\System32\tar.exe" -xf "%ZIP%" -C "%UNZ%"
if errorlevel 1 goto :zip_bad
if not exist "%UNZ%\runtime\%TAG%\python.exe" goto :zip_bad
move "%UNZ%\runtime\%TAG%" "%RT%" >NUL || goto :zip_bad
rem vendor\%TAG% already there: photolib.launch refreshes it from the zip when its stamp is old.
if exist "%BASE%\vendor\%TAG%\" goto :zip_vendor_done
if not exist "%UNZ%\vendor\%TAG%\" goto :zip_vendor_done
if not exist "%BASE%\vendor" mkdir "%BASE%\vendor"
move "%UNZ%\vendor\%TAG%" "%BASE%\vendor\%TAG%" >NUL
:zip_vendor_done
rmdir /s /q "%UNZ%"
exit /b 0
:zip_none
if exist "%ZIP%.part" del /q "%ZIP%.part"
echo   none (offline, or not published for these requirements)
exit /b 1
:zip_bad
echo   could not unpack it
if exist "%UNZ%" rmdir /s /q "%UNZ%"
exit /b 1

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
