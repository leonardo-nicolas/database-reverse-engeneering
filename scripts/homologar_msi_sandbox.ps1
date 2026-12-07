#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$Previous, [string]$Current, [string]$Licensed, [string]$WorkDirectory,
    [ValidateSet('Host','Sandbox','User')][string]$Mode = 'Host'
)
$ErrorActionPreference = 'Stop'
$study = 'C:\DBRE-Probe'
$results = 'C:\DBRE-Results'
$appName = 'database_reverse_engineering.exe'

function Confirm-Result($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}
function Test-Admin {
    [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}
function Read-InstallerString([string]$Msi, [string]$Query) {
    $instance = New-Object -ComObject WindowsInstaller.Installer
    $database = $instance.GetType().InvokeMember('OpenDatabase','InvokeMethod',$null,$instance,@($Msi,0))
    $view = $database.GetType().InvokeMember('OpenView','InvokeMethod',$null,$database,@($Query))
    try {
        [void]$view.GetType().InvokeMember('Execute','InvokeMethod',$null,$view,@())
        $row = $view.GetType().InvokeMember('Fetch','InvokeMethod',$null,$view,@())
        $row.GetType().InvokeMember('StringData','GetProperty',$null,$row,@(1))
    } finally {
        [void]$view.GetType().InvokeMember('Close','InvokeMethod',$null,$view,@())
    }
}
function Test-Product([string]$Code, [bool]$Machine) {
    $context = if ($Machine) { 4 } else { 2 }
    $sid = if ($Machine) { [NullString]::Value } else { [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
    $name = New-Object Text.StringBuilder 256
    [uint32]$length = $name.Capacity
    $result = [DbreInstallerProbe]::MsiGetProductInfoEx($Code, $sid, $context, 'InstalledProductName', $name, [ref]$length)
    if ($result -eq 1605) { return $false }
    Confirm-Result ($result -eq 0) "Nao foi possivel consultar o produto no contexto esperado ($result)."
    return $name.Length -gt 0
}
function Invoke-ProbeMsi([string]$Phase, [string[]]$Action, [int]$Expected=0) {
    $arguments = $Action + @('/qn','/norestart','/l*v', ('"{0}"' -f (Join-Path $results "$Phase.log")))
    $runner = Start-Process "$env:SystemRoot\System32\msiexec.exe" -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden
    Confirm-Result ($runner.ExitCode -eq $Expected) "$Phase retornou codigo $($runner.ExitCode)."
}
function Vault-Hash([string]$DataDirectory) {
    $database = Join-Path $DataDirectory 'config.db'
    $keycheck = Join-Path $DataDirectory 'config.db.keycheck'
    $stream = [IO.File]::OpenRead($database)
    try {
        $header = New-Object byte[] 16
        Confirm-Result ($stream.Read($header, 0, 16) -eq 16 -and
            -not [Text.Encoding]::ASCII.GetString($header).StartsWith('SQLite format 3')) 'Cofre de teste sem cabecalho cifrado.'
    } finally { $stream.Dispose() }
    (Get-FileHash -LiteralPath $database).Hash + (Get-FileHash -LiteralPath $keycheck).Hash
}
function Boot-Disposable([string]$Executable, [string]$DataDirectory) {
    $child = Start-Process -FilePath $Executable -WorkingDirectory (Split-Path -Parent $Executable) -WindowStyle Hidden -PassThru
    $log = Join-Path $DataDirectory 'PosInstalacao\inicializacao.log'
    $bootSuccess = 'Inicializa' + [char]0x00E7 + [char]0x00E3 + 'o conclu' + [char]0x00ED + 'da.'
    $completed = $false
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(100)
        while (-not $child.HasExited -and [DateTime]::UtcNow -lt $deadline) {
            if ((Test-Path -LiteralPath $log) -and [IO.File]::ReadAllText($log).Contains($bootSuccess)) {
                $completed = $true
                break
            }
            Start-Sleep -Milliseconds 250
        }
        Confirm-Result $completed 'O executavel instalado nao concluiu o boot.'
    } finally {
        if (-not $child.HasExited) {
            [void]$child.CloseMainWindow()
            if (-not $child.WaitForExit(5000)) {
                Stop-Process -Id $child.Id
                [void]$child.WaitForExit(5000)
            }
        }
    }
    return (Vault-Hash $DataDirectory)
}
function Invoke-Scope([string]$Name) {
    $admin = $Name -eq 'machine'
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $base = if ($admin) { $env:ProgramFiles } else { Join-Path $local 'Programs' }
    $install = Join-Path $base 'AssistenteEngenhariaReversa-MSI\payload'
    $menu = [Environment]::GetFolderPath($(if ($admin) {'CommonPrograms'} else {'Programs'}))
    $desktop = [Environment]::GetFolderPath($(if ($admin) {'CommonDesktopDirectory'} else {'DesktopDirectory'}))
    $data = Join-Path $local 'AssistenteEngenhariaReversa'
    $old = Join-Path $study 'previous.msi'
    $new = Join-Path $study 'current.msi'
    $license = Join-Path $study 'licensed.msi'
    $query = "SELECT Value FROM Property WHERE Property = 'ProductCode'"
    $row = [ordered]@{ escopo=$Name; administrador=(Test-Admin); etapas=[ordered]@{} }
    $oldId = $newId = $null
    try {
        Confirm-Result ($row.administrador -eq $admin) 'Token inadequado.'
        $oldId = Read-InstallerString $old $query
        $newId = Read-InstallerString $new $query
        $oldName = ((Read-InstallerString $old "SELECT FileName FROM File WHERE File = 'MainExe'") -split '\|')[-1]
        $oldExe = Join-Path $install $oldName
        $newExe = Join-Path $install $appName
        $properties = if ($admin) { @('ALLUSERS=1','DBRE_DESKTOP=1') } else {
            @('ALLUSERS=2','MSIINSTALLPERUSER=1','DBRE_DESKTOP=1')
        }
        Invoke-ProbeMsi "$Name-install" (@('/i',$new) + $properties)
        Confirm-Result (Test-Path -LiteralPath $newExe) 'Executavel ausente no diretorio do escopo.'
        Confirm-Result (Test-Product $newId $admin) 'Produto ausente no contexto de instalacao.'
        $row.etapas.instalacao = $true
        $hash = Boot-Disposable $newExe $data
        $row.etapas.boot_cofre_real = $true
        Invoke-ProbeMsi "$Name-remove" @('/x',$newId)
        Confirm-Result ((Vault-Hash $data) -eq $hash) 'A desinstalacao alterou o cofre.'
        $row.etapas.dados_apos_desinstalacao = $true

        $oldProperties = @($properties | Where-Object { $_ -ne 'DBRE_DESKTOP=1' })
        Invoke-ProbeMsi "$Name-previous" (@('/i',$old) + $oldProperties + 'ADDLOCAL=Main,DesktopShortcutFeature')
        Confirm-Result ((Test-Path -LiteralPath $oldExe) -and (Test-Product $oldId $admin)) 'Pacote anterior ausente no escopo.'
        Invoke-ProbeMsi "$Name-upgrade" (@('/i',$new) + $properties)
        Confirm-Result ((Test-Path -LiteralPath $newExe) -and (Test-Product $newId $admin) -and
            -not (Test-Path -LiteralPath $oldExe) -and -not (Test-Product $oldId $admin)) 'O upgrade deixou um arquivo ou registro anterior.'
        $row.etapas.atualizacao_sem_paralelo = $true
        $shell = New-Object -ComObject WScript.Shell
        foreach ($folder in @($menu,$desktop)) {
            $link = @(Get-ChildItem -LiteralPath $folder -Filter '*.lnk' |
                Where-Object { $shell.CreateShortcut($_.FullName).TargetPath -eq $newExe })
            Confirm-Result ($link.Count -eq 1) 'Atalho valido ausente ou duplicado.'
        }
        $row.etapas.atalhos_atualizados = $true
        Invoke-ProbeMsi "$Name-remove-upgrade" @('/x',$newId)
        Confirm-Result ((Vault-Hash $data) -eq $hash) 'A atualizacao ou a remocao alterou o cofre.'
        $row.etapas.dados_apos_atualizacao = $true
        if (-not $admin) {
            Invoke-ProbeMsi "$Name-license-reject" (@('/i',$license) + $properties) 1603
            Invoke-ProbeMsi "$Name-license-accept" (@('/i',$license) + $properties + 'DBRE_ACCEPT_LICENSE=1')
            Invoke-ProbeMsi "$Name-license-remove" @('/x',$newId)
            $row.etapas.licenca_silenciosa = $true
        }
        $row.resultado = 'APROVADO'
    } catch {
        $row.resultado = 'FALHOU'
        $row.erro = $_.Exception.Message
    } finally {
        $row | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $results "$Name.json") -Encoding UTF8
    }
}
if ($Mode -eq 'Host') {
    foreach ($file in @($Previous,$Current,$Licensed)) {
        Confirm-Result ($file -and (Test-Path -LiteralPath $file -PathType Leaf)) 'Indique as tres variantes MSI.'
    }
    Confirm-Result ($WorkDirectory -and -not (Test-Path -LiteralPath $WorkDirectory)) 'Indique um diretorio exclusivo.'
    $work = [IO.Path]::GetFullPath($WorkDirectory)
    $inputs = (New-Item -ItemType Directory -Path (Join-Path $work 'entrada')).FullName
    $outputs = (New-Item -ItemType Directory -Path (Join-Path $work 'resultados')).FullName
    Copy-Item -LiteralPath $PSCommandPath -Destination (Join-Path $inputs 'probe.ps1')
    Copy-Item -LiteralPath $Previous -Destination (Join-Path $inputs 'previous.msi')
    Copy-Item -LiteralPath $Current -Destination (Join-Path $inputs 'current.msi')
    Copy-Item -LiteralPath $Licensed -Destination (Join-Path $inputs 'licensed.msi')
    $sourceXml = [Security.SecurityElement]::Escape($inputs)
    $resultXml = [Security.SecurityElement]::Escape($outputs)
    $config = Join-Path $work 'laboratorio.wsb'
    @"
<Configuration>
  <Networking>Disable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <MappedFolders>
    <MappedFolder><HostFolder>$sourceXml</HostFolder><SandboxFolder>$study</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$resultXml</HostFolder><SandboxFolder>$results</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File $study\probe.ps1 -Mode Sandbox</Command></LogonCommand>
</Configuration>
"@ | Set-Content -LiteralPath $config -Encoding UTF8
    Start-Process -FilePath "$env:SystemRoot\System32\WindowsSandbox.exe" -ArgumentList ('"{0}"' -f $config) -WindowStyle Hidden
    Write-Output $outputs
    return
}
Confirm-Result ((Test-Path -LiteralPath "$study\probe.ps1") -and (Test-Path -LiteralPath $results -PathType Container)) 'A fase convidada exige a configuracao do Windows Sandbox.'
Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
using System.Text;

public static class DbreInstallerProbe {
    [DllImport("msi.dll", CharSet = CharSet.Unicode)]
    public static extern uint MsiGetProductInfoEx(string product, string sid, int context,
        string property, StringBuilder buffer, ref uint length);
}
'@
if ($Mode -eq 'User') {
    Confirm-Result ($env:USERNAME -eq 'DBRELabStandard' -and -not (Test-Admin)) 'Conta de teste ausente.'
    Invoke-Scope 'user'
    return
}
Confirm-Result ($env:USERNAME -eq 'WDAGUtilityAccount' -and (Test-Admin)) 'Contexto administrativo do Windows Sandbox indisponivel.'
'iniciei' | Set-Content -LiteralPath (Join-Path $results 'sandbox.txt') -Encoding ASCII
$password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aB7!') -AsPlainText -Force
try {
    New-LocalUser -Name 'DBRELabStandard' -Password $password | Out-Null
    $users = Get-LocalGroup -SID 'S-1-5-32-545'
    if (-not (Get-LocalGroupMember -Group $users.Name | Where-Object Name -Like '*\DBRELabStandard')) {
        Add-LocalGroupMember -Group $users.Name -Member 'DBRELabStandard'
    }
    $launch = @{
        FilePath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        Credential = [pscredential]::new((".\DBRELabStandard"), $password)
        LoadUserProfile = $true
        ArgumentList = "-NoProfile -ExecutionPolicy Bypass -File $study\probe.ps1 -Mode User"
        WindowStyle = 'Hidden'
        Wait = $true
    }
    Start-Process @launch
} finally {
    Invoke-Scope 'machine'
    'terminei' | Set-Content -LiteralPath (Join-Path $results 'sandbox.txt') -Encoding ASCII
}
