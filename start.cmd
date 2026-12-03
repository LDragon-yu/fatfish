@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Raindrops

echo ==========================================
echo   Raindrops 一键启动（NapCat + 核心 + Agent 桥）
echo   WebChat: http://127.0.0.1:8080
echo ==========================================
echo.

call "%~dp0scripts\windows\start_raindrops.cmd" %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo 启动失败，退出码 %RC%。请看上面的报错。
    pause
)
endlocal
