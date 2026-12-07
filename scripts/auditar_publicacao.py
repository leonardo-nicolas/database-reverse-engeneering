"""Auditoria local da árvore pública, do staging e do payload Flet."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import gzip
import hashlib
import json
import io
import ipaddress
from pathlib import Path, PurePosixPath
import plistlib
import re
import shutil
import stat
import subprocess
import tarfile
import tomllib
import zipfile

APP_FILES = frozenset({'app.py', 'pyproject.toml', 'requirements.txt'})
MODULES = frozenset(name + '.py' for name in (
    '__init__', 'app_info', 'backup_format', 'backup_ui', 'cancellation', 'catalogs',
    'connectors', 'credential_binding', 'discovery', 'errors', 'export_selection', 'exports',
    'model', 'native_updates', 'portable_backup', 'prompts', 'saved_connections',
    'self_contained', 'service', 'settings', 'sqlite_catalog', 'startup', 'tunnels',
    'optional_drivers', 'driver_ui', 'legal_info', 'help_ui',
))
ASSETS = frozenset({
    'database.ico', 'database.png', 'icon.png', 'icon.svg', 'icon_windows.ico',
    'AJUDA.md', 'SQLCipher-LICENSE.txt',
})
SQL = frozenset({
    'Firebird_2_0_Contagem_Exata.sql', 'Firebird_2_1_5_6_Contagem_Exata.sql',
    'Oracle_11g_23ai_Diagnostico_Catalogo_Schemas.sql',
})
REQUIRED = APP_FILES | {'assets/' + name for name in ASSETS}
GENERATED_LEGAL = frozenset({'assets/LEGAL-CATALOG.json', 'assets/PROJECT-LICENSE.txt'})
LOCAL_DIRS = frozenset({
    '.git', '.venv', 'venv', '.local', '.private', '.agents', '.codex', '.nox', '.tox',
    '.vscode', '.vs', '.idea', '__pycache__', '.pytest_cache', '.ruff_cache', '.mypy_cache',
    '.flet', 'build', 'dist', 'installer-output', 'exportacoes', 'evidencias', 'native_clients',
    'posinstalacao', 'drivers_python', '.ssh', '.aws', '.azure', '.kube',
})
PRIVATE_EXT = frozenset({
    '.db', '.sqlite', '.sqlite3', '.fdb', '.fbk', '.keycheck', '.env', '.pem', '.key', '.pub',
    '.ppk', '.pfx', '.p12', '.cer', '.crt', '.der', '.jks', '.keystore', '.kdbx',
    '.log', '.tmp', '.dbrebackup', '.sdrebackup',
})
TEXT_EXT = frozenset({
    '.py', '.txt', '.md', '.sql', '.json', '.jsonl', '.toml', '.yaml', '.yml', '.ini', '.cfg',
    '.ps1', '.sh', '.bat', '.wxs', '.wxl', '.wixproj', '.xml', '.svg', '.rtf', '.plist', '.iss',
    '.strings', '.stringsdict',
})
ZIP_EXT = frozenset({'.zip', '.whl', '.jar', '.xlsx', '.ods', '.docx'})
UNSUPPORTED = frozenset({'.rar', '.7z', '.cab', '.msi', '.wixpdb', '.dmg', '.pkg'})
MAX_TEXT = 24 * 1024**2
MAX_ARCHIVE = 384 * 1024**2
MAX_EXPANDED = 768 * 1024**2
MAX_ENTRIES = 16_000
MAX_DEPTH = 3

# São padrões de auditoria. Este módulo não integra o manifesto de runtime.
BRAND = re.compile(
    r'\bsd[\s_.-]*inform[áa]tica\b|\bsd[\s_.-]*(?:utility|super|importador|engenharia[\s_.-]*reversa)'
    r'|\bsdimplacatao\b|\bsdre(?:\b|(?=[_.-]|[A-Z]))', re.IGNORECASE
)
AMBIGUOUS_BRAND = re.compile(r'(?<![\w.-])SD(?![\w.-])', re.IGNORECASE)
SECRET = re.compile(
    r'-----BEGIN (?:[A-Z0-9 -]* (?:PRIVATE|PUBLIC) KEY|CERTIFICATE)-----'
    r'|(?<![\w-])(?:gh[pousr]_[A-Za-z0-9]{24,}|github_pat_[A-Za-z0-9_]{30,}'
    r'|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,})'
    r'|\b(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-\S+)\s+[A-Za-z0-9+/=]{24,}'
    r'|(?:https?|ftp|ssh|postgres(?:ql)?|mysql|mssql)://[^/\s@:]+:[^/\s@]+@'
    r'|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{12,}\b'
)
CONFIG_SECRET = re.compile(
    r'''(?im)(?:^|[,{])\s*["']?(?:password|passwd|pwd|passphrase|client[_-]secret|api[_-]key|'''
    r'''access[_-]token|refresh[_-]token|private[_-]key)["']?\s*[:=]\s*["']?'''
    r'''(?!null\b|none\b|false\b)[A-Za-z0-9+/_!@#%.-]{6,}(?=["'\s,}\]]|$)'''
)
CONFIG_EXT = frozenset({'.cfg', '.ini', '.json', '.jsonl', '.toml', '.yaml', '.yml'})
BACKUP_FIXTURES = (
    '-----BEGIN PUBLIC KEY-----', '-----BEGIN PRIVATE KEY-----',
    '-----BEGIN OPENSSH PRIVATE KEY-----', 'https://user:synthetic@private.invalid/data',
)
PERSONAL_PATH = re.compile(
    r'(?:[A-Z]:[\\/]+Users[\\/]+|/(?:home|Users)/)(?!Exemplo(?:[\\/]|$))[^\\/\s\x00]{2,}',
    re.IGNORECASE,
)
INTERNAL_HOST = re.compile(r'\b[\w-]+\.(?:corp|intranet|internal|lan|local)\b', re.IGNORECASE)
IP = re.compile(
    r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])'
    r'|(?<![\w:])(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f:]+(?![\w:])', re.IGNORECASE,
)
INTERNAL_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10', '169.254.0.0/16',
    'fc00::/7', 'fe80::/10',
))
VENDOR_CERTS = frozenset({'site-packages/certifi/cacert.pem', 'site-packages/certs/ibm_certs.pem'})
DATEUTIL_TZ = 'site-packages/dateutil/zoneinfo/dateutil-zoneinfo.tar.gz'
FLUTTER_NOTICES = 'data/flutter_assets/NOTICES.Z'
LEGACY_TERMS = frozenset({
    'sdrebackup', 'sdre_python', 'sdre_no_emoji', 'sdre_no_pause',
    'sdre_backup_testar_cofre_nativo', 'sd_engenharia_reversa.exe', 'sdre_$name',
})
LEGACY_FILES = frozenset({
    '.gitignore', 'pyproject.toml', 'dbre/backup_format.py', 'dbre/backup_format.pyc',
    'gerar-executavel.ps1', 'gerar-executavel.sh', 'gerar-instalador-msi.ps1',
    'tests/test_portable_backup.py', 'tests/test_identidade_dbre.py',
    'docs/COMPATIBILIDADE_LEGADA.md',
})


def runtime_path(name: str, *, compiled: bool = False) -> bool:
    if compiled and name.endswith('.pyc'):
        name = name[:-1]
    parts = name.split('/')
    return (name in REQUIRED or name in GENERATED_LEGAL or (len(parts) == 2 and (
        (parts[0] == 'dbre' and parts[1] in MODULES)
        or (parts[0] == 'sql' and parts[1] in SQL)
    )))


# Paths and distribution metadata, not textual mentions in help/licensing.
# Keep the core SQLCipher and sqlite runtime: those are NOT optional.
_OPTIONAL_DRIVER_PATH = re.compile(
    r'(?:^|/)(?:mssql[_-]python(?:[_-](?:odbc|rs))?|ibm[_-]db(?:[_-]dbi)?|'
    r'clidriver|pyodbc|pymysql|psycopg2(?:[_-]binary)?|fdb|firebird(?:[_-](?:base|driver))?|'
    r'oracledb|paramiko|pysocks|socks)(?:[./_-]|$)', re.I)
_OPTIONAL_DLL = re.compile(
    r'(?:^|/)(?:msodbcsql[^/]*|msodbcdiag[^/]*|mssql-auth|gsk[^/]*|db2cli[^/]*|'
    r'fbclient|oci)(?:\.dll|\.so(?:\.[0-9.]+)?|\.dylib)
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def archive_kind(name: str) -> str:
    lower = name.lower()
    if PurePosixPath(lower).suffix in ZIP_EXT:
        return 'zip'
    if lower.endswith(('.tar', '.tar.gz', '.tar.bz2', '.tar.xz', '.tgz')):
        return 'tar'
    return ''


def vendor_path(name: str) -> bool:
    parts = PurePosixPath(name.lower()).parts
    if 'flutter_assets' in parts:
        parts = parts[parts.index('flutter_assets') + 1:]
    return any(part in {'site-packages', 'dlls', 'lib', 'frameworks',
                        'python.framework', 'pythonhome', 'packages'} for part in parts)


def packaged_alias(root: Path, path: Path) -> bool:
    parts = path.relative_to(root).parts
    if not path.is_symlink():
        return False
    try:
        link = path.readlink()
        target = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    if link.is_absolute() or '..' in link.parts or not target.is_relative_to(root):
        return False
    if len(parts) >= 5 and parts[0].endswith('.app') and parts[1:3] == ('Contents', 'Frameworks'):
        framework = root.joinpath(*parts[:4])
        if not framework.name.endswith('.framework') or not target.is_relative_to(framework / 'Versions'):
            return False
        relative = parts[4:]
        if relative == ('Versions', 'Current'):
            return len(link.parts) == 1 and target.parent == framework / 'Versions' and target.is_dir()
        names = {'Resources', 'Headers', 'Modules', 'Libraries', 'Frameworks', framework.stem}
        return (len(relative) == 1 and relative[0] in names and len(link.parts) == 3
                and link.parts[0] == 'Versions' and link.name == relative[0])
    return (parts[0] == 'lib' and len(parts) == 2 and len(link.parts) == 1
            and re.fullmatch(r'lib[^/]+\.so(?:\.\d+)*', path.name) is not None
            and target.name.startswith(path.name.split('.so')[0] + '.so.')
            and target.parent == path.parent and target.is_file())


def private_path(name: str) -> bool:
    parts = PurePosixPath(name.casefold()).parts
    leaf = parts[-1]
    return (bool(LOCAL_DIRS.intersection(parts)) or leaf.startswith(('.env.', 'config.db', 'known_hosts', 'id_rsa', 'id_ed25519'))
            or leaf in {'.envrc', '.netrc', '_netrc', '.pgpass'}
            or PurePosixPath(leaf).suffix in PRIVATE_EXT)


def review_name(name: str) -> str:
    return '<nome ocultado>' if (SECRET.search(name) or CONFIG_SECRET.search(name) or PERSONAL_PATH.search(name)) else name


@dataclass(frozen=True)
class Finding:
    severity: str
    category: str
    name: str
    location: int | None = None


class Audit:
    def __init__(self):
        self.findings: list[Finding] = []
        self.files = 0
        self.archives = 0
        self.application = False
        self.archive_bytes = 0
        self.archive_entries = 0

    def issue(self, category, name, location=None, severity='ERRO'):
        self.findings.append(Finding(severity, category, review_name(name), location))

    def content(self, name: str, data: bytes, *, binary=False) -> None:
        clean_name = name.split('!')[-1].removeprefix('app/')
        if clean_name == 'scripts/auditar_publicacao.py':
            return
        config = PurePosixPath(clean_name).suffix.lower() in CONFIG_EXT
        if binary:
            # Bytecode e metadados textuais de imagens e executáveis próprios.
            views = [data.decode('utf-8', errors='ignore')]
            views.extend(data[offset:].decode('utf-16-le', errors='ignore') for offset in (0, 1)
                         if b'\0' in data)
        else:
            try:
                views = [data.decode('utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig')]
            except UnicodeError:
                self.issue('codificacao_nao_inspecionada', name)
                return
        for view in views:
            for line_no, line in enumerate(view.splitlines(), start=1):
                location = None if binary else line_no
                line = line.replace('ft.Icons.LAN', '').replace('threading.local', '')
                if clean_name in LEGACY_FILES:
                    for term in LEGACY_TERMS:
                        line = re.sub(re.escape(term), '', line, flags=re.IGNORECASE)
                if clean_name == 'tests/test_portable_backup.py':
                    for term in BACKUP_FIXTURES:
                        line = line.replace(term, '')
                if SECRET.search(line) or (config and CONFIG_SECRET.search(line)):
                    self.issue('credencial_ou_material_de_autenticacao', name, location)
                if BRAND.search(line):
                    self.issue('identidade_legada', name, location)
                elif (not binary and AMBIGUOUS_BRAND.search(line)
                      and not (clean_name == 'dbre/catalogs.py' and 'JOIN sys.schemas sd ON sd.schema_id' in line)):
                    self.issue('sigla_ambigua', name, location, 'ALERTA')
                if PERSONAL_PATH.search(line) or INTERNAL_HOST.search(line):
                    self.issue('caminho_pessoal_ou_host_interno', name, location)
                for match in IP.finditer(line):
                    try:
                        address = ipaddress.ip_address(match.group())
                    except ValueError:
                        continue
                    if any(address in net for net in INTERNAL_NETWORKS):
                        self.issue('rede_privada', name, location)
                        break

    def archive(self, name, file, kind, *, payload: bool, vendor: bool, depth: int = 0):
        if depth >= MAX_DEPTH:
            self.issue('arquivo_compactado_profundidade', name)
            return
        self.archives += 1
        try:
            if kind == 'zip':
                with zipfile.ZipFile(file) as container:
                    self.members(name, ((item.filename, item.file_size, item.is_dir(),
                                         stat.S_ISLNK(item.external_attr >> 16), item)
                                        for item in container.infolist()), container.open, payload, vendor, depth)
            else:
                with tarfile.open(fileobj=file, mode='r:*') as container:
                    # Aliases de fuso do pacote público podem referir outro membro.
                    # A auditoria valida o destino interno e nunca segue esses links.
                    public_links = vendor and name.endswith(DATEUTIL_TZ)
                    self.members(name, ((item.name, item.size, item.isdir(),
                                         not (item.isfile() or item.isdir()
                                              or (public_links and item.islnk() and ':' not in item.linkname
                                                  and '..' not in PurePosixPath(item.linkname).parts
                                                  and not PurePosixPath(item.linkname).is_absolute())), item)
                                        for item in container), container.extractfile, payload, vendor, depth)
        except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile, tarfile.TarError):
            self.issue('arquivo_compactado_nao_inspecionado', name)

    def members(self, name, members, open_member, payload, vendor, depth):
        seen = set()
        for original, size, directory, link, member in members:
            self.archive_entries += 1
            self.archive_bytes += size
            if self.archive_entries > MAX_ENTRIES or self.archive_bytes > MAX_EXPANDED:
                self.issue('arquivo_compactado_limite', name)
                return
            normalized = original.replace('\\', '/').rstrip('/')
            path = PurePosixPath(normalized)
            key = normalized.casefold()
            if not path.parts or path.is_absolute() or ':' in normalized or '..' in path.parts or key in seen or link:
                self.issue('arquivo_compactado_caminho_ambiguo', name)
                continue
            seen.add(key)
            if directory or (isinstance(member, tarfile.TarInfo) and member.islnk()):
                continue
            full = f'{name}!{normalized}'
            member_vendor = vendor or (payload and vendor_path(normalized))
            self.file(full, size, lambda: open_member(member), payload=payload, vendor=member_vendor,
                      archive_member=True, depth=depth + 1)

    def file(self, name, size, opener, *, payload=False, vendor=False, archive_member=False, depth=0):
        self.files += 1
        suffix = PurePosixPath(name).suffix.lower()
        leaf_name = name.split('!')[-1]
        # This privacy audit also prevents accidental redistribution of the
        # optional-driver profile, even in nested app ZIPs or reused builds.
        if payload and optional_driver_payload(leaf_name):
            self.issue('driver_opcional_no_payload', name)
            return
        policy_name = re.sub(r'(?i)(^|/)lib/venv/', r'\1Lib/', leaf_name) if vendor else leaf_name
        if private_path(policy_name) and not (vendor and any(
                leaf_name.lower().endswith(permit) for permit in VENDOR_CERTS)):
            self.issue('arquivo_privado', name)
            return
        if BRAND.search(leaf_name) and not vendor:
            self.issue('nome_de_arquivo_legado', name)
        kind = archive_kind(leaf_name)
        if payload and leaf_name.endswith(FLUTTER_NOTICES):
            self.archives += 1
            try:
                with opener() as stream, gzip.GzipFile(fileobj=stream) as compressed:
                    notice = compressed.read(MAX_TEXT + 1)
                if len(notice) > MAX_TEXT:
                    self.issue('arquivo_compactado_limite', name)
                else:
                    notice.decode('utf-8')
            except (OSError, EOFError, UnicodeError):
                self.issue('arquivo_compactado_nao_inspecionado', name)
            return
        if kind:
            if size > MAX_ARCHIVE:
                self.issue('arquivo_compactado_limite', name)
            else:
                with opener() as stream:
                    container = io.BytesIO(stream.read(MAX_ARCHIVE + 1)) if archive_member else stream
                    self.archive(name, container, kind, payload=payload, vendor=vendor, depth=depth)
            return
        if suffix in UNSUPPORTED:
            self.issue('arquivo_compactado_nao_inspecionado', name)
            return
        with opener() as stream:
            header = stream.read(262)
        if (header.startswith((b'PK\x03\x04', b'PK\x05\x06', b'7z\xbc\xaf\x27\x1c',
                               b'Rar!\x1a\x07', b'\x1f\x8b', b'MSCF'))
                or header[257:262] == b'ustar'):
            self.issue('arquivo_compactado_com_tipo_divergente', name)
            return
        if header.startswith(b'SQLite format 3\x00'):
            self.issue('arquivo_privado', name)
            return
        if payload and not vendor:
            prefix = re.search(r'(?:^|/)app/(.+)$', leaf_name)
            internal = prefix[1] if prefix else leaf_name
            if archive_member or prefix:
                if not runtime_path(internal, compiled=True):
                    self.issue('arquivo_fora_do_manifesto_do_aplicativo', name)
                if internal == 'app.pyc' or internal == 'app.py':
                    self.application = True
            elif suffix not in {
                '', '.exe', '.dll', '.so', '.dylib', '.pyd', '.plist', '.bin', '.dat', '.ttf', '.otf',
                '.json', '.png', '.ico', '.html', '.txt', '.manifest', '.pak', '.cat', '.frag',
                '.icns', '.nib', '.car', '.strings', '.stringsdict',
            }:
                self.issue('arquivo_fora_do_layout_de_distribuicao', name)
        binary = suffix in {'.pyc', '.png', '.ico', '.icns', '.bmp', '.exe'}
        text = suffix in TEXT_EXT or PurePosixPath(leaf_name).name in {'.gitignore', 'LICENSE', 'NOTICE', 'METADATA', 'WHEEL'}
        if vendor and suffix == '.pyc':
            with opener() as stream:
                compiled = stream.read(MAX_TEXT + 1)
            if len(compiled) > MAX_TEXT or re.search(
                    rb'[A-Za-z]:[\\/]Users[\\/][^\\/\x00\r\n]+[\\/](?:Documents|AppData)[\\/]', compiled, re.I):
                self.issue('caminho_local_em_bytecode', name)
            return
        if vendor or not (binary or text):
            return
        if size > MAX_TEXT:
            self.issue('arquivo_grande_nao_inspecionado', name)
            return
        with opener() as stream:
            data = stream.read(MAX_TEXT + 1)
        if suffix in {'.plist', '.strings', '.stringsdict'} and data.startswith(b'bplist00'):
            try:
                data = plistlib.dumps(plistlib.loads(data))
            except (ValueError, TypeError, OverflowError):
                self.issue('codificacao_nao_inspecionada', name)
                return
        self.content(name, data, binary=binary)


def tree_files(root: Path, *, skip_local=False):
    for path in sorted(root.iterdir()):
        if skip_local and (path.name.casefold() in LOCAL_DIRS or path.name.endswith('.egg-info')):
            continue
        if is_link(path) or path.is_file():
            yield path
        elif path.is_dir():
            yield from tree_files(path, skip_local=skip_local)


def git_output(root: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ['git', '--no-optional-locks', '-C', str(root), *args],
        stderr=subprocess.DEVNULL, timeout=20,
    )


def source_files(root: Path):
    if (root / '.git').exists():
        entries = git_output(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard').split(b'\0')
        return (root / entry.decode('utf-8') for entry in sorted(set(entries)) if entry)
    return tree_files(root, skip_local=True)


def scan_index_differences(root: Path, audit: Audit) -> None:
    paths = git_output(root, 'diff', '--no-ext-diff', '--name-only', '--no-renames', '--diff-filter=MDTU', '-z')
    for raw in paths.rstrip(b'\0').split(b'\0'):
        if not raw:
            continue
        path = raw.decode('utf-8')
        name = 'índice Git!' + path
        records = git_output(root, 'ls-files', '--stage', '-z', '--', ':(literal)' + path)
        for entry in records.rstrip(b'\0').split(b'\0'):
            mode, blob, stage = entry.partition(b'\t')[0].split()
            if stage != b'0' or mode not in {b'100644', b'100755'}:
                audit.issue('entrada_de_indice_nao_inspecionada', name)
                continue
            oid = blob.decode('ascii')
            size = int(git_output(root, 'cat-file', '-s', oid))
            if size > MAX_ARCHIVE:
                audit.issue('arquivo_grande_nao_inspecionado', name)
                continue
            data = git_output(root, 'cat-file', 'blob', oid)
            audit.file(name, size, lambda: io.BytesIO(data), payload=False, vendor=False)


def scan(root: Path, mode: str) -> Audit:
    audit = Audit()
    files = source_files(root) if mode == 'source' else tree_files(root)
    for path in files:
        name = path.relative_to(root).as_posix()
        if is_link(path):
            if mode == 'payload' and packaged_alias(root, path):
                audit.files += 1
            else:
                audit.issue('link_ou_caminho_fora_da_arvore', name)
        elif not path.resolve().is_relative_to(root):
            audit.issue('link_ou_caminho_fora_da_arvore', name)
        elif not path.is_file():
            audit.issue('arquivo_versionado_ausente', name, severity='ALERTA')
        elif mode == 'stage' and not runtime_path(name):
            audit.issue('arquivo_fora_do_manifesto_do_aplicativo', name)
        else:
            audit.file(name, path.stat().st_size, lambda: path.open('rb'), payload=mode == 'payload',
                       vendor=mode == 'payload' and vendor_path(name))
    if mode == 'source' and (root / '.git').exists():
        scan_index_differences(root, audit)
    if mode == 'payload' and not audit.application:
        audit.issue('payload_python_nao_identificado', '<distribuição>')
    return audit


def prepare_legal_catalog(root: Path, target: Path) -> None:
    """Copy only the manifest's public legal evidence, verifying the original bytes.

    No paths from the private legal archive or current user's installed drivers
    enter this build. Historical references remain explicitly labelled.
    """
    source = root / 'licenses'
    manifest = source / 'MANIFESTO.json'
    rows = []
    if manifest.is_file():
        if is_link(source) or is_link(manifest):
            raise ValueError('Acervo legal redirecionado.')
        entries = json.loads(manifest.read_text(encoding='utf-8'))['textos_publicaveis']
        total = 0
        for item in entries:
            relative = PurePosixPath(item['arquivo'])
            if relative.is_absolute() or '..' in relative.parts or '\\' in item['arquivo']:
                raise ValueError('Caminho de aviso legal inválido.')
            path = source.joinpath(*relative.parts)
            if is_link(path) or path.resolve(strict=True) != path or not path.is_file():
                raise ValueError('Aviso legal ausente ou redirecionado.')
            data = path.read_bytes()
            total += len(data)
            if total > MAX_TEXT or hashlib.sha256(data).hexdigest() != item['sha256']:
                raise ValueError('Hash ou tamanho de aviso legal divergente.')
            if path.suffix.lower() == '.pdf':
                # This public text catalog must not turn PDFs into garbled text.
                continue
            text = data.decode('utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig', errors='replace')
            rows.append({**item, 'text': text})
    (target / 'assets' / 'LEGAL-CATALOG.json').write_text(
        json.dumps({'entries': rows, 'historical_reference': True}, ensure_ascii=False, indent=2),
        encoding='utf-8')
    license_path = root / 'LICENSE'
    if license_path.is_file():
        if is_link(license_path) or license_path.resolve(strict=True) != license_path:
            raise ValueError('Licença principal redirecionada.')
        shutil.copy2(license_path, target / 'assets' / 'PROJECT-LICENSE.txt')


def prepare(root: Path, target: Path) -> Audit:
    if not target.is_dir() or is_link(target) or any(target.iterdir()):
        raise ValueError('O staging deve ser um diretório real, vazio e exclusivo do build.')
    files = sorted(REQUIRED | {'sql/' + name for name in SQL} | {'dbre/' + name for name in MODULES})
    for name in files:
        source = root / name
        if is_link(source) or source.resolve(strict=True) != source or not source.is_file():
            raise ValueError('Um arquivo obrigatório do manifesto está redirecionado ou ausente.')
        destination = target / name
        destination.parent.mkdir(exist_ok=True)
        shutil.copy2(source, destination)
    config = target / 'pyproject.toml'
    text = config.read_text(encoding='utf-8')
    settings = tomllib.loads(text)['tool']['flet']['app']
    protected_path = settings['path']
    text, changed = re.subn(rf'(?m)^path\s*=\s*"{re.escape(protected_path)}"\s*$', 'path = "."\n', text)
    if changed != 1:
        raise ValueError('Entrada Flet do staging não pôde ser configurada.')
    config.write_text(text, encoding='utf-8')
    prepare_legal_catalog(root, target)
    return scan(target, 'stage')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--mode', choices=('source', 'stage', 'payload'), default='source')
    parser.add_argument('--prepare', type=Path)
    parser.add_argument('--extra-text', type=Path, action='append', default=[])
    parser.add_argument('--finalize-payload', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        if args.finalize_payload:
            if args.mode != 'payload':
                raise ValueError('O finalizador é exclusivo do diretório de um build novo.')
            diagnostic = root / 'site-packages/clidriver/db2/db2diag.log'
            if diagnostic.exists():
                if not diagnostic.is_file() or diagnostic.resolve() != diagnostic:
                    raise ValueError('Log de diagnóstico redirecionado.')
                diagnostic.unlink()
        audit = prepare(root, args.prepare.absolute()) if args.prepare else scan(root, args.mode)
        for path in args.extra_text:
            with path.open('rb') as stream:
                content = stream.read(MAX_TEXT + 1)
            if len(content) > MAX_TEXT:
                audit.issue('arquivo_grande_nao_inspecionado', '<texto adicional>')
            else:
                audit.content('<texto adicional>', content)
    except (OSError, ValueError, subprocess.SubprocessError):
        print('ERRO auditoria_indisponivel')
        return 2
    for item in dict.fromkeys(audit.findings):
        location = f':{item.location}' if item.location is not None else ''
        print(f'{item.severity} {item.category} {item.name}{location}')
    errors = sum(item.severity == 'ERRO' for item in audit.findings)
    warnings = len(audit.findings) - errors
    print(f'Auditoria DBRE | arquivos={audit.files} compactados={audit.archives} erros={errors} alertas={warnings}')
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
, re.I)

def optional_driver_payload(name: str) -> bool:
    name = name.replace('\\', '/')
    return bool(_OPTIONAL_DRIVER_PATH.search(name) or _OPTIONAL_DLL.search(name))


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def archive_kind(name: str) -> str:
    lower = name.lower()
    if PurePosixPath(lower).suffix in ZIP_EXT:
        return 'zip'
    if lower.endswith(('.tar', '.tar.gz', '.tar.bz2', '.tar.xz', '.tgz')):
        return 'tar'
    return ''


def vendor_path(name: str) -> bool:
    parts = PurePosixPath(name.lower()).parts
    if 'flutter_assets' in parts:
        parts = parts[parts.index('flutter_assets') + 1:]
    return any(part in {'site-packages', 'dlls', 'lib', 'frameworks',
                        'python.framework', 'pythonhome', 'packages'} for part in parts)


def packaged_alias(root: Path, path: Path) -> bool:
    parts = path.relative_to(root).parts
    if not path.is_symlink():
        return False
    try:
        link = path.readlink()
        target = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    if link.is_absolute() or '..' in link.parts or not target.is_relative_to(root):
        return False
    if len(parts) >= 5 and parts[0].endswith('.app') and parts[1:3] == ('Contents', 'Frameworks'):
        framework = root.joinpath(*parts[:4])
        if not framework.name.endswith('.framework') or not target.is_relative_to(framework / 'Versions'):
            return False
        relative = parts[4:]
        if relative == ('Versions', 'Current'):
            return len(link.parts) == 1 and target.parent == framework / 'Versions' and target.is_dir()
        names = {'Resources', 'Headers', 'Modules', 'Libraries', 'Frameworks', framework.stem}
        return (len(relative) == 1 and relative[0] in names and len(link.parts) == 3
                and link.parts[0] == 'Versions' and link.name == relative[0])
    return (parts[0] == 'lib' and len(parts) == 2 and len(link.parts) == 1
            and re.fullmatch(r'lib[^/]+\.so(?:\.\d+)*', path.name) is not None
            and target.name.startswith(path.name.split('.so')[0] + '.so.')
            and target.parent == path.parent and target.is_file())


def private_path(name: str) -> bool:
    parts = PurePosixPath(name.casefold()).parts
    leaf = parts[-1]
    return (bool(LOCAL_DIRS.intersection(parts)) or leaf.startswith(('.env.', 'config.db', 'known_hosts', 'id_rsa', 'id_ed25519'))
            or leaf in {'.envrc', '.netrc', '_netrc', '.pgpass'}
            or PurePosixPath(leaf).suffix in PRIVATE_EXT)


def review_name(name: str) -> str:
    return '<nome ocultado>' if (SECRET.search(name) or CONFIG_SECRET.search(name) or PERSONAL_PATH.search(name)) else name


@dataclass(frozen=True)
class Finding:
    severity: str
    category: str
    name: str
    location: int | None = None


class Audit:
    def __init__(self):
        self.findings: list[Finding] = []
        self.files = 0
        self.archives = 0
        self.application = False
        self.archive_bytes = 0
        self.archive_entries = 0

    def issue(self, category, name, location=None, severity='ERRO'):
        self.findings.append(Finding(severity, category, review_name(name), location))

    def content(self, name: str, data: bytes, *, binary=False) -> None:
        clean_name = name.split('!')[-1].removeprefix('app/')
        if clean_name == 'scripts/auditar_publicacao.py':
            return
        config = PurePosixPath(clean_name).suffix.lower() in CONFIG_EXT
        if binary:
            # Bytecode e metadados textuais de imagens e executáveis próprios.
            views = [data.decode('utf-8', errors='ignore')]
            views.extend(data[offset:].decode('utf-16-le', errors='ignore') for offset in (0, 1)
                         if b'\0' in data)
        else:
            try:
                views = [data.decode('utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig')]
            except UnicodeError:
                self.issue('codificacao_nao_inspecionada', name)
                return
        for view in views:
            for line_no, line in enumerate(view.splitlines(), start=1):
                location = None if binary else line_no
                line = line.replace('ft.Icons.LAN', '').replace('threading.local', '')
                if clean_name in LEGACY_FILES:
                    for term in LEGACY_TERMS:
                        line = re.sub(re.escape(term), '', line, flags=re.IGNORECASE)
                if clean_name == 'tests/test_portable_backup.py':
                    for term in BACKUP_FIXTURES:
                        line = line.replace(term, '')
                if SECRET.search(line) or (config and CONFIG_SECRET.search(line)):
                    self.issue('credencial_ou_material_de_autenticacao', name, location)
                if BRAND.search(line):
                    self.issue('identidade_legada', name, location)
                elif (not binary and AMBIGUOUS_BRAND.search(line)
                      and not (clean_name == 'dbre/catalogs.py' and 'JOIN sys.schemas sd ON sd.schema_id' in line)):
                    self.issue('sigla_ambigua', name, location, 'ALERTA')
                if PERSONAL_PATH.search(line) or INTERNAL_HOST.search(line):
                    self.issue('caminho_pessoal_ou_host_interno', name, location)
                for match in IP.finditer(line):
                    try:
                        address = ipaddress.ip_address(match.group())
                    except ValueError:
                        continue
                    if any(address in net for net in INTERNAL_NETWORKS):
                        self.issue('rede_privada', name, location)
                        break

    def archive(self, name, file, kind, *, payload: bool, vendor: bool, depth: int = 0):
        if depth >= MAX_DEPTH:
            self.issue('arquivo_compactado_profundidade', name)
            return
        self.archives += 1
        try:
            if kind == 'zip':
                with zipfile.ZipFile(file) as container:
                    self.members(name, ((item.filename, item.file_size, item.is_dir(),
                                         stat.S_ISLNK(item.external_attr >> 16), item)
                                        for item in container.infolist()), container.open, payload, vendor, depth)
            else:
                with tarfile.open(fileobj=file, mode='r:*') as container:
                    # Aliases de fuso do pacote público podem referir outro membro.
                    # A auditoria valida o destino interno e nunca segue esses links.
                    public_links = vendor and name.endswith(DATEUTIL_TZ)
                    self.members(name, ((item.name, item.size, item.isdir(),
                                         not (item.isfile() or item.isdir()
                                              or (public_links and item.islnk() and ':' not in item.linkname
                                                  and '..' not in PurePosixPath(item.linkname).parts
                                                  and not PurePosixPath(item.linkname).is_absolute())), item)
                                        for item in container), container.extractfile, payload, vendor, depth)
        except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile, tarfile.TarError):
            self.issue('arquivo_compactado_nao_inspecionado', name)

    def members(self, name, members, open_member, payload, vendor, depth):
        seen = set()
        for original, size, directory, link, member in members:
            self.archive_entries += 1
            self.archive_bytes += size
            if self.archive_entries > MAX_ENTRIES or self.archive_bytes > MAX_EXPANDED:
                self.issue('arquivo_compactado_limite', name)
                return
            normalized = original.replace('\\', '/').rstrip('/')
            path = PurePosixPath(normalized)
            key = normalized.casefold()
            if not path.parts or path.is_absolute() or ':' in normalized or '..' in path.parts or key in seen or link:
                self.issue('arquivo_compactado_caminho_ambiguo', name)
                continue
            seen.add(key)
            if directory or (isinstance(member, tarfile.TarInfo) and member.islnk()):
                continue
            full = f'{name}!{normalized}'
            member_vendor = vendor or (payload and vendor_path(normalized))
            self.file(full, size, lambda: open_member(member), payload=payload, vendor=member_vendor,
                      archive_member=True, depth=depth + 1)

    def file(self, name, size, opener, *, payload=False, vendor=False, archive_member=False, depth=0):
        self.files += 1
        suffix = PurePosixPath(name).suffix.lower()
        leaf_name = name.split('!')[-1]
        # This privacy audit also prevents accidental redistribution of the
        # optional-driver profile, even in nested app ZIPs or reused builds.
        if payload and optional_driver_payload(leaf_name):
            self.issue('driver_opcional_no_payload', name)
            return
        policy_name = re.sub(r'(?i)(^|/)lib/venv/', r'\1Lib/', leaf_name) if vendor else leaf_name
        if private_path(policy_name) and not (vendor and any(
                leaf_name.lower().endswith(permit) for permit in VENDOR_CERTS)):
            self.issue('arquivo_privado', name)
            return
        if BRAND.search(leaf_name) and not vendor:
            self.issue('nome_de_arquivo_legado', name)
        kind = archive_kind(leaf_name)
        if payload and leaf_name.endswith(FLUTTER_NOTICES):
            self.archives += 1
            try:
                with opener() as stream, gzip.GzipFile(fileobj=stream) as compressed:
                    notice = compressed.read(MAX_TEXT + 1)
                if len(notice) > MAX_TEXT:
                    self.issue('arquivo_compactado_limite', name)
                else:
                    notice.decode('utf-8')
            except (OSError, EOFError, UnicodeError):
                self.issue('arquivo_compactado_nao_inspecionado', name)
            return
        if kind:
            if size > MAX_ARCHIVE:
                self.issue('arquivo_compactado_limite', name)
            else:
                with opener() as stream:
                    container = io.BytesIO(stream.read(MAX_ARCHIVE + 1)) if archive_member else stream
                    self.archive(name, container, kind, payload=payload, vendor=vendor, depth=depth)
            return
        if suffix in UNSUPPORTED:
            self.issue('arquivo_compactado_nao_inspecionado', name)
            return
        with opener() as stream:
            header = stream.read(262)
        if (header.startswith((b'PK\x03\x04', b'PK\x05\x06', b'7z\xbc\xaf\x27\x1c',
                               b'Rar!\x1a\x07', b'\x1f\x8b', b'MSCF'))
                or header[257:262] == b'ustar'):
            self.issue('arquivo_compactado_com_tipo_divergente', name)
            return
        if header.startswith(b'SQLite format 3\x00'):
            self.issue('arquivo_privado', name)
            return
        if payload and not vendor:
            prefix = re.search(r'(?:^|/)app/(.+)$', leaf_name)
            internal = prefix[1] if prefix else leaf_name
            if archive_member or prefix:
                if not runtime_path(internal, compiled=True):
                    self.issue('arquivo_fora_do_manifesto_do_aplicativo', name)
                if internal == 'app.pyc' or internal == 'app.py':
                    self.application = True
            elif suffix not in {
                '', '.exe', '.dll', '.so', '.dylib', '.pyd', '.plist', '.bin', '.dat', '.ttf', '.otf',
                '.json', '.png', '.ico', '.html', '.txt', '.manifest', '.pak', '.cat', '.frag',
                '.icns', '.nib', '.car', '.strings', '.stringsdict',
            }:
                self.issue('arquivo_fora_do_layout_de_distribuicao', name)
        binary = suffix in {'.pyc', '.png', '.ico', '.icns', '.bmp', '.exe'}
        text = suffix in TEXT_EXT or PurePosixPath(leaf_name).name in {'.gitignore', 'LICENSE', 'NOTICE', 'METADATA', 'WHEEL'}
        if vendor and suffix == '.pyc':
            with opener() as stream:
                compiled = stream.read(MAX_TEXT + 1)
            if len(compiled) > MAX_TEXT or re.search(
                    rb'[A-Za-z]:[\\/]Users[\\/][^\\/\x00\r\n]+[\\/](?:Documents|AppData)[\\/]', compiled, re.I):
                self.issue('caminho_local_em_bytecode', name)
            return
        if vendor or not (binary or text):
            return
        if size > MAX_TEXT:
            self.issue('arquivo_grande_nao_inspecionado', name)
            return
        with opener() as stream:
            data = stream.read(MAX_TEXT + 1)
        if suffix in {'.plist', '.strings', '.stringsdict'} and data.startswith(b'bplist00'):
            try:
                data = plistlib.dumps(plistlib.loads(data))
            except (ValueError, TypeError, OverflowError):
                self.issue('codificacao_nao_inspecionada', name)
                return
        self.content(name, data, binary=binary)


def tree_files(root: Path, *, skip_local=False):
    for path in sorted(root.iterdir()):
        if skip_local and (path.name.casefold() in LOCAL_DIRS or path.name.endswith('.egg-info')):
            continue
        if is_link(path) or path.is_file():
            yield path
        elif path.is_dir():
            yield from tree_files(path, skip_local=skip_local)


def git_output(root: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ['git', '--no-optional-locks', '-C', str(root), *args],
        stderr=subprocess.DEVNULL, timeout=20,
    )


def source_files(root: Path):
    if (root / '.git').exists():
        entries = git_output(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard').split(b'\0')
        return (root / entry.decode('utf-8') for entry in sorted(set(entries)) if entry)
    return tree_files(root, skip_local=True)


def scan_index_differences(root: Path, audit: Audit) -> None:
    paths = git_output(root, 'diff', '--no-ext-diff', '--name-only', '--no-renames', '--diff-filter=MDTU', '-z')
    for raw in paths.rstrip(b'\0').split(b'\0'):
        if not raw:
            continue
        path = raw.decode('utf-8')
        name = 'índice Git!' + path
        records = git_output(root, 'ls-files', '--stage', '-z', '--', ':(literal)' + path)
        for entry in records.rstrip(b'\0').split(b'\0'):
            mode, blob, stage = entry.partition(b'\t')[0].split()
            if stage != b'0' or mode not in {b'100644', b'100755'}:
                audit.issue('entrada_de_indice_nao_inspecionada', name)
                continue
            oid = blob.decode('ascii')
            size = int(git_output(root, 'cat-file', '-s', oid))
            if size > MAX_ARCHIVE:
                audit.issue('arquivo_grande_nao_inspecionado', name)
                continue
            data = git_output(root, 'cat-file', 'blob', oid)
            audit.file(name, size, lambda: io.BytesIO(data), payload=False, vendor=False)


def scan(root: Path, mode: str) -> Audit:
    audit = Audit()
    files = source_files(root) if mode == 'source' else tree_files(root)
    for path in files:
        name = path.relative_to(root).as_posix()
        if is_link(path):
            if mode == 'payload' and packaged_alias(root, path):
                audit.files += 1
            else:
                audit.issue('link_ou_caminho_fora_da_arvore', name)
        elif not path.resolve().is_relative_to(root):
            audit.issue('link_ou_caminho_fora_da_arvore', name)
        elif not path.is_file():
            audit.issue('arquivo_versionado_ausente', name, severity='ALERTA')
        elif mode == 'stage' and not runtime_path(name):
            audit.issue('arquivo_fora_do_manifesto_do_aplicativo', name)
        else:
            audit.file(name, path.stat().st_size, lambda: path.open('rb'), payload=mode == 'payload',
                       vendor=mode == 'payload' and vendor_path(name))
    if mode == 'source' and (root / '.git').exists():
        scan_index_differences(root, audit)
    if mode == 'payload' and not audit.application:
        audit.issue('payload_python_nao_identificado', '<distribuição>')
    return audit


def prepare(root: Path, target: Path) -> Audit:
    if not target.is_dir() or is_link(target) or any(target.iterdir()):
        raise ValueError('O staging deve ser um diretório real, vazio e exclusivo do build.')
    files = sorted(REQUIRED | {'sql/' + name for name in SQL} | {'dbre/' + name for name in MODULES})
    for name in files:
        source = root / name
        if is_link(source) or source.resolve(strict=True) != source or not source.is_file():
            raise ValueError('Um arquivo obrigatório do manifesto está redirecionado ou ausente.')
        destination = target / name
        destination.parent.mkdir(exist_ok=True)
        shutil.copy2(source, destination)
    config = target / 'pyproject.toml'
    text = config.read_text(encoding='utf-8')
    settings = tomllib.loads(text)['tool']['flet']['app']
    protected_path = settings['path']
    text, changed = re.subn(rf'(?m)^path\s*=\s*"{re.escape(protected_path)}"\s*$', 'path = "."\n', text)
    if changed != 1:
        raise ValueError('Entrada Flet do staging não pôde ser configurada.')
    config.write_text(text, encoding='utf-8')
    return scan(target, 'stage')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--mode', choices=('source', 'stage', 'payload'), default='source')
    parser.add_argument('--prepare', type=Path)
    parser.add_argument('--extra-text', type=Path, action='append', default=[])
    parser.add_argument('--finalize-payload', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        if args.finalize_payload:
            if args.mode != 'payload':
                raise ValueError('O finalizador é exclusivo do diretório de um build novo.')
            diagnostic = root / 'site-packages/clidriver/db2/db2diag.log'
            if diagnostic.exists():
                if not diagnostic.is_file() or diagnostic.resolve() != diagnostic:
                    raise ValueError('Log de diagnóstico redirecionado.')
                diagnostic.unlink()
        audit = prepare(root, args.prepare.absolute()) if args.prepare else scan(root, args.mode)
        for path in args.extra_text:
            with path.open('rb') as stream:
                content = stream.read(MAX_TEXT + 1)
            if len(content) > MAX_TEXT:
                audit.issue('arquivo_grande_nao_inspecionado', '<texto adicional>')
            else:
                audit.content('<texto adicional>', content)
    except (OSError, ValueError, subprocess.SubprocessError):
        print('ERRO auditoria_indisponivel')
        return 2
    for item in dict.fromkeys(audit.findings):
        location = f':{item.location}' if item.location is not None else ''
        print(f'{item.severity} {item.category} {item.name}{location}')
    errors = sum(item.severity == 'ERRO' for item in audit.findings)
    warnings = len(audit.findings) - errors
    print(f'Auditoria DBRE | arquivos={audit.files} compactados={audit.archives} erros={errors} alertas={warnings}')
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
