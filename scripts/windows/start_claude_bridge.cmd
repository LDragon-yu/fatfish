@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0..\.."
set "CONDA_ENVS=%USERPROFILE%\AppData\Local\miniconda3\envs"
set "PY=%RAINDROPS_PYTHON%"
if not defined PY if exist "%CONDA_ENVS%\raindrops\python.exe" set "PY=%CONDA_ENVS%\raindrops\python.exe"
if not defined PY if exist "%CONDA_ENVS%\fatfish\python.exe" set "PY=%CONDA_ENVS%\fatfish\python.exe"
if not defined PY set "PY=python"
if exist "%CONDA_ENVS%\fatfish\Library\bin" set "PATH=%CONDA_ENVS%\fatfish\Library\bin;%PATH%"
if exist "%CONDA_ENVS%\raindrops\Library\bin" set "PATH=%CONDA_ENVS%\raindrops\Library\bin;%PATH%"
echo 本地 Agent 任务桥独立 Worker（支持 Claude / Codex / Gemini / OpenCode / 内置 / 自定义）
echo 提示：常规运行已由核心插件自动托管；此窗口仅在你需要单独进程运行时使用。
"%PY%" scripts\claude_bridge_worker.py %*
pause
