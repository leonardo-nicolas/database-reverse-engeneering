"""Offline legal inventory: actual installed distributions and original notices."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
import gzip
import hashlib
import json
import re
import ssl
import sys
from zipfile import BadZipFile, ZipFile

from packaging.utils import canonicalize_name
from .app_info import APP_DIR, ASSETS_DIR
from .optional_drivers import (
    MANAGER, SYSTEM_CLIENTS, LEGAL_LIMIT, PIP_SHA256, PIP_VERSION, WINDOWS_PYTHON,
    digest, legal_name, linked, filesystem_path,
)

REPOSITORY = 'https://github.com/leonardo-nicolas/database-reverse-engeneering'
APACHE_URL = 'https://www.apache.org/licenses/LICENSE-2.0'

@dataclass
class Component:
    name: str
    version: str
    origin: str
    license: str
    documents: list[tuple[str, str | bytes]]
    url: str = ''
    status: str = 'Presente'

def _read(path):
    path = filesystem_path(path)
    try:
        if not path.is_file() or linked(path) or path.stat().st_size > LEGAL_LIMIT:
            return None
        data = path.read_bytes()
        if path.suffix.lower() in ('.pdf', '.html', '.htm', '.rtf'):
            return data
        if data.startswith((b'\xff\xfe', b'\xfe\xff')):
            return data.decode('utf-16', errors='replace')
        return data.decode('utf-8-sig', errors='replace')
    except (OSError, UnicodeError):
        return None

def _docs(folder):
    folder = filesystem_path(folder)
    if not folder.is_dir() or linked(folder):
        return []
    docs = []
    size = 0
    for path in sorted(folder.rglob('*')):
        if not path.is_file() or not legal_name(path.relative_to(folder).as_posix()):
            continue
        if not path.resolve().is_relative_to(folder.resolve()):
            continue
        text = _read(path)
        if text is not None:
            size += len(text)
            if size > LEGAL_LIMIT:
                docs.append(('Limite de leitura', 'Outros documentos permanecem no pacote original.'))
                break
            docs.append((path.relative_to(folder).as_posix(), text))
    return docs

def _corpus():
    path = ASSETS_DIR / 'LEGAL-CATALOG.json'
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding='utf-8'))['entries']
        except (OSError, KeyError, ValueError, TypeError):
            return []
    # Source checkout may already contain the public legal evidence collected
    # during the previous audit. Never read the private evidence directory.
    root = APP_DIR / 'licenses'
    manifest = root / 'MANIFESTO.json'
    if not manifest.is_file():
        return []
    try:
        rows = json.loads(manifest.read_text(encoding='utf-8'))['textos_publicaveis']
        result = []
        for item in rows:
            candidate = root / item['arquivo']
            if (not candidate.resolve().is_relative_to(root.resolve()) or not candidate.is_file()
                    or linked(candidate) or candidate.stat().st_size > LEGAL_LIMIT):
                continue
            data = candidate.read_bytes()
            if hashlib.sha256(data).hexdigest() != item['sha256']:
                continue
            text = _read(candidate)
            if text is not None:
                result.append(dict(item, text=text))
        return result
    except (OSError, KeyError, ValueError, TypeError):
        return []

def _add_unique(docs, name, text):
    if text and not any(existing == text for _, existing in docs):
        docs.append((name, text))

def _flutter_notices(corpus):
    # Native asset beside Flutter runner. A packaged Python path may be nested.
    bases = {APP_DIR, ASSETS_DIR, Path(sys.executable or '.').parent, Path(sys.prefix)}
    seen = set()
    for base in bases:
        for parent in [base, *list(base.parents)[:5]]:
            for tail in ('data/flutter_assets/NOTICES.Z', 'flutter_assets/NOTICES.Z', 'NOTICES.Z',
                         'Frameworks/App.framework/Resources/flutter_assets/NOTICES.Z'):
                path = parent / tail
                if path in seen:
                    continue
                seen.add(path)
                try:
                    if path.is_file():
                        with gzip.open(path, 'rb') as stream:
                            data = stream.read(LEGAL_LIMIT + 1)
                        if len(data) <= LEGAL_LIMIT:
                            return data.decode('utf-8'), 'Avisos do Flutter deste runtime'
                except (OSError, UnicodeError):
                    pass
    for row in corpus:
        if row['arquivo'].endswith('flutter-NOTICES-original.txt'):
            return row['text'], 'Referência da auditoria 1.2.1; confirmar com a release'
    return None, 'Avisos nativos não localizados'

def _flutter_components(text, origin):
    if not text:
        return [Component('Flutter / Dart / plugins', 'Não identificado', origin, 'Consultar fornecedor', [],
                          'https://docs.flutter.dev/resources/faq#which-software-licenses-apply-to-flutter-and-its-dependencies',
                          'Sem evidência local')]
    # Flutter stores packages sharing a license as a header, then a blank
    # line and the entire license; preserve each record as supplied.
    result = {}
    for part in text.split('\n' + '-' * 80 + '\n'):
        part = part.strip('\n')
        if not part.strip():
            continue
        header, sep, body = part.partition('\n\n')
        names = header.splitlines() if sep else ['Flutter / Dart']
        if len(names) > 150 or any(len(n) > 150 for n in names):
            names = ['Flutter / Dart (avisos adicionais)']
        for name in names:
            name = name.strip() or 'Flutter / Dart'
            docs = result.setdefault(name, [])
            _add_unique(docs, 'NOTICES / ' + str(len(docs) + 1), part)
    status = 'Referência histórica' if origin.startswith('Referência') else 'Presente'
    return [Component(name, 'Consultar runtime', origin, 'Avisos originais Flutter', docs, status=status)
            for name, docs in sorted(result.items(), key=lambda item: item[0].lower())]


def _helper_inventory():
    helper = MANAGER.root / 'installer-helper'
    if linked(helper) or not helper.is_dir():
        return []
    results = []
    candidates = [('pip-' + PIP_VERSION + '-py3-none-any.whl', 'pip auxiliar', PIP_VERSION,
                   'MIT e avisos das dependências', 'https://pypi.org/project/pip/', PIP_SHA256)]
    candidates.extend(('python-3.14.10-embed-' + arch + '.zip', 'CPython auxiliar', '3.14.10',
                       'PSF e avisos', 'https://www.python.org/downloads/release/python-31410/', sha)
                      for arch, sha in WINDOWS_PYTHON.values())
    for filename, name, version, license_label, url, sha in candidates:
        path = helper / filename
        try:
            if linked(path) or not path.is_file() or path.stat().st_size > 32 * 1024**2 or digest(path) != sha:
                continue
            docs = []
            with ZipFile(path) as archive:
                size = 0
                for member in archive.infolist():
                    if not member.is_dir() and legal_name(member.filename):
                        size += member.file_size
                        if size > LEGAL_LIMIT:
                            break
                        docs.append((member.filename, archive.read(member)))
            results.append(Component(name, version, 'Cache do auxiliar no perfil atual', license_label, docs, url))
        except (OSError, BadZipFile):
            continue
    return results

def inventory(native_root=None):
    warning = ''
    try:
        MANAGER.activate()
    except Exception:
        warning = 'Alguns componentes opcionais locais precisam de diagnóstico.'
    corpus = _corpus()
    components = []
    managed = {}
    try:
        groups = MANAGER._groups()
    except Exception:
        groups = []
        warning = 'O diretório de componentes opcionais precisa de revisão.'
    for key, folder in groups:
        if key not in MANAGER.active:
            continue
        try:
            for wheel in json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))['wheels']:
                managed[canonicalize_name(wheel['name'])] = (folder, wheel)
        except (OSError, ValueError, KeyError):
            continue
    seen = set()
    for dist in sorted(metadata.distributions(), key=lambda d: (d.metadata.get('Name') or '').lower()):
        name = dist.metadata.get('Name')
        if not name or canonicalize_name(name) in seen or canonicalize_name(name) == 'dbre':
            continue
        normalized = canonicalize_name(name)
        seen.add(normalized)
        docs = []
        base = filesystem_path(dist.locate_file('')).resolve()
        for record in dist.files or ():
            if not legal_name(str(record)):
                continue
            path = filesystem_path(dist.locate_file(record))
            if path.resolve().is_relative_to(base):
                _add_unique(docs, str(record), _read(path))
        original = managed.get(normalized)
        origin = 'Instalado sob demanda no perfil atual' if original else 'Ambiente / runtime Python atual'
        if original:
            folder, wheel = original
            for label, value in _docs(folder / 'legal' / (wheel['name'] + '-' + wheel['version'])):
                _add_unique(docs, label, value)
        for row in corpus:
            parts = Path(row['arquivo']).parts
            if (len(parts) > 2 and parts[0] == 'python'
                    and parts[1].lower().endswith('-' + dist.version.lower())
                    and canonicalize_name(row['componente']) == normalized):
                _add_unique(docs, row['arquivo'], row['text'])
        meta = dist.metadata
        declared = meta.get('License-Expression') or meta.get('License') or '; '.join(c for c in meta.get_all('Classifier', []) if c.startswith('License ::')) or 'Consultar textos originais'
        if meta.get('License'):
            _add_unique(docs, 'METADATA / License', meta['License'])
        # Only links to the official registry, no arbitrary URLs from metadata.
        components.append(Component(name, dist.version, origin, declared.splitlines()[0][:160], docs,
                                    'https://pypi.org/project/' + normalized + '/',
                                    'Presente' if docs else 'Aviso ausente'))
    # Native legal evidence is labelled, not confused with a current binary
    # inventory. Removed drivers' native notices are shown only when installed.
    native = {}
    for row in corpus:
        if not row['arquivo'].startswith('nativos/') or row['arquivo'].endswith('flutter-NOTICES-original.txt'):
            continue
        name = row['componente']
        if 'candidata' in row['escopo'] or 'termos dos binários oficiais de build' in row['escopo']:
            continue
        if name in ('libpq', 'GNU GPL-3.0') and 'psycopg2-binary' not in seen:
            continue
        if name == 'mssql-python-rs' and name not in seen:
            continue
        label = Path(row['arquivo']).parts[1]
        docs = native.setdefault((name, label), [])
        _add_unique(docs, row['arquivo'], row['text'])
    for (name, label), docs in native.items():
        components.append(Component(name, label, 'Acervo da auditoria 1.2.1', 'Texto original', docs,
                                    status='Referência histórica'))
    sqlcipher = _read(ASSETS_DIR / 'SQLCipher-LICENSE.txt')
    if sqlcipher:
        from sqlcipher3 import dbapi2
        with closing(dbapi2.connect(':memory:')) as cipher:
            version = cipher.execute('PRAGMA cipher_version').fetchone()[0]
        components.append(Component('SQLCipher Community (Zetetic LLC)', version.split()[0], 'Núcleo criptográfico',
            'Licença Community com atribuição', [('Licença e disclaimer originais', sqlcipher)],
            'https://www.zetetic.net/sqlcipher/community/'))
    components.append(Component('OpenSSL (CPython)', ssl.OPENSSL_VERSION.split()[1], 'Runtime CPython',
                                'Termos do OpenSSL', [], 'https://openssl-library.org/source/license/'))
    for label in ('LICENSE.txt', 'LICENSE'):
        python_license = _read(Path(sys.base_prefix) / label)
        if python_license:
            components.append(Component('CPython', sys.version.split()[0], 'Runtime local', 'PSF e avisos',
                                        [(label, python_license)], 'https://docs.python.org/3/license.html'))
            break
    flutter, origin = _flutter_notices(corpus)
    components.extend(_flutter_components(flutter, origin))
    if native_root:
        from .native_updates import current_target
        target = current_target()
        folder = Path(native_root) / 'native_clients' / target.key
        for kind in ('oracle', 'firebird'):
            base = folder / kind
            if not base.is_dir() or linked(base):
                continue
            for version in sorted(base.iterdir()):
                if not version.is_dir() or linked(version) or not re.fullmatch(r'\d+(?:\.\d+){2,4}', version.name):
                    continue
                docs = _docs(version)
                components.append(Component('Oracle Instant Client' if kind == 'oracle' else 'Firebird fbclient',
                    version.name, 'Cliente nativo obtido neste perfil', 'Termos do fornecedor', docs,
                    SYSTEM_CLIENTS['Oracle Instant Client' if kind == 'oracle' else 'Firebird fbclient']))
    components.extend(_helper_inventory())
    for label, url in SYSTEM_CLIENTS.items():
        components.append(Component(label, 'Externo / verificar instalação', 'Pré-requisito opcional do fornecedor',
                                    'Termos oficiais', [], url, 'Externo'))
    return sorted(components, key=lambda x: (x.name.casefold(), x.version)), warning

def _project_document(name, asset):
    for path in (ASSETS_DIR / asset, APP_DIR / name):
        text = _read(path)
        if text:
            return text
    # A setuptools wheel stores the declared license-files in its own metadata.
    try:
        distribution = metadata.distribution('dbre')
        for record in distribution.files or ():
            parts = Path(str(record)).parts
            if len(parts) >= 3 and parts[-1] == name and parts[-2] == 'licenses' and parts[-3].endswith('.dist-info'):
                text = _read(Path(distribution.locate_file(record)))
                if text:
                    return text
    except (metadata.PackageNotFoundError, OSError, ValueError):
        pass
    return None


def project_license():
    text = _project_document('LICENSE', 'PROJECT-LICENSE.txt')
    if text and 'Apache License' in text and 'Version 2.0, January 2004' in text:
        return 'Apache License 2.0 (Apache-2.0)', text
    if text:
        return 'Licença principal: consultar texto local', text
    return 'Licença principal não localizada', (
        'Consulte o arquivo LICENSE do repositório oficial. '
        'A licença do DBRE não substitui as licenças de terceiros.')


def project_notices():
    result = []
    for name, asset in (('NOTICE', 'PROJECT-NOTICE.txt'),
                        ('THIRD_PARTY_NOTICES.md', 'THIRD-PARTY-NOTICES.md')):
        text = _project_document(name, asset)
        if text:
            result.append((name, text))
        else:
            result.append((name, 'Documento local não localizado. Consulte o repositório oficial.'))
    return result
