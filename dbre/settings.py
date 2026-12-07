"""Cofre SQLCipher com chave-mestra no keyring nativo e domínios HKDF.

Chaves derivadas independentes para SQLCipher, credenciais do banco, SSH e proxy.
Históricos segregados e criptografados. Cofres antigos passam por migração
com cópia de segurança SQLCipher ainda criptografada, sem exportar plaintext.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import base64
import importlib
import json
import hashlib
import hmac
import os
from pathlib import Path
import secrets
import shutil
import sys
import threading
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from platformdirs import user_config_dir

from .app_info import SERVICE
from .saved_connections import ENTRY_ID, ENTRY_LABEL, HISTORIES, entry_id, identity, metadata, metadata_sql

SECRET_FIELDS = frozenset({
    'password', 'sqlite_key', 'key_passphrase', 'token', 'access_token',
    'refresh_token', 'client_secret', 'api_key', 'authorization',
    'auth_header', 'private_key', 'secret',
})
_BACKUP_SETTINGS = frozenset({'preferences', 'stages', 'library_paths'})


def _is_secret_field(key: str) -> bool:
    label = str(key).casefold()
    return (label in SECRET_FIELDS or
            label.endswith(('_password', '_passphrase', '_token', '_secret')))


def _needs_rehardening(item) -> bool:
    if isinstance(item, list):
        return any(_needs_rehardening(x) for x in item)
    if isinstance(item, dict):
        for key, value in item.items():
            if key == 'options' and isinstance(value, (dict, list)):
                return True
            if _is_secret_field(key) and value is not None and (
                    not isinstance(value, str) or not value.startswith('enc:')):
                return True
            if _needs_rehardening(value):
                return True
    return False

KEY_CONTEXT = b'AssistenteEngenhariaReversa/keystore/v2/'


class VaultUnavailable(RuntimeError):
    """Cofre nativo, SQLCipher ou migração indisponível; arquivo preservado."""


class VaultCorrupt(RuntimeError):
    """Banco com corrupção detectada após autenticação ou payload inválido."""


def derive_key(master: bytes, purpose: str) -> bytes:
    """HKDF-SHA256 com separação explícita de domínios e rótulos estáveis."""
    if len(master) != 32 or purpose not in ('sqlcipher', 'database', 'ssh', 'proxy', 'verifier'):
        raise ValueError('Chave mestra ou finalidade HKDF inválida.')
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=KEY_CONTEXT + purpose.encode('ascii')).derive(master)


def _native_backend():
    try:
        if sys.platform == 'win32':
            from keyring.backends.Windows import WinVaultKeyring
            return WinVaultKeyring()
        if sys.platform == 'darwin':
            from keyring.backends.macOS import Keyring
            return Keyring()
        if sys.platform.startswith('linux'):
            from keyring.backends.SecretService import Keyring
            return Keyring()
    except Exception as exc:
        raise VaultUnavailable('Cofre nativo indisponível; verifique o serviço do SO.') from exc
    raise VaultUnavailable(f'Cofre nativo não suportado: {sys.platform!r}.')


def _secure_path(path: Path):
    if path.is_symlink():
        raise VaultUnavailable('Arquivo do cofre não pode ser link simbólico.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != 'nt':
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass


class Vault:
    def __init__(self, directory=None, *, backend=None, sqlcipher_module=None, recover_corrupt=False,
                 read_only=False):
        self._lock = threading.RLock()
        self._read_only = read_only
        self._closed = False
        self.recovery_notice = ''
        self.path = Path(directory or user_config_dir(SERVICE, appauthor=False)).expanduser() / 'config.db'
        if read_only:
            if recover_corrupt or not self.path.is_file() or self.path.is_symlink():
                raise VaultUnavailable('A leitura exige um cofre existente e não permite recuperação.')
        else:
            _secure_path(self.path)
        self._backend = backend if backend is not None else _native_backend()
        self._account = str(self.path.resolve())
        try:
            raw = self._backend.get_password(SERVICE, self._account)
        except Exception as exc:
            raise VaultUnavailable('Falha no cofre de chaves do sistema.') from exc
        existed = self.path.exists()
        if not raw:
            if existed or read_only:
                raise VaultUnavailable('Chave nativa indisponível: configuração anterior preservada.')
            raw = secrets.token_hex(32)
            try:
                self._backend.set_password(SERVICE, self._account, raw)
                if self._backend.get_password(SERVICE, self._account) != raw:
                    raise VaultUnavailable('Chave nativa não pôde ser verificada.')
            except Exception as exc:
                raise VaultUnavailable('Não foi possível gravar a chave mestra nativa.') from exc
        if len(raw) != 64 or any(ch not in '0123456789abcdef' for ch in raw.lower()):
            raise VaultUnavailable('Chave mestra nativa inválida; arquivo preservado.')
        self._key = bytes.fromhex(raw)  # chave legada; nunca gravada no arquivo
        self._sqlcipher_key = derive_key(self._key, 'sqlcipher')
        self.fernet = Fernet(base64.urlsafe_b64encode(derive_key(self._key, 'database')))
        self.ssh_fernet = Fernet(base64.urlsafe_b64encode(derive_key(self._key, 'ssh')))
        self.proxy_fernet = Fernet(base64.urlsafe_b64encode(derive_key(self._key, 'proxy')))
        self._legacy_fernet = Fernet(base64.urlsafe_b64encode(self._key))
        try:
            self.driver = sqlcipher_module or importlib.import_module('sqlcipher3.dbapi2')
        except ImportError as exc:
            raise VaultUnavailable('SQLCipher é obrigatório; sqlite3 comum não é alternativa.') from exc
        # Marcador de identidade independente do arquivo SQLCipher. NÃO é chave,
        # senha, nem verificador de integridade das páginas. Serve exclusivamente
        # para provar que a chave-mestra nativa é a esperada para este perfil.
        # Cofres anteriores não possuem o marcador: na dúvida, preservar sempre.
        verifier_exists = self._verifier_path().exists()
        verified = self._verifier_matches() if verifier_exists else False
        if verifier_exists and not verified:
            raise VaultUnavailable('A chave nativa não corresponde ao cofre existente. Arquivo e credencial preservados.')
        if read_only:
            if not verified:
                raise VaultUnavailable('A leitura do perfil exige o verificador de chave existente.')
            self._open_read_only()
            return
        try:
            self._open_with_key(self._sqlcipher_key)
            self._upgrade_legacy_if_required()
            self._bootstrap_histories()
            self._reharden_saved_profiles()
            self._ensure_history_ids()
            self._write_verifier()
            return
        except Exception as modern_error:
            if isinstance(modern_error, VaultUnavailable):
                raise
            if not existed or not self._is_database_failure(modern_error):
                raise VaultUnavailable('Não foi possível abrir o cofre; arquivo preservado.') from modern_error
            # Recuperação SÓ quando explicitamente solicitada, com uma chave
            # previamente confirmada por marcador independente. Nunca confundir
            # "file is not a database" com corrupção por si só.
            if recover_corrupt and verified:
                self._quarantine()
                self._open_with_key(self._sqlcipher_key)
                self._bootstrap_histories()
                self._reharden_saved_profiles()
                self._ensure_history_ids()
                self._write_verifier()
                self.recovery_notice = ('Corrupção detectada com identidade de chave validada; '
                                        'arquivo antigo preservado em quarentena.')
                return

        # Formato legado só é migrado após autenticação REAL com a chave v1.
        # Duas falhas de abertura jamais autorizam trocar um cofre íntegro por
        # outro vazio. Esse era o defeito crítico D03 da homologação Windows.
        try:
            self._open_with_key(self._key)
        except Exception as legacy_error:
            raise VaultUnavailable(
                'Não foi possível autenticar o cofre com as chaves atual e legada. '
                'Arquivo original preservado, sem recriação nem quarentena. '
                'Confirme a chave do sistema operacional ou recupere de um backup.'
            ) from legacy_error
        self._migrate_legacy()
        self._bootstrap_histories()
        self._reharden_saved_profiles()
        self._ensure_history_ids()
        self._write_verifier()

    def _read_state(self):
        if any(self.path.with_name(self.path.name + ext).exists()
               for ext in ('-wal', '-journal', '-shm')):
            raise VaultUnavailable('O cofre em uso possui arquivos auxiliares de escrita.')
        info = self.path.stat()
        return info.st_size, info.st_mtime_ns, info.st_ino

    def _open_read_only(self):
        """Abre um v2 estável sem criar arquivo, credencial, journal ou migração."""
        self._snapshot_state = self._read_state()
        uri = self.path.resolve().as_uri() + '?mode=ro&immutable=1'
        db = self.driver.connect(uri, uri=True, check_same_thread=False, timeout=15)
        try:
            db.execute(f'''PRAGMA key = "x'{self._sqlcipher_key.hex()}'"''')
            if not db.execute('PRAGMA cipher_version').fetchone():
                raise VaultUnavailable('SQLCipher real obrigatório.')
            db.execute('PRAGMA query_only=ON')
            version = db.execute('SELECT MIN(version) FROM info').fetchone()[0]
            if version is None or version < 2:
                raise VaultUnavailable('A leitura sem migração exige um cofre HKDF v2.')
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise VaultUnavailable('A integridade do cofre não foi confirmada na abertura em leitura.')
            self._require_stable_snapshot()
        except Exception:
            db.close()
            raise
        self.db = db

    def _require_stable_snapshot(self):
        if self._read_state() != self._snapshot_state:
            raise VaultUnavailable('O cofre mudou durante a leitura.')

    def _reharden_saved_profiles(self):
        """Migração idempotente v2: campos livres antes não autenticados pelo Fernet."""
        for name, domain in (('history', 'database'), ('ssh_history', 'ssh'),
                             ('proxy_history', 'proxy')):
            stored = self.get(name, [])
            if _needs_rehardening(stored):
                plain = self._unprotect(stored, domain)
                self.put(name, self._protect(plain, domain))

    def _verifier_path(self) -> Path:
        return self.path.with_name(self.path.name + '.keycheck')

    def _verifier_tag(self) -> str:
        key = derive_key(self._key, 'verifier')
        message = b'sqlcipher-key-identity-v1\x00' + self._account.encode('utf-8')
        return 'v1:' + hmac.new(key, message, hashlib.sha256).hexdigest()

    def _verifier_matches(self) -> bool:
        try:
            stored = self._verifier_path().read_text(encoding='ascii').strip()
        except (OSError, UnicodeError):
            return False
        return hmac.compare_digest(stored, self._verifier_tag())

    def _write_verifier(self):
        """Grava verificador SEM alterar SQLCipher ou chaves Fernet já existentes."""
        target = self._verifier_path()
        if target.exists():
            if not self._verifier_matches():
                raise VaultUnavailable('Verificador do cofre incompatível. Configuração preservada.')
            return
        staging = target.with_name(target.name + '.' + secrets.token_hex(8) + '.tmp')
        try:
            staging.write_text(self._verifier_tag(), encoding='ascii')
            if os.name != 'nt':
                staging.chmod(0o600)
            # Instala somente após sucesso da autenticação SQLCipher.
            staging.replace(target)
        except OSError:
            # Não bloquear uso do banco já autenticado; sem marcador, qualquer
            # recuperação futura continuará conservadora e sem automatismos.
            self.recovery_notice = 'Verificador independente indisponível; recuperação automática desabilitada.'
        finally:
            try:
                staging.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _is_database_failure(exc: Exception) -> bool:
        message = str(exc).lower()
        return any(s in message for s in ('not a database', 'file is encrypted',
            'database disk image is malformed', 'malformed', 'quick_check',
            'cipher_integrity_check', 'hmac verification failed',
            'corrupt settings payload', 'file is not a database'))

    def _open_with_key(self, sqlcipher_key: bytes):
        db = self.driver.connect(str(self.path), check_same_thread=False, timeout=15)
        try:
            db.execute(f'''PRAGMA key = "x'{sqlcipher_key.hex()}'"''')
            if not db.execute('PRAGMA cipher_version').fetchone():
                raise VaultUnavailable('SQLCipher real obrigatório: cipher_version indisponível.')
            check = db.execute('PRAGMA quick_check').fetchone()
            if not check or str(check[0]).lower() != 'ok':
                raise VaultCorrupt('quick_check: '+str(check))
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA secure_delete=ON')
            db.execute('CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS info (version INTEGER NOT NULL)')
            db.execute('INSERT INTO info SELECT 2 WHERE NOT EXISTS (SELECT 1 FROM info)')
            for name, payload in db.execute('SELECT name,payload FROM settings').fetchall():
                try:
                    json.loads(payload)
                except (ValueError, TypeError) as exc:
                    raise VaultCorrupt('corrupt settings payload: '+str(name)) from exc
            db.commit()
            self.db = db
            if os.name != 'nt' and self.path.is_file():
                self.path.chmod(0o600)
        except Exception:
            db.close()
            raise

    def _backup_path(self, prefix: str) -> Path:
        suffix = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
        candidate = self.path.with_name(f'{self.path.name}.{prefix}-{suffix}')
        index = 1
        while candidate.exists():
            candidate = self.path.with_name(f'{self.path.name}.{prefix}-{suffix}-{index}')
            index += 1
        return candidate

    def _upgrade_legacy_if_required(self):
        """Recriptografa os segredos v1 apenas quando o banco indicar versão 1.

        A operação acontece em uma transação. Se o processo for interrompido,
        a próxima abertura com a chave v2 pode tentar novamente com segurança.
        """
        version = self.db.execute('SELECT MIN(version) FROM info').fetchone()[0]
        if version is None or version >= 2:
            return
        old_rows = self.db.execute('SELECT name,payload FROM settings').fetchall()
        rebuilt = [(name, json.dumps(self._protect(self._legacy_decode(json.loads(payload))),
                                     ensure_ascii=False, default=str))
                   for name, payload in old_rows]
        with self.db:
            for name, payload in rebuilt:
                self.db.execute('UPDATE settings SET payload=? WHERE name=?', (payload, name))
            self.db.execute('UPDATE info SET version=2')

    def _migrate_legacy(self):
        """Troca a chave SQLCipher e recriptografa segredos com backup cifrado.

        Faz REKEY primeiro. Assim, queda entre REKEY e a troca dos tokens
        mantém a marca version=1 e permite retomar a migração ao abrir.
        """
        backup = self._backup_path('pre-hkdf')
        self.db.close()
        shutil.copy2(self.path, backup)
        if os.name != 'nt':
            backup.chmod(0o600)
        try:
            self._open_with_key(self._key)
            self.db.execute(f'''PRAGMA rekey = "x'{self._sqlcipher_key.hex()}'"''')
            self.db.commit()
            self.db.close()
            self._open_with_key(self._sqlcipher_key)
            self._upgrade_legacy_if_required()
            for name in ('history', 'ssh_history', 'proxy_history'):
                self._unprotect(self.get(name, []))
            self.recovery_notice = ('Cofre anterior migrado para HKDF com chaves separadas. '
                                    f'Cópia criptografada preservada: {backup.name}')
        except Exception as exc:
            try:
                self.db.close()
            except Exception:
                pass
            try:
                shutil.copy2(backup, self.path)
            except Exception as restore_error:
                raise VaultUnavailable('Migração falhou; cópia criptografada original em '+str(backup)) from restore_error
            raise VaultUnavailable('Migração de chaves interrompida; configurações originais restauradas.') from exc

    def _quarantine(self):
        candidate = self._backup_path('corrupt')
        self.path.replace(candidate)
        for ext in ('-wal', '-shm', '-journal', '.keycheck'):
            sidecar = self.path.with_name(self.path.name + ext)
            if sidecar.exists() and not sidecar.is_symlink():
                sidecar.replace(candidate.with_name(candidate.name + ext))

    def get(self, name: str, default=None):
        if self._read_only and name in HISTORIES.values():
            raise VaultUnavailable('Use a projeção de metadados para ler históricos neste modo.')
        with self._lock:
            row = self.db.execute('SELECT payload FROM settings WHERE name=?', (name,)).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row[0])
            except (ValueError, TypeError) as exc:
                raise VaultCorrupt('Dados de configuração ilegíveis: '+name) from exc

    def put(self, name: str, value: Any):
        with self._lock:
            self._write_setting(name, value)
            self.db.commit()

    def _write_setting(self, name: str, value: Any):
        payload = json.dumps(value, ensure_ascii=False, default=str)
        self.db.execute('INSERT OR REPLACE INTO settings (name,payload) VALUES (?,?)', (name, payload))

    def delete(self, name: str):
        with self._lock:
            self.db.execute('DELETE FROM settings WHERE name=?', (name,))
            self.db.commit()

    def _cipher(self, domain: str):
        return {'database': self.fernet, 'ssh': self.ssh_fernet,
                'proxy': self.proxy_fernet}[domain]

    def _protect(self, item: Any, domain='database'):
        if isinstance(item, dict):
            result = {}
            for key, value in item.items():
                nested = 'ssh' if key == 'ssh_hops' else 'proxy' if key == 'proxy' else domain
                if key == 'options' and isinstance(value, (dict, list)):
                    # "options" é um campo extensível: protege o objeto TODO,
                    # pois não é possível antecipar nomes de futuros tokens.
                    blob = json.dumps(value, ensure_ascii=False, default=str).encode('utf-8')
                    result[key] = 'encjson:' + self._cipher(nested).encrypt(blob).decode('ascii')
                elif _is_secret_field(key) and value is not None:
                    result[key] = 'enc:' + self._cipher(domain).encrypt(str(value).encode('utf-8')).decode('ascii')
                else:
                    result[key] = self._protect(value, nested)
            return result
        if isinstance(item, list):
            return [self._protect(v, domain) for v in item]
        return item

    def _unprotect(self, item: Any, domain='database'):
        if isinstance(item, dict):
            result = {}
            for key, value in item.items():
                nested = 'ssh' if key == 'ssh_hops' else 'proxy' if key == 'proxy' else domain
                if key == 'options' and isinstance(value, str) and value.startswith('encjson:'):
                    try:
                        blob = self._cipher(nested).decrypt(value[8:].encode('ascii'))
                        result[key] = json.loads(blob.decode('utf-8'))
                    except (InvalidToken, ValueError, UnicodeError) as exc:
                        raise VaultCorrupt('Opções protegidas falharam na autenticação.') from exc
                elif _is_secret_field(key) and isinstance(value, str) and value.startswith('enc:'):
                    try:
                        result[key] = self._cipher(domain).decrypt(value[4:].encode('ascii')).decode('utf-8')
                    except (InvalidToken, ValueError, UnicodeError) as exc:
                        raise VaultCorrupt('Credencial não passou na autenticação criptográfica.') from exc
                else:
                    result[key] = self._unprotect(value, nested)
            return result
        if isinstance(item, list):
            return [self._unprotect(v, domain) for v in item]
        return item

    def _legacy_decode(self, item: Any):
        """Decodifica histórico v1 e migra dados previamente parciais.

        Um token inválido com prefixo enc: é erro, nunca tratado como senha em
        texto puro. Tokens sem prefixo são considerados legados somente se
        o Fernet validar criptograficamente o conteúdo.
        """
        if isinstance(item, dict):
            result = {}
            for key, value in item.items():
                if _is_secret_field(key) and isinstance(value, str):
                    token = value[4:] if value.startswith('enc:') else value
                    try:
                        result[key] = self._legacy_fernet.decrypt(token.encode('ascii')).decode('utf-8')
                    except (InvalidToken, UnicodeEncodeError) as exc:
                        if value.startswith('enc:'):
                            raise VaultUnavailable('Token legado inválido; backup original preservado.') from exc
                        result[key] = value
                else:
                    result[key] = self._legacy_decode(value)
            return result
        if isinstance(item, list):
            return [self._legacy_decode(value) for value in item]
        return item

    @contextmanager
    def _history_transaction(self):
        with self._lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                yield
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    @property
    def backup_writable(self) -> bool:
        return not self._read_only and not self._closed

    def backup_settings_snapshot(self) -> dict:
        """Lê somente as três persistências candidatas à projeção portátil."""
        with self._lock:
            if not self.backup_writable:
                raise VaultUnavailable('Backup exige cofre aberto para escrita.')
            rows = self.db.execute(
                "SELECT name, payload FROM settings WHERE name IN ('preferences','stages','library_paths')"
            ).fetchall()
        return {name: json.loads(payload) for name, payload in rows}

    def merge_backup_settings(self, merge, check_cancel):
        """Revalida e grava as configurações selecionadas em uma transação."""
        with self._lock:
            if not self.backup_writable:
                raise VaultUnavailable('Backup exige cofre aberto para escrita.')
            with self._history_transaction():
                check_cancel()
                writes, result = merge(self.backup_settings_snapshot())
                if not writes.keys() <= _BACKUP_SETTINGS:
                    raise ValueError('Persistência fora do escopo do backup portátil.')
                for name, value in writes.items():
                    check_cancel()
                    self._write_setting(name, value)
                check_cancel()
        return result

    def _ensure_history_ids(self):
        with self._history_transaction():
            for category, name in HISTORIES.items():
                records = self.get(name, [])
                missing = [i for i, record in enumerate(records) if not record.get(ENTRY_ID)]
                if missing:
                    for i in missing:
                        records[i][ENTRY_ID] = entry_id(category, i, records[i])
                    self._write_setting(name, records)

    def saved_connections(self, category: str) -> list[dict]:
        """Lista metadados sem autenticar nem devolver tokens Fernet."""
        return [entry for _, entry in self._history_metadata(category)]

    def _history_metadata(self, category: str) -> list[tuple[int, dict]]:
        with self._lock:
            if self._read_only:
                self._require_stable_snapshot()
            rows = self.db.execute(metadata_sql(category), (HISTORIES[category],)).fetchall()
            if self._read_only:
                self._require_stable_snapshot()
        return [(index, metadata(category, index, json.loads(payload))) for index, payload in rows]

    def _history_index(self, category: str, records: list[dict], saved_id: str) -> int | None:
        return next((i for i, record in enumerate(records)
                     if entry_id(category, i, record) == saved_id), None)

    def saved_profile(self, category: str, saved_id: str, *, expected: dict | None = None,
                      include_secrets: bool = True) -> dict | None:
        """Autentica e devolve apenas o perfil que corresponde ao identificador."""
        if self._read_only:
            if expected is None:
                raise VaultUnavailable('Confirme os metadados do perfil antes de autenticar seus segredos.')
            with self._lock:
                for index, item in self._history_metadata(category):
                    if item['id'] == saved_id:
                        if item != expected:
                            raise VaultUnavailable('Os metadados do perfil mudaram.')
                        row = self.db.execute(
                            'SELECT entry.value FROM settings JOIN json_each(settings.payload) AS entry '
                            'WHERE settings.name = ? AND entry.key = ?', (HISTORIES[category], index),
                        ).fetchone()
                        self._require_stable_snapshot()
                        if row is None:
                            raise VaultUnavailable('O perfil conferido não está mais disponível.')
                        record = json.loads(row[0])
                        if metadata(category, index, record) != item:
                            raise VaultUnavailable('O registro não coincide com os metadados conferidos.')
                        return self._decode_history(record, category, include_secrets=include_secrets)
            return None
        records = self.get(HISTORIES[category], [])
        index = self._history_index(category, records, saved_id)
        if index is not None:
            return self._decode_history(records[index], category, include_secrets=include_secrets)
        return None

    @staticmethod
    def _strip_history_secrets(value):
        if isinstance(value, dict):
            return {k: Vault._strip_history_secrets(v) for k, v in value.items()
                    if not _is_secret_field(k) and k != 'options'}
        if isinstance(value, list):
            return [Vault._strip_history_secrets(item) for item in value]
        return value

    def _decode_history(self, record: dict, category: str, *, include_secrets: bool = True) -> dict:
        data = {k: v for k, v in record.items() if k not in (ENTRY_ID, ENTRY_LABEL)}
        return self._unprotect(data, category) if include_secrets else self._strip_history_secrets(data)

    def rename_saved_connection(self, category: str, saved_id: str, label: str) -> bool:
        label = label.strip()
        if len(label) > 100 or (label and not label.isprintable()):
            raise ValueError('O nome deve ter até 100 caracteres visíveis.')
        name = HISTORIES[category]
        with self._history_transaction():
            records = self.get(name, [])
            index = self._history_index(category, records, saved_id)
            if index is None:
                return False
            records[index][ENTRY_LABEL] = label
            self._write_setting(name, records)
        return True

    @staticmethod
    def route_without_saved_secret(category: str, profile: dict, deleted: dict) -> dict:
        """Mantém a rota técnica e retira só o material salvo da identidade removida."""
        def scrub(route):
            if identity(category, route) != identity(category, deleted):
                return route
            return Vault._strip_history_secrets(route)

        if category == 'ssh':
            return dict(profile, ssh_hops=[scrub(hop) for hop in profile.get('ssh_hops') or []])
        if category == 'proxy' and profile.get('proxy'):
            return dict(profile, proxy=scrub(profile['proxy']))
        return profile

    def delete_saved_connection(self, category: str, saved_id: str) -> bool:
        name = HISTORIES[category]
        with self._history_transaction():
            records = self.get(name, [])
            index = self._history_index(category, records, saved_id)
            if index is None:
                return False
            deleted = records.pop(index)
            self._write_setting(name, records)
            if category == 'database':
                if self.get('last_connection_id', saved_id if index == 0 else None) == saved_id:
                    self._write_setting('last_connection_id', None)
            else:
                profiles = self.get('history', [])
                updated = [self.route_without_saved_secret(category, profile, deleted) for profile in profiles]
                if updated != profiles:
                    self._write_setting('history', updated)
        return True

    def _remember_saved(self, category: str, record: dict):
        name = HISTORIES[category]
        key = identity(category, record)
        with self._history_transaction():
            previous = self.get(name, [])
            # Preserva nome e identificador quando a mesma identidade se autentica de novo.
            remaining = []
            existing = None
            for index, item in enumerate(previous):
                if identity(category, item) == key and existing is None:
                    existing = item
                    record[ENTRY_ID] = entry_id(category, index, item)
                    record[ENTRY_LABEL] = item.get(ENTRY_LABEL, '')
                else:
                    remaining.append(item)
            if existing is None:
                record[ENTRY_ID] = secrets.token_hex(16)
            self._write_setting(name, [record] + remaining[:199])
            if category == 'database':
                self._write_setting('last_connection_id', record[ENTRY_ID])

    def _remember_route(self, domain: str, route: dict):
        if not route.get('host') or not route.get('user') and domain == 'ssh':
            return
        self._remember_saved(domain, self._protect(dict(route), domain))

    def remember_ssh(self, hop: dict):
        self._remember_route('ssh', hop)
        key_path = str(hop.get('key_file') or '').strip()
        if key_path:
            self.remember_library('ssh_key', key_path)

    def remember_proxy(self, proxy: dict):
        if (proxy.get('kind') or 'none') != 'none':
            self._remember_route('proxy', proxy)

    def ssh_profiles(self):
        return [self._decode_history(item, 'ssh') for item in self.get('ssh_history', [])]

    def proxy_profiles(self):
        return [self._decode_history(item, 'proxy') for item in self.get('proxy_history', [])]

    def remember_library(self, kind: str, path: str):
        """Histórico de caminhos/nomes por driver, sem exigir DLL em outros SGBDs."""
        if kind not in ('firebird', 'oracle', 'sqlserver_odbc', 'ssh_key'):
            raise ValueError('Tipo de biblioteca desconhecido.')
        path = str(path or '').strip()
        if not path:
            return
        saved = self.get('library_paths', {})
        old = [v for v in saved.get(kind, []) if v.casefold() != path.casefold()]
        saved[kind] = [path] + old[:99]
        self.put('library_paths', saved)

    def library_paths(self, kind: str) -> list[str]:
        return list(self.get('library_paths', {}).get(kind, []))

    def remember(self, profile, auto_charset: bool):
        data = asdict(profile)
        data['auto_charset'] = bool(auto_charset)
        self._remember_saved('database', self._protect(data))
        for hop in data.get('ssh_hops', []):
            self.remember_ssh(hop)
        self.remember_proxy(data.get('proxy') or {})
        if data.get('client_library'):
            self.remember_library('firebird' if data['kind'].startswith('firebird') else 'oracle', data['client_library'])
        if data['kind'] == 'sqlserver' and data.get('odbc_driver'):
            self.remember_library('sqlserver_odbc', data['odbc_driver'])

    def _bootstrap_histories(self):
        """Indexa históricos v1 de rotas já validadas, sem pedir novos logins.

        Executa só uma vez para não recriar credenciais após limpeza manual.
        """
        if self.get('route_histories_bootstrapped', False):
            return
        for profile in self.profiles():
            for hop in profile.get('ssh_hops', []):
                self.remember_ssh(hop)
            self.remember_proxy(profile.get('proxy') or {})
            kind = profile.get('kind') or ''
            library = profile.get('client_library') or ''
            if library and (kind.startswith('firebird') or kind == 'oracle'):
                self.remember_library('firebird' if kind.startswith('firebird') else 'oracle', library)
            if kind == 'sqlserver' and profile.get('odbc_driver'):
                self.remember_library('sqlserver_odbc', profile['odbc_driver'])
        self.put('route_histories_bootstrapped', True)

    def profiles(self):
        return [self._decode_history(profile, 'database') for profile in self.get('history', [])]

    def clear_history(self):
        """Apaga histórico de conexão, credenciais independentes e caminhos."""
        with self._history_transaction():
            for name in (*HISTORIES.values(), 'library_paths', 'route_histories_bootstrapped'):
                self.db.execute('DELETE FROM settings WHERE name=?', (name,))
            self._write_setting('last_connection_id', None)

    def close(self):
        with self._lock:
            self.db.close()
            self._closed = True
