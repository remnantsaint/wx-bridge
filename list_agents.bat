@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Python environment not found. Follow README.md to create .venv first.
    pause
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0list_agents.py" %*
set "result=%ERRORLEVEL%"
echo.
pause
exit /b %result%
