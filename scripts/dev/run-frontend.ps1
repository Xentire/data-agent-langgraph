# 前端窗口（3000）—— 由 start-all.ps1 拉起，也可单独运行
$Host.UI.RawUI.WindowTitle = "frontend :3000"

$Root   = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$WebDir = Join-Path $Root "data-agent-frontend-nuxt"
Set-Location $WebDir

if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
    Write-Host "[!] node_modules 不存在，先安装依赖（约 3-5 分钟）" -ForegroundColor Yellow
    # Windows 上必须用 hoisted，pnpm 的符号链接会被系统拒绝
    pnpm install --node-linker=hoisted
}

Write-Host "启动 frontend (3000) ..." -ForegroundColor Cyan
pnpm dev
