@echo off
setlocal
title Stop WeChat Bridge
set "WX_BRIDGE_ROOT=%~dp0"
echo Requesting admin rights - please click YES on the UAC prompt...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $root=$env:WX_BRIDGE_ROOT; $python=Join-Path $root '.venv\Scripts\pythonw.exe'; $script=Join-Path $root 'supervisor.py'; if (-not (Test-Path -LiteralPath $python)) { Write-Error 'Python environment not found. Follow README.md to create .venv first.'; exit 1 }; $quotedScript=[string][char]34+$script+[string][char]34; $p=Start-Process -FilePath $python -ArgumentList ($quotedScript+' --stop') -WorkingDirectory $root -Verb RunAs -WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode"
if errorlevel 1 (
    echo Failed to stop the bridge. Check out\supervisor.log.
    pause
    exit /b 1
)
echo.
echo Bridge stopped. Other Python programs are unaffected.
timeout /t 4 >nul
