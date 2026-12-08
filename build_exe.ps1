$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "[1/5] 构建前端静态资源..." -ForegroundColor Cyan
Push-Location (Join-Path $Root "frontend")
if (-not (Test-Path "node_modules")) {
    npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw "前端依赖安装失败" }
}
npm.cmd run build
if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
Pop-Location

Write-Host "[2/5] 同步 Python 桌面打包依赖..." -ForegroundColor Cyan
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv sync --extra desktop --extra dev
    if ($LASTEXITCODE -ne 0) { throw "桌面依赖安装失败" }
}

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$PyInstaller = Join-Path $Root ".venv\Scripts\pyinstaller.exe"

Write-Host "[3/5] 生成高对比度桌面图标..." -ForegroundColor Cyan
& $VenvPy (Join-Path $Root "desktop\make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "图标生成失败" }

Write-Host "[4/5] 使用 PyInstaller 打包绿色桌面目录..." -ForegroundColor Cyan
$Staging = Join-Path $Root "build\desktop-release"
& $PyInstaller --noconfirm --distpath $Staging (Join-Path $Root "desktop\colabstudio.spec")
if ($LASTEXITCODE -ne 0) { throw "桌面程序打包失败" }

$OutDir = Join-Path $Root "dist\ColabStudio"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
# Mirror program files cleanly to remove stale DLLs/JS while preserving user data/.
robocopy (Join-Path $Staging "ColabStudio") $OutDir /MIR /XD data /R:2 /W:1 /NJH /NJS /NFL /NDL | Out-Null
if ($LASTEXITCODE -ge 8) { throw "复制桌面程序失败，请关闭正在运行的 ColabStudio 后重试" }
$DataDir = Join-Path $OutDir "data"
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir | Out-Null
}

Write-Host "[5/5] 打包完成！" -ForegroundColor Green
$SizeMb = [math]::Round(((Get-ChildItem $OutDir -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host "  主程序: $(Join-Path $OutDir 'ColabStudio.exe')" -ForegroundColor Green
Write-Host "  CLI/MCP: $(Join-Path $OutDir 'ColabStudioCLI.exe')" -ForegroundColor Green
Write-Host "  总大小: $SizeMb MB" -ForegroundColor Cyan
exit 0
