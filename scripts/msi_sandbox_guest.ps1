#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Sandbox','User','Profile','UserPackage')][string]$Mode = 'Sandbox',
    [ValidateSet('seed','verify','remove','after-remove')][string]$Stage = 'seed',
    [switch]$IsolationOnly,
    [switch]$UserInstall,
    [switch]$RemoveUserPackage
)
$ErrorActionPreference = 'Stop'
$study = 'C:\DBRE-Probe'
$results = 'C:\DBRE-Results'
$appName = 'database_reverse_engineering.exe'
$msiLocal = 'C:\ProgramData\DBRELabMsiInputs'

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
    $guestLog = Join-Path $env:TEMP "$Phase.log"
    $arguments = $Action + @('/qn','/norestart','/l*v', ('"{0}"' -f $guestLog))
    $runner = Start-Process "$env:SystemRoot\System32\msiexec.exe" -ArgumentList $arguments -PassThru -WindowStyle Hidden
    try {
        Confirm-Result ($runner.WaitForExit(600000)) "$Phase excedeu o prazo de espera."
        Confirm-Result ($runner.ExitCode -eq $Expected) "$Phase retornou codigo $($runner.ExitCode)."
    } finally {
        if (Test-Path -LiteralPath $guestLog) {
            Copy-Item -LiteralPath $guestLog -Destination (Join-Path $results "$Phase.log")
        }
    }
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
    $log = Join-Path $DataDirectory 'PosInstalacao\inicializacao.log'
    $previousLog = if (Test-Path -LiteralPath $log) { (Get-Item -LiteralPath $log).LastWriteTimeUtc }
    $child = Start-Process -FilePath $Executable -WorkingDirectory (Split-Path -Parent $Executable) -WindowStyle Hidden -PassThru
    $bootSuccess = 'Inicializa' + [char]0x00E7 + [char]0x00E3 + 'o conclu' + [char]0x00ED + 'da.'
    $completed = $false
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(100)
        while (-not $child.HasExited -and [DateTime]::UtcNow -lt $deadline) {
            if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).LastWriteTimeUtc -ne $previousLog) {
                $record = [IO.File]::ReadAllText($log)
                $lastBoot = $record.LastIndexOf('=== Boot ', [StringComparison]::Ordinal)
                if ($lastBoot -ge 0 -and $record.Substring($lastBoot).Contains($bootSuccess)) {
                    $completed = $true
                    break
                }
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
function Start-LabUser([string]$User, [string[]]$Options, [int]$TimeoutMs=900000) {
    $launch = @{
        FilePath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        Credential = $profileCredentials[$User]
        LoadUserProfile = $true
        ArgumentList = @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',"$study\probe.ps1") + $Options
        WindowStyle = 'Hidden'
        PassThru = $true
    }
    $process = Start-Process @launch
    Confirm-Result ($process.WaitForExit($TimeoutMs)) 'Processo da conta de laboratorio excedeu o prazo.'
    $exitCode = $process.ExitCode
    Confirm-Result ($null -eq $exitCode -or $exitCode -eq 0) "Processo da conta $User retornou $exitCode."
}

function Test-IsolationStage([string]$Phase, [string[]]$Users=@('DBRELabStandard','DBRELabOther'), [switch]$Individual) {
    $tag = if ($Individual) { '-individual' } else { '' }
    foreach ($user in $Users) {
        $options = @('-Mode','Profile','-Stage',$Phase)
        if ($Individual) { $options += '-UserInstall' }
        try {
            Start-LabUser $user $options
        } catch {
            throw "Fase $Phase para ${user}: $($_.Exception.Message)"
        }
        $evidence = Join-Path $results "$user-$Phase$tag.json"
        Confirm-Result (Test-Path -LiteralPath $evidence -PathType Leaf) "Evidencia de $Phase ausente para $user."
        Confirm-Result ((Get-Content -LiteralPath $evidence -Raw | ConvertFrom-Json).ok) 'A conta de laboratório não confirmou o isolamento.'
    }
}

function Invoke-Profile([string]$Phase) {
    Confirm-Result ($env:USERNAME -in @('DBRELabStandard','DBRELabOther') -and -not (Test-Admin)) 'Token de perfil inadequado.'
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $base = if ($UserInstall) { Join-Path $local 'Programs' } else { $env:ProgramFiles }
    $install = Join-Path $base 'AssistenteEngenhariaReversa-MSI\payload'
    if ($Phase -eq 'seed') {
        [void](Boot-Disposable (Join-Path $install $appName) (Join-Path $local 'AssistenteEngenhariaReversa'))
        $archive = Join-Path $study 'profiles\python-3.14.10-embed-amd64.zip'
        Confirm-Result ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -eq
            '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159') 'Auxiliar de laboratório com hash divergente.'
        Expand-Archive -LiteralPath $archive -DestinationPath (Join-Path $local 'DBRELabAux')
    }
    $python = Join-Path $local 'DBRELabAux\python.exe'
    # The compiled launcher already resolves DLLs from its directory. The lab Python lives in a different folder.
    $shim = "import os,runpy,sys; app_dlls=os.add_dll_directory(sys.argv.pop(1)); sys.path.extend((sys.argv.pop(1),sys.argv.pop(1))); runpy.run_path(sys.argv.pop(1),run_name='__main__')"
    $scope = if ($UserInstall) { 'individual' } else { 'global' }
    $ErrorActionPreference = 'Continue'
    $messages = @(& $python -B -I -S -c $shim $install (Join-Path $install 'app') (Join-Path $install 'site-packages') (Join-Path $study 'profile.py') $Phase $scope 2>&1)
    $exitCode = $LASTEXITCODE
    if ($messages.Count) {
        $messages | Out-File -LiteralPath (Join-Path $results "$env:USERNAME-$Phase-$scope-python.log") -Encoding UTF8
    }
    exit $exitCode
}

function Invoke-UserPackage {
    $who = $env:USERNAME
    Confirm-Result ($who -in @('DBRELabStandard','DBRELabOther') -and -not (Test-Admin)) 'Token de perfil inadequado.'
    $msi = Join-Path $msiLocal 'current.msi'
    $code = Read-InstallerString $msi "SELECT Value FROM Property WHERE Property = 'ProductCode'"
    $operation = if ($RemoveUserPackage) { 'remove' } else { 'install' }
    $state = [ordered]@{ ok=$false; operacao=$operation }
    try {
        if ($RemoveUserPackage) {
            Invoke-ProbeMsi "$who-individual-remove" @('/x',$code)
            Confirm-Result (-not (Test-Product $code $false)) 'O registro individual permaneceu.'
        } else {
            Invoke-ProbeMsi "$who-individual-install" @('/i',$msi,'ALLUSERS=2','MSIINSTALLPERUSER=1')
            Confirm-Result ((Test-Product $code $false) -and -not (Test-Product $code $true)) 'Escopo individual incorreto.'
            $local = [Environment]::GetFolderPath('LocalApplicationData')
            $exe = Join-Path $local "Programs\AssistenteEngenhariaReversa-MSI\payload\$appName"
            [void](Boot-Disposable $exe (Join-Path $local 'AssistenteEngenhariaReversa'))
        }
        $state.ok = $true
    } finally {
        $state | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $results "$who-individual-$operation.json") -Encoding UTF8
    }
}

function Test-IndividualProfiles {
    $users = @('DBRELabStandard','DBRELabOther')
    $installed = @()
    $row = [ordered]@{ resultado='FALHOU' }
    try {
        foreach ($user in $users) {
            Start-LabUser $user @('-Mode','UserPackage')
            $file = Join-Path $results "$user-individual-install.json"
            Confirm-Result ((Test-Path -LiteralPath $file) -and (Get-Content -LiteralPath $file -Raw | ConvertFrom-Json).ok) 'Instalacao individual de perfil sem evidencia.'
            $installed += $user
        }
        Test-IsolationStage 'after-remove' -Individual
        Start-LabUser 'DBRELabStandard' @('-Mode','UserPackage','-RemoveUserPackage')
        $removed = Join-Path $results 'DBRELabStandard-individual-remove.json'
        Confirm-Result ((Test-Path -LiteralPath $removed) -and (Get-Content -LiteralPath $removed -Raw | ConvertFrom-Json).ok) 'Remocao individual sem evidencia.'
        $installed = @('DBRELabOther')
        Test-IsolationStage 'after-remove' @('DBRELabOther') -Individual
        $row.resultado = 'APROVADO'
    } catch {
        $row.erro = $_.Exception.Message
    } finally {
        foreach ($user in $installed) {
            try {
                Start-LabUser $user @('-Mode','UserPackage','-RemoveUserPackage')
                $file = Join-Path $results "$user-individual-remove.json"
                Confirm-Result ((Test-Path -LiteralPath $file) -and (Get-Content -LiteralPath $file -Raw | ConvertFrom-Json).ok) 'Remocao individual sem evidencia.'
            }
            catch { $row.erro_remocao = $_.Exception.Message; $row.resultado = 'FALHOU' }
        }
        $row | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $results 'perfis-individuais.json') -Encoding UTF8
    }
}

function Invoke-Scope([string]$Name) {
    $admin = $Name -eq 'machine'
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $base = if ($admin) { $env:ProgramFiles } else { Join-Path $local 'Programs' }
    $install = Join-Path $base 'AssistenteEngenhariaReversa-MSI\payload'
    $menu = [Environment]::GetFolderPath($(if ($admin) {'CommonPrograms'} else {'Programs'}))
    $desktop = [Environment]::GetFolderPath($(if ($admin) {'CommonDesktopDirectory'} else {'DesktopDirectory'}))
    $data = Join-Path $local 'AssistenteEngenhariaReversa'
    $old = Join-Path $msiLocal 'previous.msi'
    $new = Join-Path $msiLocal 'current.msi'
    $license = Join-Path $msiLocal 'licensed.msi'
    $query = "SELECT Value FROM Property WHERE Property = 'ProductCode'"
    $row = [ordered]@{ escopo=$Name; administrador=(Test-Admin); etapas=[ordered]@{} }
    $oldId = $newId = $null
    try {
        Confirm-Result ($row.administrador -eq $admin) 'Token inadequado.'
        $pythonCommands = @(Get-Command python.exe,pip.exe -CommandType Application -ErrorAction SilentlyContinue |
            Where-Object Source -NotLike '*\Microsoft\WindowsApps\*')
        $row.etapas.sem_python_ou_pip_no_path = $pythonCommands.Count -eq 0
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
        $profiles = $admin -and (Test-Path -LiteralPath "$study\profile.py" -PathType Leaf)
        if ($profiles) {
            try {
                Test-IsolationStage 'seed'
                Test-IsolationStage 'verify'
                $row.etapas.perfis_isolados = $true
            } catch {
                $row.etapas.perfis_isolados = $false
                $row.erro_perfis = $_.Exception.Message
                if ($IsolationOnly) { throw }
            }
        }
        Invoke-ProbeMsi "$Name-remove" @('/x',$newId)
        Confirm-Result ((Vault-Hash $data) -eq $hash) 'A desinstalacao alterou o cofre.'
        $row.etapas.dados_apos_desinstalacao = $true

        $oldProperties = @($properties | Where-Object { $_ -ne 'DBRE_DESKTOP=1' })
        Invoke-ProbeMsi "$Name-previous" (@('/i',$old) + $oldProperties + 'ADDLOCAL=Main,DesktopShortcutFeature')
        Confirm-Result ((Test-Path -LiteralPath $oldExe) -and (Test-Product $oldId $admin)) 'Pacote anterior ausente no escopo.'
        Confirm-Result ((Boot-Disposable $oldExe $data) -eq $hash) 'O executavel anterior alterou a fixture.'
        Invoke-ProbeMsi "$Name-upgrade" (@('/i',$new) + $properties)
        Confirm-Result ((Test-Path -LiteralPath $newExe) -and (Test-Product $newId $admin) -and
            ($oldExe -eq $newExe -or -not (Test-Path -LiteralPath $oldExe)) -and
            -not (Test-Product $oldId $admin)) 'O upgrade deixou um arquivo ou registro anterior.'
        Confirm-Result ((Boot-Disposable $newExe $data) -eq $hash) 'O executavel atualizado alterou a fixture.'
        $row.etapas.atualizacao_sem_paralelo = $true
        if ($profiles -and $row.etapas.perfis_isolados) {
            try {
                Test-IsolationStage 'verify'
                Test-IsolationStage 'remove' @('DBRELabStandard')
                Test-IsolationStage 'after-remove'
                $row.etapas.perfis_preservados_no_upgrade = $true
            } catch {
                $row.etapas.perfis_preservados_no_upgrade = $false
                $row.erro_perfis = $_.Exception.Message
            }
        }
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
if ($Mode -eq 'Profile') {
    try {
        Invoke-Profile $Stage
    } catch {
        $_.Exception.Message | Set-Content -LiteralPath (Join-Path $results "$env:USERNAME-$Stage-error.txt") -Encoding UTF8
        exit 1
    }
    return
}
if ($Mode -eq 'UserPackage') {
    Invoke-UserPackage
    return
}
Confirm-Result ($env:USERNAME -eq 'WDAGUtilityAccount' -and (Test-Admin)) 'Contexto administrativo do Windows Sandbox indisponivel.'
'iniciei' | Set-Content -LiteralPath (Join-Path $results 'sandbox.txt') -Encoding ASCII
$profileCredentials = @{}
try {
    [void](New-Item -ItemType Directory -Path $msiLocal)
    foreach ($file in @('previous.msi','current.msi','licensed.msi')) {
        Copy-Item -LiteralPath (Join-Path $study $file) -Destination (Join-Path $msiLocal $file)
    }
    $users = Get-LocalGroup -SID 'S-1-5-32-545'
    foreach ($user in @('DBRELabStandard','DBRELabOther')) {
        $password = ConvertTo-SecureString ([guid]::NewGuid().ToString('N') + 'aB7!') -AsPlainText -Force
        $account = New-LocalUser -Name $user -Password $password
        if (-not (Get-LocalGroupMember -Group $users.Name | Where-Object SID -eq $account.SID)) {
            Add-LocalGroupMember -Group $users.Name -Member $account
        }
        $profileCredentials[$user] = [pscredential]::new(".\$user", $password)
    }
    Invoke-Scope 'machine'
    if (-not $IsolationOnly) {
        Start-LabUser 'DBRELabStandard' @('-Mode','User') 4800000
        Confirm-Result (Test-Path -LiteralPath (Join-Path $results 'user.json') -PathType Leaf) 'Resultado do escopo individual ausente.'
    }
    $machineEvidence = Get-Content -LiteralPath (Join-Path $results 'machine.json') -Raw | ConvertFrom-Json
    if ($machineEvidence.resultado -eq 'APROVADO' -and $machineEvidence.etapas.perfis_preservados_no_upgrade) {
        Test-IndividualProfiles
    }
} catch {
    $_.Exception.Message | Set-Content -LiteralPath (Join-Path $results 'sandbox-error.txt') -Encoding UTF8
} finally {
    'terminei' | Set-Content -LiteralPath (Join-Path $results 'sandbox.txt') -Encoding ASCII
}
