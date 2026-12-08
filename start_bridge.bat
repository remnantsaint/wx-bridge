@echo off
setlocal
title Start WeChat Bridge
set "WX_BRIDGE_ROOT=%~dp0"
echo Requesting admin rights - please click YES on the UAC prompt...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $root=$env:WX_BRIDGE_ROOT; $python=Join-Path $root '.venv\Scripts\pythonw.exe'; $script=Join-Path $root 'supervisor.py'; if (-not (Test-Path -LiteralPath $python)) { Write-Error 'Python environment not found. Follow README.md to create .venv first.'; exit 1 }; $quotedScript=[string][char]34+$script+[string][char]34; Start-Process -FilePath $python -ArgumentList $quotedScript -WorkingDirectory $root -Verb RunAs -WindowStyle Hidden"
if errorlevel 1 (
    echo Failed to start the bridge.
    pause
    exit /b 1
)
echo.
echo Started in background. No window is normal.
echo Log file: out\supervisor.log in the project folder.
timeout /t 6 >nul
