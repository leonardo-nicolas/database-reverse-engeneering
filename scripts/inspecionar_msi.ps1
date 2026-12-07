#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Path,
    [string]$Previous,
    [switch]$ExpectLicense
)
$ErrorActionPreference = 'Stop'
$installer = New-Object -ComObject WindowsInstaller.Installer

function Invoke-Installer($Object, [string]$Name, [string]$Access, [object[]]$Arguments) {
    $Object.GetType().InvokeMember($Name, $Access, $null, $Object, $Arguments)
}

function Get-MsiRows($Database, [string]$Sql, [string[]]$Columns) {
    $view = Invoke-Installer $Database 'OpenView' 'InvokeMethod' @($Sql)
    try {
        [void](Invoke-Installer $view 'Execute' 'InvokeMethod' @())
        while ($record = Invoke-Installer $view 'Fetch' 'InvokeMethod' @()) {
            $row = [ordered]@{}
            for ($index = 0; $index -lt $Columns.Count; $index++) {
                $row[$Columns[$index]] = Invoke-Installer $record 'StringData' 'GetProperty' @($index + 1)
            }
            [pscustomobject]$row
        }
    } finally {
        [void](Invoke-Installer $view 'Close' 'InvokeMethod' @())
    }
}

function Read-Msi([string]$InputPath) {
    $file = (Resolve-Path -LiteralPath $InputPath).ProviderPath
    Invoke-Installer $installer 'OpenDatabase' 'InvokeMethod' @($file, 0)
}

function Get-Properties($Database) {
    $properties = @{}
    foreach ($row in @(Get-MsiRows $Database 'SELECT `Property`, `Value` FROM `Property`' @('Name', 'Value'))) {
        $properties[$row.Name] = $row.Value
    }
    return $properties
}

function Get-MsiComponent($Database, [string]$Id) {
    Get-MsiRows $Database ('SELECT `ComponentId`, `Directory_`, `KeyPath` FROM `Component` WHERE `Component` = ''{0}''' -f $Id) @('Guid','Directory','Key')
}

function Get-RegistryKeyPath($Database, [string]$Id) {
    Get-MsiRows $Database ('SELECT `Root`, `Key`, `Name` FROM `Registry` WHERE `Registry` = ''{0}''' -f $Id) @('Root','Key','Name')
}

function Get-Launcher($Database) {
    Get-MsiRows $Database 'SELECT `Component_`, `FileName` FROM `File` WHERE `File` = ''MainExe''' @('Component', 'File')
}

$db = Read-Msi $Path
$properties = Get-Properties $db
$launcher = Get-Launcher $db
$cab = @(Get-MsiRows $db 'SELECT `Cabinet` FROM `Media`' @('Cabinet'))
$dialogs = @(Get-MsiRows $db 'SELECT `Dialog` FROM `Dialog`' @('Id'))
$shortcuts = @(Get-MsiRows $db 'SELECT `Shortcut`, `Target`, `Arguments` FROM `Shortcut`' @('Id','Target','Arguments'))
$sequence = @{}
foreach ($action in @(Get-MsiRows $db 'SELECT `Action`, `Sequence` FROM `InstallExecuteSequence`' @('Name','Number'))) {
    $sequence[$action.Name] = [int]$action.Number
}
if ($properties.Manufacturer -ne 'DBRE' -or ($launcher.File -split '\|')[-1] -ne 'database_reverse_engineering.exe') {
    throw 'O produto MSI ou seu executável principal não tem a identidade esperada.'
}
if (-not $cab -or @($cab | Where-Object Cabinet -NotLike '#*').Count) { throw 'CAB incorporado ausente.' }
if (($dialogs.Id -contains 'DBRELicenseDlg') -ne [bool]$ExpectLicense) { throw 'Variante de licença divergente.' }
foreach ($dialog in @('DBREProgressDlg','DBREExitDialog','DBRERemoveDlg','DBREReleaseNotesDlg')) {
    if ($dialogs.Id -cnotcontains $dialog) { throw "Diálogo obrigatório ausente: $dialog" }
}
$notes = @(Get-MsiRows $db 'SELECT `Type`, `Text` FROM `Control` WHERE `Dialog_` = ''DBREReleaseNotesDlg'' AND `Control` = ''NotesText''' @('Type','Text'))
if ($notes.Count -ne 1 -or $notes[0].Type -ne 'ScrollableText' -or -not $notes[0].Text.StartsWith('{\rtf1')) {
    throw 'As notas de versão precisam ser exibidas pelo próprio MSI.'
}
$expectedTarget = '[PAYLOAD]' + ($launcher.File -split '\|')[-1]
if (@($shortcuts | Where-Object Target -EQ $expectedTarget).Count -ne 4) { throw 'O destino dos atalhos diverge do arquivo principal.' }
if (@($shortcuts | Where-Object { $_.Target -eq '[System64Folder]msiexec.exe' -and $_.Arguments -eq '/x [ProductCode] /qf' }).Count -ne 2) {
    throw 'Os atalhos de desinstalação estão incompletos.'
}
if ($sequence.RemoveExistingProducts -le $sequence.InstallInitialize -or
        $sequence.RemoveExistingProducts -ge $sequence.InstallFiles) { throw 'Sequência de atualização inconsistente.' }

$stableComponents = @('StartMenuShortcut','DBREUninstallShortcut','DesktopShortcut','DBREReleaseNotesComponent')
$machineComponents = @('DBREMachineStartMenuShortcut','DBREMachineUninstallShortcut','DBREMachineDesktopShortcut')
$machineGuids = @($machineComponents | ForEach-Object { (Get-MsiComponent $db $_).Guid })
if ($machineGuids.Count -ne 3 -or @($machineGuids | Sort-Object -Unique).Count -ne 3 -or $machineGuids -contains $null) {
    throw 'Os componentes dos atalhos globais precisam de identidades distintas.'
}
$comparison = $null
if ($Previous) {
    $old = Read-Msi $Previous
    $oldProperties = Get-Properties $old
    $oldLauncher = Get-Launcher $old
    if ($oldProperties.UpgradeCode -ne $properties.UpgradeCode -or
            $oldProperties.ProductCode -eq $properties.ProductCode -or
            [version]$oldProperties.ProductVersion -ge [version]$properties.ProductVersion) {
        throw 'A nova família de pacote não está configurada como atualização maior da versão anterior.'
    }
    $oldExeComponent = Get-MsiComponent $old $oldLauncher.Component
    $newExeComponent = Get-MsiComponent $db $launcher.Component
    $samePath = (($oldLauncher.File -split '\|')[-1] -eq ($launcher.File -split '\|')[-1]) -and
        $oldExeComponent.Directory -eq $newExeComponent.Directory
    if ($samePath -and ($oldExeComponent.Guid -ne $newExeComponent.Guid -or $oldExeComponent.Key -ne $newExeComponent.Key)) {
        throw 'O executável no mesmo caminho perdeu a identidade estável de seu componente.'
    }
    if (-not $samePath -and $oldExeComponent.Guid -eq $newExeComponent.Guid) {
        throw 'O executável mudou de caminho e precisa de identidade de componente própria.'
    }
    foreach ($id in $stableComponents) {
        $after = Get-MsiComponent $db $id
        if (-not $after.Guid) { throw 'Componente esperado ausente.' }
        $before = Get-MsiRows $old ('SELECT `Directory_`, `KeyPath` FROM `Component` WHERE `ComponentId` = ''{0}''' -f $after.Guid) @('Directory','Key')
        if (-not $before -or $before.Directory -ne $after.Directory) {
            throw 'Um componente de atalho ou de notas perdeu sua identidade estável.'
        }
        if ($id -ne 'DBREReleaseNotesComponent') {
            $beforeKey = Get-RegistryKeyPath $old $before.Key
            $afterKey = Get-RegistryKeyPath $db $after.Key
            if ($beforeKey.Root -notin @('-1','1') -or $afterKey.Root -ne '1' -or
                    $beforeKey.Key -ne $afterKey.Key -or $beforeKey.Name -ne $afterKey.Name) {
                throw 'O caminho efetivo de um atalho individual mudou na atualização.'
            }
        }
    }
    $oldPayload = @{}
    $componentQuery = 'SELECT `Component`, `ComponentId`, `Directory_`, `KeyPath` FROM `Component`'
    foreach ($row in Get-MsiRows $old $componentQuery @('Id','Guid','Directory','Key')) {
        if ($row.Id -like 'C_*' -and $row.Id -ne $oldLauncher.Component) { $oldPayload[$row.Id] = $row }
    }
    $stablePayload = 0
    foreach ($row in Get-MsiRows $db $componentQuery @('Id','Guid','Directory','Key')) {
        if (-not $oldPayload.ContainsKey($row.Id) -or $row.Id -eq $launcher.Component) { continue }
        $before = $oldPayload[$row.Id]
        if ($row.Guid -ne $before.Guid -or $row.Directory -ne $before.Directory -or $row.Key -ne $before.Key) {
            throw 'Um arquivo com caminho estável perdeu a identidade do componente.'
        }
        $stablePayload++
    }
    $stableMachineShortcuts = 0
    foreach ($id in $machineComponents) {
        $after = Get-MsiComponent $db $id
        $before = Get-MsiComponent $old $id
        if ($before) {
            if ($before.Guid -ne $after.Guid -or $before.Directory -ne $after.Directory -or $before.Key -ne $after.Key) {
                throw 'Um atalho global com caminho estável perdeu a identidade do componente.'
            }
            $stableMachineShortcuts++
        } elseif (Get-MsiRows $old ('SELECT `Component` FROM `Component` WHERE `ComponentId` = ''{0}''' -f $after.Guid) @('Id')) {
            throw 'Um componente global com nova chave reutiliza uma identidade anterior.'
        }
    }
    $comparison = [ordered]@{
        versao_anterior = $oldProperties.ProductVersion
        upgrade_code_preservado = $true
        product_code_distinto = $true
        caminho_executavel_preservado = $samePath
        componente_executavel_distinto = $oldExeComponent.Guid -ne $newExeComponent.Guid
        componentes_estaveis = $stableComponents.Count
        componentes_payload_estaveis = $stablePayload
        componentes_atalhos_globais_preservados = $stableMachineShortcuts
        componentes_novos_atalhos_globais = $machineGuids.Count - $stableMachineShortcuts
    }
}
[ordered]@{
    produto = $properties.ProductName
    versao = $properties.ProductVersion
    executavel = ($launcher.File -split '\|')[-1]
    cab_incorporado = $true
    licenca = [bool]$ExpectLicense
    comparacao_instalador = $comparison
} | ConvertTo-Json -Depth 4
