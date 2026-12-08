# Java 后端窗口（8065）—— 由 start-all.ps1 拉起，也可单独运行
$Host.UI.RawUI.WindowTitle = "backend :8065"

$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $Root

# 密码由 start-all.ps1 通过环境变量传进来；单独运行时用默认值
$pwd_ = $env:DEV_MYSQL_PASSWORD
if ([string]::IsNullOrEmpty($pwd_)) { $pwd_ = "root" }

$init = $env:DEV_SQL_INIT
if ([string]::IsNullOrEmpty($init)) { $init = "never" }

$env:DATA_AGENT_DATASOURCE_PASSWORD = $pwd_
$env:DATA_AGENT_DATASOURCE_SQL_INIT = $init
$env:AGENT_RUNTIME_SERVICE_TOKEN    = "dev-service-token"
$env:AGENT_RUNTIME_HMAC_SECRET      = "dev-hmac-secret"

# 防御：某些宿主（IDE / 打包器）会注入 SERVER__PORT，
# Spring 的宽松绑定会把它当成 server.port，导致后端起在随机端口上并撞车。
Remove-Item Env:\SERVER__PORT -ErrorAction SilentlyContinue
Remove-Item Env:\SERVER_PORT  -ErrorAction SilentlyContinue
$env:SERVER_PORT = "8065"

Write-Host "启动 backend (8065)，SQL_INIT=$init ..." -ForegroundColor Cyan
Write-Host "首次启动要下依赖 + 建表，等出现 Started DataAgentApplication" -ForegroundColor DarkGray

mvn -pl data-agent-management spring-boot:run
