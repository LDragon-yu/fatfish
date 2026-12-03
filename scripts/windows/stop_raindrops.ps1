[CmdletBinding()]
param(
    [string]$NapCatDir = ""
)

$ErrorActionPreference = "Continue"

$coreProcs = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and $_.CommandLine -match "-m\s+raindrops"
}
foreach ($proc in $coreProcs) {
    Write-Host "停止 core PID $($proc.ProcessId)"
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
}

$workerProcs = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and $_.CommandLine -match "claude_bridge_worker\.py"
}
foreach ($proc in $workerProcs) {
    Write-Host "停止独立 Agent Worker PID $($proc.ProcessId)"
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
}

if (-not $NapCatDir) { $NapCatDir = $env:RAINDROPS_NAPCAT_DIR }
if (-not $NapCatDir) {
    $root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
    foreach ($candidate in @((Join-Path $root "vendor\NapCat"), (Join-Path $root "vendor\napcat"))) {
        if (Test-Path $candidate) { $NapCatDir = $candidate; break }
    }
}
if ($NapCatDir) {
    $napProcs = Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -and $_.CommandLine -like "*$NapCatDir*"
    }
    foreach ($proc in $napProcs) {
        Write-Host "停止 NapCat/QQ PID $($proc.ProcessId)"
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "未指定 NapCatDir；如果 NapCat/QQ 窗口还在，请手动关闭。"
}
