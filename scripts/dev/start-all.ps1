# =====================================================================
# 一键启动本地开发环境（三个窗口）
#
# 用法：
#   1. 同目录下建 local.env（已被 .gitignore 忽略），写一行：
#        MYSQL_ROOT_PASSWORD=你的root密码
#   2. 右键本文件 -> "使用 PowerShell 运行"
#      或在 PowerShell 里执行：.\scripts\dev\start-all.ps1
#
# 会依次打开三个窗口：
#   agent-service  :8090   (FastAPI + LangGraph，决策层)
#   backend        :8065   (SpringBoot，业务网关)
#   frontend       :3000   (Nuxt)
# =====================================================================

$ErrorActionPreference = "Stop"

$Root     = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$AgentDir = Join-Path $Root "agent-service"
$WebDir   = Join-Path $Root "data-agent-frontend-nuxt"
$Here     = $PSScriptRoot
$LocalEnv = Join-Path $Here "local.env"

# ---------------------------- 配置 -----------------------------------
# 首次启动保持 always（自动建表 + 导入示例智能体/业务知识）
# 表建好之后改成 never，否则每次启动都会重跑初始化脚本
$SQL_INIT = "always"
# ---------------------------------------------------------------------

# 从 local.env 读密码（不进 git，避免明文提交）
$MYSQL_ROOT_PASSWORD = ""
if (Test-Path $LocalEnv) {
    Get-Content $LocalEnv -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*MYSQL_ROOT_PASSWORD\s*=\s*(.+?)\s*$') {
            $MYSQL_ROOT_PASSWORD = $Matches[1].Trim('"').Trim("'")
        }
    }
}
if ([string]::IsNullOrEmpty($MYSQL_ROOT_PASSWORD)) {
    Write-Host ""
    Write-Host "  [x] 没找到 MySQL 密码" -ForegroundColor Red
    Write-Host "      在这个目录下新建 local.env，写一行：" -ForegroundColor Yellow
    Write-Host "        MYSQL_ROOT_PASSWORD=你的root密码" -ForegroundColor White
    Write-Host "      完整路径：$LocalEnv" -ForegroundColor DarkGray
    Write-Host ""
    Read-Host "按回车退出"
    exit 1
}

# 端口占用检查，避免起来就冲突
$busy = @()
foreach ($p in 8090, 8065, 3000) {
    if (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) {
        $busy += $p
    }
}
if ($busy.Count -gt 0) {
    Write-Host ""
    Write-Host "  [!] 这些端口已被占用：$($busy -join ', ')" -ForegroundColor Yellow
    Write-Host "      可能是上次没关干净的窗口。想先清掉的话，复制这行执行：" -ForegroundColor Yellow
    $kill = "Get-NetTCPConnection -LocalPort " + ($busy -join ',') + " -State Listen | ForEach-Object { Stop-Process -Id `$_.OwningProcess -Force }"
    Write-Host "      $kill" -ForegroundColor DarkGray
    Write-Host ""
    Read-Host "按回车退出（先清理再重跑）"
    exit 1
}

# 密码只放在环境变量里传给子窗口，不写进子脚本
$env:DEV_MYSQL_PASSWORD = $MYSQL_ROOT_PASSWORD
$env:DEV_SQL_INIT       = $SQL_INIT

Write-Host "正在打开三个窗口 ..." -ForegroundColor Cyan

Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $Here "run-agent.ps1"))
Start-Sleep -Milliseconds 800
Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $Here "run-backend.ps1"))
Start-Sleep -Milliseconds 800
Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $Here "run-frontend.ps1"))

Write-Host ""
Write-Host "  三个窗口已打开，启动顺序无所谓，但都要等各自就绪：" -ForegroundColor Green
Write-Host "    agent    :8090  ->  出现 Uvicorn running on ... 后可用"
Write-Host "    backend  :8065  ->  出现 Started DataAgentApplication"
Write-Host "    frontend :3000  ->  出现 Local: http://localhost:3000/"
Write-Host ""
Write-Host "  前端通常最快，后端首次要 1-2 分钟。三个都就绪后打开：" -ForegroundColor Green
Write-Host "    http://localhost:3000" -ForegroundColor White
Write-Host ""
Read-Host "按回车退出本窗口（不影响已打开的三个服务）"
