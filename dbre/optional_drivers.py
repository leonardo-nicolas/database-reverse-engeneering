"""Optional Python drivers. Install only on the current user's device.

No pip imports in the GUI process, no arbitrary requirements, no sdist/build hooks,
no changes to the application's installed files or to the encrypted vault.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from email.parser import BytesParser
from importlib import invalidate_caches, metadata, import_module
from importlib.machinery import PathFinder, all_suffixes
import hashlib
import errno
import csv
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
import unicodedata
from urllib.parse import urlsplit, quote
import zipfile

from packaging.requirements import Requirement
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version
from platformdirs import user_data_dir

from .app_info import SERVICE

@dataclass(frozen=True)
class Driver:
    name: str
    requirement: str
    module: str
    engines: str
    license: str
    vendor: str

DRIVERS = {
    'mssql': Driver('Microsoft SQL Server', 'mssql-python==1.19.0', 'mssql_python', 'SQL Server', 'MIT + termos Microsoft dos componentes nativos', 'https://github.com/microsoft/mssql-python'),
    'odbc': Driver('ODBC Python', 'pyodbc==5.5.0', 'pyodbc', 'SQL Server legado', 'MIT-0 + termos dos binários nativos', 'https://github.com/mkleehammer/pyodbc'),
    'mysql': Driver('PyMySQL', 'PyMySQL[rsa,ed25519]==1.2.4', 'pymysql', 'MySQL / MariaDB', 'MIT', 'https://github.com/PyMySQL/PyMySQL'),
    'postgres': Driver('Psycopg2', 'psycopg2-binary==2.9.13', 'psycopg2', 'PostgreSQL', 'LGPL com exceções; libpq e dependências nativas', 'https://www.psycopg.org/'),
    'fdb': Driver('FDB', 'fdb==2.0.4', 'fdb', 'Firebird 1–2.5', 'Licença permissiva própria', 'https://github.com/FirebirdSQL/fdb'),
    'firebird': Driver('Firebird Driver', 'firebird-driver==2.1.2', 'firebird.driver', 'Firebird 3+', 'MIT', 'https://github.com/FirebirdSQL/python3-driver'),
    'oracle': Driver('Oracle Python Driver', 'oracledb==3.4.2', 'oracledb', 'Oracle Thin / Thick', 'UPL-1.0 OR Apache-2.0', 'https://github.com/oracle/python-oracledb'),
    'db2': Driver('IBM Db2', 'ibm_db==3.4.0', 'ibm_db_dbi', 'Db2 LUW', 'Apache-2.0 + termos IBM CLI / GSKit', 'https://github.com/ibmdb/python-ibmdb'),
    'ssh': Driver('Paramiko', 'paramiko==4.0.0', 'paramiko', 'Túneis SSH', 'LGPL-2.1', 'https://www.paramiko.org/'),
    'proxy': Driver('PySocks', 'PySocks==1.7.1', 'socks', 'Proxy SOCKS / HTTP CONNECT', 'BSD', 'https://github.com/Anorov/PySocks'),
}
BY_MODULE = {v.module: k for k, v in DRIVERS.items()}
# O instalador oficial de ODBC é um pré-requisito do pyodbc; não é um wheel.
SYSTEM_CLIENTS = {
    'Microsoft ODBC 17/18': 'https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server',
    'Microsoft Visual C++ Runtime': 'https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist',
    'IBM CLI': 'https://www.ibm.com/docs/en/db2/12.1.x?topic=cli-deploying-database-applications',
    'Oracle Instant Client': 'https://www.oracle.com/database/technologies/instant-client/',
    'Firebird fbclient': 'https://www.firebirdsql.org/en/downloads/',
}
# Only these reviewed transitive distributions may be added to the runtime.
# Requirements already provided by the core must match the wheel metadata.
DEPENDENCY_VERSIONS = {
    'azure-core': '1.41.0',
    'azure-identity': '1.27.1',
    'bcrypt': '5.1.0',
    'firebird-base': '2.0.4',
    'invoke': '3.0.3',
    'msal': '1.39.0',
    'msal-extensions': '1.3.1',
    'mssql-python-odbc': '18.6.2.2',
    'mssql-python-rs': '0.5.0',
    'protobuf': '5.29.6',
    'pyjwt': '2.15.1',
    'pynacl': '1.6.2',
    'python-dateutil': '2.9.0.post0',
    'six': '1.17.0',
}
MAX_DOWNLOAD = 1024**3
MAX_EXPANDED = 2 * MAX_DOWNLOAD
LEGAL_LIMIT = 24 * 1024**2
MAX_METADATA = 4 * 1024**2
# SHA-256 published on python.org/downloads/release/python-31410/
WINDOWS_PYTHON = {
    'win-amd64': ('amd64', '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'),
    'win32': ('win32', '11a28e8c00a6d8f56b0a6164d52546133a9ed015a5b33e04536917e4fd6e306c'),
    'win-arm64': ('arm64', 'bbe116bb1248820359cbf25127ac5c7794ea161869d83686cfbc9a45203ff836'),
}
PIP_VERSION = '26.3'
PIP_SHA256 = 'f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13'
IBM_WINDOWS_WHEEL_SHA256 = '79c377a2d943f9ded2dcec5eece5a64a3c08a225a303819b051cf389046d42aa'
IBM_STARTUP_FILE = 'ibm_db_dll.pth'
WINDOWS_DEVICES = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])(?:\.|$)', re.I)

class DriverSetupError(RuntimeError):
    """Only fixed, public messages may be raised by the manager."""

class MissingDriver(RuntimeError):
    def __init__(self, message, key=None):
        super().__init__(message)
        self.key = key

def driver_root():
    abi = re.sub(r'[^a-zA-Z0-9_.-]', '_', sysconfig.get_config_var('SOABI') or sys.implementation.cache_tag)
    return Path(user_data_dir(SERVICE, appauthor=False, roaming=False)) / 'drivers_python' / (sysconfig.get_platform() + '-' + abi)

def filesystem_path(path):
    """Use extended absolute paths only for local filesystem operations.

    Keep ordinary paths for sys.path, wheel file URIs, ACL subprocesses,
    and module loading. Never shorten, normalize or rename wheel members.
    """
    path = Path(path)
    if os.name != 'nt':
        return path
    value = str(path)
    if value.startswith(('\\\\?\\', '\\\\.\\')):
        return path
    value = os.path.abspath(value)
    if value.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + value[2:])
    return Path('\\\\?\\' + value)


def operation_error(exc):
    """Expose useful diagnostics without paths, credentials or raw subprocess output."""
    if isinstance(exc, DriverSetupError):
        return str(exc)
    kind = type(exc).__name__
    if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,79}', kind):
        kind = 'Exception'
    detail = [kind]
    for name in ('errno', 'winerror'):
        value = getattr(exc, name, None)
        if isinstance(value, int):
            detail.append(f'{name}={value}')
    lengths = [len(value) for name in ('filename', 'filename2')
               if isinstance(value := getattr(exc, name, None), str)]
    if lengths:
        detail.append(f'comprimento do caminho={max(lengths)}')
    long_path = (getattr(exc, 'winerror', None) == 206
                 or getattr(exc, 'errno', None) == errno.ENAMETOOLONG)
    message = ('O Windows recusou um caminho longo.' if long_path
               else 'Não foi possível concluir a operação.')
    return message + ' Detalhes: ' + ', '.join(detail) + '.'


def digest(path):
    with filesystem_path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else _legacy_digest(stream)

def _legacy_digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        h.update(chunk)
    return h.hexdigest()

def linked(path):
    try:
        info = filesystem_path(path).lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def _fold(name):
    return unicodedata.normalize('NFKC', name).casefold()


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise DriverSetupError('Preparação cancelada.')

def legal_name(name):
    p = PurePosixPath(name.replace('\\', '/'))
    leaf = p.name.lower()
    if p.suffix.lower() in ('.py', '.pyc', '.pyd', '.dll', '.so', '.dylib', '.exe', '.zip', '.whl', '.png', '.ico'):
        return False
    return (any(word in leaf for word in ('license', 'licence', 'copying', 'copyright', 'notice', 'disclaimer', 'eula', 'redist', 'authors', 'license.terms'))
            or (any(x.lower() in ('license', 'licenses', 'licence', 'licences') for x in p.parts[:-1])
                and (p.suffix.lower() in ('', '.txt', '.md', '.html', '.htm', '.xml', '.rtf', '.pdf') or leaf.startswith(('li_', 'la_')))))

def _read_text(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', errors='replace')
    return data.decode('utf-8-sig', errors='replace')

def _archive_items(z, *, wheel=False, omit_ibm_startup=False):
    entries = z.infolist()
    if len(entries) > 100000 or sum(x.file_size for x in entries) > MAX_EXPANDED:
        raise DriverSetupError('Pacote excede os limites de expansão.')
    seen = {}
    for item in entries:
        name = item.orig_filename
        parts = name.removesuffix('/').split('/')
        mode = stat.S_IFMT(item.external_attr >> 16)
        if (name != item.filename or item.flag_bits & 1
                or mode not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                or (item.create_system == 0 and item.external_attr & 0x400)
                or any(not p or p in ('.', '..') or p.rstrip(' .') != p
                       or WINDOWS_DEVICES.match(p) or re.search(r'[<>:"\\|?*\x00-\x1f]', p)
                       for p in parts)):
            raise DriverSetupError('Caminho inseguro ou duplicado no pacote.')
        if wheel and not (omit_ibm_startup and name == IBM_STARTUP_FILE) and any(
                         p.casefold().endswith(('.pth', '._pth', '.pyc'))
                         or p.casefold() in ('__pycache__', 'sitecustomize.py', 'usercustomize.py')
                         for p in parts):
            raise DriverSetupError('Arquivo de inicialização automática não permitido no wheel.')
        for length in range(1, len(parts) + 1):
            spelling = '/'.join(parts[:length])
            key = _fold(spelling)
            leaf = length == len(parts)
            directory = item.is_dir() or not leaf
            previous = seen.get(key)
            if previous and (previous[:2] != (spelling, directory) or (leaf and previous[2])):
                raise DriverSetupError('Caminho inseguro ou duplicado no pacote.')
            seen[key] = (spelling, directory, leaf or bool(previous and previous[2]))
    return entries

def _get(url, hosts):
    import requests
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.hostname not in hosts or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)
            or parts.query or parts.fragment):
        raise DriverSetupError('Origem de pacote não autorizada.')
    # Não herda proxy, netrc ou credenciais da sessão de banco.
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(url, timeout=(12, 90), stream=True, allow_redirects=False)
        if response.status_code != 200:
            response.close()
            raise DriverSetupError('O fornecedor oficial não entregou o arquivo.')
        return response, session
    except Exception:
        session.close()
        raise

def _pypi_files(name, version):
    response, session = _get('https://pypi.org/pypi/' + quote(str(name), safe='') + '/' + quote(str(version), safe='') + '/json', {'pypi.org'})
    try:
        blob = bytearray()
        for block in response.iter_content(65536):
            blob.extend(block)
            if len(blob) > MAX_METADATA:
                raise DriverSetupError('Resposta do índice excede o limite.')
        data = json.loads(blob)
        return {x['filename']: x for x in data['urls'] if x.get('packagetype') == 'bdist_wheel' and not x.get('yanked')}
    finally:
        response.close()
        session.close()

def _download(url, destination, sha, hosts, *, cancel=None, limit=MAX_DOWNLOAD):
    if not re.fullmatch('[0-9a-f]{64}', sha):
        raise DriverSetupError('Fornecedor não publicou SHA-256 válido.')
    response, session = _get(url, hosts)
    try:
        size = 0
        with destination.open('xb') as stream:
            for block in response.iter_content(1024 * 1024):
                size += len(block)
                _cancelled(cancel)
                if size > limit:
                    raise DriverSetupError('Download excede o limite.')
                stream.write(block)
        if digest(destination) != sha:
            raise DriverSetupError('SHA-256 do arquivo oficial não confere.')
    finally:
        response.close()
        session.close()

def _environment():
    env = {}
    if os.name == 'nt':
        from ctypes import create_unicode_buffer, windll
        buffer = create_unicode_buffer(32768)
        if not windll.kernel32.GetWindowsDirectoryW(buffer, len(buffer)):
            raise DriverSetupError('Diretório do Windows indisponível para o auxiliar.')
        env['SystemRoot'] = buffer.value
        env['PATH'] = str(Path(buffer.value) / 'System32')
    else:
        env['PATH'] = '/usr/bin:/bin'
    env['PIP_CONFIG_FILE'] = os.devnull
    return env

def _run(command, cwd, timeout=900):
    # Sem shell, sem stdin, sem logs contendo URLs/segredos da máquina.
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    return subprocess.run([str(x) for x in command], cwd=str(cwd),
                          env={**_environment(), 'TMP': str(cwd), 'TEMP': str(cwd), 'TMPDIR': str(cwd)},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, creationflags=flags, check=False)

def _pip_command(python, bootstrap=None):
    if bootstrap is None:
        bootstrap = metadata.distribution('pip').locate_file('')
    code = 'import sys,runpy;sys.path.append(sys.argv.pop(1));runpy.run_module("pip",run_name="__main__")'
    return [str(python), '-B', '-I', '-S', '-c', code, str(bootstrap)]

def _python_signature():
    return [sys.version_info.major, sys.version_info.minor, sysconfig.get_platform(), sysconfig.get_config_var('Py_GIL_DISABLED') or 0, sys.implementation.name]

def _matches_python(exe, cwd):
    if not exe.is_file() or not re.fullmatch(r'python(?:w)?(?:[0-9.]*)?(?:\.exe)?', exe.name, re.I):
        return False
    probe = 'import json,sys,sysconfig;print(json.dumps([sys.version_info.major,sys.version_info.minor,sysconfig.get_platform(),sysconfig.get_config_var("Py_GIL_DISABLED") or 0,sys.implementation.name]))'
    try:
        result = _run([exe, '-I', '-c', probe], cwd, timeout=15)
        return result.returncode == 0 and json.loads(result.stdout) == _python_signature()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False

def _extract(zpath, destination, *, wheel=False):
    with zipfile.ZipFile(zpath) as archive:
        _archive_items(archive, wheel=wheel)
        archive.extractall(filesystem_path(destination))

def _get_helper(root, work):
    # Source installs can use their own verified interpreter. A Flet embedded
    # executable is NOT launched as if it were python.exe.
    candidates = [Path(sys.executable or '.'), Path(getattr(sys, '_base_executable', '') or '.')]
    candidates += [Path(sys.prefix) / 'python.exe', Path(sys.base_prefix) / 'python.exe']
    for exe in candidates:
        if _matches_python(exe, root):
            try:
                cmd = _pip_command(exe)
            except metadata.PackageNotFoundError:
                break
            if _run(cmd + ['--version'], root, timeout=30).returncode == 0:
                return cmd

    # Windows desktop: provision a private, matching CPython executable only
    # when the embedded engine exposes no executable Python. No system install.
    if os.name != 'nt' or sys.version_info[:2] != (3, 14) or sysconfig.get_config_var('Py_GIL_DISABLED'):
        raise DriverSetupError('Não há Python executável compatível com pip. Instale Python da mesma ABI; o auxiliar automático desta versão cobre Windows CPython 3.14.')
    target = WINDOWS_PYTHON.get(sysconfig.get_platform())
    if not target:
        raise DriverSetupError('Arquitetura do auxiliar Python não suportada.')
    suffix, sha = target
    cache = root / 'installer-helper'
    cache.mkdir(mode=0o700, exist_ok=True)
    if linked(cache):
        raise DriverSetupError('Diretório do auxiliar redirecionado.')
    archive_name = 'python-3.14.10-embed-' + suffix + '.zip'
    archive = cache / archive_name
    wheelname = 'pip-' + PIP_VERSION + '-py3-none-any.whl'
    wheel = cache / wheelname
    if not archive.is_file():
        _download('https://www.python.org/ftp/python/3.14.10/' + archive_name,
                  work / archive_name, sha, {'www.python.org'}, limit=32 * 1024**2)
        (work / archive_name).replace(archive)
    if not wheel.is_file():
        info = _pypi_files('pip', PIP_VERSION).get(wheelname)
        if not info or info['digests']['sha256'] != PIP_SHA256:
            raise DriverSetupError('Wheel oficial do pip não localizado.')
        _download(info['url'], work / wheelname, PIP_SHA256, {'files.pythonhosted.org'}, limit=16 * 1024**2)
        (work / wheelname).replace(wheel)
    for source, expected in ((archive, sha), (wheel, PIP_SHA256)):
        if linked(source) or source.stat().st_nlink != 1:
            raise DriverSetupError('Arquivo do auxiliar redirecionado.')
        local = work / source.name
        shutil.copyfile(source, local)
        if digest(local) != expected:
            raise DriverSetupError('Integridade do auxiliar divergente. Remova o cache installer-helper com o DBRE fechado.')
    tree = work / 'python-helper'
    tree.mkdir()
    _extract(work / archive_name, tree)
    bootstrap = work / 'pip-bootstrap'
    bootstrap.mkdir()
    _extract(work / wheelname, bootstrap, wheel=True)
    if not _matches_python(tree / 'python.exe', work):
        raise DriverSetupError('ABI do auxiliar Python não confere.')
    cmd = _pip_command(tree / 'python.exe', bootstrap)
    if _run(cmd + ['--version'], work, timeout=30).returncode != 0:
        raise DriverSetupError('O auxiliar não conseguiu iniciar pip.')
    return cmd

def _installed_versions():
    return {canonicalize_name(d.metadata['Name']): d.version for d in metadata.distributions() if d.metadata.get('Name')}

def _inventory(tree):
    tree = filesystem_path(tree)
    result = {}
    if not tree.exists():
        return result
    pending = [tree]
    while pending:
        for path in pending.pop().iterdir():
            if linked(path):
                raise DriverSetupError('Componente local contém link não autorizado.')
            if path.is_dir():
                pending.append(path)
                continue
            if not path.is_file() or path.stat().st_nlink != 1:
                raise DriverSetupError('Componente local contém arquivo não regular.')
            relative = path.relative_to(tree).as_posix()
            # Diagnostic data created by the IBM driver carries no executable content.
            if relative.casefold() != 'clidriver/db2/db2diag.log':
                result[relative] = digest(path)
    return result

def _check_user_context():
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise DriverSetupError('Execute o DBRE sem elevação para obter ou carregar drivers do perfil atual.')


@contextmanager
def _install_lock(root):
    path = root / '.install-lock-v2'
    if linked(path):
        raise DriverSetupError('Arquivo de trava redirecionado.')
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags, 0o600), 'r+b', buffering=0) as stream:
        info = os.fstat(stream.fileno())
        if linked(path) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not os.path.samestat(info, path.stat()):
            raise DriverSetupError('Arquivo de trava inválido.')
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise DriverSetupError('Outro processo está alterando os drivers. Tente novamente.') from exc
        # The kernel releases the lock when this handle closes, including on a crash.
        yield


def _assert_profile(root):
    for directory in (root, *root.parents):
        if linked(directory):
            raise DriverSetupError('Caminho do perfil redirecionado.')
    if os.name == 'nt':
        # Compare SIDs, independent of the Windows display language. Reject
        # access that can replace the directory, its contents or its ACL.
        windows = Path(_environment()['SystemRoot'])
        command = windows / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        script = """
        $ErrorActionPreference = 'Stop'
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $trusted = @($sid, 'S-1-5-18', 'S-1-5-32-544', 'S-1-3-4')
        foreach ($path in @('.', '..')) {
            $acl = Get-Acl -LiteralPath $path
            if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) { exit 1 }
            foreach ($entry in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
                if ($entry.AccessControlType -eq 'Allow' -and
                    ($entry.PropagationFlags -band 2) -eq 0 -and
                    ($entry.FileSystemRights -band 0xD0156) -ne 0 -and
                    $entry.IdentityReference.Value -notin $trusted) { exit 1 }
            }
        }
        exit 0
        """
        if _run([command, '-NoProfile', '-NonInteractive', '-Command', script], root, timeout=15).returncode:
            raise DriverSetupError('A ACL do perfil permite alterações por outra conta ou não pôde ser verificada.')
    else:
        for directory in (root, root.parent):
            info = directory.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise DriverSetupError('Diretório do perfil permite alterações por outra conta.')


def _top_names(site):
    names = set()
    suffixes = tuple(all_suffixes())
    for path in site.iterdir():
        name = path.name.partition('.')[0]
        if path.name.endswith(('.dist-info', '.data')) or not name.isidentifier():
            continue
        # pip can place command launchers in bin or Scripts when using --target.
        # Keep checking these directories if Python can load any of their contents.
        if path.name.casefold() in ('bin', 'scripts') and path.is_dir() and all(
            child.is_file() and not linked(child) and not child.name.casefold().endswith(suffixes)
            for child in path.iterdir()
        ):
            continue
        names.add(name)
    return names


def _assert_imports(site):
    paths = [p for p in sys.path if p != str(site)]
    for name in _top_names(site):
        if name in sys.stdlib_module_names or name in sys.modules or PathFinder.find_spec(name, paths):
            raise DriverSetupError('Um módulo do wheel colide com um módulo do núcleo ou outro driver.')


def _lease(root, key, *, exclusive=False):
    """Keep a handle open while a process can import files in this group."""
    path = root / ('.lease-' + key)
    if linked(path):
        raise DriverSetupError('Arquivo de trava redirecionado.')
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    stream = os.fdopen(os.open(path, flags, 0o600), 'r+b', buffering=0)
    try:
        info = os.fstat(stream.fileno())
        if linked(path) or info.st_nlink != 1 or not os.path.samestat(info, path.stat()):
            raise DriverSetupError('Arquivo de trava inválido.')
        if os.name == 'nt':
            import msvcrt
            slots = range(1) if exclusive else range(64)
            for slot in slots:
                stream.seek(slot)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 64 if exclusive else 1)
                    return stream
                except OSError:
                    continue
        else:
            import fcntl
            try:
                fcntl.flock(stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                return stream
            except BlockingIOError:
                pass
    except BaseException:
        stream.close()
        raise
    stream.close()
    return None


@dataclass(frozen=True)
class Wheel:
    path: Path
    name: str
    version: str
    sha256: str
    license: str
    documents: tuple[tuple[str, str | bytes], ...]
    requirements: tuple[str, ...] = ()
    site_files: frozenset[str] = frozenset()

@dataclass
class Prepared:
    key: str
    temp: Path
    wheels: tuple[Wheel, ...]
    constraints: dict[str, str]
    command: list[str] | None = None
    external: dict[str, str] = field(default_factory=dict)

def inspect_wheel(path, *, release=None):
    name, version, _, tags = parse_wheel_filename(path.name)
    if not set(sys_tags()).intersection(tags):
        raise DriverSetupError('Wheel incompatível com a ABI desta aplicação.')
    official = (release if release is not None else _pypi_files(name, version)).get(path.name)
    actual = digest(path)
    if not official or official['digests']['sha256'] != actual:
        raise DriverSetupError('Wheel não corresponde ao arquivo oficial do PyPI.')
    with zipfile.ZipFile(path) as z:
        entries = _archive_items(z, wheel=True, omit_ibm_startup=actual == IBM_WINDOWS_WHEEL_SHA256)
        infos = [x for x in entries if x.filename.endswith('.dist-info/METADATA')]
        if len(infos) != 1 or infos[0].file_size > MAX_METADATA:
            raise DriverSetupError('METADATA inválido no wheel.')
        meta = BytesParser().parsebytes(z.read(infos[0]))
        if canonicalize_name(meta.get('Name', '')) != name or version != Version(meta.get('Version', '0')):
            raise DriverSetupError('Identidade do wheel divergente.')
        requirements = tuple(meta.get_all('Requires-Dist', []))
        for req in requirements:
            if Requirement(req).url:
                raise DriverSetupError('Dependência por URL direta não autorizada.')
        docs = []
        size = 0
        for entry in entries:
            if entry.is_dir() or not legal_name(entry.filename):
                continue
            size += entry.file_size
            if size > LEGAL_LIMIT:
                raise DriverSetupError('Avisos legais excedem o limite de leitura.')
            docs.append((entry.filename, z.read(entry)))
        license_text = meta.get('License-Expression') or meta.get('License') or '; '.join(x for x in meta.get_all('Classifier', []) if x.startswith('License ::')) or 'Ver avisos do fornecedor'
        if not docs and license_text:
            docs.append(('METADATA / licença declarada', license_text))
        vendor_documents = {_fold(PurePosixPath(label).name) for label, _ in docs}
        if name == 'ibm-db' and not any(n.startswith(('odbc_li_', 'li_')) for n in vendor_documents):
            raise DriverSetupError('Termos do IBM CLI não localizados. Consulte o fornecedor.')
        if name == 'mssql-python-odbc' and 'microsoft_odbc_driver_for_sql_server_license.txt' not in vendor_documents:
            raise DriverSetupError('Termos do Microsoft ODBC não localizados. Consulte o fornecedor.')
        site_files = set()
        for entry in entries:
            if entry.is_dir():
                continue
            parts = PurePosixPath(entry.filename).parts
            if parts[0].endswith('.data'):
                if len(parts) < 3 or parts[1] not in ('purelib', 'platlib'):
                    raise DriverSetupError('Wheel tenta gravar fora do diretório de módulos.')
                parts = parts[2:]
            dest = _fold('/'.join(parts))
            if dest in site_files:
                raise DriverSetupError('Arquivos instalados com caminhos conflitantes.')
            site_files.add(dest)
        return Wheel(path, name, str(version), actual, license_text.splitlines()[0][:180], tuple(docs),
                     requirements, frozenset(site_files))


def _select_wheel(name, version, target, cancel, budget):
    release = _pypi_files(name, version)
    rank = {tag: i for i, tag in enumerate(sys_tags())}
    candidates = []
    for filename, info in release.items():
        try:
            wheel_name, wheel_version, _, tags = parse_wheel_filename(filename)
        except ValueError:
            continue
        if wheel_name == name and wheel_version == version and (supported := tags.intersection(rank)):
            candidates.append((min(rank[t] for t in supported), filename, info))
    if not candidates:
        raise DriverSetupError(f'Wheel oficial compatível indisponível para {name}.')
    _, filename, info = min(candidates)
    if PurePosixPath(urlsplit(info['url']).path).name != filename or not 0 < info['size'] <= budget:
        raise DriverSetupError('Nome ou tamanho do wheel incompatível com o índice.')
    path = target / filename
    _download(info['url'], path, info['digests']['sha256'], {'files.pythonhosted.org'},
              cancel=cancel, limit=info['size'])
    if path.stat().st_size != info['size']:
        raise DriverSetupError('Tamanho do wheel difere do índice.')
    return inspect_wheel(path, release=release)


def _omit_ibm_startup(site, wheels):
    if not any(w.sha256 == IBM_WINDOWS_WHEEL_SHA256 for w in wheels):
        return
    path = site / IBM_STARTUP_FILE
    if path.is_file():
        path.unlink()
    for record in site.glob('ibm_db-*.dist-info/RECORD'):
        with record.open(encoding='utf-8', newline='') as stream:
            rows = [row for row in csv.reader(stream) if row[0] != IBM_STARTUP_FILE]
        with record.open('w', encoding='utf-8', newline='') as stream:
            csv.writer(stream).writerows(rows)


def _resolve_wheels(requirement, target, installed, cancel):
    """Resolve from the reviewed catalogue against the whole active profile."""
    requested = [Requirement(requirement)]
    catalog = {canonicalize_name(Requirement(d.requirement).name): str(next(iter(Requirement(d.requirement).specifier)).version)
               for d in DRIVERS.values()}
    catalog.update(DEPENDENCY_VERSIONS)
    distributions = {canonicalize_name(d.metadata['Name']): d for d in metadata.distributions()
                     if d.metadata.get('Name')}
    chosen, external, visited, files = {}, {}, set(), set()
    budget = MAX_DOWNLOAD
    while requested:
        _cancelled(cancel)
        req = requested.pop(0)
        name = canonicalize_name(req.name)
        version = installed.get(name) or catalog.get(name)
        if req.url or not version or not req.specifier.contains(version):
            raise DriverSetupError(f'Dependência incompatível ou indisponível no catálogo aprovado: {name}.')
        if name in installed:
            external[name] = version
            requirements = distributions[name].requires or ()
        else:
            if name not in chosen:
                wheel = _select_wheel(name, Version(version), target, cancel, budget)
                if files & wheel.site_files:
                    raise DriverSetupError('Dois wheels tentam instalar o mesmo arquivo.')
                chosen[name] = wheel
                files.update(wheel.site_files)
                budget -= wheel.path.stat().st_size
            requirements = chosen[name].requirements
        for extra in {'', *req.extras}:
            if (name, extra) in visited:
                continue
            visited.add((name, extra))
            for declaration in requirements:
                dependency = Requirement(declaration)
                if dependency.url:
                    raise DriverSetupError('Dependência por URL direta não autorizada.')
                if not dependency.marker or dependency.marker.evaluate({'extra': extra}):
                    requested.append(dependency)
    return tuple(chosen.values()), external

class DriverManager:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else driver_root()
        self.lock = threading.RLock()
        self.active = set()
        self.handles = []
        self.leases = {}
        self.pending = {}
        self._failed = set()
        self.activation_errors = {}
        self.preparing = set()
        self._checked_root = False

    def _root(self):
        _check_user_context()
        if any(linked(p) for p in (self.root, *self.root.parents)):
            raise DriverSetupError('Caminho do perfil redirecionado.')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _assert_profile(self.root)
        self._checked_root = True
        return self.root

    def _groups(self):
        if not self.root.is_dir():
            return []
        if linked(self.root):
            raise DriverSetupError('Diretório de drivers redirecionado.')
        groups = []
        for key in DRIVERS:
            folder = self.root / key
            if not folder.exists() and not linked(folder):
                continue
            if not folder.is_dir() or linked(folder):
                raise DriverSetupError('Diretório de componente redirecionado.')
            groups.append((key, folder))
        return groups

    def activate(self):
        with self.lock:
            groups = self._groups()
            if groups:
                _check_user_context()
                if not self._checked_root:
                    _assert_profile(self.root)
                    self._checked_root = True
            remaining = {key: folder for key, folder in groups if key not in self.active}
            while remaining:
                previous = len(remaining)
                versions = _installed_versions()
                for key, folder in tuple(remaining.items()):
                    lease = None
                    try:
                        if (folder / 'disabled').is_file():
                            removal = _lease(self.root, key, exclusive=True)
                            if removal:
                                with removal:
                                    self._remove_tree(folder)
                            remaining.pop(key)
                            continue
                        info = self._manifest(key, folder)
                        if any(versions.get(name) != version for name, version in info['external'].items()):
                            continue
                        lease = _lease(self.root, key)
                        if lease is None or (folder / 'disabled').is_file():
                            raise DriverSetupError('Componente em manutenção em outro processo.')
                        self._activate_one(key, folder, info)
                        self.leases[key], lease = lease, None
                        self.activation_errors.pop(key, None)
                    except (OSError, ValueError, KeyError, TypeError, DriverSetupError):
                        self.activation_errors[key] = 'Integridade, ABI ou dependências do componente local precisam de revisão.'
                    finally:
                        if lease is not None:
                            lease.close()
                    remaining.pop(key)
                if len(remaining) == previous:
                    for key in remaining:
                        self.activation_errors[key] = 'Dependência do perfil ausente ou incompatível.'
                    break

    def _manifest(self, key, folder):
        record = folder / 'manifest.json'
        if (linked(record) or not record.is_file() or record.stat().st_nlink != 1
                or record.stat().st_size > LEGAL_LIMIT):
            raise DriverSetupError('Instalação de componente incompleta.')
        info = json.loads(record.read_text(encoding='utf-8'))
        if (info.get('format') != 2 or info.get('key') != key or info.get('abi') != _python_signature()
                or info.get('user_confirmed') is not True or not isinstance(info.get('external'), dict)):
            raise DriverSetupError('Manifesto de componente incompatível. Repare a instalação.')
        return info

    def _activate_one(self, key, folder, info):
        site, legal = folder / 'site-packages', folder / 'legal'
        if (linked(site) or not site.is_dir() or linked(legal)
                or _inventory(site) != info.get('files') or _inventory(legal) != info.get('legal_files')):
            raise DriverSetupError('Integridade de componente local divergente.')
        _assert_imports(site)
        actual = {canonicalize_name(d.metadata['Name']): d.version for d in metadata.distributions(path=[str(site)])}
        declared = {w['name']: w['version'] for w in info['wheels']}
        required = Requirement(DRIVERS[key].requirement)
        name = canonicalize_name(required.name)
        if actual != declared or name not in actual or not required.specifier.contains(actual[name]):
            raise DriverSetupError('Distribuições locais incompatíveis com o manifesto.')
        if actual.keys() & _installed_versions().keys():
            raise DriverSetupError('Conflito de distribuições entre o núcleo e os drivers locais.')
        # No .pth execution, no replacement of already-imported core packages.
        # Prevent runtime-generated bytecode from invalidating the verified tree.
        sys.dont_write_bytecode = True
        if os.name == 'nt' and key == 'db2':
            cli = site / 'clidriver' / 'bin'
            if cli.is_dir() and not linked(cli):
                self.handles.append(os.add_dll_directory(str(cli)))
        sys.path.append(str(site))
        self.active.add(key)
        invalidate_caches()

    def status(self, key, *, refresh=True):
        try:
            if refresh:
                self.activate()
            if (self.root / key / 'disabled').is_file():
                return 'Reinício pendente'
            if key in self.activation_errors:
                return 'Diagnóstico necessário'
            if key in self._failed:
                return 'Instalado; importação falhou'
            metadata.version(Requirement(DRIVERS[key].requirement).name)
            return 'Disponível'
        except metadata.PackageNotFoundError:
            return 'Não instalado'
        except Exception:
            return 'Diagnóstico necessário'

    def prepare(self, key, *, cancel=None):
        if key not in DRIVERS:
            raise DriverSetupError('Componente não autorizado.')
        with self.lock:
            root = self._root()
            self.activate()
            if self.status(key, refresh=False) == 'Disponível' or (root / key).exists():
                raise DriverSetupError('Componente já instalado; nenhuma versão será sobrescrita.')
            if key in self.pending or key in self.preparing:
                raise DriverSetupError('Já existe uma preparação deste componente.')
            tmp = Path(tempfile.mkdtemp(prefix='.download-', dir=root))
            versions = _installed_versions()
            self.preparing.add(key)
        try:
            wheels, external = _resolve_wheels(DRIVERS[key].requirement, tmp, versions, cancel)
            _cancelled(cancel)
            prepared = Prepared(key, tmp, wheels, versions, external=external)
            with self.lock:
                self.pending[key] = prepared
            return prepared
        except BaseException:
            shutil.rmtree(filesystem_path(tmp), ignore_errors=True)
            raise
        finally:
            with self.lock:
                self.preparing.discard(key)

    def cancel(self, prepared):
        with self.lock:
            if self.pending.get(prepared.key) is prepared:
                self.pending.pop(prepared.key)
                shutil.rmtree(filesystem_path(prepared.temp), ignore_errors=True)

    def _remove_tree(self, folder):
        # Rename first, so an interrupted purge cannot reappear as installed.
        if linked(folder) or folder.parent != self.root:
            raise DriverSetupError('Diretório do componente redirecionado.')
        work = Path(tempfile.mkdtemp(prefix='.removed-', dir=self.root))
        filesystem_path(folder).rename(filesystem_path(work / 'component'))
        shutil.rmtree(filesystem_path(work), ignore_errors=True)
        self.activation_errors.pop(folder.name, None)

    def remove(self, key):
        if key not in DRIVERS:
            raise DriverSetupError('Componente não autorizado.')
        with self.lock, _install_lock(self._root()):
            folders = dict(self._groups())
            folder = folders.get(key)
            if folder is None:
                raise DriverSetupError('O componente não foi instalado pelo DBRE.')
            supplied = {canonicalize_name(d.metadata['Name']) for d in
                        metadata.distributions(path=[str(folder / 'site-packages')]) if d.metadata.get('Name')}
            for other, other_folder in folders.items():
                if other == key:
                    continue
                info = self._manifest(other, other_folder)
                if supplied.intersection(info['external']):
                    raise DriverSetupError(f'Remova primeiro o componente que usa esta dependência: {DRIVERS[other].name}.')
            marker = folder / 'disabled'
            if linked(marker):
                raise DriverSetupError('Marcador de manutenção redirecionado.')
            if not marker.exists():
                marker.touch(exist_ok=False)
            if key not in self.active:
                lease = _lease(self.root, key, exclusive=True)
                if lease:
                    with lease:
                        self._remove_tree(folder)
                    return True
            return False

    def snapshot(self):
        try:
            self.activate()
        except (OSError, DriverSetupError):
            return {key: ('Diagnóstico necessário', '', False) for key in DRIVERS}
        versions = _installed_versions()
        return {key: (self.status(key, refresh=False),
                      versions.get(canonicalize_name(Requirement(driver.requirement).name), ''),
                      (self.root / key / 'manifest.json').is_file())
                for key, driver in DRIVERS.items()}

    def install(self, prepared, *, accepted=False):
        with self.lock:
            if self.pending.get(prepared.key) is not prepared or not accepted:
                raise DriverSetupError('Instalação não autorizada pelo usuário.')
            root = self._root()
            try:
                with _install_lock(root):
                    self._install(prepared, root)
            finally:
                self.cancel(prepared)

    def _install(self, prepared, root):
        self.activate()
        if _installed_versions() != prepared.constraints:
            raise DriverSetupError('Dependências mudaram; refaça a preparação.')
        if not prepared.wheels or (root / prepared.key).exists():
            raise DriverSetupError('Componente já disponível ou instalado.')
        tree = prepared.temp / 'install'
        site = tree / 'site-packages'
        site.mkdir(parents=True)
        command = prepared.command or _get_helper(root, prepared.temp)
        requirements = prepared.temp / 'approved.txt'
        for wheel in prepared.wheels:
            if linked(wheel.path) or wheel.path.stat().st_nlink != 1 or digest(wheel.path) != wheel.sha256:
                raise DriverSetupError('Wheel foi alterado após a revisão dos termos.')
        requirements.write_text('\n'.join(
            w.path.as_uri() + ' --hash=sha256:' + w.sha256 for w in prepared.wheels) + '\n', encoding='utf-8')
        result = _run(command + ['--isolated', '--disable-pip-version-check', '--no-input',
                      'install', '--no-index', '--no-deps', '--no-cache-dir', '--no-compile',
                      '--only-binary=:all:', '--require-hashes', '--target', str(site), '-r', str(requirements)],
                      prepared.temp)
        if result.returncode:
            raise DriverSetupError(f'pip não conseguiu instalar os wheels verificados (exit={result.returncode}).')
        _omit_ibm_startup(site, prepared.wheels)
        versions = {canonicalize_name(d.metadata['Name']): d.version for d in metadata.distributions(path=[str(site)])}
        if versions != {w.name: w.version for w in prepared.wheels}:
            raise DriverSetupError('Distribuições instaladas divergentes do download.')
        _assert_imports(site)
        legal = filesystem_path(tree / 'legal')
        for wheel in prepared.wheels:
            if digest(wheel.path) != wheel.sha256:
                raise DriverSetupError('Wheel não corresponde ao documento aprovado.')
            with zipfile.ZipFile(wheel.path) as z:
                for item in _archive_items(z, wheel=True, omit_ibm_startup=wheel.sha256 == IBM_WINDOWS_WHEEL_SHA256):
                    if not item.is_dir() and legal_name(item.filename):
                        dest = legal / (wheel.name + '-' + wheel.version) / item.filename
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(z.read(item))
        destination = root / prepared.key
        (tree / 'manifest.json').write_text(json.dumps({
            'format': 2, 'key': prepared.key, 'abi': _python_signature(), 'files': _inventory(site),
            'legal_files': _inventory(legal), 'external': prepared.external,
            'wheels': [{'name': w.name, 'version': w.version, 'sha256': w.sha256, 'license': w.license}
                       for w in prepared.wheels], 'user_confirmed': True,
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        filesystem_path(tree).rename(filesystem_path(destination))
        self.activate()
        if prepared.key not in self.active:
            raise DriverSetupError('Instalação armazenada, mas ativação não aprovada. Confira a integridade e a ABI.')
        try:
            import_module(DRIVERS[prepared.key].module)
        except Exception as exc:
            self._failed.add(prepared.key)
            raise DriverSetupError('Arquivos instalados, mas o módulo não carregou. Verifique os clientes nativos e reinicie se houve carga parcial.') from exc

    def require(self, module):
        key = BY_MODULE.get(module)
        try:
            self.activate()
            if key and (key in self.activation_errors or key in self._failed
                        or (self.root / key / 'disabled').is_file()):
                raise DriverSetupError('Componente precisa de diagnóstico antes de carregar.')
            return import_module(module)
        except (ImportError, OSError, DriverSetupError) as exc:
            if key:
                label = DRIVERS[key].name
                raise MissingDriver('Driver ' + label + ' indisponível. Abra Configurações > Drivers Python para instalar ou diagnosticar.', key) from exc
            raise

MANAGER = DriverManager()
