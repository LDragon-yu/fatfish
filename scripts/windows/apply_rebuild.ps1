[CmdletBinding()]
param(
    [string]$StagingDb = "",
    [string]$ProductionDb = "",
    [string]$Python = "",
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $StagingDb) { $StagingDb = Join-Path $Root "private\archive\rebuild.db" }
if (-not $ProductionDb) { $ProductionDb = Join-Path $Root "private\raindrops.db" }
if (-not (Test-Path $StagingDb)) { throw "staging 数据库不存在：$StagingDb" }
if (-not (Test-Path $ProductionDb)) { throw "生产数据库不存在：$ProductionDb" }

function Resolve-RaindropsPython {
    param([string]$Root, [string]$Explicit)
    $candidates = @()
    if ($Explicit) { $candidates += $Explicit }
    if ($env:RAINDROPS_PYTHON) { $candidates += $env:RAINDROPS_PYTHON }
    if ($env:FATFISH_PYTHON) { $candidates += $env:FATFISH_PYTHON }
    $candidates += (Join-Path $Root ".venv\Scripts\python.exe")
    $candidates += (Join-Path $env:USERPROFILE "AppData\Local\miniconda3\envs\raindrops\python.exe")
    $candidates += (Join-Path $env:USERPROFILE "AppData\Local\miniconda3\envs\fatfish\python.exe")
    $conda = Get-Command conda -ErrorAction SilentlyContinue
    if ($conda) {
        $base = & $conda.Source info --base 2>$null
        if ($base) {
            foreach ($name in @("raindrops", "fatfish")) {
                $candidates += (Join-Path $base "envs\$name\python.exe")
            }
        }
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return (Resolve-Path $candidate).Path }
    }
    return $null
}

$pythonPath = Resolve-RaindropsPython -Root $Root -Explicit $Python
if (-not $pythonPath) { throw "找不到 Python" }

$listener = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($listener) {
    $coreProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    if (-not $coreProcess -or $coreProcess.CommandLine -notmatch "-m\s+raindrops") {
        throw "端口 8080 被其他进程占用：PID $($listener.OwningProcess)，未停止。"
    }
    Write-Host "停止 core PID $($coreProcess.ProcessId)"
    Stop-Process -Id $coreProcess.ProcessId -Force -ErrorAction SilentlyContinue
}
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 250
    if (-not (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue)) { break }
}

$backupDir = Join-Path $Root "private\backup"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null

Write-Host "合并 staging 的聊天/记忆表到生产库（保留用户、角色、音色和设置）"
& $pythonPath (Join-Path $Root "scripts\apply_memory_rebuild.py") --source $StagingDb --target $ProductionDb --yes
if ($LASTEXITCODE -ne 0) { throw "记忆表合并失败，生产库未切换。" }

if ($NoStart) {
    Write-Host "已合并，未启动 core。"
    exit 0
}

& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "restart_raindrops.ps1") -Root $Root
