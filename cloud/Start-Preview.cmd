@echo off
setlocal
cd /d "%~dp0"
where node.exe >nul 2>&1
if errorlevel 1 (
  echo Node.js 22.19 or newer is required.
  pause
  exit /b 1
)
if not exist node_modules\.bin\wrangler.cmd (
  call npm.cmd ci
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
echo Local preview only. No Cloudflare login or GPU required.
echo Open http://127.0.0.1:8799/console/ after startup. Press Ctrl+C to stop.
call npm.cmd run preview
if errorlevel 1 pause
