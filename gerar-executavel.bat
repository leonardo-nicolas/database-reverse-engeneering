@echo off
setlocal
where pwsh.exe >nul 2>&1
if not errorlevel 1 goto core
if exist "%ProgramFiles%\PowerShell\7\pwsh.exe" goto core_absolute
if not exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" goto missing
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0gerar-executavel.ps1" %*
exit /b %errorlevel%
:core
pwsh.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0gerar-executavel.ps1" %*
exit /b %errorlevel%
:core_absolute
"%ProgramFiles%\PowerShell\7\pwsh.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0gerar-executavel.ps1" %*
exit /b %errorlevel%
:missing
echo [ERRO] PowerShell 7 ou Windows PowerShell 5.1 nao encontrado.
pause
exit /b 1
