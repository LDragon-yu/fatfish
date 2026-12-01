@echo off
setlocal
cd /d "%~dp0..\.."
set "CONDA_ENVS=%USERPROFILE%\AppData\Local\miniconda3\envs"
set "PY=%RAINDROPS_PYTHON%"
if not defined PY if exist "%CONDA_ENVS%\raindrops\python.exe" set "PY=%CONDA_ENVS%\raindrops\python.exe"
if not defined PY if exist "%CONDA_ENVS%\fatfish\python.exe" set "PY=%CONDA_ENVS%\fatfish\python.exe"
if not defined PY set "PY=python"
if exist "%CONDA_ENVS%\fatfish\Library\bin" set "PATH=%CONDA_ENVS%\fatfish\Library\bin;%PATH%"
if exist "%CONDA_ENVS%\raindrops\Library\bin" set "PATH=%CONDA_ENVS%\raindrops\Library\bin;%PATH%"
echo 本地 Claude Code bridge worker
echo 默认使用 DeepSeek Anthropic 兼容接口，不需要 Claude 登录
"%PY%" scripts\claude_bridge_worker.py --provider deepseek
pause
