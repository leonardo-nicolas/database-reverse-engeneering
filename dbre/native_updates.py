"""Consulta e download explícitos de clientes nativos, sem acesso a bancos/cofre.

Pacotes ficam ao lado de config.db, em subdiretórios por plataforma/versão.
Nenhum instalador é executado, nem PATH ou biblioteca em uso são alterados.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import hashlib
import os
import platform
import re
import stat
import struct
import sysconfig
import tempfile
from urllib.parse import urljoin, urlsplit
import zipfile

from packaging.version import Version

from .app_info import app_version

ORACLE_HOME = 'https://www.oracle.com/database/technologies/instant-client/'
FIREBIRD_HOME = 'https://www.firebirdsql.org/en/downloads/'
FIREBIRD_API = 'https://api.github.com/repos/FirebirdSQL/firebird/releases?per_page=100'
ORACLE_PAGES = {
    ('Windows', 'x64'): 'winx64-64-downloads.html',
    ('Windows', 'x86'): 'microsoft-windows-32-downloads.html',
    ('Linux', 'x64'): 'linux-x86-64-downloads.html',
    ('Linux', 'x86'): 'linux-x86-32-downloads.html',
    ('Linux', 'arm64'): 'linux-arm-aarch64-downloads.html',
    ('Darwin', 'x64'): 'macos-intel-x86-downloads.html',
    ('Darwin', 'x86'): 'macos-intel-x86-downloads.html',
    ('Darwin', 'arm64'): 'macos-arm64-downloads.html',
}
MAX_PACKAGE = 1024 * 1024 * 1024
MAX_EXPANDED = 2 * MAX_PACKAGE
SHA = re.compile(r'^[a-fA-F0-9]{64}$')

@dataclass(frozen=True)
class Target:
    system: str
    arch: str
    bits: int

    @property
    def key(self):
        return f'{self.system.lower()}-{self.arch}-{self.bits}'

    @property
    def label(self):
        return f'{self.system} · {self.arch} · {self.bits} bits'


def current_target():
    bits = struct.calcsize('P') * 8
    system = platform.system()
    build = sysconfig.get_platform().lower()
    machine = platform.machine().lower()
    if system == 'Windows':
        arch = {'win32': 'x86', 'win-amd64': 'x64', 'win-arm64': 'arm64'}.get(build, 'unknown')
    else:
        # platform.machine identifica o processo em macOS sob Rosetta; em Linux
        # o tamanho do ponteiro distingue userspace x86 em kernel x86_64.
        if machine in ('x86_64', 'amd64', 'i386', 'i686', 'x86'):
            arch = 'x64' if bits == 64 else 'x86'
        elif machine in ('aarch64', 'arm64') and bits == 64:
            arch = 'arm64'
        else:
            arch = 'unknown'
    return Target(system, arch, bits)


def official_url(kind, target):
    if kind == 'firebird':
        return FIREBIRD_HOME
    return ORACLE_HOME + ORACLE_PAGES.get((target.system, target.arch), 'downloads.html')


@dataclass(frozen=True)
class Package:
    kind: str
    version: str
    name: str
    url: str
    sha256: str


def _allowed(url, hosts):
    p = urlsplit(url)
    return p.scheme == 'https' and p.hostname in hosts and not p.username and not p.password and p.port in (None, 443)


def _get(url, hosts, *, stream=False):
    import requests

    # Valida cada salto, nunca repassa credenciais aos fornecedores.
    for _ in range(6):
        if not _allowed(url, hosts):
            raise ValueError('Origem ou redirecionamento não autorizado.')
        with requests.Session() as session:
            session.trust_env = False  # não herda netrc, credenciais ou proxies do ambiente
            response = session.get(url, timeout=(8, 30), stream=stream, allow_redirects=False,
                                   headers={'User-Agent': 'DBRE/NativeClients'})
        if response.is_redirect:
            next_url = urljoin(url, response.headers['Location'])
            response.close()
            url = next_url
            continue
        try:
            response.raise_for_status()
        except Exception:
            response.close()
            raise
        return response
    raise ValueError('Excesso de redirecionamentos.')


def oracle_packages(html, target):
    from bs4 import BeautifulSoup

    if (target.system, target.arch) not in ORACLE_PAGES:
        return []
    packages = []
    for row in BeautifulSoup(html, 'html.parser').select('tr'):
        for link in row.find_all('a', href=True):
            if ' '.join(link.stripped_strings).casefold() not in ('basic package','basic package (zip)','basic package (dmg)'):
                continue
            url = urljoin(official_url('oracle', target), link['href'])
            if not _allowed(url, {'download.oracle.com'}):
                continue
            name = PurePosixPath(urlsplit(url).path).name
            match = re.fullmatch(r'instantclient-basic-[\w.\-]+?-(\d+(?:\.\d+){2,4})(?:dbru)?\.(?:zip|dmg)', name, re.I)
            digest = re.search(r'SHA\s*256\s*:?\s*([a-fA-F0-9]{64})', row.get_text(' ', strip=True), re.I)
            tokens = {('Windows','x64'):('windows.x64','nt.x64'), ('Windows','x86'):('basic-nt-', 'windows.x32', 'windows.x86'),
                      ('Linux','x64'):('linux.x64',), ('Linux','x86'):('basic-linux-',), ('Linux','arm64'):('linux.arm64','linux.aarch64'),
                      ('Darwin','x64'):('macos.x64','macosx.x64'), ('Darwin','x86'):('macos.x32','macosx.x86'), ('Darwin','arm64'):('macos.arm64','macosx.arm64')}[(target.system,target.arch)]
            if match and digest and any(token in name.lower() for token in tokens):
                packages.append(Package('oracle', match[1], name, url, digest[1].lower()))
    return sorted(set(packages), key=lambda p: Version(p.version), reverse=True)


def firebird_packages(releases, target):
    suffixes = {
        ('Windows', 'x64'): ('-windows-x64.zip', '-x64.zip'),
        ('Windows', 'x86'): ('-windows-x86.zip', '-win32.zip'),
        ('Linux', 'x64'): ('-linux-x64.tar.gz', '-amd64.tar.gz'),
        ('Linux', 'x86'): ('-linux-x86.tar.gz', '-i686.tar.gz'),
        ('Linux', 'arm64'): ('-linux-arm64.tar.gz',),
        ('Darwin', 'x64'): ('-macos-x64.pkg',),
        ('Darwin', 'arm64'): ('-macos-arm64.pkg',),
    }.get((target.system, target.arch), ())
    packages = []
    for release in releases:
        if release.get('draft') or release.get('prerelease'):
            continue
        for asset in release.get('assets', []):
            name = asset.get('name', '')
            if not re.fullmatch(r'Firebird-[\w.\-]+', name, re.I) or not name.lower().endswith(suffixes):
                continue
            match = re.match(r'Firebird-(\d+\.\d+\.\d+(?:\.\d+)?)-', name, re.I)
            url = asset.get('browser_download_url', '')
            digest = str(asset.get('digest') or '').removeprefix('sha256:')
            if match and SHA.fullmatch(digest) and _allowed(url, {'github.com'}) and urlsplit(url).path.startswith('/FirebirdSQL/firebird/releases/download/'):
                packages.append(Package('firebird', match[1], name, url, digest.lower()))
    return sorted(set(packages), key=lambda p: Version(p.version), reverse=True)


def available_packages(kind, target):
    if kind == 'oracle':
        if (target.system, target.arch) not in ORACLE_PAGES:
            return []
        with _get(official_url(kind, target), {'www.oracle.com', 'oracle.com'}) as response:
            return oracle_packages(response.text, target)
    if kind == 'firebird':
        with _get(FIREBIRD_API, {'api.github.com'}) as response:
            return firebird_packages(response.json(), target)
    raise ValueError('Componente desconhecido.')


def package_dir(root, target, package):
    if package.kind not in ('oracle', 'firebird') or not re.fullmatch(r'\d+(?:\.\d+){2,4}', package.version):
        raise ValueError('Identificador de pacote inválido.')
    return Path(root) / 'native_clients' / target.key / package.kind / package.version


def _library_name(kind):
    return 'oci.dll' if kind == 'oracle' else 'fbclient.dll'


@dataclass(frozen=True)
class ManagedClient:
    version: str
    path: str


class NativeLibraryError(ValueError):
    """Mensagens fixas para validação local e troca de cliente nativo."""


def managed_clients(root, target, kind):
    """Somente runtimes extraídos, presentes e da arquitetura correta."""
    base = Path(root) / 'native_clients' / target.key / kind
    if target.system != 'Windows' or not base.is_dir():
        return []
    found = set()
    for folder in base.iterdir():
        if not folder.is_dir() or not re.fullmatch(r'\d+(?:\.\d+){2,4}', folder.name):
            continue
        for dll in (folder / 'runtime').rglob(_library_name(kind)):
            if dll.is_file() and _pe_matches(dll, target):
                found.add(ManagedClient(folder.name, str(dll.parent if kind == 'oracle' else dll)))
    return sorted(found, key=lambda item: (Version(item.version), item.path), reverse=True)


def managed_paths(root, target, kind):
    return [item.path for item in managed_clients(root, target, kind)]


def client_path_key(value):
    return os.path.normcase(os.path.abspath(os.path.expanduser(os.path.expandvars(str(value))))) if value else ''


def validate_client_path(kind, value, target):
    """Não carrega DLL. Caminho vazio continua sendo busca padrão do driver.

    No Windows, valida PE da DLL principal; dependências e compatibilidade
    com o servidor são verificadas pelo próprio driver na conexão.
    """
    value = str(value or '').strip()
    if not value:
        return ''
    path = Path(os.path.expandvars(value)).expanduser()
    if kind == 'oracle':
        if path.is_file():
            if target.system == 'Windows' and path.name.casefold() != 'oci.dll':
                raise NativeLibraryError('Selecione o diretório do Oracle Instant Client ou o arquivo oci.dll.')
            path = path.parent
        if not path.is_dir():
            raise NativeLibraryError('Diretório do Oracle Instant Client não encontrado.')
        dll = path / 'oci.dll'
    elif kind == 'firebird':
        if not path.is_file():
            raise NativeLibraryError('Arquivo da biblioteca Firebird não encontrado.')
        dll = path
    else:
        raise ValueError('Componente desconhecido.')
    if target.system == 'Windows':
        if not dll.is_file():
            raise NativeLibraryError('oci.dll não encontrada no diretório informado.')
        try:
            matches = _pe_matches(dll, target)
        except ImportError:
            raise NativeLibraryError('Validação de arquitetura indisponível. Instale a dependência pefile.') from None
        if not matches:
            raise NativeLibraryError(f'Biblioteca inválida ou incompatível com o processo ({target.label}).')
    return str(path.resolve())


def managed_versions(root, target, kind):
    base = Path(root) / 'native_clients' / target.key / kind
    if not base.is_dir():
        return []
    return sorted([p.name for p in base.iterdir() if p.is_dir() and re.fullmatch(r'\d+(?:\.\d+){2,4}', p.name)
                   and any(f.is_file() for f in p.iterdir())], key=Version, reverse=True)


def external_versions(kind, paths, target):
    """Versão de arquivo PE, sem carregar DLL. Em outros SOs, não inventa versão."""
    if target.system != 'Windows':
        return []
    import pefile
    found = set()
    for path in paths:
        if not path:
            continue
        f = Path(path).expanduser()
        if kind == 'oracle':
            f = f / 'oci.dll'
        try:
            pe = pefile.PE(str(f), fast_load=True)
            try:
                expected = {'x86': 0x14c, 'x64': 0x8664, 'arm64': 0xaa64}.get(target.arch)
                if pe.FILE_HEADER.Machine != expected:
                    continue
                pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
                v = pe.VS_FIXEDFILEINFO[0]
                found.add(f'{v.FileVersionMS >> 16}.{v.FileVersionMS & 65535}.{v.FileVersionLS >> 16}.{v.FileVersionLS & 65535}')
            finally:
                pe.close()
        except (OSError, AttributeError, IndexError, pefile.PEFormatError):
            continue
    return sorted(found, key=Version, reverse=True)


def _pe_matches(dll, target):
    import pefile
    try:
        pe = pefile.PE(str(dll), fast_load=True)
        try:
            return (pe.FILE_HEADER.Machine == {'x86': 0x14c, 'x64': 0x8664, 'arm64': 0xaa64}.get(target.arch)
                    and bool(pe.FILE_HEADER.Characteristics & 0x2000))  # IMAGE_FILE_DLL
        finally:
            pe.close()
    except (OSError, pefile.PEFormatError):
        return False


def _extract_windows(archive, output, kind, target):
    output.mkdir()
    with zipfile.ZipFile(archive) as z:
        items = z.infolist()
        if sum(i.file_size for i in items) > MAX_EXPANDED:
            raise ValueError('Pacote descompactado excede o limite.')
        for info in items:
            path = PurePosixPath(info.filename)
            if (path.is_absolute() or '..' in path.parts or '\\' in info.filename or ':' in info.filename
                    or stat.S_ISLNK(info.external_attr >> 16)):
                raise ValueError('Caminho inseguro no pacote.')
        z.extractall(output)
    dlls = list(output.rglob(_library_name(kind)))
    if not dlls:
        raise ValueError('Biblioteca esperada ausente no pacote.')
    if not any(_pe_matches(dll, target) for dll in dlls):
        raise ValueError('Arquitetura da biblioteca incompatível.')


def download_package(root, target, package):
    if not SHA.fullmatch(package.sha256) or not re.fullmatch(r'[\w.\-]+', package.name) or package.name in ('.', '..'):
        raise ValueError('Pacote sem nome ou SHA-256 válido.')
    if PurePosixPath(urlsplit(package.url).path).name != package.name:
        raise ValueError('Nome divergente da URL oficial.')
    dest = package_dir(root, target, package)
    if dest.exists():
        raise FileExistsError('Versão já armazenada; nenhuma biblioteca será sobrescrita.')
    dest.parent.mkdir(parents=True, exist_ok=True)
    hosts = {'download.oracle.com'} if package.kind == 'oracle' else {'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}
    with tempfile.TemporaryDirectory(prefix='.download-', dir=dest.parent) as temp:
        staging = Path(temp) / 'package'
        staging.mkdir()
        archive = staging / package.name
        digest = hashlib.sha256()
        size = 0
        with _get(package.url, hosts, stream=True) as response, archive.open('wb') as out:
            for chunk in response.iter_content(1024 * 1024):
                size += len(chunk)
                if size > MAX_PACKAGE:
                    raise ValueError('Pacote excede o limite permitido.')
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != package.sha256.lower():
            raise ValueError('SHA-256 divergente; download descartado.')
        if target.system == 'Windows' and package.name.lower().endswith('.zip'):
            _extract_windows(archive, staging / 'runtime', package.kind, target)
        if dest.exists():
            raise FileExistsError('Versão já armazenada.')
        staging.rename(dest)
    return dest / package.name
