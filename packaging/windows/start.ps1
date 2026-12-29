<#
.SYNOPSIS
  Start the SicFAN hub from a portable installation on Windows.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start.ps1 -BindHost 0.0.0.0 -Port 8787
#>
[CmdletBinding()]
param(
  [string]$BindHost = "127.0.0.1",
  [int]$Port = 8787
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
  Write-Error "尚未安装，请先运行 install.bat 或 install.ps1"
  exit 1
}
if (-not (Test-Path (Join-Path $Root ".env"))) {
  Write-Error "缺少 .env，请先运行 install.bat 或 install.ps1"
  exit 1
}

& $py -m alembic -c (Join-Path $Root "server\alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) { throw "数据库迁移失败" }

Write-Host "SicFAN 控制台: http://${BindHost}:$Port/web/  (Ctrl+C 停止)"
& $py -m uvicorn hub.main:app --host $BindHost --port $Port
