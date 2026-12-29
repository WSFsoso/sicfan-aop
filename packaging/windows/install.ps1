<#
.SYNOPSIS
  SicFAN portable installer for Windows x64.
.DESCRIPTION
  Creates a local .venv, installs the hub package from .\server, generates
  a .env with fresh random secrets and initializes the SQLite database.
  Requires Python 3.12+ available via the py launcher or python on PATH.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithDsh
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -Python "C:\Python313\python.exe"
#>
[CmdletBinding()]
param(
  [switch]$WithDsh,
  [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Test-PythonCommand {
  param(
    [string]$Exe,
    [string[]]$Pre = @()
  )
  $argsList = @()
  if ($Pre.Count -gt 0) { $argsList += $Pre }
  $argsList += @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)")
  try {
    $global:LASTEXITCODE = 0
    & $Exe @argsList 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
  } catch {
    return $false
  }
}

$selectedExe = $null
$selectedPre = @()

if ($Python) {
  if (Test-PythonCommand -Exe $Python) {
    $selectedExe = $Python
  } else {
    Write-Error "指定的 Python 不可用或版本低于 3.12: $Python"
    exit 1
  }
} elseif (Test-PythonCommand -Exe "py" -Pre @("-3.13")) {
  $selectedExe = "py"
  $selectedPre = @("-3.13")
} elseif (Test-PythonCommand -Exe "py" -Pre @("-3.12")) {
  $selectedExe = "py"
  $selectedPre = @("-3.12")
} elseif (Test-PythonCommand -Exe "python") {
  $selectedExe = "python"
} elseif (Test-PythonCommand -Exe "python3") {
  $selectedExe = "python3"
}

if (-not $selectedExe) {
  Write-Error "未找到 Python 3.12+。请先安装 Python 3.12/3.13（勾选 Add to PATH 或保留 py 启动器），或使用 -Python 指定 python.exe 路径后重试。"
  exit 1
}

$venv = Join-Path $Root ".venv"
$venvPy = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
  Write-Host "[1/4] 创建虚拟环境 (Python: $selectedExe $($selectedPre -join ' '))..."
  & $selectedExe @selectedPre -m venv $venv
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
    throw "创建虚拟环境失败"
  }
} else {
  Write-Host "[1/4] 复用已有虚拟环境。"
}

$py = $venvPy
Write-Host "[2/4] 安装 SicFAN 中枢与依赖（首次需要网络，约 1-3 分钟）..."
& $py -m pip install --disable-pip-version-check -e (Join-Path $Root "server")
if ($LASTEXITCODE -ne 0) { throw "pip install 失败" }

Write-Host "[3/4] 生成 .env 与数据目录..."
foreach ($dir in @("data\dsh-home", "data\workspaces", "data\logs")) {
  New-Item -ItemType Directory -Force -Path (Join-Path $Root $dir) | Out-Null
}
& $py (Join-Path $Root "tools\generate_env.py") (Join-Path $Root ".env") (Join-Path $Root "server\.env.example")
if ($LASTEXITCODE -ne 0) { throw "生成 .env 失败" }

if ($WithDsh) {
  Write-Host "[可选] 下载并安装 Node 24 + DSH 运行时到 .runtime\ ..."
  & $py (Join-Path $Root "simulation\setup_dsh_runtime.py")
  if ($LASTEXITCODE -ne 0) { throw "DSH 运行时安装失败" }
}

Write-Host "[4/4] 初始化数据库..."
& $py -m alembic -c (Join-Path $Root "server\alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) { throw "数据库迁移失败" }

Write-Host ""
Write-Host "SicFAN 安装完成。"
Write-Host "  - 配置文件: $Root\.env（包含随机生成的密钥，请妥善保管）"
Write-Host "  - 首次初始化令牌: 查看 .env 中的 HUB_BOOTSTRAP_TOKEN"
Write-Host "  - 启动服务: 双击 start.bat 或运行 .\start.ps1"
Write-Host "  - 控制台地址: http://127.0.0.1:8787/web/"
Write-Host "  - 可选: 运行 .\install.ps1 -WithDsh 下载 Node 24 + DSH 运行时"
