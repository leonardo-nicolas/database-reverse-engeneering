"""Projeção, análise, publicação atômica e mesclagem de backups portáteis."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading
from time import perf_counter
import unicodedata

from .backup_format import (
    EXTENSION, MAX_BYTES, ODBC_DRIVERS, PREFERENCES, BackupData,
    BackupError, PublicPrompt, decode_backup, encode_backup, prompt_body, prompt_key,
    valid_preference, validate_payload, validate_prompt,
)
from .settings import VaultUnavailable

ODBC_HISTORY_LIMIT = 100
_ODBC_NAMES = {name.casefold(): name for name in ODBC_DRIVERS}
_AUDIT_LOCK = threading.Lock()


@dataclass(frozen=True, repr=False)
class PromptReview:
    position: int
    candidate: PublicPrompt | None
    # Local-only values: never include these in BackupData, the checksum or logs.
    local_title: str | None = None
    local_body: str | None = None
    rejection: str | None = None


@dataclass(frozen=True, repr=False)
class ExportReview:
    preferences: tuple[tuple[str, str | int], ...]
    odbc_drivers: tuple[str, ...]
    prompts: tuple[PromptReview, ...]
    omitted: int
    missing_preferences: tuple[str, ...] = ()
    invalid_preferences: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExportResult:
    preferences: int
    odbc_drivers: int
    prompts: int


@dataclass(frozen=True)
class RestoreItem:
    section: str
    source: int
    status: str
    replacement: int | None = None


@dataclass(frozen=True, repr=False)
class RestorePlan:
    data: BackupData
    items: tuple[RestoreItem, ...]
    revision: str
    driver_slots: int

    def count(self, status: str) -> int:
        return sum(item.status == status for item in self.items)


@dataclass(frozen=True, repr=False)
class RestoreResult:
    preferences: tuple[tuple[str, str | int], ...]
    stages: list | None
    driver_hints: list | None
    applied: int
    duplicates: int
    ignored_conflicts: int


class _SafeAuditHandler(RotatingFileHandler):
    def handleError(self, record):
        # logging.Handler normalmente escreve a exceção original no stderr.
        raise OSError('Auditoria indisponível.')


def _write_audit(path: Path, operation: str, code: str, counts: dict, elapsed: float) -> None:
    try:
        with _AUDIT_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = _SafeAuditHandler(path, maxBytes=256 * 1024, backupCount=2, encoding='utf-8')
            try:
                formatter = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
                handler.setFormatter(formatter)
                count_text = ' '.join(f'{key}={value:d}' for key, value in sorted(counts.items()))
                message = f'{operation} resultado={code} duração_ms={round(elapsed * 1000)} {count_text}'.rstrip()
                severity = logging.INFO if code == 'OK' and not (
                    counts.get('omitidos') or counts.get('rejeitados') or counts.get('conflitos')
                ) else logging.WARNING
                handler.handle(logging.LogRecord('dbre.backup', severity, '', 0, message, (), None))
            finally:
                handler.close()
    except OSError:
        # O commit e a publicação já concluídos independem do arquivo de auditoria.
        if sys.stderr is not None:
            try:
                print(f'backup_portatil operação={operation} resultado={code} auditoria=INDISPONIVEL',
                      file=sys.stderr)
            except OSError:
                pass


def _cancel_if_requested(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise BackupError('CANCELADO')


def _normalize_driver(value: str) -> str:
    return value.strip().casefold()


def _split_snapshot(snapshot: dict) -> tuple[dict, list, dict, list]:
    prefs = snapshot.get('preferences', {})
    stages = snapshot.get('stages', [])
    libraries = snapshot.get('library_paths', {})
    if type(prefs) is not dict or type(stages) is not list or type(libraries) is not dict:
        raise BackupError('PERSISTENCIA')
    drivers = libraries.get('sqlserver_odbc', [])
    if type(drivers) is not list:
        raise BackupError('PERSISTENCIA')
    return prefs, stages, libraries, drivers


def _revision(snapshot: dict) -> str:
    # Identificador de concorrência local, nunca serializado no backup ou no log.
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode('ascii')).hexdigest()


def _export_review(snapshot: dict, cancel) -> ExportReview:
    prefs, stages, _, drivers = _split_snapshot(snapshot)
    preferences = tuple((name, prefs[name]) for name in PREFERENCES
                        if name in prefs and valid_preference(name, prefs[name]))
    odbc = tuple(dict.fromkeys(_ODBC_NAMES[_normalize_driver(name)] for name in drivers
                               if type(name) is str and _normalize_driver(name) in _ODBC_NAMES))
    omitted = len(prefs) - len(preferences) + len(drivers) - len(odbc)
    prompts = []
    for index, stage in enumerate(stages, start=2):
        _cancel_if_requested(cancel)
        candidate = None
        title = body = None
        rejection = None
        if type(stage) is dict:
            raw_title, raw_body = stage.get('title'), stage.get('body')
            title = raw_title if type(raw_title) is str else None
            body = raw_body if type(raw_body) is str else None
            try:
                candidate = validate_prompt(title, body)
            except BackupError as exc:
                rejection = exc.code
                if exc.code != 'REVISAO':
                    omitted += 1
        else:
            rejection = 'TEXTO'
            omitted += 1
        prompts.append(PromptReview(index, candidate, title, body, rejection))
    missing = tuple(name for name in PREFERENCES if name not in prefs)
    invalid = tuple(name for name in PREFERENCES if name in prefs and not valid_preference(name, prefs[name]))
    return ExportReview(preferences, odbc, tuple(prompts), omitted, missing, invalid)


def _plan(data: BackupData, snapshot: dict) -> RestorePlan:
    prefs, stages, _, drivers = _split_snapshot(snapshot)
    items = []
    for index, (name, value) in enumerate(data.preferences):
        if name not in prefs:
            items.append(RestoreItem('preferences', index, 'new'))
        elif valid_preference(name, prefs[name]) and prefs[name] == value:
            items.append(RestoreItem('preferences', index, 'duplicate'))
        else:
            items.append(RestoreItem('preferences', index, 'conflict', index))
    known_drivers = {_normalize_driver(name) for name in drivers if type(name) is str}
    slots = max(0, ODBC_HISTORY_LIMIT - len(drivers))
    for index, name in enumerate(data.odbc_drivers):
        status = 'duplicate' if _normalize_driver(name) in known_drivers else 'new' if slots else 'rejected'
        items.append(RestoreItem('odbc_drivers', index, status))

    by_title: dict[str, list[int]] = {}
    for index, stage in enumerate(stages):
        if isinstance(stage, dict) and isinstance(stage.get('title'), str):
            by_title.setdefault(prompt_key(stage['title']), []).append(index)
    for index, prompt in enumerate(data.prompts):
        matches = by_title.get(prompt_key(prompt.title), [])
        if any(isinstance(stages[i].get('body'), str)
               and prompt_body(stages[i]['body']) == prompt_body(prompt.body) for i in matches):
            items.append(RestoreItem('prompts', index, 'duplicate'))
        elif not matches:
            items.append(RestoreItem('prompts', index, 'new'))
        else:
            replacement = None
            if len(matches) == 1:
                local = stages[matches[0]]
                try:
                    validate_prompt(local.get('title'), local.get('body'), allow_review=True)
                except BackupError:
                    pass  # Não oferece substituir uma etapa que a política não pode mostrar.
                else:
                    replacement = matches[0]
            items.append(RestoreItem('prompts', index, 'conflict', replacement))
    return RestorePlan(data, tuple(items), _revision(snapshot), slots)


def _merge(plan: RestorePlan, snapshot: dict, selected: set[int], replacements: set[int]):
    current = _plan(plan.data, snapshot)
    if current.revision != plan.revision or current.items != plan.items:
        raise BackupError('PLANO_DESATUALIZADO')
    if any(current.items[index].status != 'conflict' or current.items[index].replacement is None
           for index in replacements):
        raise BackupError('SELECAO')

    prefs, stages, libraries, drivers = _split_snapshot(snapshot)
    preference_changes = []
    appended_stages = []
    stage_changed = False
    new_drivers = []
    applied = 0
    for index, item in enumerate(current.items):
        if index not in selected or (item.status != 'new' and index not in replacements):
            continue
        if item.section == 'preferences':
            preference_changes.append(current.data.preferences[item.source])
        elif item.section == 'odbc_drivers':
            new_drivers.append(current.data.odbc_drivers[item.source])
        else:
            prompt = current.data.prompts[item.source]
            record = {'title': prompt.title, 'body': prompt.body}
            if item.replacement is None:
                appended_stages.append(record)
            else:
                # Chaves locais desconhecidas e a posição original são preservadas.
                stages[item.replacement].update(record)
                stage_changed = True
        applied += 1

    if len(new_drivers) > current.driver_slots:
        raise BackupError('LIMITE_LOCAL')
    writes = {}
    if preference_changes:
        prefs.update(preference_changes)
        writes['preferences'] = prefs
    if new_drivers:
        drivers.extend(new_drivers)
        libraries['sqlserver_odbc'] = drivers
        writes['library_paths'] = libraries
    if stage_changed or appended_stages:
        stages.extend(appended_stages)
        writes['stages'] = stages
    return writes, RestoreResult(
        tuple(preference_changes), writes.get('stages'), drivers if new_drivers else None,
        applied, current.count('duplicate'), current.count('conflict') - len(replacements),
    )


def _filename(value: str) -> str:
    if (type(value) is not str or not value or len(value) > 100 or value != value.strip()
            or not re.fullmatch(r'[\w .-]+', value) or value.startswith('.') or value.endswith('.')):
        raise BackupError('NOME_ARQUIVO')
    stem = unicodedata.normalize('NFKC', value.split('.')[0]).strip().casefold()
    if re.fullmatch(r'con|aux|prn|nul|(?:com|lpt)[0-9]', stem):
        raise BackupError('NOME_ARQUIVO')
    return value if value.casefold().endswith('.' + EXTENSION) else f'{value}.{EXTENSION}'


def _publish(path: Path, content: bytes, cancel) -> None:
    """Publica apenas um arquivo completo, sem substituir um destino existente."""
    _cancel_if_requested(cancel)
    if os.path.lexists(path):
        raise BackupError('ARQUIVO_EXISTENTE')
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.dbre-backup-', suffix='.tmp',
                                         delete=False) as temp:
            staged = Path(temp.name)
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
        # Confirm bytes on disk before exposing the final name.
        if _read(staged) != content:
            raise BackupError('INTEGRIDADE')
        _cancel_if_requested(cancel)
        if os.name == 'nt':
            os.rename(staged, path)  # No Windows, falha se o destino já existe.
        else:
            os.link(staged, path)  # No POSIX, cria o nome final atomicamente e sem sobrescrever.
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def _read(path: Path) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise BackupError('ARQUIVO')
    if info.st_size > MAX_BYTES:
        raise BackupError('LIMITE')
    with path.open('rb') as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise BackupError('ARQUIVO')
        return file.read(MAX_BYTES + 1)


class PortableBackup:
    def __init__(self, vault, *, log_path: Path | None = None):
        self.vault = vault
        self.log_path = log_path if log_path is not None else (
            vault.path.parent / 'PosInstalacao' / 'backup_portatil.log' if vault is not None else None
        )

    def _require_vault(self) -> None:
        if self.vault is None or not self.vault.backup_writable:
            raise BackupError('COFRE_INDISPONIVEL')

    @contextmanager
    def _operation(self, operation):
        started = perf_counter()
        counts = {}
        status = 'OK'
        try:
            self._require_vault()
            yield counts
        except BackupError as exc:
            status = exc.code
            raise
        except (OSError, VaultUnavailable) as exc:
            if isinstance(exc, VaultUnavailable):
                status = 'COFRE_INDISPONIVEL'
            elif isinstance(exc, FileExistsError):
                status = 'ARQUIVO_EXISTENTE'
            elif isinstance(exc, PermissionError):
                status = 'PERMISSAO'
            else:
                status = 'ESPACO' if exc.errno == errno.ENOSPC else 'ARQUIVO'
            raise BackupError(status) from None
        except Exception as exc:
            status = 'ESPACO' if getattr(exc, 'sqlite_errorcode', None) == 13 else 'PERSISTENCIA'
            raise BackupError(status) from None
        finally:
            if self.log_path is not None:
                _write_audit(self.log_path, operation, status, counts, perf_counter() - started)

    def prepare_export(self, cancel=None) -> ExportReview:
        with self._operation('preparar_exportacao') as counts:
            review = _export_review(self.vault.backup_settings_snapshot(), cancel)
            _cancel_if_requested(cancel)
            counts.update(preferencias=len(review.preferences), drivers=len(review.odbc_drivers),
                          prompts=len(review.prompts),
                          sinalizados=sum(item.rejection == 'REVISAO' for item in review.prompts),
                          omitidos=review.omitted)
            return review

    def export(self, directory: Path, filename: str, data: BackupData, cancel=None, *, approved_reviews=()) -> ExportResult:
        with self._operation('publicar_backup') as counts:
            _cancel_if_requested(cancel)
            content, clean = encode_backup(data, approved_reviews=approved_reviews)
            # Verify the actual serialized representation before atomic publication.
            decoded = decode_backup(content)
            if decoded != clean:
                raise BackupError('INTEGRIDADE')
            _publish(Path(directory) / _filename(filename), content, cancel)
            result = ExportResult(len(decoded.preferences), len(decoded.odbc_drivers), len(decoded.prompts))
            counts.update(preferencias=result.preferences, drivers=result.odbc_drivers, prompts=result.prompts)
            return result

    def analyze(self, path: Path, cancel=None) -> RestorePlan:
        with self._operation('analisar_backup') as counts:
            _cancel_if_requested(cancel)
            counts['rejeitados'] = 1
            data = decode_backup(_read(Path(path)))
            plan = _plan(data, self.vault.backup_settings_snapshot())
            _cancel_if_requested(cancel)
            counts.update(novos=plan.count('new'), duplicados=plan.count('duplicate'),
                          conflitos=plan.count('conflict'), rejeitados=plan.count('rejected'))
            return plan

    def restore(self, plan: RestorePlan, selected, replacements=(), cancel=None) -> RestoreResult:
        with self._operation('restaurar_backup') as counts:
            _cancel_if_requested(cancel)
            selected, replacements = tuple(selected), tuple(replacements)
            if any(type(i) is not int or not 0 <= i < len(plan.items) for i in (*selected, *replacements)):
                raise BackupError('SELECAO')
            selected, replacements = set(selected), set(replacements)
            if not replacements <= selected:
                raise BackupError('SELECAO')
            # Entradas externas já foram validadas na análise. A aplicação valida novamente
            # e recalcula identidades e conflitos sob o mesmo lock que protege o commit.
            if validate_payload(plan.data.payload(), allow_review=True) != plan.data:
                raise BackupError('FORMATO')

            def merge(snapshot):
                return _merge(plan, snapshot, selected, replacements)

            result = self.vault.merge_backup_settings(merge, lambda: _cancel_if_requested(cancel))
            counts.update(aplicados=result.applied, duplicados=result.duplicates,
                          conflitos=result.ignored_conflicts, rejeitados=plan.count('rejected'))
            return result
