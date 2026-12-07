# PowerShell 7 / Windows. Chaves no estilo K&R.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.venv')) {
    py -3 -m venv .venv
}
& '.venv\Scripts\python.exe' -m pip install -r requirements.txt
& '.venv\Scripts\python.exe' app.py
