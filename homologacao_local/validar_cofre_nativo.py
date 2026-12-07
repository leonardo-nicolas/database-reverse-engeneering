"""Cofre nativo do Windows e SQLCipher, exclusivamente em perfis descartáveis."""
from __future__ import annotations

import argparse
import base64
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import asdict
from importlib import metadata
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import traceback
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken

from dbre.model import Profile
from dbre.settings import SERVICE, Vault, VaultCorrupt, VaultUnavailable, _native_backend, derive_key

from .apoio import (
    APPROVED, BLOCKED, FAILED, UNTESTED, Blocked, CheckFailed, Report, Untested, case_dir,
    check, child, database_file, make_root, parse_child, safe_error, sha256,
)

MODULE = 'homologacao_local.validar_cofre_nativo'
LABELS = ('sqlcipher', 'database', 'ssh', 'proxy')
SQLITE_HEADER = b'SQLite format 3\0'


class MemoryCredential:
    def __init__(self):
        self.entries = {}

    def get_password(self, service, account):
        return self.entries.get((service, account))

    def set_password(self, service, account, value):
        self.entries[(service, account)] = value

    def delete_password(self, service, account):
        del self.entries[(service, account)]


class LabCredential:
    """Redireciona somente a conta solicitada para um serviço exclusivo de teste."""
    def __init__(self, directory, store, *, read_only=False):
        self.path = database_file(directory)
        self.service = f'DBRE.Homologacao.{directory.parent.name}.{directory.name}'
        self.account = str(self.path)
        self.store = store
        self.read_only = read_only
        self.owned = None

    def verify(self, service, account):
        if service != SERVICE or account != self.account:
            raise ValueError('Conta de credencial fora do cenário de laboratório.')
        database_file(self.path.parent)

    def get_password(self, service, account):
        self.verify(service, account)
        return self.store.get_password(self.service, self.account)

    def set_password(self, service, account, value):
        self.verify(service, account)
        if self.read_only or self.get_password(service, account) is not None:
            raise ValueError('A entrada de laboratório já existe ou é somente leitura.')
        self.owned = value
        self.store.set_password(self.service, self.account, value)

    def remove_owned(self):
        if self.owned is None:
            return
        existing = self.get_password(SERVICE, self.account)
        if existing is not None:
            check(secrets.compare_digest(existing, self.owned), 'A credencial de teste mudou de conteúdo.')
            self.store.delete_password(self.service, self.account)
        check(self.get_password(SERVICE, self.account) is None, 'A credencial de teste continuou presente.')
        self.owned = None


class ReadOnlyKey:
    def __init__(self, key=None, *, unavailable=False):
        self.key = key
        self.unavailable = unavailable
        self.writes = 0

    def get_password(self, service, account):
        if self.unavailable:
            raise OSError('Falha injetada: cofre do SO indisponível.')
        return self.key

    def set_password(self, service, account, value):
        self.writes += 1
        raise AssertionError('O cenário não aceita escrita de chave.')


def driver():
    import sqlcipher3.dbapi2 as sqlcipher
    return sqlcipher


def apply_key(db, key, *, rekey=False):
    operation = 'rekey' if rekey else 'key'
    db.execute(f"""PRAGMA {operation} = "x'{key.hex()}'" """)


@contextmanager
def keyed(path, key, *, read_only=False):
    uri = path.as_uri() + '?mode=ro' if read_only else str(path)
    with closing(driver().connect(uri, uri=read_only, timeout=10)) as db:
        apply_key(db, key)
        yield db


def accepted(path, key):
    try:
        with keyed(path, key, read_only=True) as db:
            return db.execute('SELECT version FROM info').fetchone()[0]
    except driver().DatabaseError:
        return None


def marker():
    return 'DBRE-LAB-' + secrets.token_hex(18)


def fixture(directory):
    password = marker() + " ç漢🙂\n' ;{}\t" + ('長x' * 2700)
    library = str(directory / 'biblioteca de teste' / 'fbclient.dll')
    key_path = str(directory / 'chave de teste' / 'id_ed25519')
    profile = Profile(
        kind='firebird25', host='banco.invalid', port=3050, database='inventário',
        user='qa', password=password, sqlite_key=marker(), client_library=library,
        ssh_hops=[{'host': 'salto.invalid', 'port': 22, 'user': 'qa-ssh', 'auth': 'key',
                   'key_file': key_path, 'key_passphrase': marker(), 'password': password}],
        proxy={'kind': 'socks5', 'host': 'proxy.invalid', 'port': 1080,
               'user': 'qa-proxy', 'password': password},
    )
    return {
        'profile': asdict(profile) | {'auto_charset': True},
        'preferences': {'theme': 'light', 'grid_page_size': 60, 'engine': 'firebird25',
                        'host': 'banco.invalid', 'output': str(directory / 'exports'),
                        'cache': True, 'restore_last_connection': False},
        'stages': [{'title': 'Edição técnica', 'body': 'Validar café e 漢字.\nLinha 2.'}],
        'libraries': {'firebird': library, 'ssh_key': key_path,
                      'oracle': str(directory / 'oracle-lab'),
                      'sqlserver_odbc': 'ODBC Driver 18 for SQL Server'},
    }


def secret_values(data):
    profile = data['profile']
    return [profile['password'].split()[0], profile['sqlite_key'],
            profile['ssh_hops'][0]['key_passphrase']]


def secret_encodings(values):
    return [needle for value in values for needle in
            (value.encode('utf-8'), value.encode('utf-16-le'))]


def key_encodings(master):
    values = [master, *(derive_key(master, label) for label in (*LABELS, 'verifier'))]
    rendered = [representation for value in values for representation in
                (value.hex(), value.hex().upper(), base64.urlsafe_b64encode(value).decode('ascii'))]
    return values + secret_encodings(rendered)


def has_token_pattern(content):
    return any(prefix in content for prefix in secret_encodings(['gAAAAA']))


def no_needles(content, needles):
    return all(needle not in content for needle in needles)


def store_fixture(vault, data):
    details = dict(data['profile'])
    auto_charset = details.pop('auto_charset')
    vault.remember(Profile(**details), auto_charset)
    for name in ('preferences', 'stages'):
        vault.put(name, data[name])
    for category, path in data['libraries'].items():
        vault.remember_library(category, path)


def validate_fixture(vault, data):
    check(vault.profiles() == [data['profile']], 'O perfil de banco divergiu após abertura.')
    check(vault.ssh_profiles() == data['profile']['ssh_hops'], 'O histórico SSH divergiu.')
    check(vault.proxy_profiles() == [data['profile']['proxy']], 'O histórico de proxy divergiu.')
    for name in ('preferences', 'stages'):
        check(vault.get(name) == data[name], 'Preferências ou prompts divergiram.')
    for category, value in data['libraries'].items():
        check(vault.library_paths(category) == [value], 'O caminho não reapareceu em sua categoria.')


def check_fernet(vault, master, data):
    saved = vault.get('history')[0]
    inline = (saved, saved['ssh_hops'][0], saved['proxy'])
    ciphers = [Fernet(base64.urlsafe_b64encode(derive_key(master, name))) for name in LABELS]
    first_tokens = [record['password'] for record in inline]
    check(len(set(first_tokens)) == 3, 'Tokens de domínios distintos coincidiram.')
    pairs = [
        (1, inline[0]['password'], data['profile']['password']),
        (1, inline[0]['sqlite_key'], data['profile']['sqlite_key']),
        (2, inline[1]['password'], data['profile']['password']),
        (2, inline[1]['key_passphrase'], data['profile']['ssh_hops'][0]['key_passphrase']),
        (3, inline[2]['password'], data['profile']['password']),
        (2, vault.get('ssh_history')[0]['password'], data['profile']['password']),
        (3, vault.get('proxy_history')[0]['password'], data['profile']['password']),
    ]
    for expected_index, stored, expected_value in pairs:
        check(stored.startswith('enc:'), 'Um campo de segredo conhecido não recebeu token.')
        for index, cipher in enumerate(ciphers):
            try:
                value = cipher.decrypt(stored[4:].encode('ascii')).decode('utf-8')
            except InvalidToken:
                check(index != expected_index, 'O domínio esperado não autenticou o token.')
            else:
                check(index == expected_index and value == expected_value,
                      'Uma chave de outro domínio aceitou o token ou o conteúdo divergiu.')
    return [stored[4:].encode('ascii') for _, stored, _ in pairs]


class RekeyObserver:
    """Observa apenas a ocorrência do comando, sem armazenar texto ou chave."""
    def __init__(self, stage='observe'):
        self.stage = stage
        self.calls = 0

    def connect(self, *args, **kwargs):
        db = driver().connect(*args, **kwargs)
        observer = self

        class Connection:
            def __getattr__(self, name):
                return getattr(db, name)

            def __enter__(self):
                db.__enter__()
                return self

            def __exit__(self, *error):
                return db.__exit__(*error)

            def execute(self, statement, *args):
                if not statement.startswith('PRAGMA rekey'):
                    return db.execute(statement, *args)
                observer.calls += 1
                if observer.stage == 'exception-before':
                    raise OSError('Falha de laboratório antes do rekey.')
                if observer.stage == 'exit-before':
                    os._exit(71)
                result = db.execute(statement, *args)
                if observer.stage == 'exception-after':
                    raise OSError('Falha de laboratório depois do rekey.')
                if observer.stage == 'exit-after':
                    os._exit(72)
                return result

        return Connection()


def legacy_data(data, master):
    cipher = Fernet(base64.urlsafe_b64encode(master))

    def protect(value):
        if isinstance(value, list):
            return [protect(item) for item in value]
        if isinstance(value, dict):
            return {name: 'enc:' + cipher.encrypt(item.encode()).decode('ascii')
                    if name in ('password', 'sqlite_key', 'key_passphrase') else protect(item)
                    for name, item in value.items()}
        return value

    return {'history': protect([data['profile']]), 'preferences': data['preferences'],
            'stages': data['stages'],
            'library_paths': {kind: [value] for kind, value in data['libraries'].items()}}


def make_legacy(path, data, master):
    with keyed(path, master) as db:
        db.execute('CREATE TABLE settings (name TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        db.execute('CREATE TABLE info (version INTEGER NOT NULL)')
        db.execute('INSERT INTO info VALUES (1)')
        db.executemany('INSERT INTO settings VALUES (?, ?)',
                       [(name, json.dumps(payload, ensure_ascii=False))
                        for name, payload in legacy_data(data, master).items()])
        db.commit()


def worker(args):
    payload = json.load(sys.stdin)
    directory = case_dir(Path(args.root), args.case, create=False)
    path = database_file(directory)
    if args.key_mode == 'native':
        backend = LabCredential(directory, _native_backend(), read_only=True)
    else:
        backend = ReadOnlyKey(payload['master'])
    buffered = io.StringIO()
    try:
        with redirect_stdout(buffered), redirect_stderr(buffered):
            observer = RekeyObserver(args.worker)
            with closing(Vault(directory=directory, backend=backend,
                               sqlcipher_module=observer)) as vault:
                validate_fixture(vault, payload['fixture'])
                master = bytes.fromhex(backend.get_password(SERVICE, str(path)))
                tokens = check_fernet(vault, master, payload['fixture'])
                version = vault.db.execute('SELECT version FROM info').fetchone()[0]
                needles = secret_encodings(secret_values(payload['fixture'])) + key_encodings(master) + tokens
    except Exception as exc:
        return {'ok': False, 'error': safe_error(exc)}
    return {'ok': True, 'pid': os.getpid(), 'version': version, 'rekey': observer.calls,
            'redacted': no_needles(buffered.getvalue().encode('utf-8'), needles)}


class Suite:
    def __init__(self, report, key_mode):
        self.report = report
        self.key_mode = key_mode
        self.mode = 'REAL' if key_mode == 'native' else 'MISTO (credencial em memória)'
        self.store = None
        self.credential_count = 0
        self.cleanup_errors = []
        self.home = None
        self.current = None
        self.master = None

    @contextmanager
    def scope(self, name):
        directory = case_dir(self.report.root, name)
        backend = LabCredential(directory, self.store)
        try:
            yield directory, backend
        finally:
            if backend.owned is not None:
                try:
                    backend.remove_owned()
                except Exception as exc:
                    self.cleanup_errors.append(f'{backend.service} / {backend.account} ({safe_error(exc)})')
                else:
                    self.credential_count += 1

    def vault(self, directory, backend, sqlcipher_module=None, *, recover_corrupt=False):
        database_file(directory)
        return Vault(directory=directory, backend=backend, sqlcipher_module=sqlcipher_module,
                     recover_corrupt=recover_corrupt)

    def open_child(self, path, data, master, stage='reopen'):
        payload = {'fixture': data}
        if self.key_mode != 'native':
            payload['master'] = master.hex()
        result = child(MODULE, '--worker', stage, '--root', path.parent.parent,
                       '--case', path.parent.name, '--key-mode', self.key_mode, data=payload)
        needles = secret_encodings(secret_values(data)) + key_encodings(master)
        check(no_needles(result.stdout + result.stderr, needles), 'Saída do subprocesso contém um segredo.')
        check(not has_token_pattern(result.stdout + result.stderr), 'Saída do subprocesso contém padrão de token Fernet.')
        if stage.startswith('exit-'):
            return result.returncode
        info = parse_child(result)
        check(result.returncode == 0 and info.get('ok') and info.get('redacted'),
              'O subprocesso não validou o cofre e os domínios Fernet.')
        check(info['pid'] != os.getpid() and info['version'] == 2, 'PID ou versão incompatível na reabertura.')
        return info['pid']

    def environment(self):
        with closing(driver().connect(':memory:')) as db:
            version = db.execute('PRAGMA cipher_version').fetchone()
        check(version and version[0], 'PRAGMA cipher_version vazio.')
        self.report.environment['sqlcipher'] = version[0]
        for package in ('sqlcipher3', 'cryptography', 'keyring', 'flet'):
            self.report.environment[package] = metadata.version(package)
        return f'PRAGMA cipher_version = {version[0]}.'

    def native_probe(self):
        try:
            self.store = _native_backend()
            check(type(self.store).__name__ == 'WinVaultKeyring', 'Backend diferente de WinVaultKeyring.')
            with self.scope('credential-probe') as (_, backend):
                check(backend.get_password(SERVICE, backend.account) is None, 'Conta de teste já presente.')
                value = secrets.token_hex(32)
                backend.set_password(SERVICE, backend.account, value)
                check(backend.get_password(SERVICE, backend.account) == value, 'Leitura nativa não confirmou a gravação.')
                backend.remove_owned()
            return f'WinVaultKeyring: criação, leitura e remoção exata verificadas. Serviço {backend.service}.'
        except (CheckFailed, Blocked):
            raise
        except Exception as exc:
            raise Blocked(f'WinVaultKeyring indisponível ({safe_error(exc)}).') from None

    def integrity(self, path, master):
        with keyed(path, derive_key(master, 'sqlcipher'), read_only=True) as db:
            use_hmac = db.execute('PRAGMA cipher_use_hmac').fetchone()
            check(use_hmac and str(use_hmac[0]).lower() in ('1', 'on'), 'HMAC do SQLCipher desabilitado.')
            mac = db.execute('PRAGMA cipher_integrity_check').fetchall()
            quick = db.execute('PRAGMA quick_check').fetchall()
        check(mac == [] and quick == [('ok',)], 'Verificações de integridade não passaram.')

    def modern(self, directory, backend):
        self.home = database_file(directory)
        self.current = fixture(directory)
        with closing(self.vault(directory, backend)) as vault:
            store_fixture(vault, self.current)
            validate_fixture(vault, self.current)
        raw = backend.get_password(SERVICE, backend.account)
        check(raw and len(raw) == 64, 'Chave gerada pelo Vault não foi persistida.')
        self.master = bytes.fromhex(raw)
        self.integrity(self.home, self.master)
        pid = self.open_child(self.home, self.current, self.master)
        return (f'Perfil, preferências, prompt e 4 categorias reabertos pelo PID {pid}. '
                f'quick_check=ok, HMAC ativo, cipher_integrity_check sem erros. SHA-256 {sha256(self.home)}. '
                f'Serviço de laboratório {backend.service}.')

    def hkdf(self):
        master, other_master = secrets.token_bytes(32), secrets.token_bytes(32)
        keys = [derive_key(master, name) for name in LABELS]
        check(len(set(keys)) == 4 and all(len(key) == 32 for key in keys), 'Separação ou tamanho inválido.')
        for label, expected in zip(LABELS, keys):
            check(derive_key(master, label) == expected and derive_key(other_master, label) != expected,
                  'HKDF falhou na comparação de entradas.')
        # Extrair/expandir com HMAC independente da API HKDF da aplicação.
        import hmac
        prk = hmac.digest(bytes(32), master, 'sha256')
        for label, expected in zip(LABELS, keys):
            context = b'AssistenteEngenhariaReversa/keystore/v2/' + label.encode('ascii')
            check(hmac.digest(prk, context + b'\x01', 'sha256') == expected, 'Rótulo ou etapa HKDF divergiu.')
        for inputs in ((master, 'unknown'), (master[:-1], 'sqlcipher')):
            try:
                derive_key(*inputs)
            except ValueError:
                continue
            raise CheckFailed('HKDF aceitou rótulo ou chave mestra inválida.')
        return '4 saídas de 32 bytes, comparação HMAC independente, mudança de contexto/chave e rejeição de entradas inválidas.'

    def encryption_at_rest(self, backend):
        path, master, data = self.home, self.master, self.current
        with closing(self.vault(path.parent, backend)) as vault:
            tokens = check_fernet(vault, master, data)
        needles = secret_encodings(secret_values(data)) + key_encodings(master) + tokens
        check(not path.read_bytes().startswith(SQLITE_HEADER), 'Cabeçalho SQLite comum no cofre.')
        check(no_needles(path.read_bytes(), needles), 'O arquivo bruto contém material sensível.')
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                db.execute('SELECT payload FROM settings').fetchall()
        except sqlite3.DatabaseError:
            pass
        else:
            raise CheckFailed('sqlite3 comum leu a configuração em modo somente leitura.')
        wrong = [secrets.token_bytes(32), *(derive_key(master, label) for label in LABELS[1:])]
        check(accepted(path, derive_key(master, 'sqlcipher')) == 2, 'Chave derivada esperada rejeitada.')
        check(all(accepted(path, key) is None for key in wrong), 'Uma chave incorreta abriu o arquivo.')
        return 'Cabeçalho cifrado; SQLite comum rejeitou leitura; 4 chaves incorretas rejeitadas; 7 tokens só autenticaram no domínio esperado.'

    def sidecars(self):
        directory = case_dir(self.report.root, 'journals')
        path = database_file(directory)
        shutil.copy2(self.home, path)
        key = derive_key(self.master, 'sqlcipher')
        needles = secret_encodings(secret_values(self.current)) + key_encodings(self.master)
        transient = marker()
        needles.extend(secret_encodings([transient]))
        names = []
        with keyed(path, key) as db:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute("UPDATE settings SET payload=? WHERE name='stages'", (json.dumps(transient),))
            journal = path.with_name(path.name + '-journal')
            check(journal.is_file() and journal.stat().st_size > 0, 'Journal DELETE não chegou a ser criado.')
            check(no_needles(journal.read_bytes(), needles), 'Material sensível encontrado no journal.')
            names.append(journal.name)
            db.rollback()
            check(db.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',), 'Não foi possível gerar WAL de laboratório.')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute("UPDATE settings SET payload=? WHERE name='stages'", (json.dumps(transient),))
            db.commit()
            for suffix in ('-wal', '-shm'):
                aux = path.with_name(path.name + suffix)
                check(aux.is_file() and aux.stat().st_size > 0, 'Arquivo auxiliar esperado ausente.')
                check(no_needles(aux.read_bytes(), needles), 'Material sensível encontrado em arquivo auxiliar.')
                names.append(aux.name)
        check(no_needles(path.read_bytes(), needles), 'Arquivo cifrado contém marcador após checkpoint.')
        moved = directory / 'handle-liberado.db'
        path.rename(moved)
        moved.rename(path)
        self.integrity(path, self.master)
        return 'Inspeção com arquivos auxiliares presentes: ' + ', '.join(names) + '. Renomeação após close e integridade confirmadas.'

    def clearing(self, backend):
        path = self.home
        key_before = backend.get_password(SERVICE, backend.account)
        with closing(self.vault(path.parent, backend)) as vault:
            vault.clear_history()
            rows = {row[0] for row in vault.db.execute('SELECT name FROM settings')}
            check(not rows & {'history', 'ssh_history', 'proxy_history', 'library_paths'},
                  'Entradas de histórico permaneceram na tabela settings.')
        with closing(self.vault(path.parent, backend)) as vault:
            check(not (vault.profiles() or vault.ssh_profiles() or vault.proxy_profiles()),
                  'Histórico foi recriado na inicialização.')
            check(vault.get('preferences') == self.current['preferences'], 'Preferências foram removidas com o histórico.')
        check(backend.get_password(SERVICE, backend.account) == key_before, 'A chave nativa mudou ao limpar o histórico.')
        return 'Linhas removidas da tabela; reabertura vazia; preferências e chave original mantidas.'

    def acl(self):
        results = []
        script = (
            "$security = Get-Acl -LiteralPath $env:DBRE_HOMOLOG_ACL_PATH -ErrorAction Stop; "
            "$security.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]) | "
            "Select-Object @{n='Sid';e={$_.IdentityReference.Value}}, "
            "@{n='Tipo';e={[string]$_.AccessControlType}}, IsInherited | ConvertTo-Json -Compress"
        )
        for path in (self.home.parent, self.home):
            result = subprocess.run(['icacls.exe', str(path)], capture_output=True, check=False, timeout=20)
            if result.returncode:
                raise Blocked(f'icacls falhou com saída {result.returncode}.')
            env = os.environ | {'DBRE_HOMOLOG_ACL_PATH': str(path)}
            shell = shutil.which('pwsh.exe') or shutil.which('powershell.exe')
            if not shell:
                raise Blocked('PowerShell indisponível para interpretar a DACL do arquivo.')
            acl = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', script],
                                 env=env, capture_output=True, check=False, timeout=20)
            if acl.returncode:
                raise Blocked(f'Get-Acl falhou com saída {acl.returncode}.')
            rules = json.loads(acl.stdout)
            results.append(rules if isinstance(rules, list) else [rules])
        disallowed = {'S-1-1-0', 'S-1-5-11', 'S-1-5-32-545'}
        check(not any(rule['Tipo'] == 'Allow' and rule['Sid'] in disallowed
                      for rules in results for rule in rules), 'ACL concedeu acesso direto a um grupo amplo.')
        counts = [sum(rule['IsInherited'] for rule in rules) for rules in results]
        totals = [len(rules) for rules in results]
        groups = sorted({rule['Sid'] for rules in results for rule in rules
                         if rule['Sid'] in ('S-1-5-18', 'S-1-5-32-544', 'S-1-3-4')})
        return (f'icacls e Get-Acl: pasta {counts[0]}/{totals[0]} e arquivo {counts[1]}/{totals[1]} ACEs herdadas; '
                f'SIDs conhecidos {", ".join(groups)}; nenhum Allow para Everyone, Authenticated Users ou Users.')

    def case_with_modern(self, name, probe):
        with self.scope(name) as (directory, backend):
            path = database_file(directory)
            data = fixture(directory)
            with closing(self.vault(directory, backend)) as vault:
                store_fixture(vault, data)
            master = bytes.fromhex(backend.get_password(SERVICE, backend.account))
            return probe(path, backend, data, master)

    def preserve(self, path, backend, data, master, fault):
        verifier = path.with_name(path.name + '.keycheck')
        check(verifier.is_file(), 'A base íntegra de laboratório precisa de um keycheck.')
        original_verifier = verifier.read_bytes()
        original_stat = path.stat()
        before = sha256(path)
        original = backend.get_password(SERVICE, backend.account)
        if fault == 'missing':
            backend.remove_owned()
            blocked_backend = backend
        elif fault == 'unavailable':
            blocked_backend = ReadOnlyKey(unavailable=True)
        else:
            blocked_backend = ReadOnlyKey(secrets.token_hex(32))
        needle = secret_encodings(secret_values(data)) + key_encodings(master)
        attempts = (False, True) if fault == 'wrong' else (False,)
        if fault == 'wrong':
            needle += key_encodings(bytes.fromhex(blocked_backend.key))
        for recovery in attempts:
            error = ''
            try:
                with closing(self.vault(path.parent, blocked_backend, recover_corrupt=recovery)) as vault:
                    error = f'Vault abriu com {len(vault.profiles())} perfis'
            except VaultUnavailable as exc:
                error = type(exc).__name__
                exception_text = traceback.format_exc().encode('utf-8')
                check(no_needles(exception_text, needle) and not has_token_pattern(exception_text),
                      'Exceção vazou material sensível.')
            after = sha256(path) if path.is_file() else 'ausente'
            quarantined = list(path.parent.glob('config.db.corrupt-*'))
            check(error == 'VaultUnavailable' and before == after and not quarantined,
                  f'recover_corrupt={recovery}, {error}, SHA-256 antes {before}, depois {after}, '
                  f'artefatos de quarentena {len(quarantined)}.')
            current_stat = path.stat()
            check((current_stat.st_dev, current_stat.st_ino) == (original_stat.st_dev, original_stat.st_ino)
                  and verifier.is_file() and verifier.read_bytes() == original_verifier,
                  'Arquivo ativo ou identidade do cofre foram substituídos.')
        if fault == 'missing':
            check(backend.get_password(SERVICE, backend.account) is None, 'A chave ausente foi gerada silenciosamente.')
            backend.set_password(SERVICE, backend.account, original)
        else:
            check(backend.get_password(SERVICE, backend.account) == original and blocked_backend.writes == 0,
                  'A chave original foi substituída ou houve tentativa de escrita.')
        with closing(self.vault(path.parent, backend)) as vault:
            validate_fixture(vault, data)
        return (f'VaultUnavailable em {len(attempts)} tentativa(s), recover_corrupt={attempts}. '
                f'SHA-256 antes {before}, depois {after}. Identidade preservada, sem quarentena. '
                'Credencial legítima reabriu o histórico.')

    def missing_driver(self, path, backend, data, master):
        before = sha256(path)
        real_import = __import__('importlib').import_module

        def import_without_cipher(name, *args, **kwargs):
            if name == 'sqlcipher3.dbapi2':
                raise ImportError('Indisponibilidade injetada do SQLCipher.')
            return real_import(name, *args, **kwargs)

        with patch('dbre.settings.importlib.import_module', side_effect=import_without_cipher):
            try:
                with closing(self.vault(path.parent, backend)):
                    raise CheckFailed('O cofre abriu sem SQLCipher.')
            except VaultUnavailable as exc:
                check('SQLCipher é obrigatório' in str(exc), 'Mensagem de dependência ausente não identificou SQLCipher.')
        check(sha256(path) == before, 'Ausência de SQLCipher alterou o cofre existente.')
        return f'ImportError injetado; VaultUnavailable e SHA-256 preservado ({before}).'

    def corruption(self, path, backend, data, master, *, invalid_json=False):
        key = derive_key(master, 'sqlcipher')
        self.integrity(path, master)
        verifier = path.with_name(path.name + '.keycheck')
        with closing(self.vault(path.parent, backend)) as vault:
            check(vault._verifier_matches(), 'O keycheck da amostra íntegra não autenticou.')
        native_before = backend.get_password(SERVICE, backend.account)
        original = sha256(path)
        if invalid_json:
            with keyed(path, key) as db:
                db.execute("UPDATE settings SET payload=? WHERE name='stages'", ('{',))
                db.commit()
            self.integrity(path, master)
        else:
            with keyed(path, key, read_only=True) as db:
                page_size = int(db.execute('PRAGMA cipher_page_size').fetchone()[0])
            check(path.stat().st_size >= page_size * 2, 'A base local precisa ter mais de uma página.')
            with path.open('r+b') as stream:
                stream.seek(-page_size + 32, os.SEEK_END)
                original_byte = stream.read(1)
                stream.seek(-1, os.SEEK_CUR)
                stream.write(bytes([original_byte[0] ^ 1]))
            with keyed(path, key, read_only=True) as db:
                mac_errors = db.execute('PRAGMA cipher_integrity_check').fetchall()
            check(len(mac_errors) == 1, 'A alteração de uma página não foi detectada pelo HMAC.')
        sidecar = path.with_name(path.name + '-shm')
        sidecar.write_bytes(b'dbre-lab-sidecar')
        originals = {item: item.read_bytes() for item in (path, sidecar, verifier)}
        before_stat = path.stat()
        before = sha256(path)
        try:
            with closing(self.vault(path.parent, backend, recover_corrupt=False)):
                raise CheckFailed('Abertura normal aceitou uma base corrompida.')
        except VaultUnavailable:
            needles = secret_encodings(secret_values(data)) + key_encodings(master)
            failure = traceback.format_exc().encode('utf-8')
            check(no_needles(failure, needles) and not has_token_pattern(failure),
                  'A abertura normal expôs material sensível.')
        check(not list(path.parent.glob('config.db.corrupt-*')),
              'A abertura normal moveu o cofre para quarentena.')
        check(all(item.is_file() and item.read_bytes() == content for item, content in originals.items()),
              'A abertura normal mudou os bytes do banco, sidecar ou verificador.')
        after = sha256(path)
        after_stat = path.stat()
        check(after == before and (after_stat.st_dev, after_stat.st_ino) == (before_stat.st_dev, before_stat.st_ino)
              and backend.get_password(SERVICE, backend.account) == native_before,
              'O cofre mudou de identidade durante a abertura normal.')
        with closing(self.vault(path.parent, backend, recover_corrupt=True)) as vault:
            check('quarentena' in vault.recovery_notice and not vault.profiles() and vault._verifier_matches(),
                  'Recuperação explícita não criou um novo cofre autenticado.')
            vault.put('recovery_probe', {'ok': True})
        quarantined = set(path.parent.glob('config.db.corrupt-*'))
        backups = [item for item in quarantined if not item.name.endswith(('-shm', '.keycheck'))]
        check(len(backups) == 1 and len(quarantined) == 3,
              'Quarentena não preservou exatamente banco, sidecar e keycheck.')
        backup = backups[0]
        check(sha256(backup) == before and all(
            backup.with_name(backup.name + item.name[len(path.name):]).read_bytes() == content
            for item, content in originals.items()
        ), 'A recuperação explícita alterou os bytes preservados.')
        check(backend.get_password(SERVICE, backend.account) == native_before,
              'Recuperação explícita mudou a credencial legítima.')
        with closing(self.vault(path.parent, backend)) as vault:
            check(vault.get('recovery_probe') == {'ok': True}, 'O novo cofre não pôde ser reaberto normalmente.')
        self.integrity(path, master)
        detail = 'JSON inválido com páginas autenticadas' if invalid_json else 'Falha HMAC em uma página'
        return (f'{detail}. SHA-256 íntegro inicial {original}. Abertura normal preservou caminho, '
                f'identidade e SHA-256 {after}. Recuperação autorizada preservou banco {sha256(backup)}, '
                f'keycheck e sidecar. Novo cofre reaberto, SHA-256 {sha256(path)}.')

    def token(self, path, backend, data, master):
        key = derive_key(master, 'sqlcipher')
        with keyed(path, key) as db:
            payload = json.loads(db.execute("SELECT payload FROM settings WHERE name='history'").fetchone()[0])
            old_token = payload[0]['password']
            token = bytearray(base64.urlsafe_b64decode(old_token[4:]))
            token[-1] ^= 1
            changed_token = base64.urlsafe_b64encode(token)
            payload[0]['password'] = 'enc:' + changed_token.decode('ascii')
            db.execute("UPDATE settings SET payload=? WHERE name='history'", (json.dumps(payload),))
            db.commit()
        before = sha256(path)
        self.integrity(path, master)
        try:
            with closing(self.vault(path.parent, backend)) as vault:
                vault.profiles()
        except VaultCorrupt:
            exception = traceback.format_exc().encode('utf-8')
            needles = (secret_encodings(secret_values(data)) + key_encodings(master)
                       + [old_token[4:].encode('ascii'), changed_token])
            check(no_needles(exception, needles), 'Traceback revelou material sensível.')
        else:
            raise CheckFailed('Token adulterado não foi rejeitado.')
        check(sha256(path) == before and not list(path.parent.glob('config.db.corrupt-*')),
              'A falha Fernet recriou ou mudou o banco de laboratório.')
        return f'HMAC das páginas válido, autenticação Fernet rejeitou, traceback sem marcadores/chaves/tokens; SHA-256 {before}.'

    def opaque_fields(self, path, backend, data, master):
        value = marker()
        extended = dict(data['profile'])
        auto_charset = extended.pop('auto_charset')
        extended['proxy'] = dict(extended['proxy']) | {'options': {'token': value}}
        with closing(self.vault(path.parent, backend)) as vault:
            vault.remember(Profile(**extended), auto_charset)
        with keyed(path, derive_key(master, 'sqlcipher')) as db:
            stored = db.execute("SELECT payload FROM settings WHERE name='proxy_history'").fetchone()[0]
            inline = db.execute("SELECT payload FROM settings WHERE name='history'").fetchone()[0]
            check(value not in stored and value not in inline,
                  'O payload interno do SQLCipher contém o marcador em texto puro.')
            records = json.loads(stored)
            protected = (records[0]['options'], json.loads(inline)[0]['proxy']['options'])
            for token in protected:
                check(isinstance(token, str) and token.startswith('encjson:'),
                      'Campo options precisa ser um token encjson autenticado.')
                for domain in (*LABELS, 'verifier'):
                    cipher = Fernet(base64.urlsafe_b64encode(derive_key(master, domain)))
                    try:
                        decoded = cipher.decrypt(token[8:].encode('ascii'))
                    except InvalidToken:
                        check(domain != 'proxy', 'A chave do proxy não autenticou options.')
                    else:
                        check(domain == 'proxy' and json.loads(decoded) == {'token': value},
                              'Domínio incorreto autenticou options ou o payload divergiu.')
        check(value.encode() not in path.read_bytes(), 'Marcador saiu da proteção em repouso do SQLCipher.')
        with closing(self.vault(path.parent, backend)) as vault:
            check(vault.proxy_profiles()[0]['options'] == {'token': value}
                  and vault.profiles()[0]['proxy']['options'] == {'token': value},
                  'API do cofre não restaurou as opções originais.')
            damaged = bytearray(base64.urlsafe_b64decode(protected[0][8:]))
            damaged[-1] ^= 1
            changed = base64.urlsafe_b64encode(damaged).decode('ascii')
            records[0]['options'] = 'encjson:' + changed
            vault.put('proxy_history', records)
            before = sha256(path)
            try:
                vault.proxy_profiles()
            except VaultCorrupt:
                failure = traceback.format_exc().encode('utf-8')
                needles = secret_encodings([value, changed, *(token[8:] for token in protected)])
                check(no_needles(failure, needles + key_encodings(master)),
                      'O diagnóstico de autenticação revelou material sensível.')
            else:
                raise CheckFailed('A API aceitou options adulterado.')
        check(sha256(path) == before and not list(path.parent.glob('config.db.corrupt-*')),
              'A rejeição de options adulterado mudou ou moveu o cofre.')
        return ('options em dois payloads encjson, sem marcador interno. Somente o domínio proxy '
                f'autenticou. API recuperou o conteúdo e rejeitou a adulteração. SHA-256 {before}.')

    def migrate(self, name, stage):
        with self.scope(name) as (directory, backend):
            path = database_file(directory)
            data = fixture(directory)
            master = secrets.token_bytes(32)
            backend.set_password(SERVICE, backend.account, master.hex())
            make_legacy(path, data, master)
            with keyed(path, master, read_only=True) as db:
                check(db.execute('PRAGMA quick_check').fetchall() == [('ok',)], 'Fixture v1 inválida.')
                check(db.execute('PRAGMA cipher_integrity_check').fetchall() == [], 'HMAC inválido na fixture v1.')
            check(accepted(path, master) == 1 and accepted(path, derive_key(master, 'sqlcipher')) is None,
                  'Chave ou versão incoerentes na base v1.')
            before = sha256(path)
            observer = RekeyObserver(stage)
            if stage.startswith('exit-'):
                code = self.open_child(path, data, master, stage)
                expected_key = master if stage == 'exit-before' else derive_key(master, 'sqlcipher')
                check(code == (71 if stage == 'exit-before' else 72) and accepted(path, expected_key) == 1,
                      'O processo não terminou no ponto previsto ou a versão intermediária divergiu.')
            elif stage.startswith('exception-'):
                try:
                    with closing(self.vault(directory, backend, observer)):
                        raise CheckFailed('A injeção de falha não interrompeu a migração.')
                except VaultUnavailable as exc:
                    check('originais restauradas' in str(exc), 'Falha de migração sem confirmação de restauração.')
                check(observer.calls == 1 and sha256(path) == before and accepted(path, master) == 1,
                      'A base v1 não foi restaurada byte a byte.')
            else:
                with closing(self.vault(directory, backend, observer)) as vault:
                    validate_fixture(vault, data)
                    check_fernet(vault, master, data)
                    check('Cópia criptografada' in vault.recovery_notice, 'Cópia não mencionada após migração.')
                check(observer.calls == 1, 'O fluxo não invocou exatamente um PRAGMA rekey.')
            backups = list(directory.glob('config.db.pre-hkdf-*'))
            check(len(backups) == 1 and sha256(backups[0]) == before, 'Cópia pré-HKDF não corresponde à origem.')
            backup = backups[0]
            backup_bytes = backup.read_bytes()
            check(not backup_bytes.startswith(SQLITE_HEADER) and accepted(backup, master) == 1,
                  'Backup pré-HKDF não confirmou criptografia/versão esperadas.')
            check(accepted(backup, derive_key(master, 'sqlcipher')) is None,
                  'Backup pré-HKDF aceitou chave da versão nova.')
            check(no_needles(backup_bytes, secret_encodings(secret_values(data)) + key_encodings(master)),
                  'Backup bruto contém marcador sensível.')
            pid = self.open_child(path, data, master)
            check(accepted(path, master) is None, 'Cofre migrado ainda abriu com a chave legada.')
            self.integrity(path, master)
            return (f'{stage}; v1 e backup SHA-256 {before}; v2 SHA-256 {sha256(path)}; '
                    f'PID {pid} reabriu com histórico autêntico e info.version=2.')

    def interrupt_native_rekey(self):
        with self.scope('interrupcao-journal') as (directory, backend):
            path = database_file(directory)
            data = fixture(directory)
            master = secrets.token_bytes(32)
            backend.set_password(SERVICE, backend.account, master.hex())
            make_legacy(path, data, master)
            with keyed(path, master) as db:
                db.execute('CREATE TABLE lab_pages (payload BLOB)')
                db.executemany('INSERT INTO lab_pages VALUES (zeroblob(?))',
                               [(1024 * 1024,)] * 48)
                db.commit()
            original_hash = sha256(path)
            journal = path.with_name('config.db-journal')
            check(not journal.exists(), 'Journal não deveria existir antes da migração de laboratório.')
            payload = {'fixture': data}
            if self.key_mode != 'native':
                payload['master'] = master.hex()
            args = [sys.executable, '-B', '-m', MODULE, '--worker', 'exit-after',
                    '--root', str(path.parent.parent), '--case', path.parent.name, '--key-mode', self.key_mode]
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as process:
                try:
                    process.stdin.write(json.dumps(payload).encode())
                    process.stdin.close()
                    process.stdin = None
                    deadline = time.monotonic() + 25
                    terminated = False
                    while process.poll() is None and time.monotonic() < deadline:
                        try:
                            size = journal.stat().st_size
                        except FileNotFoundError:
                            size = 0
                        if size > 8 * 1024 * 1024 and process.poll() is None:
                            process.kill()
                            terminated = True
                            break
                        time.sleep(0.002)
                finally:
                    if process.poll() is None:
                        process.kill()
                    out, err = process.communicate(timeout=10)
            needles = secret_encodings(secret_values(data)) + key_encodings(master)
            check(no_needles(out + err, needles) and not has_token_pattern(out + err),
                  'Saída do worker interrompido contém material sensível.')
            if not terminated or not journal.exists() or process.returncode == 72:
                raise Untested('Não foi possível confirmar simultaneamente o journal ativo e a interrupção antes do retorno do rekey.')
            journal_size = journal.stat().st_size
            check(no_needles(journal.read_bytes(), needles), 'Journal de rekey revelou material sensível.')
            if sha256(path) == original_hash:
                raise Untested('Journal observado, mas a amostra não confirmou escrita parcial no arquivo principal.')
            pid = self.open_child(path, data, master)
            self.integrity(path, master)
            with keyed(path, derive_key(master, 'sqlcipher'), read_only=True) as db:
                rows = db.execute('SELECT COUNT(*), SUM(length(payload)) FROM lab_pages').fetchone()
            check(rows == (48, 48 * 1024 * 1024), 'A recuperação perdeu páginas além das configurações.')
            check(any(sha256(backup) == original_hash for backup in directory.glob('config.db.pre-hkdf-*')),
                  'Nenhum backup pré-HKDF permaneceu idêntico à base antes da retomada.')
            return (f'Encerramento do PID {process.pid} com journal de {journal_size} bytes e alteração parcial no arquivo; '
                    f'PID {pid} recuperou os 48 MiB, histórico e v2. Backup original SHA-256 {original_hash}; '
                    f'v2 SHA-256 {sha256(path)}.')

    def concurrency(self, path, backend, data, master):
        ready = threading.Barrier(2, timeout=15)

        def write(worker_index):
            with closing(self.vault(path.parent, backend)) as vault:
                ready.wait()
                for item in range(15):
                    vault.put(f'lab-{worker_index}-{item}', [worker_index, item])

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(write, index) for index in range(2)]
            for task in tasks:
                task.result()
        with closing(self.vault(path.parent, backend)) as vault:
            for index in range(2):
                for item in range(15):
                    check(vault.get(f'lab-{index}-{item}') == [index, item], 'Uma escrita concorrente foi perdida.')
            validate_fixture(vault, data)
        self.integrity(path, master)
        pid = self.open_child(path, data, master)
        return f'Duas conexões e 30 transações de chaves distintas; PID {pid} reabriu.'

    def denied_directory(self):
        directory = case_dir(self.report.root, 'denied-write')
        account = subprocess.run(['whoami.exe', '/user', '/fo', 'csv', '/nh'], capture_output=True, check=False)
        import re
        match = re.search(rb'S-1-(?:\d+-)*\d+', account.stdout)
        if not match:
            raise Blocked('Não foi possível identificar o SID do processo para o teste de DACL.')
        sid = '*' + match.group().decode('ascii')
        options = {'capture_output': True, 'check': False, 'timeout': 20}
        rule = subprocess.run(['icacls.exe', str(directory), '/deny', sid + ':(WD,AD)'], **options)
        if rule.returncode:
            raise Blocked('icacls não permitiu negar criação de arquivos na pasta descartável.')
        backend = ReadOnlyKey(secrets.token_hex(32))
        try:
            try:
                with self.vault_context(directory, backend):
                    raise CheckFailed('O cofre abriu em diretório sem permissão de escrita.')
            except VaultUnavailable as exc:
                check('arquivo preservado' in str(exc), 'Falha de permissão sem diagnóstico do cofre.')
            check(not database_file(directory).exists(), 'O cenário deixou um banco parcial.')
        finally:
            reverted = subprocess.run(['icacls.exe', str(directory), '/remove:d', sid], **options)
            check(reverted.returncode == 0, 'Remoção da ACE de teste falhou no diretório descartável.')
        return 'DACL de teste impediu a criação; VaultUnavailable; arquivo inexistente; ACE temporária removida.'

    @contextmanager
    def vault_context(self, directory, backend):
        with closing(self.vault(directory, backend)) as vault:
            yield vault

    def execute(self):
        r = self.report
        r.run('B01 SQLCipher', 'REAL', self.environment)
        r.run('C01 HKDF', 'REAL', self.hkdf)
        if self.key_mode == 'native':
            r.run('B02 Windows Credential Manager', 'REAL', self.native_probe)
            if r.scenarios[-1].status != APPROVED:
                r.add('B03–D12 Casos com cofre', self.mode, BLOCKED, 'Credential Manager indisponível neste contexto.')
                self.finish_cleanup()
                return
        else:
            self.store = MemoryCredential()
            r.add('B02 Windows Credential Manager', 'REAL', UNTESTED, 'Execução específica com chave em memória.')
        if not r.environment.get('sqlcipher'):
            r.add('B03–D12 Casos com cofre', self.mode, BLOCKED, 'SQLCipher real indisponível.')
            self.finish_cleanup()
            return
        with self.scope('persistencia') as (directory, backend):
            r.run('B03 Persistência e integridade em outro processo', self.mode,
                  lambda: self.modern(directory, backend))
            if r.scenarios[-1].status == APPROVED:
                r.run('B04 Repouso, chaves erradas e Fernet', self.mode, lambda: self.encryption_at_rest(backend))
                r.run('B05 Journal, WAL, SHM e handles', 'REAL', self.sidecars)
                r.run('B06 DACL dos arquivos', 'REAL', self.acl)
                r.run('C02 Limpeza do histórico', self.mode, lambda: self.clearing(backend))
            else:
                for name in ('B04 Repouso e Fernet', 'B05 Arquivos auxiliares', 'B06 DACL', 'C02 Limpeza'):
                    r.add(name, self.mode, BLOCKED, 'A fixture persistida não foi validada.')
        r.run('C03 Opções sensíveis em encjson', self.mode, lambda: self.case_with_modern('opaque-fields', self.opaque_fields))
        for name, fault in (('D01 Cofre nativo indisponível', 'unavailable'),
                            ('D02 Credencial ausente', 'missing'), ('D03 Chave incorreta', 'wrong')):
            mode = self.mode if fault == 'missing' else 'MISTO (falha injetada na leitura)'
            r.run(name, mode, lambda: self.case_with_modern(
                fault, lambda *args: self.preserve(*args, fault)))
        r.run('D04 Corrupção física autenticável', self.mode, lambda: self.case_with_modern('physical-corruption', self.corruption))
        r.run('D05 JSON inválido autenticado', self.mode, lambda: self.case_with_modern(
            'invalid-json', lambda *args: self.corruption(*args, invalid_json=True)))
        r.run('D06 Token Fernet adulterado', self.mode, lambda: self.case_with_modern('invalid-token', self.token))
        for name, stage in (('D07 Migração v1 para v2', 'observe'),
                            ('D08 Restauração antes do rekey', 'exception-before'),
                            ('D09 Restauração após o rekey', 'exception-after'),
                            ('D10 Saída abrupta antes do rekey', 'exit-before'),
                            ('D11 Saída abrupta após o rekey', 'exit-after')):
            mode = self.mode if stage == 'observe' else 'MISTO (checkpoint injetado, arquivo e SQLCipher reais)'
            r.run(name, mode, lambda: self.migrate(stage, stage))
        r.run('D12 Interrupção dentro da chamada nativa rekey', self.mode, self.interrupt_native_rekey)
        r.run('D13 Concorrência de escritas independentes', self.mode,
              lambda: self.case_with_modern('concurrency', self.concurrency))
        r.run('E01 Ausência do módulo SQLCipher', 'MISTO (importação injetada)',
              lambda: self.case_with_modern('missing-driver', self.missing_driver))
        r.run('E02 Diretório com escrita negada', 'MISTO (DACL real e chave em memória)', self.denied_directory)
        self.finish_cleanup()

    def finish_cleanup(self):
        if self.cleanup_errors:
            self.report.add('Z01 Limpeza de credenciais', self.mode, FAILED, ' | '.join(self.cleanup_errors))
        else:
            self.report.add('Z01 Limpeza de credenciais', self.mode, APPROVED,
                            f'{self.credential_count} entradas removidas por serviço e conta exatos '
                            'nos blocos de limpeza; a ausência também foi verificada no cenário de sondagem.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key-mode', choices=('native', 'memory'), default='native')
    parser.add_argument('--worker', choices=('reopen', 'exit-before', 'exit-after'), help=argparse.SUPPRESS)
    parser.add_argument('--capture-worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--root', help=argparse.SUPPRESS)
    parser.add_argument('--case', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        result = worker(args)
        print(json.dumps(result))
        return int(not result['ok'])
    if args.root or args.case:
        parser.error('O runner cria seu próprio diretório temporário.')
    # SQLCipher e bibliotecas podem emitir diagnóstico nativo em stderr.
    # A sessão chamadora retém a saída do worker em memória e publica somente JSON.
    if not args.capture_worker:
        result = subprocess.run([sys.executable, '-B', '-m', MODULE, '--capture-worker',
                                 '--key-mode', args.key_mode], capture_output=True, check=False)
        output = parse_child(result)
        print(json.dumps(output, ensure_ascii=True))
        return result.returncode
    report = Report('cofre', make_root())
    Suite(report, args.key_mode).execute()
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
