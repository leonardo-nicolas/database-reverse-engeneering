#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Previous,
    [Parameter(Mandatory)][string]$Current,
    [Parameter(Mandatory)][string]$Licensed,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$ProfileKit,
    [switch]$IsolationOnly
)
$ErrorActionPreference = 'Stop'
$study = 'C:\DBRE-Probe'
$results = 'C:\DBRE-Results'
function Confirm-Result($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}
foreach ($file in @($Previous,$Current,$Licensed)) {
    Confirm-Result ($file -and (Test-Path -LiteralPath $file -PathType Leaf)) 'Indique as tres variantes MSI.'
}
Confirm-Result ($WorkDirectory -and -not (Test-Path -LiteralPath $WorkDirectory)) 'Indique um diretorio exclusivo.'
Confirm-Result (-not $IsolationOnly -or $ProfileKit) 'O ensaio de isolamento exige o kit de perfis.'
$work = [IO.Path]::GetFullPath($WorkDirectory)
$inputs = (New-Item -ItemType Directory -Path (Join-Path $work 'entrada')).FullName
$outputs = (New-Item -ItemType Directory -Path (Join-Path $work 'resultados')).FullName
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'msi_sandbox_guest.ps1') -Destination (Join-Path $inputs 'probe.ps1')
Copy-Item -LiteralPath $Previous -Destination (Join-Path $inputs 'previous.msi')
Copy-Item -LiteralPath $Current -Destination (Join-Path $inputs 'current.msi')
Copy-Item -LiteralPath $Licensed -Destination (Join-Path $inputs 'licensed.msi')
if ($ProfileKit) {
    Confirm-Result (Test-Path -LiteralPath (Join-Path $ProfileKit 'matrix.json') -PathType Leaf) 'Kit de perfis incompleto.'
    Copy-Item -LiteralPath $ProfileKit -Destination (Join-Path $inputs 'profiles') -Recurse
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'msi_sandbox_profile.py') -Destination (Join-Path $inputs 'profile.py')
}
$sourceXml = [Security.SecurityElement]::Escape($inputs)
$resultXml = [Security.SecurityElement]::Escape($outputs)
$config = Join-Path $work 'laboratorio.wsb'
$guestOptions = if ($IsolationOnly) { '-Mode Sandbox -IsolationOnly' } else { '-Mode Sandbox' }
@"
<Configuration>
  <Networking>Disable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <MappedFolders>
<MappedFolder><HostFolder>$sourceXml</HostFolder><SandboxFolder>$study</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
<MappedFolder><HostFolder>$resultXml</HostFolder><SandboxFolder>$results</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File $study\probe.ps1 $guestOptions</Command></LogonCommand>
</Configuration>
"@ | Set-Content -LiteralPath $config -Encoding UTF8
Start-Process -FilePath "$env:SystemRoot\System32\WindowsSandbox.exe" -ArgumentList ('"{0}"' -f $config) -WindowStyle Hidden
Write-Output $outputs
return
