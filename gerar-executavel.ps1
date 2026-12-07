[CmdletBinding()]
param([switch]$NoEmoji, [switch]$ReuseVenv, [string]$LogDirectory)

# Executar na raiz do projeto (a localização atual não importa).
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$legacy = $PSVersionTable.PSEdition -eq 'Desktop'
$windows = $legacy -or ($PSVersionTable.PSEdition -eq 'Core' -and $IsWindows)
$platform = if ($windows) { 'windows' } elseif ($IsLinux) { 'linux' } elseif ($IsMacOS) { 'macos' } else { 'unsupported' }
$stage = $null
$stageRoot = $null
$tempBase = $null
$outDir = $null
$exitCode = 1
$transcribing = $false
$logFile = $null
$oldOutputEncoding = $OutputEncoding
$oldConsoleEncoding = $null
$oldInputEncoding = $null
$oldCodePage = $null
$envNames = @('PYTHONUTF8','PYTHONIOENCODING','PYTHONUNBUFFERED','PYTHONHOME','PYTHONPATH','VIRTUAL_ENV','PATH','LC_ALL','LANG','PIP_NO_CACHE_DIR','UV_NO_CACHE','PYTHONDONTWRITEBYTECODE','PYTHONPYCACHEPREFIX','FLUTTER_SUPPRESS_ANALYTICS','DART_SUPPRESS_ANALYTICS')
$oldEnv = @{}
foreach ($name in $envNames) {
    $oldEnv[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

# Durante a transição, a opção mais recente tem precedência.
function Get-BuildOption([string]$Name) {
    $configured = [Environment]::GetEnvironmentVariable("DBRE_$Name", 'Process')
    if ($null -ne $configured) { return $configured }
    return [Environment]::GetEnvironmentVariable("SDRE_$Name", 'Process')
}
$emoji = -not $NoEmoji -and (Get-BuildOption NO_EMOJI) -ne '1' -and $env:TERM -ne 'dumb'
try { if ([Console]::IsOutputRedirected) { $emoji = $false } } catch { $emoji = $false }
function Write-Step([string]$Message, [string]$Symbol = '🔧') {
    if ($emoji) { Write-Host "$Symbol $Message" } else { Write-Host "[BUILD] $Message" }
}
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    # PS 5.1 transforma stderr nativo em ErrorRecord; não confundir warning com falha.
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host ([string]$_) }
    $nativeCode = $LASTEXITCODE
    if ($nativeCode -ne 0) {
        throw "Falha (exit $nativeCode) ao executar $Exe. Consulte a saída acima."
    }
}
function Set-UnixUtf8 {
    if (-not (Get-Command locale -CommandType Application -ErrorAction SilentlyContinue)) { return $false }
    $current = & locale charmap 2>$null
    if ($LASTEXITCODE -eq 0 -and "$current" -match '^UTF-?8$') { return $true }
    $available = @(& locale -a 2>$null)
    foreach ($candidate in @('C.UTF-8','C.utf8','en_US.UTF-8','en_US.utf8','pt_BR.UTF-8','UTF-8') + $available) {
        if ($candidate -notmatch 'utf-?8') { continue }
        $env:LC_ALL = $candidate
        $env:LANG = $candidate
        $map = & locale charmap 2>$null
        if ($LASTEXITCODE -eq 0 -and "$map" -match '^UTF-?8$') { return $true }
    }
    [Environment]::SetEnvironmentVariable('LC_ALL', $oldEnv['LC_ALL'], 'Process')
    [Environment]::SetEnvironmentVariable('LANG', $oldEnv['LANG'], 'Process')
    return $false
}

# O probe devolve o interpretador base, inclusive se o shell estiver com .venv ativo.
$probeCode = "import sys,struct; assert sys.implementation.name == 'cpython' and sys.version_info[:2] >= (3,14) and sys.version_info.releaselevel == 'final' and struct.calcsize('P') == 8; print(sys._base_executable)"
$baseProbe = "import sys,struct; assert sys.prefix == sys.base_prefix and sys.implementation.name == 'cpython' and sys.version_info[:2] >= (3,14) and sys.version_info.releaselevel == 'final' and struct.calcsize('P') == 8; print(sys.executable)"
function Find-BuildPython {
    $candidates = @()
    if ((Get-BuildOption PYTHON)) {
        $candidates += @{ exe = (Get-BuildOption PYTHON); args = @() }
    } else {
        if ($windows) {
            $candidates += @{ exe = 'py.exe'; args = @('-3.14') }
            $candidates += @{ exe = 'py.exe'; args = @('-3') }
        }
        foreach ($name in @('python3.14','python3','python')) {
            $candidates += @{ exe = $name; args = @() }
        }
    }
    foreach ($candidate in $candidates) {
        $command = Get-Command $candidate.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $command) { continue }
        $arguments = @($candidate.args) + @('-I','-X','utf8','-c',$probeCode)
        try {
            $result = @(& $command.Source @arguments 2>$null)
            if ($LASTEXITCODE -ne 0 -or $result.Count -ne 1) { continue }
            $base = ([string]$result[0]).Trim()
            if (-not (Test-Path -LiteralPath $base -PathType Leaf)) { continue }
            $verified = @(& $base -I -X utf8 -c $baseProbe 2>$null)
            if ($LASTEXITCODE -eq 0 -and $verified.Count -eq 1) { return ([string]$verified[0]).Trim() }
        } catch { continue }
    }
    throw 'CPython estável 3.14 ou superior, 64 bits, não encontrado. Instale em https://www.python.org/downloads/ ou defina DBRE_PYTHON com o caminho do interpretador base.'
}

# Testa o mesmo tipo de link (diretório) que os plugins Flutter usam, no volume do staging.
$symlinkProbe = @'
from pathlib import Path
import os, sys, tempfile
with tempfile.TemporaryDirectory(prefix='symlink-probe-', dir=sys.argv[1]) as tmp:
    root = Path(tmp)
    target = root / 'target'
    target.mkdir()
    (target / 'probe.txt').write_text('ok', encoding='utf-8')
    link = root / 'plugin-link'
    try:
        os.symlink(target, link, target_is_directory=True)
        if not link.is_symlink() or (link / 'probe.txt').read_text(encoding='utf-8') != 'ok':
            raise OSError('Link simbolico nao funcional')
        print('Symlink de diretorio: OK')
    except OSError as exc:
        print(f'Symlink de diretorio: FALHOU | winerror={getattr(exc, "winerror", None)} | errno={exc.errno} | {exc}', file=sys.stderr)
        raise SystemExit(1)
    finally:
        if link.is_symlink():
            if os.name == 'nt':
                link.rmdir()
            else:
                link.unlink()
'@

$verifyMac = @'
import plistlib, sys
from pathlib import Path
p = Path(sys.argv[1]) / 'Contents'
with (p / 'Info.plist').open('rb') as f:
    name = plistlib.load(f)['CFBundleExecutable']
exe = p / 'MacOS' / name
assert exe.is_file(), f'Executavel ausente: {exe}'
print(exe)
'@

try {
    # Mesmo padrão de platformdirs.user_config_dir(SERVICE, appauthor=False).
    $xdgConfig = ([string]$env:XDG_CONFIG_HOME).Trim()
    $dataBase = if ($windows) { [Environment]::GetFolderPath('LocalApplicationData') } elseif ($xdgConfig) { $xdgConfig } elseif ($platform -eq 'macos') { Join-Path $HOME 'Library/Application Support' } else { Join-Path $HOME '.config' }
    $logDir = if ($LogDirectory) { [IO.Path]::GetFullPath($LogDirectory) } else {
        Join-Path (Join-Path $dataBase 'AssistenteEngenhariaReversa') 'PosInstalacao'
    }
    [void](New-Item -ItemType Directory -Path $logDir -Force)
    $logFile = Join-Path $logDir ('build-' + $platform + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8) + '.log')
    Start-Transcript -LiteralPath $logFile -ErrorAction Stop | Out-Null
    $transcribing = $true
    Write-Host "Log: $logFile"
    if ($platform -eq 'unsupported') { throw 'Sistema operacional não suportado.' }
    if ($legacy -and $PSVersionTable.PSVersion -lt [version]'5.1') { throw 'Windows PowerShell 5.1 ou superior é obrigatório.' }
    $utf8 = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = $utf8
    if ($windows) {
        try {
            $oldCodePage = [Console]::OutputEncoding.CodePage
            $oldConsoleEncoding = [Console]::OutputEncoding
            $oldInputEncoding = [Console]::InputEncoding
            & chcp.com 65001 | Out-Null
            [Console]::OutputEncoding = $utf8
            [Console]::InputEncoding = $utf8
        } catch {
            $emoji = $false
        }
    } else {
        try {
            $oldConsoleEncoding = [Console]::OutputEncoding
            $oldInputEncoding = [Console]::InputEncoding
            [Console]::OutputEncoding = $utf8
            [Console]::InputEncoding = $utf8
        } catch { $emoji = $false }
        if (-not (Set-UnixUtf8)) { $emoji = $false; Write-Warning 'Locale UTF-8 não disponível; Python continua em UTF-8, mensagens próprias sem emojis.' }
    }
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUNBUFFERED = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PIP_NO_CACHE_DIR = '1'
    $env:UV_NO_CACHE = '1'
    $env:FLUTTER_SUPPRESS_ANALYTICS = 'true'
    $env:DART_SUPPRESS_ANALYTICS = 'true'
    Remove-Item Env:PYTHONPYCACHEPREFIX -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONHOME, Env:PYTHONPATH -ErrorAction SilentlyContinue
    $edition = if ($legacy) { 'Windows PowerShell legado' } else { 'PowerShell Core' }
    Write-Step "$edition $($PSVersionTable.PSVersion) | $platform | UTF-8" '🌐'
    foreach ($name in @('app.py','pyproject.toml','requirements.txt','dbre','assets','scripts/auditar_publicacao.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $name))) { throw "Arquivo/diretório obrigatório ausente: $name" }
    }
    $python = Find-BuildPython
    $archProbe = if ($windows) { 'import sysconfig; print(sysconfig.get_platform().lower())' } else { 'import platform; print(platform.machine().lower())' }
    $archOutput = & $python -I -c $archProbe
    if ($LASTEXITCODE -ne 0 -or -not $archOutput) { throw 'Não foi possível identificar a arquitetura do Python.' }
    $arch = ([string]$archOutput).Trim()
    if ($arch -in @('amd64','x86_64','x64','win-amd64')) { $arch = 'x64' } elseif ($arch -in @('aarch64','arm64','win-arm64')) { $arch = 'arm64' } else { throw "Arquitetura não suportada: $arch" }
    if ($windows -and $arch -ne 'x64') { throw 'O build Flet Windows requer Python x64; em Windows ARM use Python x64 sob emulação.' }
    Write-Step "Python base: $python ($arch)" '🐍'
    Invoke-Native $python @('-I','--version')
    if ($platform -eq 'macos') {
        if (-not (Get-Command xcodebuild -CommandType Application -ErrorAction SilentlyContinue)) { throw 'Instale o Xcode completo antes do build macOS.' }
        Invoke-Native 'xcodebuild' @('-version')
    }
    $tempBase = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).ProviderPath
    $stageRoot = Join-Path $tempBase ('dbre-build-' + [Guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $stageRoot)
    $stage = Join-Path $stageRoot 'app'
    [void](New-Item -ItemType Directory -Path $stage)
    $audit = Join-Path $root 'scripts/auditar_publicacao.py'
    Invoke-Native $python @('-I','-X','utf8',$audit,'--root',$root,'--prepare',$stage)

    if ($windows) {
        Write-Step 'Verificando suporte a links simbólicos de diretório no volume do build.' '🔎'
        try {
            Invoke-Native $python @('-I','-c',$symlinkProbe,$stage)
        } catch {
            Write-Warning 'O Flutter exige symlinks para os plugins. A .venv existente foi preservada.'
            Write-Host 'Abra as configurações do Windows com: Start-Process "ms-settings:developers"'
            Write-Host 'Ative o Modo de Desenvolvedor se permitido pela política da organização e execute o script novamente.'
            Write-Host 'Se já estiver ativo, verifique permissões, políticas e suporte do volume TEMP a links simbólicos.'
            throw 'Pré-requisito Windows não atendido: criação de symlink de diretório falhou. Consulte o erro nativo acima.'
        }
    }
    $venv = if ($ReuseVenv) { Join-Path $root '.venv' } else { Join-Path $stageRoot 'venv' }
    if (-not $ReuseVenv) {
        Invoke-Native $python @('-I','-m','venv',$venv)
    }
    $bin = Join-Path $venv $(if ($windows) { 'Scripts' } else { 'bin' })
    $venvPython = Join-Path $bin $(if ($windows) { 'python.exe' } else { 'python' })
    $flet = Join-Path $bin $(if ($windows) { 'flet.exe' } else { 'flet' })
    $env:VIRTUAL_ENV = $venv
    $env:PATH = $bin + [IO.Path]::PathSeparator + $env:PATH
    if (-not $ReuseVenv) {
        Write-Step 'Instalando dependências e Flet CLI no ambiente descartável.' '📦'
        Invoke-Native $venvPython @('-m','pip','install','--no-cache-dir','--upgrade','pip','setuptools','wheel')
        Invoke-Native $venvPython @('-m','pip','install','--no-cache-dir','-r',(Join-Path $root 'requirements.txt'),'flet[cli]>=1.0,<1.2')
    }
    if (-not (Test-Path -LiteralPath $flet -PathType Leaf)) { throw 'Flet CLI ausente no ambiente de build.' }
    Invoke-Native $venvPython @('-I','-c',$probeCode)
    Invoke-Native $venvPython @('-m','pip','check')
    Invoke-Native $venvPython @('-c',"import flet, sqlcipher3.dbapi2, keyring, cryptography, requests, packaging, xlsxwriter, odf; print('Imports do nucleo OK')")
    $targetDir = Join-Path (Join-Path $root 'dist') "$platform-$arch"
    [void](New-Item -ItemType Directory -Path $targetDir -Force)
    $outDir = Join-Path $targetDir ((Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
    $arguments = @('build',$platform,$stage,'--output',$outDir,'--artifact','database_reverse_engineering','--module-name','app.py','--no-compile-app','--no-compile-packages','--project','dbre','--bundle-id','org.dbre.assistant','--company','DBRE','--python-version','3.14','--include','pyproject.toml','--no-rich-output','--yes')
    if ($platform -eq 'macos') {
        $macArch = if ($arch -eq 'x64') { 'x86_64' } else { 'arm64' }
        $arguments += @('--arch',$macArch)
    }
    Write-Step "Build nativo Flet: $platform / $arch / runtime 3.14" '🚀'
    Push-Location -LiteralPath $stage
    try { Invoke-Native $flet $arguments } finally { Pop-Location }
    $artifact = if ($windows) { Join-Path $outDir 'database_reverse_engineering.exe' } elseif ($platform -eq 'macos') { Join-Path $outDir 'database_reverse_engineering.app' } else { Join-Path $outDir 'database_reverse_engineering' }
    if ($platform -eq 'macos') {
        if (-not (Test-Path -LiteralPath $artifact -PathType Container)) { throw "Bundle .app não encontrado: $artifact" }
        Invoke-Native $venvPython @('-I','-c',$verifyMac,$artifact)
    } else {
        if (-not (Test-Path -LiteralPath $artifact -PathType Leaf)) { throw "Executável não encontrado: $artifact" }
    }
    if ($windows) {
        Write-Step 'Habilitando e verificando caminhos longos no manifesto do executável.' '🔎'
        Invoke-Native $venvPython @('-B','-I','-X','utf8',(Join-Path $root 'scripts/enable_windows_long_paths.py'),$artifact)
    }
    if ($platform -eq 'linux') { Invoke-Native 'chmod' @('+x',$artifact); Invoke-Native 'test' @('-x',$artifact) }
    Invoke-Native $venvPython @('-I','-X','utf8',$audit,'--root',$outDir,'--mode','payload','--finalize-payload')
    Write-Step "Build concluído: $artifact" '✅'
    Write-Step "Artefato de homologacao (nao publicar sem nova auditoria de licencas): $outDir" '📁'
    $exitCode = 0
} catch {
    Write-Host "[ERRO] $($_.Exception.Message)" -ForegroundColor Red
    if ($outDir) { Write-Host "Saída possivelmente incompleta (não distribuir): $outDir" }
    Write-Host 'Consulte BUILD-README.md para requisitos da plataforma.'
} finally {
    if ($stageRoot -and (Test-Path -LiteralPath $stageRoot -PathType Container)) {
        $owned = Get-Item -LiteralPath $stageRoot -Force
        if ($owned.Parent.FullName -eq $tempBase -and $owned.Name -match '^dbre-build-[0-9a-f]{32}$' -and
                -not ($owned.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            try { Remove-Item -LiteralPath $owned.FullName -Recurse -Force -ErrorAction Stop }
            catch { Write-Warning 'O staging descartável ficou retido no diretório temporário.' }
        }
    }
    Write-Host "Código final do build: $exitCode"
    if ($logFile) { Write-Host "Log completo: $logFile" }
    if ($transcribing) { try { Stop-Transcript | Out-Null } catch { Write-Warning $_.Exception.Message } }
    if ((Get-BuildOption NO_PAUSE) -ne '1') {
        try {
            if (-not [Console]::IsInputRedirected) { [void](Read-Host 'Pressione Enter para fechar') }
        } catch { Write-Warning 'Terminal sem entrada interativa; pausa indisponível.' }
    }
    foreach ($name in $envNames) { [Environment]::SetEnvironmentVariable($name, $oldEnv[$name], 'Process') }
    if ($windows -and $oldCodePage) { try { & chcp.com $oldCodePage | Out-Null } catch {} }
    if ($oldConsoleEncoding) { try { [Console]::OutputEncoding = $oldConsoleEncoding } catch {} }
    if ($oldInputEncoding) { try { [Console]::InputEncoding = $oldInputEncoding } catch {} }
    $OutputEncoding = $oldOutputEncoding
}
exit $exitCode
