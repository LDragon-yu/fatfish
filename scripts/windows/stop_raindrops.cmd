@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_raindrops.ps1" %*
pause
endlocal
