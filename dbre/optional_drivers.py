"""Optional Python drivers. Install only on the current user's device.

No pip imports in the GUI process, no arbitrary requirements, no sdist/build hooks,
no changes to the application's installed files or to the encrypted vault.
"""
from __future__ import annotations

from dataclasses import dataclass
from email.parser import BytesParser
from importlib import invalidate_caches, metadata, util, import_module
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
from urllib.parse import urlsplit, quote
import zipfile

from packaging.requirements import Requirement
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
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
    'mysql': Driver('PyMySQL', 'PyMySQL==1.2.4', 'pymysql', 'MySQL / MariaDB', 'MIT', 'https://github.com/PyMySQL/PyMySQL'),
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
MAX_DOWNLOAD = 1024**3
MAX_EXPANDED = 2 * MAX_DOWNLOAD
LEGAL_LIMIT = 24 * 1024**2
# SHA-256 published on python.org/downloads/release/python-31410/
WINDOWS_PYTHON = {
    'win-amd64': ('amd64', '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'),
    'win32': ('win32', '11a28e8c00a6d8f56b0a6164d52546133a9ed015a5b33e04536917e4fd6e306c'),
    'win-arm64': ('arm64', 'bbe116bb1248820359cbf25127ac5c7794ea161869d83686cfbc9a45203ff836'),
}
PIP_VERSION = '26.3'

class DriverSetupError(RuntimeError):
    """Only fixed, public messages may be raised by the manager."""

class MissingDriver(RuntimeError):
    def __init__(self, message, key=None):
        super().__init__(message)
        self.key = key

def driver_root():
    abi = re.sub(r'[^a-zA-Z0-9_.-]', '_', sysconfig.get_config_var('SOABI') or sys.implementation.cache_tag)
    return Path(user_data_dir(SERVICE, appauthor=False, roaming=False)) / 'drivers_python' / (sysconfig.get_platform() + '-' + abi)

def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else _legacy_digest(stream)

def _legacy_digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        h.update(chunk)
    return h.hexdigest()

def linked(path):
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()) or bool(getattr(path.lstat(), 'st_file_attributes', 0) & 0x400)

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

def _archive_items(z):
    entries = z.infolist()
    if len(entries) > 100000 or sum(x.file_size for x in entries) > MAX_EXPANDED:
        raise DriverSetupError('Pacote excede os limites de expansão.')
    seen = set()
    for item in entries:
        name = item.filename
        p = PurePosixPath(name)
        if (p.is_absolute() or not p.parts or '..' in p.parts or '\\' in name or ':' in name
                or stat.S_ISLNK(item.external_attr >> 16)
                or any(x.rstrip(' .') != x for x in p.parts)
                or p.as_posix().casefold() in seen):
            raise DriverSetupError('Caminho inseguro ou duplicado no pacote.')
        seen.add(p.as_posix().casefold())
    return entries

def _get(url, hosts):
    import requests
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.hostname not in hosts or parts.username or parts.password or parts.port not in (None, 443):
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
        data = response.json()
        return {x['filename']: x for x in data['urls'] if x.get('packagetype') == 'bdist_wheel' and not x.get('yanked')}
    finally:
        response.close()
        session.close()

def _download(url, destination, sha, hosts):
    if not re.fullmatch('[0-9a-f]{64}', sha):
        raise DriverSetupError('Fornecedor não publicou SHA-256 válido.')
    response, session = _get(url, hosts)
    try:
        size = 0
        with destination.open('xb') as stream:
            for block in response.iter_content(1024 * 1024):
                size += len(block)
                if size > MAX_DOWNLOAD:
                    raise DriverSetupError('Download excede o limite.')
                stream.write(block)
        if digest(destination) != sha:
            raise DriverSetupError('SHA-256 do arquivo oficial não confere.')
    finally:
        response.close()
        session.close()

def _environment():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('PIP_', 'PYTHON_'))}
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
                 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NETRC'):
        for key in tuple(env):
            if key.upper() == name:
                env.pop(key)
    env['PIP_CONFIG_FILE'] = os.devnull
    return env

def _run(command, cwd, timeout=900):
    # Sem shell, sem stdin, sem logs contendo URLs/segredos da máquina.
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    return subprocess.run([str(x) for x in command], cwd=str(cwd), env=_environment(),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, creationflags=flags, check=False)

def _pip_command(python, bootstrap=None):
    if bootstrap is None:
        return [str(python), '-B', '-I', '-m', 'pip']
    code = 'import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("pip",run_name="__main__")'
    return [str(python), '-B', '-I', '-c', code, str(bootstrap)]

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

def _extract(zpath, destination):
    with zipfile.ZipFile(zpath) as archive:
        _archive_items(archive)
        archive.extractall(destination)

def _get_helper(root):
    # Source installs can use their own verified interpreter. A Flet embedded
    # executable is NOT launched as if it were python.exe.
    candidates = [Path(sys.executable or '.'), Path(getattr(sys, '_base_executable', '') or '.')]
    candidates += [Path(sys.prefix) / 'python.exe', Path(sys.base_prefix) / 'python.exe']
    for exe in candidates:
        if _matches_python(exe, root):
            cmd = _pip_command(exe)
            if _run(cmd + ['--version'], root, timeout=30).returncode == 0:
                return cmd

    helper = root / 'installer-helper'
    if helper.exists():
        if linked(helper):
            raise DriverSetupError('Diretório do auxiliar redirecionado.')
        python = helper / 'python.exe'
        bootstrap = helper / 'pip-bootstrap'
        record = helper / 'integrity.json'
        if not record.is_file() or linked(record):
            raise DriverSetupError('Manifesto de integridade do auxiliar ausente.')
        actual = _inventory(helper)
        actual.pop('integrity.json', None)
        if json.loads(record.read_text(encoding='utf-8')) != actual:
            raise DriverSetupError('Integridade do auxiliar Python divergente.')
        if _matches_python(python, root) and bootstrap.is_dir() and not linked(bootstrap):
            return _pip_command(python, bootstrap)
        raise DriverSetupError('Auxiliar Python inválido; remova apenas a pasta installer-helper com o aplicativo fechado.')

    # Windows desktop: provision a private, matching CPython executable only
    # when the embedded engine exposes no executable Python. No system install.
    if os.name != 'nt' or sys.version_info[:2] != (3, 14) or sysconfig.get_config_var('Py_GIL_DISABLED'):
        raise DriverSetupError('Não há Python executável compatível com pip. Instale Python da mesma ABI; o auxiliar automático desta versão cobre Windows CPython 3.14.')
    target = WINDOWS_PYTHON.get(sysconfig.get_platform())
    if not target:
        raise DriverSetupError('Arquitetura do auxiliar Python não suportada.')
    suffix, sha = target
    with tempfile.TemporaryDirectory(prefix='.helper-', dir=root) as temp:
        tmp = Path(temp)
        archive = tmp / 'python.zip'
        _download('https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-' + suffix + '.zip',
                  archive, sha, {'www.python.org'})
        tree = tmp / 'helper'
        tree.mkdir()
        _extract(archive, tree)
        wheelname = 'pip-' + PIP_VERSION + '-py3-none-any.whl'
        info = _pypi_files('pip', PIP_VERSION).get(wheelname)
        if not info:
            raise DriverSetupError('Wheel oficial do pip não localizado.')
        wheel = tmp / wheelname
        _download(info['url'], wheel, info['digests']['sha256'], {'files.pythonhosted.org'})
        bootstrap = tree / 'pip-bootstrap'
        bootstrap.mkdir()
        _extract(wheel, bootstrap)
        if not _matches_python(tree / 'python.exe', root):
            raise DriverSetupError('ABI do auxiliar Python não confere.')
        cmd = _pip_command(tree / 'python.exe', bootstrap)
        if _run(cmd + ['--version'], root, timeout=30).returncode != 0:
            raise DriverSetupError('O auxiliar não conseguiu iniciar pip.')
        (tree / 'integrity.json').write_text(json.dumps(_inventory(tree), sort_keys=True), encoding='utf-8')
        tree.rename(helper)
    return _pip_command(helper / 'python.exe', helper / 'pip-bootstrap')

def _installed_versions():
    return {canonicalize_name(d.metadata['Name']): d.version for d in metadata.distributions() if d.metadata.get('Name')}

def _inventory(tree):
    result = {}
    for path in tree.rglob('*'):
        if linked(path):
            raise DriverSetupError('Componente local contém link não autorizado.')
        relative = path.relative_to(tree).as_posix()
        # The IBM client can generate this exact diagnostic log while running.
        # It is never imported or treated as an executable or configuration file.
        if path.is_file() and relative.casefold() != 'clidriver/db2/db2diag.log':
            result[relative] = digest(path)
    return result

def _check_user_context():
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise DriverSetupError('Execute o DBRE sem elevação para obter ou carregar drivers do perfil atual.')

@dataclass(frozen=True)
class Wheel:
    path: Path
    name: str
    version: str
    sha256: str
    license: str
    documents: tuple[tuple[str, str], ...]

@dataclass
class Prepared:
    key: str
    temp: Path
    wheels: tuple[Wheel, ...]
    constraints: dict[str, str]
    command: list[str]

def inspect_wheel(path):
    name, version, _, tags = parse_wheel_filename(path.name)
    if not set(sys_tags()).intersection(tags):
        raise DriverSetupError('Wheel incompatível com a ABI desta aplicação.')
    official = _pypi_files(name, version).get(path.name)
    actual = digest(path)
    if not official or official['digests']['sha256'] != actual:
        raise DriverSetupError('Wheel não corresponde ao arquivo oficial do PyPI.')
    with zipfile.ZipFile(path) as z:
        entries = _archive_items(z)
        infos = [x for x in entries if x.filename.endswith('.dist-info/METADATA')]
        if len(infos) != 1:
            raise DriverSetupError('METADATA inválido no wheel.')
        meta = BytesParser().parsebytes(z.read(infos[0]))
        if canonicalize_name(meta['Name']) != name or str(version) != meta['Version']:
            raise DriverSetupError('Identidade do wheel divergente.')
        for req in meta.get_all('Requires-Dist', []):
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
            if PurePosixPath(entry.filename).suffix.lower() == '.pdf':
                docs.append((entry.filename, 'Documento PDF original preservado no pacote; consulte o fornecedor antes de aceitar.'))
            else:
                docs.append((entry.filename, _read_text(z.read(entry))))
        license_text = meta.get('License-Expression') or meta.get('License') or '; '.join(x for x in meta.get_all('Classifier', []) if x.startswith('License ::')) or 'Ver avisos do fornecedor'
        if not docs and license_text:
            docs.append(('METADATA / licença declarada', license_text))
        if name in ('ibm-db', 'mssql-python-odbc') and not any('license' in n.lower() or 'licence' in n.lower() or 'la_' in n.lower() for n, _ in docs):
            raise DriverSetupError('Termos proprietários não localizados no wheel. Consulte o fornecedor.')
        return Wheel(path, name, str(version), actual, license_text.splitlines()[0][:180], tuple(docs))

class DriverManager:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else driver_root()
        self.lock = threading.RLock()
        self.active = set()
        self.handles = []
        self.pending = {}
        self._failed = set()
        self.activation_errors = {}

    def _root(self):
        _check_user_context()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if linked(self.root):
            raise DriverSetupError('Diretório de drivers redirecionado.')
        return self.root

    def _groups(self):
        if not self.root.is_dir():
            return []
        if linked(self.root):
            raise DriverSetupError('Diretório de drivers redirecionado.')
        groups = []
        for key in DRIVERS:
            folder = self.root / key
            if not folder.exists():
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
            for key, folder in groups:
                if key in self.active:
                    continue
                try:
                    self._activate_one(key, folder)
                    self.activation_errors.pop(key, None)
                except (OSError, ValueError, KeyError, TypeError, DriverSetupError):
                    self.activation_errors[key] = 'Integridade, ABI ou dependências do componente local precisam de revisão.'

    def _activate_one(self, key, folder):
        site = folder / 'site-packages'
        record = folder / 'manifest.json'
        legal = folder / 'legal'
        if not site.is_dir() or linked(site) or not record.is_file() or linked(record):
            raise DriverSetupError('Instalação de componente incompleta.')
        info = json.loads(record.read_text(encoding='utf-8'))
        if (info.get('key') != key or info.get('abi') != _python_signature()
                or _inventory(site) != info.get('files')
                or (legal.exists() and linked(legal))
                or _inventory(legal) != info.get('legal_files')):
            raise DriverSetupError('Integridade de componente local divergente.')
        versions = _installed_versions()
        for dist in metadata.distributions(path=[str(site)]):
            name = canonicalize_name(dist.metadata['Name'])
            if name in versions:
                raise DriverSetupError('Conflito de dependências entre o aplicativo e os drivers locais.')
        # No .pth execution, no replacement of already-imported core packages.
        # Prevent runtime-generated bytecode from invalidating the verified tree.
        sys.dont_write_bytecode = True
        if os.name == 'nt':
            cli = site / 'clidriver' / 'bin'
            if cli.is_dir() and not linked(cli):
                self.handles.append(os.add_dll_directory(str(cli)))
        sys.path.append(str(site))
        self.active.add(key)
        invalidate_caches()

    def status(self, key):
        try:
            self.activate()
            if key in self.activation_errors:
                return 'Diagnóstico necessário'
            try:
                metadata.version(Requirement(DRIVERS[key].requirement).name)
                spec = util.find_spec(DRIVERS[key].module)
            except (metadata.PackageNotFoundError, ImportError, ValueError):
                spec = None
            if key in self._failed:
                return 'Instalado; importação falhou'
            return 'Disponível' if spec else 'Não instalado'
        except Exception:
            return 'Diagnóstico necessário'

    def prepare(self, key):
        if key not in DRIVERS:
            raise DriverSetupError('Componente não autorizado.')
        with self.lock:
            root = self._root()
            self.activate()
            if self.status(key) == 'Disponível' or (root / key).exists():
                raise DriverSetupError('Componente já instalado; nenhuma versão será sobrescrita.')
            if key in self.pending:
                raise DriverSetupError('Já existe uma preparação deste componente.')
            tmp = Path(tempfile.mkdtemp(prefix='.download-', dir=root))
            try:
                lock = root / '.install-lock'
                # Serialize bootstrap creation between processes.
                try:
                    lock.mkdir()
                except FileExistsError:
                    raise DriverSetupError('Outro processo está preparando drivers.')
                try:
                    command = _get_helper(root)
                finally:
                    lock.rmdir()
                versions = _installed_versions()
                constraints = tmp / 'constraints.txt'
                constraints.write_text('\n'.join(k + '==' + v for k, v in sorted(versions.items())) + '\n', encoding='utf-8')
                downloads = tmp / 'wheels'
                downloads.mkdir()
                result = _run(command + ['--isolated', '--disable-pip-version-check', '--no-input', 'download',
                              '--no-cache-dir', '--progress-bar', 'off', '--index-url', 'https://pypi.org/simple',
                              '--only-binary=:all:', '--constraint', str(constraints), '--dest', str(downloads),
                              DRIVERS[key].requirement], tmp)
                if result.returncode:
                    raise DriverSetupError('Não foi possível resolver wheels oficiais compatíveis. Confira a rede, ABI e versões instaladas.')
                paths = sorted(downloads.iterdir())
                if not paths or any(p.suffix != '.whl' or not p.is_file() or linked(p) for p in paths):
                    raise DriverSetupError('O resolvedor retornou arquivos inesperados.')
                if sum(p.stat().st_size for p in paths) > MAX_DOWNLOAD:
                    raise DriverSetupError('Download excede o limite.')
                wheels = tuple(inspect_wheel(p) for p in paths)
                wanted = canonicalize_name(Requirement(DRIVERS[key].requirement).name)
                if wanted not in {w.name for w in wheels}:
                    raise DriverSetupError('Driver solicitado ausente no download.')
                for wheel in wheels:
                    if wheel.name in versions and versions[wheel.name] != wheel.version:
                        raise DriverSetupError('Uma dependência existente teria de ser substituída.')
                prepared = Prepared(key, tmp, tuple(w for w in wheels if w.name not in versions), versions, command)
                self.pending[key] = prepared
                return prepared
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise

    def cancel(self, prepared):
        with self.lock:
            if self.pending.get(prepared.key) is prepared:
                self.pending.pop(prepared.key)
                shutil.rmtree(prepared.temp, ignore_errors=True)

    def install(self, prepared, *, accepted=False):
        with self.lock:
            if self.pending.get(prepared.key) is not prepared or not accepted:
                raise DriverSetupError('Instalação não autorizada pelo usuário.')
            root = self._root()
            lock = root / '.install-lock'
            try:
                lock.mkdir()
            except FileExistsError:
                raise DriverSetupError('Outro processo está instalando drivers.')
            try:
                self.activate()
                if _installed_versions() != prepared.constraints:
                    raise DriverSetupError('Dependências mudaram; refaça a preparação.')
                if not prepared.wheels or (root / prepared.key).exists():
                    raise DriverSetupError('Componente já disponível ou instalado.')
                tree = prepared.temp / 'install'
                site = tree / 'site-packages'
                site.mkdir(parents=True)
                for wheel in prepared.wheels:
                    if digest(wheel.path) != wheel.sha256:
                        raise DriverSetupError('Wheel foi alterado após a revisão dos termos.')
                result = _run(prepared.command + ['--isolated', '--disable-pip-version-check', '--no-input',
                              'install', '--no-index', '--no-deps', '--no-cache-dir', '--no-compile',
                              '--only-binary=:all:', '--target', str(site)] + [str(w.path) for w in prepared.wheels], prepared.temp)
                if result.returncode:
                    raise DriverSetupError('pip não conseguiu instalar os wheels verificados.')
                versions = {canonicalize_name(d.metadata['Name']): d.version for d in metadata.distributions(path=[str(site)])}
                if versions != {w.name: w.version for w in prepared.wheels}:
                    raise DriverSetupError('Distribuições instaladas divergentes do download.')
                # Preserve original legal texts outside the installed modules, including
                # non-standard IBM notices that pip may not retain in dist-info.
                legal = tree / 'legal'
                for wheel in prepared.wheels:
                    with zipfile.ZipFile(wheel.path) as z:
                        for item in _archive_items(z):
                            if not item.is_dir() and legal_name(item.filename):
                                dest = legal / (wheel.name + '-' + wheel.version) / item.filename
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(z.read(item))
                (tree / 'manifest.json').write_text(json.dumps({
                    'key': prepared.key, 'abi': _python_signature(), 'files': _inventory(site),
                    'legal_files': _inventory(legal),
                    'wheels': [{'name': w.name, 'version': w.version, 'sha256': w.sha256, 'license': w.license}
                               for w in prepared.wheels], 'user_confirmed': True,
                }, ensure_ascii=False, indent=2), encoding='utf-8')
                tree.rename(root / prepared.key)
                self.activate()
                if prepared.key not in self.active:
                    raise DriverSetupError('Instalação armazenada, mas ativação não aprovada. Confira a integridade e a ABI.')
                try:
                    import_module(DRIVERS[prepared.key].module)
                except Exception as exc:
                    self._failed.add(prepared.key)
                    raise DriverSetupError('Arquivos instalados, mas o módulo não pôde ser carregado. Confira os clientes nativos; se houve carga parcial, reinicie antes de tentar novamente.') from exc
            finally:
                lock.rmdir()
                self.cancel(prepared)

    def require(self, module):
        key = BY_MODULE.get(module)
        try:
            self.activate()
            if key in self.activation_errors or key in self._failed:
                raise DriverSetupError('Componente precisa de diagnóstico antes de carregar.')
            return import_module(module)
        except (ImportError, OSError, DriverSetupError) as exc:
            if key:
                label = DRIVERS[key].name
                raise MissingDriver('Driver ' + label + ' indisponível. Abra Configurações > Drivers Python para instalar ou diagnosticar.', key) from exc
            raise

MANAGER = DriverManager()
