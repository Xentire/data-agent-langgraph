# Agent 服务窗口（8090）—— 由 start-all.ps1 拉起，也可单独运行
$Host.UI.RawUI.WindowTitle = "agent-service :8090"

$Root     = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$AgentDir = Join-Path $Root "agent-service"
Set-Location $AgentDir

# 优先用 agent-service/.venv 里的解释器；没有就退回 PATH 里的 python。
# 这里不要写死本机绝对路径——换台机器就跑不起来了。
$VenvPython = Join-Path $AgentDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

Write-Host "解释器: $Python" -ForegroundColor DarkGray

# 依赖自检：缺 pydantic_settings 时 uvicorn 会直接崩，提前说清楚
& $Python -c "import pydantic_settings, fastapi, langgraph" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "  [x] 这个解释器缺少 agent-service 的依赖（pydantic_settings 等）" -ForegroundColor Red
    Write-Host "      先在这个窗口里装一遍：" -ForegroundColor Yellow
    Write-Host "      & `"$Python`" -m pip install -e `".[dev]`"" -ForegroundColor White
    Write-Host ""
    Read-Host "按回车退出"
    exit 1
}

Write-Host "启动 agent-service (8090) ..." -ForegroundColor Cyan
Write-Host "看到 Uvicorn running on http://127.0.0.1:8090 就成了" -ForegroundColor DarkGray
Write-Host ""

& $Python -m uvicorn app.main:app --port 8090
