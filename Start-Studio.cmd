@echo off
setlocal
set "COLABSTUDIO_DATA_DIR=%~dp0data"
if exist "%~dp0dist\ColabStudio\ColabStudio.exe" (
    start "" "%~dp0dist\ColabStudio\ColabStudio.exe"
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
)
