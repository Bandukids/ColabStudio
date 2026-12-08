$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$VenvPip = Join-Path $Root ".venv\Scripts\pip.exe"

if (Get-Command uv -ErrorAction SilentlyContinue) {
    Write-Host "[ColabStudio] 使用 uv 同步 Python 依赖..." -ForegroundColor Cyan
    uv sync
} elseif (-not (Test-Path $VenvPy)) {
    Write-Host "[ColabStudio] 创建 Python 虚拟环境..." -ForegroundColor Cyan
    python -m venv (Join-Path $Root ".venv")
    & $VenvPip install -r (Join-Path $Root "backend\requirements.txt")
}

$DistIndex = Join-Path $Root "frontend\dist\index.html"
if (-not (Test-Path $DistIndex)) {
    Write-Host "[ColabStudio] 构建前端静态资源..." -ForegroundColor Cyan
    Push-Location (Join-Path $Root "frontend")
    if (-not (Test-Path "node_modules")) {
        npm install
    }
    npm run build
    Pop-Location
}

Write-Host "[ColabStudio] 启动工作台: http://127.0.0.1:8765" -ForegroundColor Green
$env:PYTHONPATH = "$Root;$Root\backend"
& $VenvPy -m uvicorn app.main:app --host 127.0.0.1 --port 8765
