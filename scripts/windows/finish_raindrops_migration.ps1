[CmdletBinding()]
param(
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$source = "D:\fatfish"
$trash = "D:\Raindrops"

Write-Host "这个脚本会："
Write-Host "  1. 删除旧的 D:\Raindrops（包含 AstrBot / Raindrops 版）"
Write-Host "  2. 把当前项目 D:\fatfish 改名为 D:\Raindrops"
Write-Host ""
Write-Host "执行前请先关闭：NapCat / QQ、AstrBot，以及任何停在 D:\Raindrops 或 D:\fatfish 的终端。"
Write-Host ""

if (-not (Test-Path -LiteralPath $trash)) {
    if (Test-Path -LiteralPath $source) {
        Write-Host "旧 D:\Raindrops 已不存在；可以直接改名。"
    } else {
        Write-Host "找不到 $source。"
        exit 1
    }
}

if (-not $Yes) {
    Write-Host "这是预览。确认关闭相关程序后，加 -Yes 执行："
    Write-Host "  powershell -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Yes"
    exit 0
}

# 离开两个目录，避免当前 shell 锁住目录。
Set-Location "C:\"

if (Test-Path -LiteralPath $trash) {
    Write-Host "删除旧项目：$trash"
    Remove-Item -LiteralPath $trash -Recurse -Force
}

if (Test-Path -LiteralPath $source) {
    Write-Host "改名：$source -> $trash"
    Rename-Item -LiteralPath $source -NewName "Raindrops"
}

Write-Host "完成。现在项目在 D:\Raindrops。"
