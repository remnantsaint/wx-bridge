@echo off
title Stop WeChat Bridge
echo Requesting admin rights - please click YES on the UAC prompt...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile','-Command','Get-Process python,pythonw -ErrorAction SilentlyContinue | Stop-Process -Force' -Verb RunAs -WindowStyle Hidden"
echo.
echo Stop requested.
timeout /t 4
