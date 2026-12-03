[CmdletBinding()]
param(
    [string]$Root = "",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

if (-not $Root) {
    $Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
Set-Location $Root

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

$python = Resolve-RaindropsPython -Root $Root -Explicit $Python
if (-not $python) {
    throw "找不到 Python。请用 -Python 或 RAINDROPS_PYTHON 指定 python.exe。"
}
& $python -c "import raindrops" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "Python 无法导入 raindrops：$python"
}

$pythonDir = Split-Path $python
if ((Split-Path $pythonDir -Leaf) -ieq "Scripts") { $envRoot = Split-Path $pythonDir } else { $envRoot = $pythonDir }
foreach ($sub in @("Library\bin", "Scripts")) {
    $dir = Join-Path $envRoot $sub
    if ((Test-Path $dir) -and ($env:PATH -notlike "*$dir*")) { $env:PATH = "$dir;$env:PATH" }
}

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

$listener = $null
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 250
    $listener = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue
    if (-not $listener) { break }
}
if ($listener) {
    throw "端口 8080 仍被占用，未启动新进程。"
}

Write-Host "启动 raindrops core：$python -m raindrops"
Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$python`" -m raindrops" -WorkingDirectory $Root

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 1
        if ($response.StatusCode -eq 200) { $ready = $true; break }
    } catch { }
}
if ($ready) {
    Write-Host "Raindrops 已重启：http://127.0.0.1:8080"
    Write-Host "记忆图谱：http://127.0.0.1:8080/app"
    try {
        $healthInfo = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 2
        if ($healthInfo.agent_bridge -and $healthInfo.agent_bridge.worker_alive) {
            Write-Host "本地 Agent 任务桥已在线：backend=$($healthInfo.agent_bridge.resolved_backend)（$($healthInfo.agent_bridge.mode)）"
        }
    } catch { }
} else {
    Write-Warning "core 还没起来，请看新打开的 core 窗口。"
}
