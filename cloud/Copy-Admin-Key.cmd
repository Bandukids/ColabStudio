@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Security; $file=Join-Path (Get-Location) 'admin.dpapi'; if(-not (Test-Path -LiteralPath $file)){Write-Host 'No pending admin key. Use npm run admin to rotate the key if needed.';exit 1}; $raw=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($file),$null,[Security.Cryptography.DataProtectionScope]::CurrentUser); Set-Clipboard -Value ([Text.Encoding]::UTF8.GetString($raw)); [Array]::Clear($raw,0,$raw.Length); Write-Host 'Copied to clipboard. Save the key in your password manager, then paste it into your Cloudflare console.'; if((Read-Host 'Enter SAVED to remove the local encrypted copy') -ceq 'SAVED'){Remove-Item -LiteralPath $file}"
if errorlevel 1 pause
