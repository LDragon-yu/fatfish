@echo off
setlocal
cd /d "%~dp0.."
set "RAINDROPS_PORT=8081"
set "RAINDROPS_DATA_DIR=%CD%\private\preview"
set "RAINDROPS_PROACTIVE=0"
set "ONEBOT_ENABLED=0"
set "CONDA_ENVS=%USERPROFILE%\AppData\Local\miniconda3\envs"
set "PY=%RAINDROPS_PYTHON%"
if not defined PY if exist "%CONDA_ENVS%\raindrops\python.exe" set "PY=%CONDA_ENVS%\raindrops\python.exe"
if not defined PY if exist "%CONDA_ENVS%\fatfish\python.exe" set "PY=%CONDA_ENVS%\fatfish\python.exe"
if not defined PY set "PY=python"
if exist "%CONDA_ENVS%\raindrops\Library\bin" set "PATH=%CONDA_ENVS%\raindrops\Library\bin;%PATH%"
if exist "%CONDA_ENVS%\fatfish\Library\bin" set "PATH=%CONDA_ENVS%\fatfish\Library\bin;%PATH%"
"%PY%" -m raindrops
