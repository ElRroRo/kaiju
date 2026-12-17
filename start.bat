@echo off
REM Kaiju on Windows: sets up .venv on the first start, then opens in your browser.
REM Close this window to stop Kaiju.
REM KAIJU_PORT changes the port; KAIJU_NO_BROWSER=1 starts without opening a browser.
setlocal
cd /d "%~dp0"
if "%KAIJU_PORT%"=="" set "KAIJU_PORT=8791"
set "URL=http://127.0.0.1:%KAIJU_PORT%"

curl.exe -fs --max-time 2 "%URL%/api/health" >nul 2>&1
if not errorlevel 1 (
  echo Kaiju is already running at %URL%
  if not defined KAIJU_NO_BROWSER start "" "%URL%"
  exit /b 0
)

set "UV="
set "SYS_PY="
call :find_uv

if not defined UV (
  py -3.13 -c "import sys; sys.exit(0 if (3,12)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>&1
  if not errorlevel 1 set "SYS_PY=py -3.13"
)
if not defined UV if not defined SYS_PY (
  py -3.12 -c "import sys; sys.exit(0 if (3,12)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>&1
  if not errorlevel 1 set "SYS_PY=py -3.12"
)
if not defined UV if not defined SYS_PY (
  python -c "import sys; sys.exit(0 if (3,12)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>&1
  if not errorlevel 1 set "SYS_PY=python"
)

if not defined UV if not defined SYS_PY (
  where winget >nul 2>&1
  if not errorlevel 1 (
    echo Installing uv via Windows Package Manager ^(winget^) ...
    winget install --id=astral-sh.uv -e --source winget --accept-package-agreements --accept-source-agreements
    call :find_uv
  )
)

if not defined UV if not defined SYS_PY (
  set "WHY=neither uv nor Python 3.12/3.13 was found. Install uv from https://docs.astral.sh/uv/ or Python 3.13 from https://www.python.org/downloads/ and start again."
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  if defined UV (
    echo Creating .venv with Python 3.13 ...
    "%UV%" venv -q -p 3.13 .venv
  ) else (
    echo Creating .venv with %SYS_PY% ...
    %SYS_PY% -m venv .venv
  )
  if errorlevel 1 (
    if exist ".venv" rmdir /s /q ".venv" >nul 2>&1
    set "WHY=the Python virtual environment could not be created in .venv. Check the messages above and start again."
    goto :fail
  )
)
if not exist ".venv\Scripts\python.exe" (
  set "WHY=the Python virtual environment could not be set up in .venv. Delete the .venv folder and start again."
  goto :fail
)

REM Install on the first start, and again whenever pyproject.toml is newer than the last install.
set "NEED="
if not exist ".venv\.installed" set "NEED=1"
if not defined NEED (
  ".venv\Scripts\python.exe" -c "import os,sys; sys.exit(1 if os.path.getmtime('pyproject.toml') > os.path.getmtime('.venv/.installed') else 0)"
  if errorlevel 1 set "NEED=1"
)
if defined NEED (
  echo Installing the packages ^(a few minutes the first time^) ...
  if defined UV (
    "%UV%" pip install -q -p .venv\Scripts\python.exe -e ".[markets]"
  ) else (
    ".venv\Scripts\python.exe" -m pip install -q -e ".[markets]"
  )
  if errorlevel 1 (
    set "WHY=the packages did not install. The messages above say why; start again once it is fixed."
    goto :fail
  )
  type nul > .venv\.installed
)

echo Starting Kaiju at %URL% ^(close this window to stop it^) ...
if not defined KAIJU_NO_BROWSER set "KAIJU_OPEN_BROWSER=1"
".venv\Scripts\python.exe" -m kaiju.server
if errorlevel 1 (
  set "WHY=Kaiju stopped with an error. Read the messages above."
  goto :fail
)
endlocal
exit /b 0

:find_uv
where uv >nul 2>&1
if not errorlevel 1 (
  set "UV=uv"
  exit /b 0
)
if exist "%USERPROFILE%\.local\bin\uv.exe" (
  set "UV=%USERPROFILE%\.local\bin\uv.exe"
  exit /b 0
)
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe" (
  set "UV=%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe"
  exit /b 0
)
if exist "%USERPROFILE%\.cargo\bin\uv.exe" (
  set "UV=%USERPROFILE%\.cargo\bin\uv.exe"
  exit /b 0
)
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\astral-sh.uv*") do (
  if exist "%%D\uv.exe" (
    set "UV=%%D\uv.exe"
    exit /b 0
  )
)
exit /b 0

:fail
echo.
echo Kaiju could not start: %WHY%
REM Keep a double-clicked window open long enough to read why; scripted starts (CI, KAIJU_NO_BROWSER) do not wait.
if not defined KAIJU_NO_BROWSER if not defined CI pause
endlocal
exit /b 1
