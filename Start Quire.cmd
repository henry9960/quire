@echo off
set "QUIRE_CUSTOM_SOURCES_FILE=%~dp0quire_sources.json"
if exist "%~dp0.env" (
    for /f "usebackq tokens=1,* delims==" %%a in ("%~dp0.env") do set "%%a=%%b"
)
setlocal
rem Starts Quire. The first run sets up its own Python environment in your user folder.
set "APP=%~dp0"
set "HOMEDIR=%USERPROFILE%\.quire"
set "ENVDIR=%HOMEDIR%\env"
set "PY=%ENVDIR%\Scripts\python.exe"
set "STAMP=%ENVDIR%\installed.txt"
if not exist "%HOMEDIR%" mkdir "%HOMEDIR%"
call :ready && goto run
rem Setup holds this file open, so that a second start can't get in its way.
set "TAKEN=1"
2>nul (
  9>"%HOMEDIR%\setup.lock" call :setup 2>&1
)
if defined TAKEN (
  echo Quire is already being set up in another window. It opens there when that finishes.
  pause
  exit /b 1
)
if defined FAILED (
  echo.
  echo %FAILED%
  pause
  exit /b 1
)
:run
echo %* | "%SystemRoot%\System32\find.exe" "--browser" >nul && goto browser
start "" "%ENVDIR%\Scripts\pythonw.exe" "%APP%start_quire.py" %*
exit /b 0
:browser
rem This window stays open: closing it stops Quire.
"%PY%" "%APP%start_quire.py" %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" pause
exit /b %CODE%

:ready
if not exist "%STAMP%" exit /b 1
"%SystemRoot%\System32\fc.exe" /b "%APP%requirements.txt" "%STAMP%" >nul 2>&1 || exit /b 1
"%PY%" -c "import pip" >nul 2>&1
exit /b %errorlevel%

:setup
set "TAKEN="
set "FAILED="
call :ready && exit /b 0
echo Setting up Quire. This happens once and needs the internet.
rem An environment that was half made, or whose Python has been removed, is made again.
if exist "%ENVDIR%" (
  "%PY%" -c "import pip" >nul 2>&1 || rmdir /s /q "%ENVDIR%"
)
if not exist "%PY%" (
  py -3 -m venv "%ENVDIR%" 2>nul || python -m venv "%ENVDIR%" 2>nul
)
set "FAILED=Quire needs Python 3.11 or newer. Install it from https://www.python.org/downloads/ and run this again."
if not exist "%PY%" exit /b 1
"%PY%" -c "import sys; sys.exit(sys.version_info < (3, 11))" || (
  rmdir /s /q "%ENVDIR%"
  exit /b 1
)
set "FAILED=Setup didn't finish. Check your internet connection and run this again."
"%PY%" -m pip install --disable-pip-version-check -q -r "%APP%requirements.txt" || exit /b 1
copy /y "%APP%requirements.txt" "%STAMP%" >nul
set "FAILED="
exit /b 0
