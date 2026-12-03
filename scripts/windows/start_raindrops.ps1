[CmdletBinding()]
param(
    [string]$Root = "",
    [string]$NapCatDir = "",
    [string]$Python = "",
    [string]$AgentBackend = "",
    [switch]$ExternalAgentWorker,
    [switch]$NoAgentWorker,
    [switch]$NoNapCat,
    [switch]$NoBrowser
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
    throw "找不到 Python。请创建 .venv，或用 conda 创建名为 raindrops（或旧名 fatfish）的环境，或用 -Python / RAINDROPS_PYTHON 指定 python.exe。"
}

# conda 环境的 ffmpeg 在 Library\bin；让 core 进程能直接找到
$pythonDir = Split-Path $python
if ((Split-Path $pythonDir -Leaf) -ieq "Scripts") { $envRoot = Split-Path $pythonDir } else { $envRoot = $pythonDir }
foreach ($sub in @("Library\bin", "Scripts")) {
    $dir = Join-Path $envRoot $sub
    if ((Test-Path $dir) -and ($env:PATH -notlike "*$dir*")) { $env:PATH = "$dir;$env:PATH" }
}
if (-not (Test-Path (Join-Path $Root ".env"))) {
    Write-Warning "没有 .env，请先运行 python scripts\setup_secrets.py，并设置 OWNER_QQ / ONEBOT_ACCESS_TOKEN。"
}

if (-not $NoNapCat) {
    if (-not $NapCatDir) { $NapCatDir = $env:RAINDROPS_NAPCAT_DIR }
    if (-not $NapCatDir) {
        foreach ($candidate in @((Join-Path $Root "vendor\NapCat"), (Join-Path $Root "vendor\napcat"))) {
            if (Test-Path $candidate) { $NapCatDir = $candidate; break }
        }
    }
    if (-not $NapCatDir) {
        throw "请用 -NapCatDir 指定 NapCat 目录，或设置环境变量 RAINDROPS_NAPCAT_DIR。"
    }
    if (-not (Test-Path $NapCatDir)) { throw "NapCat 目录不存在：$NapCatDir" }

    $launcher = Get-ChildItem -Path $NapCatDir -Filter "napcat.bat" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $launcher) {
        $launcher = Get-ChildItem -Path $NapCatDir -Filter "launcher.bat" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if (-not $launcher) { throw "在 $NapCatDir 里找不到 napcat.bat 或 launcher.bat。" }

    $napCatRunning = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -match "NapCat" -or
            $_.Name -eq "NapCatWinBootMain.exe" -or
            ($_.Name -eq "cmd.exe" -and $_.CommandLine -match "napcat")
        } |
        Select-Object -First 1
    if ($napCatRunning) {
        $napCatWebUI = Get-NetTCPConnection -State Listen -LocalPort 6099 -ErrorAction SilentlyContinue
        if ($napCatWebUI) {
            Write-Host "NapCat 已在运行（PID $($napCatRunning.ProcessId)），跳过重复启动。"
        } else {
            Write-Warning "NapCat 进程还在，但 WebUI 6099 没监听，可能注入失败；请重启 NapCat/QQ。"
        }
    } else {
        Write-Host "启动 NapCat：$($launcher.FullName)"
        Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$($launcher.FullName)`"" -WorkingDirectory $launcher.DirectoryName
    }
}

$coreRunning = $false
try {
    $health = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 2
    if ($health.StatusCode -eq 200) { $coreRunning = $true }
} catch { }
if ($coreRunning) {
    Write-Host "raindrops core 已在运行，跳过重复启动。"
} else {
    Write-Host "启动 raindrops core（含内置 Agent 任务桥插件）：$python -m raindrops"
    Start-Process -FilePath "cmd.exe" -ArgumentList "/k", "`"$python`" -m raindrops" -WorkingDirectory $Root
}

$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 1
        if ($response.StatusCode -eq 200) { $ready = $true; break }
    } catch { }
}

function Start-ExternalAgentWorkerIfNeeded {
    param([string]$PythonExe, [string]$RootDir, [string]$BackendName)
    $existing = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match "claude_bridge_worker\.py" } |
        Select-Object -First 1
    if ($existing) {
        Write-Host "外部 Agent Worker 已在运行（PID $($existing.ProcessId)），跳过重复启动。"
        return
    }
    $workerScript = Join-Path $RootDir "scripts\claude_bridge_worker.py"
    if (-not (Test-Path $workerScript)) {
        Write-Warning "找不到 Agent Worker 脚本：$workerScript"
        return
    }
    $cmdArgs = "`"$PythonExe`" `"$workerScript`""
    if ($BackendName) {
        $cmdArgs += " --backend $BackendName"
    }
    Write-Host "启动外部本地 Agent Worker：$cmdArgs"
    Start-Process -FilePath "cmd.exe" -ArgumentList "/k", $cmdArgs -WorkingDirectory $RootDir
}

if ($ready) {
    Write-Host "WebChat：http://127.0.0.1:8080"
    Write-Host "OneBot 反向 WS：ws://127.0.0.1:8080/onebot/ws"
    try {
        $healthInfo = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 2
        if (-not $healthInfo.onebot.connected) {
            Write-Warning "core 已启动，但 OneBot 还没连上；请重启 NapCat/QQ，或在 NapCat 里重新连接。"
        }
        $ab = $healthInfo.agent_bridge
        if (-not $NoAgentWorker) {
            if ($ExternalAgentWorker -or $AgentBackend) {
                Start-ExternalAgentWorkerIfNeeded -PythonExe $python -RootDir $Root -BackendName $AgentBackend
            } elseif ($ab -and $ab.worker_alive) {
                $modeLabel = if ($ab.mode -eq "plugin") { "插件自动托管" } else { "外部 Worker" }
                Write-Host "本地 Agent 任务桥已在线：backend=$($ab.resolved_backend)（$modeLabel，可在「插件中心 → 本地 Agent 桥」随时切换任意 Agent）"
            } elseif ($ab -and (-not $ab.auto_start_worker)) {
                Write-Host "本地 Agent 桥已关闭插件自动托管，自动拉起独立外部 Worker…"
                Start-ExternalAgentWorkerIfNeeded -PythonExe $python -RootDir $Root -BackendName $AgentBackend
            } elseif (-not $ab) {
                Write-Host "未检测到内置 Agent 桥状态（可能为旧版已运行 core），拉起独立外部 Worker…"
                Start-ExternalAgentWorkerIfNeeded -PythonExe $python -RootDir $Root -BackendName $AgentBackend
            }
        }
    } catch { }
    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:8080" }
} else {
    Write-Warning "WebChat 还没起来，请看 core 窗口的报错。"
}
