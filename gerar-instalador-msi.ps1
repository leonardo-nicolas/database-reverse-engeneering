#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$BuildDir,
    [string]$Version,
    [string]$LicenseFile,
    [string]$ReleaseNotesFile,
    [string]$LogDirectory,
    [switch]$ParaDistribuicao,
    [switch]$NoPause
)
$ErrorActionPreference = 'Stop'
$exitCode = 1
$transcriptStarted = $false
$logFile = $null
$pushed = $false
$utf8 = New-Object System.Text.UTF8Encoding($false)
$strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)
$ns = 'http://wixtoolset.org/schemas/v4/wxs'

function Get-StableHex([string]$Text) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($Text)))).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}
function Add-WixNode($Document, $Parent, [string]$Name, [hashtable]$Attributes) {
    $node = $Document.CreateElement($Name, $ns)
    foreach ($key in $Attributes.Keys) { $node.SetAttribute($key, [string]$Attributes[$key]) }
    [void]$Parent.AppendChild($node)
    return ,$node
}
function Read-InstallerText([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.Extension -ine '.txt') {
        throw 'Licença e notas devem ser arquivos TXT regulares, sem links.'
    }
    if ($item.Length -gt 1048576) { throw 'Arquivo TXT acima do limite de 1 MiB.' }
    $text = $strictUtf8.GetString([IO.File]::ReadAllBytes($item.FullName))
    if ($text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) { $text = $text.Substring(1) }
    if ([string]::IsNullOrWhiteSpace($text)) { throw 'Arquivo TXT vazio. Remova-o ou informe conteúdo válido.' }
    if ($text -match '[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]') { throw 'Arquivo TXT contém caracteres de controle inválidos.' }
    return $text
}
function ConvertTo-InstallerRtf([string]$Text) {
    $buffer = New-Object System.Text.StringBuilder
    [void]$buffer.Append('{\rtf1\ansi\ansicpg1252\uc1\deff0{\fonttbl{\f0\fnil Segoe UI;}}\f0\fs18 ')
    $normalized = $Text.Replace("`r`n", "`n").Replace("`r", "`n")
    foreach ($character in $normalized.ToCharArray()) {
        $number = [int]$character
        if ($number -eq 10) {
            [void]$buffer.Append('\par ')
        } elseif ($number -eq 9) {
            [void]$buffer.Append('\tab ')
        } elseif ($number -in @(92, 123, 125)) {
            [void]$buffer.Append('\').Append($character)
        } elseif ($number -ge 32 -and $number -le 126 -and $number -notin @(33, 36, 91, 93)) {
            [void]$buffer.Append($character)
        } else {
            if ($number -gt 32767) { $number -= 65536 }
            [void]$buffer.Append('\u').Append($number).Append('?')
        }
    }
    [void]$buffer.Append('}')
    return $buffer.ToString()
}
function Assert-X64([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $reader = New-Object System.IO.BinaryReader($stream)
    try {
        if ($stream.Length -lt 64 -or $reader.ReadUInt16() -ne 0x5A4D) { throw 'Arquivo não é PE válido.' }
        $stream.Position = 60
        $offset = $reader.ReadInt32()
        if ($offset -lt 64 -or $offset -gt ($stream.Length - 6)) { throw 'Cabeçalho PE inválido.' }
        $stream.Position = $offset
        if ($reader.ReadUInt32() -ne 0x4550 -or $reader.ReadUInt16() -ne 0x8664) { throw 'Build não é Windows x64 (AMD64).' }
    } finally {
        $reader.Dispose()
        $stream.Dispose()
    }
}
try {
    if ($env:OS -ne 'Windows_NT') { throw 'O MSI deve ser gerado no Windows.' }
    [Console]::OutputEncoding = $utf8
    [Console]::InputEncoding = $utf8
    $OutputEncoding = $utf8
    & chcp.com 65001 | Out-Null
    $logDir = if ($LogDirectory) { [IO.Path]::GetFullPath($LogDirectory) } else {
        Join-Path $env:LOCALAPPDATA 'AssistenteEngenhariaReversa\PosInstalacao'
    }
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $id = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
    $logFile = Join-Path $logDir "build-installer-msi-$id.log"
    Start-Transcript -LiteralPath $logFile | Out-Null
    $transcriptStarted = $true
    Write-Host "🌐 PowerShell $($PSVersionTable.PSEdition) $($PSVersionTable.PSVersion) | UTF-8"
    Write-Host "Log: $logFile"
    foreach ($parameterName in @('BuildDir', 'LicenseFile', 'ReleaseNotesFile')) {
        $parameterValue = Get-Variable -Name $parameterName -ValueOnly
        if ($parameterValue) {
            $resolvedPath = (Resolve-Path -LiteralPath $parameterValue -ErrorAction Stop).ProviderPath
            Set-Variable -Name $parameterName -Value $resolvedPath
        }
    }
    Push-Location -LiteralPath $PSScriptRoot
    $pushed = $true
    $projectRoot = $PSScriptRoot
    $candidateRoot = Get-Item -LiteralPath $PSScriptRoot
    while ($candidateRoot) {
        if (Test-Path -LiteralPath (Join-Path $candidateRoot.FullName 'pyproject.toml') -PathType Leaf) {
            $projectRoot = $candidateRoot.FullName
            break
        }
        $candidateRoot = $candidateRoot.Parent
    }
    if (-not $BuildDir) {
        $buildRoot = Join-Path $projectRoot 'dist\windows-x64'
        if (-not (Test-Path -LiteralPath $buildRoot -PathType Container)) { $buildRoot = $PSScriptRoot }
        if (Test-Path -LiteralPath $buildRoot -PathType Container) {
            Write-Host 'Builds encontrados (confira o log de sucesso antes de selecionar):'
            $buildCandidates = @(Get-ChildItem -LiteralPath $buildRoot -Directory | Where-Object {
                -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
                (Test-Path -LiteralPath (Join-Path $_.FullName 'database_reverse_engineering.exe') -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $_.FullName 'flutter_windows.dll') -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $_.FullName 'data') -PathType Container)
            } | Sort-Object Name -Descending | Select-Object -First 10)
            if ($buildCandidates.Count -eq 0) {
                Write-Host 'Nenhum build com a estrutura esperada encontrado.' -ForegroundColor Yellow
            } else {
                $buildCandidates | ForEach-Object { Write-Host $_.FullName }
            }
        }
        $BuildDir = (Read-Host 'Informe a pasta do build Windows x64 concluído').Trim().Trim('"')
    }
    if (-not $Version) {
        $toml = Join-Path $projectRoot 'pyproject.toml'
        $suggestion = ''
        if (Test-Path -LiteralPath $toml -PathType Leaf) {
            $text = [IO.File]::ReadAllText($toml)
            $project = [regex]::Match($text, '(?ms)^\[project\]\s*\r?\n(.*?)(?=^\[|\z)')
            $match = [regex]::Match($project.Groups[1].Value, '(?m)^\s*version\s*=\s*["'']([0-9]+\.[0-9]+\.[0-9]+)["'']')
            if ($match.Success) { $suggestion = $match.Groups[1].Value }
        }
        $Version = Read-Host "Versão MSI (major.minor.build) [$suggestion]"
        if (-not $Version) { $Version = $suggestion }
    }
    if ($Version -notmatch '^(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,4})$') { throw 'Versão MSI inválida. Informe três componentes numéricos, ex.: 1.2.0.' }
    $parts = $Version.Split('.')
    if ([int]$parts[0] -gt 255 -or [int]$parts[1] -gt 255 -or [int]$parts[2] -gt 65535) { throw 'Versão MSI fora do limite 255.255.65535.' }
    if ([version]$Version -lt [version]'1.3.0') { throw 'O perfil de drivers sob demanda exige versão MSI 1.3.0 ou superior; não reutilize o ProductCode anterior.' }
    if (-not $BuildDir) { throw 'Pasta de build não informada.' }
    $sourceItem = Get-Item -LiteralPath $BuildDir -Force
    if (-not $sourceItem.PSIsContainer -or ($sourceItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'A origem deve ser um diretório real, sem junction/symlink.' }
    $source = $sourceItem.FullName.TrimEnd('\')
    $expected = @('database_reverse_engineering.exe', 'flutter_windows.dll')
    foreach ($required in $expected) {
        $path = Join-Path $source $required
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Build incompleto: $required ausente." }
        Assert-X64 $path
    }
    $exeVersion = (Get-Item -LiteralPath (Join-Path $source $expected[0])).VersionInfo
    $payloadVersion = '{0}.{1}.{2}' -f $exeVersion.ProductMajorPart,$exeVersion.ProductMinorPart,$exeVersion.ProductBuildPart
    if ($payloadVersion -ne $Version) { throw "O executável declara $payloadVersion e o MSI foi solicitado para $Version." }
    if (-not (Test-Path -LiteralPath (Join-Path $source 'data') -PathType Container)) { throw 'Build incompleto: pasta data ausente.' }
    $python = Join-Path $projectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Prepare a .venv do projeto para executar a auditoria obrigatória do payload.'
    }
    $manifestCheck = Join-Path $projectRoot 'scripts\enable_windows_long_paths.py'
    & $python -B -I -X utf8 $manifestCheck (Join-Path $source $expected[0]) --check
    if ($LASTEXITCODE -ne 0) { throw 'O manifesto Windows do build não suporta caminhos longos. Gere um novo build.' }
    $audit = Join-Path $projectRoot 'scripts\auditar_publicacao.py'
    & $python -I -X utf8 $audit --root $source --mode payload
    if ($LASTEXITCODE -ne 0) { throw 'A auditoria do payload Flet bloqueou o MSI.' }
    Write-Warning 'MSI para homologacao. A exclusao dos drivers opcionais nao comprova as licencas do runtime, CRT, Flutter, SQLCipher, MPL e WiX. Nao publicar antes de nova auditoria.'
    $package = Join-Path $PSScriptRoot 'installer\Package.wxs'
    $ui = Join-Path $PSScriptRoot 'installer\ScopeUI.wxs'
    $localization = Join-Path $PSScriptRoot 'installer\ScopeFix.pt-BR.wxl'
    foreach ($path in @($package, $ui, $localization)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Fonte WiX ausente: $path" }
    }
    $command = Get-Command wix.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) {
        $compiler = $command.Source
    } else {
        $compiler = Join-Path $env:USERPROFILE '.dotnet\tools\wix.exe'
    }
    if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'WiX não encontrado. Instale: dotnet tool install --global wix --version 7.0.1' }
    $wixVersion = (& $compiler --version | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $wixVersion -notmatch '^7\.0\.1(?:\+|$)') { throw "WiX esperado: 7.0.1; encontrado: $wixVersion" }
    $extensions = (& $compiler extension list -g | Out-String)
    if ($LASTEXITCODE -ne 0 -or $extensions -notmatch '(?m)^WixToolset\.UI\.wixext\s+7\.0\.1\s*$') { throw 'Extensão ausente ou EULA não aceita. Confira wix extension list -g; instale WixToolset.UI.wixext/7.0.1 após aceitar os termos.' }
    if ($extensions -notmatch '(?m)^WixToolset\.Util\.wixext\s+7\.0\.1\s*$') {
        throw 'Extensão Util ausente. Execute: wix extension add -g WixToolset.Util.wixext/7.0.1'
    }
    $branding = Join-Path $PSScriptRoot 'installer-assets\branding'
    foreach ($name in @('app.ico', 'app-remove.ico', 'banner.bmp', 'banner-remove.bmp', 'dialog.bmp', 'dialog-remove.bmp')) {
        if (-not (Test-Path -LiteralPath (Join-Path $branding $name) -PathType Leaf)) { throw "Branding ausente: $name" }
    }
    Write-Host "🔧 WiX $wixVersion | UI e Util 7.0.1"
    Write-Host "📦 Origem: $source | versão: $Version"

    # Enumeração explícita sem seguir reparse points. Nunca colhe a raiz do código-fonte.
    $queue = New-Object 'System.Collections.Generic.Queue[System.IO.DirectoryInfo]'
    $queue.Enqueue($sourceItem)
    $files = New-Object 'System.Collections.Generic.List[System.IO.FileInfo]'
    while ($queue.Count -gt 0) {
        $folder = $queue.Dequeue()
        foreach ($entry in (Get-ChildItem -LiteralPath $folder.FullName -Force)) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'A origem contém symlink/junction. Não será seguida nem empacotada.' }
            if ($entry.Name -match '^(config\.db(?:[.\-].*)?|\.venv|\.git|native_clients|PosInstalacao|installer-output|\.env(?:\..*)?|known_hosts(?:\..*)?|id_rsa(?:\..*)?|id_ed25519(?:\..*)?)$' -or $entry.Extension -in @('.dbrebackup', '.sdrebackup', '.pfx', '.p12', '.ppk', '.key')) { throw 'A origem contém arquivo ou pasta potencialmente privada. Revise o build antes de distribuir.' }
            if ($entry.PSIsContainer) { $queue.Enqueue($entry) } else { $files.Add($entry) }
        }
    }
    if ($files.Count -lt 3) { throw 'Distribuição incompleta.' }
    $outDir = Join-Path (Join-Path $PSScriptRoot 'installer-output\msi') $id
    if ($outDir.StartsWith($source + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'A saída não pode ficar dentro da origem.' }
    $buildWork = Join-Path $logDir "insumos-msi-$id"
    if ($buildWork.StartsWith($source + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'O diretório de logs e insumos deve ficar fora da distribuição Flet.'
    }
    New-Item -ItemType Directory -Path $buildWork | Out-Null
    # Generate plain-text release notes and (only when present) a self-contained RTF license.
    # Do not harvest the entire assets folder; only explicitly selected text and public branding.
    $hasLicense = 0
    $licenseRtf = Join-Path $buildWork 'LICENSE.generated.rtf'
    if (-not $LicenseFile) {
        $candidate = Join-Path $PSScriptRoot 'installer-assets\license\LICENSE.txt'
        if (Test-Path -LiteralPath $candidate) { $LicenseFile = $candidate }
    }
    if ($LicenseFile) {
        & $python -I -X utf8 $audit --root $source --mode payload --extra-text $LicenseFile
        if ($LASTEXITCODE -ne 0) { throw 'A auditoria bloqueou o texto de licença ou o payload.' }
        $licenseText = Read-InstallerText $LicenseFile
        [IO.File]::WriteAllText($licenseRtf, (ConvertTo-InstallerRtf $licenseText), [Text.Encoding]::ASCII)
        $hasLicense = 1
        Write-Host '📄 Licença TXT incluída; a aceitação será solicitada antes da instalação.'
    } else {
        Write-Host '📄 Sem arquivo de licença: diálogo de licença não será compilado.'
    }
    if (-not $ReleaseNotesFile) {
        $candidate = Join-Path $PSScriptRoot 'installer-assets\release-notes\RELEASE-NOTES.txt'
        if (Test-Path -LiteralPath $candidate) { $ReleaseNotesFile = $candidate }
    }
    $notesFile = Join-Path $buildWork 'RELEASE-NOTES.txt'
    if ($ReleaseNotesFile) {
        & $python -I -X utf8 $audit --root $source --mode payload --extra-text $ReleaseNotesFile
        if ($LASTEXITCODE -ne 0) { throw 'A auditoria bloqueou as notas de versão ou o payload.' }
        $notes = Read-InstallerText $ReleaseNotesFile
    } else {
        $notes = @"
Assistente de Engenharia Reversa
Versão do pacote MSI: $Version

Notas do instalador - revisão 3.1
- Instalação individual ou global, com cofre independente por usuário.
- Identidade visual do aplicativo, confirmação de desinstalação e licença opcional.
- Abertura opcional do aplicativo e destas notas ao concluir.
- A desinstalação preserva a persistência pessoal e as credenciais.

Estas notas descrevem o instalador, não um changelog completo da aplicação Flet.
"@
    }
    # A BOM is intentional for compatibility with older Windows text editors.
    [IO.File]::WriteAllText($notesFile, $notes, (New-Object System.Text.UTF8Encoding($true)))
    $notesRtf = Join-Path $buildWork 'release-notes.rtf'
    [IO.File]::WriteAllText($notesRtf, (ConvertTo-InstallerRtf $notes), [Text.Encoding]::ASCII)
    foreach ($path in @($branding, $licenseRtf, $notesFile, $notesRtf)) {
        if ($path.Contains('$(') -or $path.Contains('!(')) { throw 'Caminho contém sintaxe reservada ao WiX.' }
    }
    # WXS gerado, com identidade estável por caminho relativo e arquivos individuais.
    $doc = New-Object System.Xml.XmlDocument
    $root = Add-WixNode $doc $doc 'Wix' @{}
    $fragment = Add-WixNode $doc $root 'Fragment' @{}
    $payload = Add-WixNode $doc $fragment 'DirectoryRef' @{Id='PAYLOAD'}
    $group = Add-WixNode $doc $fragment 'ComponentGroup' @{Id='PayloadFiles'}
    $dirs = @{}
    foreach ($file in ($files | Sort-Object FullName)) {
        $relative = $file.FullName.Substring($source.Length + 1)
        if ($relative.Contains('$(') -or $relative.Contains('!(') -or $file.FullName.Contains('$(') -or $file.FullName.Contains('!(')) { throw 'Caminho contém sintaxe reservada ao pré-processador WiX.' }
        $segments = $relative.Split('\')
        $parent = $payload
        $prefix = ''
        for ($i = 0; $i -lt $segments.Length - 1; $i++) {
            $prefix += '/' + $segments[$i]
            if (-not $dirs.ContainsKey($prefix)) {
                $dirId = 'D_' + (Get-StableHex $prefix.ToLowerInvariant()).Substring(0, 40)
                $dirs[$prefix] = Add-WixNode $doc $parent 'Directory' @{Id=$dirId; Name=$segments[$i]}
            }
            $parent = $dirs[$prefix]
        }
        $token = (Get-StableHex $relative.ToLowerInvariant()).Substring(0, 40)
        $componentId = 'C_' + $token
        $fileId = 'F_' + $token
        if ($relative -ieq 'database_reverse_engineering.exe') { $fileId = 'MainExe' }
        $component = Add-WixNode $doc $parent 'Component' @{Id=$componentId; Guid='*'}
        $attributes = @{Id=$fileId; Source=$file.FullName; Name=$file.Name; KeyPath='yes'}
        # Flutter reads these font assets privately. Do not register them with Windows.
        if ($file.Extension -in @('.otf', '.ttf', '.ttc')) { $attributes.DefaultLanguage = '0' }
        [void](Add-WixNode $doc $component 'File' $attributes)
        [void](Add-WixNode $doc $group 'ComponentRef' @{Id=$componentId})
    }
    $generated = Join-Path $buildWork 'Payload.generated.wxs'
    $writerSettings = New-Object System.Xml.XmlWriterSettings
    $writerSettings.Encoding = $utf8
    $writerSettings.Indent = $true
    $writer = [System.Xml.XmlWriter]::Create($generated, $writerSettings)
    try { $doc.Save($writer) } finally { $writer.Dispose() }
    # ProductCode estável por versão: não publicar builds diferentes com a mesma versão MSI.
    $productHex = Get-StableHex "759E383E-3588-47C2-B82C-0B03D9B27D43/$Version/x64"
    $productCode = ([Guid]::ParseExact($productHex.Substring(0, 32), 'N')).ToString('B')
    $artifactName = "database_reverse_engineering-$Version-win-x64.msi"
    $artifact = Join-Path $buildWork $artifactName
    Write-Host "🧩 Arquivos: $($files.Count) | ProductCode: $productCode"
    Write-Host '🚀 Gerando MSI nativo com CAB incorporado e validação WiX padrão.'
    $compilerLog = Join-Path $logDir "wix-compiler-$id.log"
    Write-Host "Log completo do compilador: $compilerLog"
    $compilerWriter = New-Object System.IO.StreamWriter($compilerLog, $false, $utf8)
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $compiler build -arch x64 -culture pt-BR -loc $localization -ext WixToolset.UI.wixext/7.0.1 -ext WixToolset.Util.wixext/7.0.1 -d "BrandingDir=$branding" -d "HasLicense=$hasLicense" -d "LicenseRtf=$licenseRtf" -d "NotesFile=$notesFile" -d "NotesRtf=$notesRtf" -d "ReleaseVersion=$Version" -d "ReleaseProductCode=$productCode" -out $artifact $package $ui $generated 2>&1 | ForEach-Object {
            $line = $_.ToString()
            $compilerWriter.WriteLine($line)
            $compilerWriter.Flush()
            Write-Host $line
        }
        $compilerExitCode = $LASTEXITCODE
    } finally {
        $compilerWriter.Dispose()
        $ErrorActionPreference = $oldPreference
    }
    if ($compilerExitCode -ne 0) { throw "WiX falhou (exit $compilerExitCode). Não distribua a saída." }
    if (-not (Test-Path -LiteralPath $artifact -PathType Leaf)) { throw 'O MSI esperado não foi encontrado.' }
    # O processo separado encerra a sessão COM do Windows Installer antes da promoção do arquivo.
    $powershell = Join-Path $PSHOME $(if ($PSVersionTable.PSEdition -eq 'Core') { 'pwsh.exe' } else { 'powershell.exe' })
    $inspectionArgs = @('-NoProfile', '-NonInteractive', '-File', (Join-Path $projectRoot 'scripts\inspecionar_msi.ps1'), '-Path', $artifact)
    if ($hasLicense) { $inspectionArgs += '-ExpectLicense' }
    & $powershell @inspectionArgs
    if ($LASTEXITCODE -ne 0) { throw 'As tabelas do MSI não passaram na inspeção.' }
    $tempBase = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).ProviderPath
    $cabAudit = Join-Path $tempBase ('dbre-msi-audit-' + [Guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $cabAudit)
    try {
        $iceLog = Join-Path $logDir "wix-ice-$id.log"
        New-Item -ItemType File -Path $iceLog | Out-Null
        & $compiler msi validate -intermediateFolder $cabAudit $artifact 2>&1 | ForEach-Object {
            $line = $_.ToString()
            Add-Content -LiteralPath $iceLog -Value $line -Encoding UTF8
            Write-Host $line
        }
        if ($LASTEXITCODE -ne 0) { throw 'A validação independente ICE rejeitou o pacote MSI.' }
        Write-Host 'Validação independente ICE concluída.'
        $extract = Join-Path $cabAudit 'arquivos'
        & $compiler msi decompile -x $extract -o (Join-Path $cabAudit 'instalador.wxs') $artifact
        if ($LASTEXITCODE -ne 0) { throw 'Falha ao inspecionar o CAB após o build.' }
        & $python -B -I -X utf8 (Join-Path $projectRoot 'scripts\auditar_cab_msi.py') $source $generated $extract $notesFile
        if ($LASTEXITCODE -ne 0) { throw 'O CAB não passou pela conferência pós-build.' }
    } finally {
        $owned = Get-Item -LiteralPath $cabAudit -Force
        if ($owned.Parent.FullName -eq $tempBase -and $owned.Name -match '^dbre-msi-audit-[0-9a-f]{32}$' -and
                -not ($owned.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Remove-Item -LiteralPath $owned.FullName -Recurse -Force
        }
    }
    $hash = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($ParaDistribuicao) {
        & $python -B -I -X utf8 (Join-Path $projectRoot 'scripts\auditar_redistribuicao.py') --version $Version $artifact
        if ($LASTEXITCODE -ne 0) { throw 'A barreira de redistribuição bloqueou o MSI.' }
    }
    $hash | Set-Content -LiteralPath "$artifact.sha256" -Encoding ASCII
    New-Item -ItemType Directory -Path $outDir | Out-Null
    $published = Join-Path $outDir $artifactName
    Move-Item -LiteralPath "$artifact.sha256" -Destination "$published.sha256"
    Move-Item -LiteralPath $artifact -Destination $published
    Write-Host "✅ MSI: $published"
    Write-Host "SHA-256: $hash"
    Write-Host 'Homologue ambos os escopos antes da distribuição.'
    $exitCode = 0
} catch {
    Write-Host "[ERRO] $($_.Exception.Message)" -ForegroundColor Red
} finally {
    if ($pushed) { Pop-Location }
    Write-Host "Código final: $exitCode"
    if ($logFile) { Write-Host "Log: $logFile" }
    if ($transcriptStarted) { Stop-Transcript | Out-Null }
    if (-not $NoPause) { [void](Read-Host 'Pressione Enter para fechar') }
}
exit $exitCode
