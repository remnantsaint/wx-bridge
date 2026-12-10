@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
rem Keep installer scratch files inside this project's environment.
rem tempfile may otherwise fall back to the working directory on this PC.
set "TEMP=%CD%\.venv\.install-tmp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "PIP_CACHE_DIR=%CD%\.venv\.pip-cache"
if not exist "%TEMP%" mkdir "%TEMP%"
if errorlevel 1 goto failed
if not exist "%PIP_CACHE_DIR%" mkdir "%PIP_CACHE_DIR%"
if errorlevel 1 goto failed
if not exist ".venv\Scripts\python.exe" (
    echo Creating the project environment...
    py -3.12 -m venv .venv
    if errorlevel 1 goto failed
)
echo Installing project dependencies...
".venv\Scripts\python.exe" -m pip --disable-pip-version-check install -r requirements.txt
if errorlevel 1 goto failed
echo Checking imports...
".venv\Scripts\python.exe" -c "import psutil, truststore, wechatauto; print('Dependencies ready.')"
if errorlevel 1 goto failed
if not exist config.json copy /y config.example.json config.json >nul
echo Ready. Edit config.json, then run login.bat and list_teams.bat.
pause
exit /b 0
:failed
echo Setup failed. Install Python 3.12 x64 and review the error above.
pause
exit /b 1
