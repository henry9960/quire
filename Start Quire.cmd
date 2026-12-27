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
if not exist "%APP%requirements.txt" (
  echo Quire has to be taken out of its zip file first. Right-click the zip file, choose Extract All, and open this in the new folder.
  pause
  exit /b 1
)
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
echo Setting up Quire. This happens once, needs the internet and takes a minute or two.
rem An environment that was half made, or whose Python has been removed, is made again.
if exist "%ENVDIR%" (
  "%PY%" -c "import pip" >nul 2>&1 || rmdir /s /q "%ENVDIR%"
)
if not exist "%PY%" (
  py -3 -m venv "%ENVDIR%" 2>nul || python -m venv "%ENVDIR%" 2>nul
)
rem A Python that is too old, or newer than Quire's parts are made for, won't do.
"%PY%" -c "import sys; sys.exit(not (3, 11) <= sys.version_info < (3, 15))" >nul 2>&1 || rmdir /s /q "%ENVDIR%" 2>nul
set "FAILED=Quire couldn't fetch the Python it needs. Check your internet connection and run this again."
if not exist "%PY%" call :python || exit /b 1
if not exist "%PY%" exit /b 1
set "FAILED=Setup didn't finish. Check your internet connection and run this again."
"%PY%" -m pip install --disable-pip-version-check -q -r "%APP%requirements.txt" || exit /b 1
copy /y "%APP%requirements.txt" "%STAMP%" >nul
rem Covers for the guide that opens the first time. Quire starts without them too.
pushd "%APP%" && ("%PY%" -m quire.classics >nul 2>&1 & popd)
set "FAILED="
exit /b 0

:python
rem Without a Python to use, Quire fetches its own into its folder. Nothing is installed for the whole computer.
echo Fetching Python. This computer doesn't have one that Quire can use.
set "TOOLS=%HOMEDIR%\tools"
for /f "usebackq tokens=1-5" %%a in ("%APP%quire\programs.txt") do if "%%a %%c"=="uv windows" (
  set "UVNAME=uv-%%b"
  set "UVSUM=%%d"
  set "UVURL=%%e"
)
set "UV=%TOOLS%\%UVNAME%\uv.exe"
if not exist "%UV%" call :uv || exit /b 1
set "UV_PYTHON_INSTALL_DIR=%HOMEDIR%\python"
set "UV_PYTHON_INSTALL_REGISTRY=0"
"%UV%" venv -q --no-config --managed-python --python 3.12 --seed "%ENVDIR%"
exit /b %errorlevel%

:uv
set "NEW=%TOOLS%\new-uv"
if exist "%NEW%" rmdir /s /q "%NEW%"
mkdir "%NEW%\out"
"%SystemRoot%\System32\curl.exe" -fsSL --retry 3 -o "%NEW%\uv.zip" "%UVURL%" || exit /b 1
"%SystemRoot%\System32\certutil.exe" -hashfile "%NEW%\uv.zip" SHA256 | "%SystemRoot%\System32\find.exe" /i "%UVSUM%" >nul || exit /b 1
"%SystemRoot%\System32\tar.exe" -xf "%NEW%\uv.zip" -C "%NEW%\out" || exit /b 1
move "%NEW%\out" "%TOOLS%\%UVNAME%" >nul || exit /b 1
rmdir /s /q "%NEW%"
exit /b 0
