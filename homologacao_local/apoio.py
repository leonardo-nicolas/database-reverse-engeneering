"""Infraestrutura para os runners voluntários. Nunca recebe um perfil externo."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile


APPROVED = 'APROVADO'
FAILED = 'FALHOU'
BLOCKED = 'BLOQUEADO'
UNTESTED = 'NÃO TESTADO'
ROOT_PATTERN = re.compile(r'dbre-homolog-[0-9a-f]{32}\Z')
CASE_PATTERN = re.compile(r'[a-z0-9][a-z0-9_-]*\Z')
ROOT_MARKER = '.dbre-homologacao'


class Blocked(RuntimeError):
    """Dependência ou recurso necessário indisponível."""


class CheckFailed(AssertionError):
    """Mensagem fixa e apta a ser incluída na evidência."""


class Untested(RuntimeError):
    """A execução não atingiu o ponto necessário para validar o cenário."""


def check(condition, message):
    if not condition:
        raise CheckFailed(message)


def safe_error(exc):
    """Extrai diagnóstico sem persistir str(exc), argumentos ou frames."""
    code = getattr(exc, 'winerror', None) or getattr(exc, 'sqlite_errorcode', None)
    if isinstance(code, int):
        return f'{type(exc).__name__}, código {code}'
    return type(exc).__name__


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def make_root():
    parent = Path(tempfile.gettempdir()).resolve(strict=True)
    root = parent / ('dbre-homolog-' + secrets.token_hex(16))
    root.mkdir(mode=0o700)
    (root / ROOT_MARKER).write_text(root.name, encoding='ascii')
    return verify_root(root)


def verify_root(value):
    root = Path(value)
    temp = Path(tempfile.gettempdir()).resolve(strict=True)
    if root.parent != temp or not ROOT_PATTERN.fullmatch(root.name):
        raise ValueError('O diretório deve ser exclusivo e filho direto de TEMP.')
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError('O diretório de laboratório é inválido ou redirecionado.')
    marker = root / ROOT_MARKER
    if marker.is_symlink() or not marker.is_file() or marker.read_text(encoding='ascii') != root.name:
        raise ValueError('O diretório não tem a marca de criação do runner.')
    return root


def case_dir(root, name, *, create=True):
    if not CASE_PATTERN.fullmatch(name):
        raise ValueError('Identificador de cenário inválido.')
    directory = verify_root(root) / name
    if create:
        directory.mkdir(mode=0o700)
    if directory.resolve(strict=True) != directory or not directory.is_dir():
        raise ValueError('O caminho do cenário foi redirecionado.')
    return directory


def database_file(directory):
    directory = case_dir(directory.parent, directory.name, create=False)
    path = directory / 'config.db'
    if path.resolve() != path or path.is_symlink():
        raise ValueError('O arquivo de laboratório foi redirecionado.')
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError('O arquivo de laboratório precisa ser regular e exclusivo.')
    return path


def child(module, *args, data=None, timeout=40):
    """Retém saída em memória. Segredos opcionais passam somente por stdin."""
    return subprocess.run(
        [sys.executable, '-B', '-m', module, *map(str, args)],
        input=json.dumps(data).encode() if data is not None else b'',
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=timeout,
    )


def parse_child(result):
    # A última linha é a resposta estruturada, gerada pelo próprio runner.
    lines = result.stdout.splitlines()
    if not lines:
        raise CheckFailed(f'Subprocesso sem resposta estruturada, saída {result.returncode}.')
    try:
        return json.loads(lines[-1])
    except (ValueError, TypeError):
        raise CheckFailed(f'Resposta inválida do subprocesso, saída {result.returncode}.') from None


@dataclass
class Scenario:
    id: str
    mode: str
    status: str
    evidence: str


class Report:
    def __init__(self, title, root):
        self.title = title
        self.root = verify_root(root)
        self.scenarios = []
        self.environment = {'python': sys.version.split()[0], 'executable': sys.executable}

    def add(self, name, mode, status, evidence):
        self.scenarios.append(Scenario(name, mode, status, evidence))

    def run(self, name, mode, probe):
        try:
            evidence = probe()
        except Blocked as exc:
            self.add(name, mode, BLOCKED, str(exc))
        except Untested as exc:
            self.add(name, mode, UNTESTED, str(exc))
        except CheckFailed as exc:
            self.add(name, mode, FAILED, str(exc))
        except Exception as exc:
            self.add(name, mode, FAILED, f'Falha sem diagnóstico específico ({safe_error(exc)}).')
        else:
            self.add(name, mode, APPROVED, evidence)

    def write(self):
        path = self.root / 'evidencias.json'
        path.write_text(json.dumps({
            'runner': self.title, 'perfil_temporario': str(self.root),
            'environment': self.environment, 'scenarios': [asdict(row) for row in self.scenarios],
        }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        return path

    def finish(self, *, optional_untested=()):
        path = self.write()
        print(json.dumps({'evidencias': str(path), 'resultados': {
            status: sum(row.status == status for row in self.scenarios)
            for status in (APPROVED, FAILED, BLOCKED, UNTESTED)
        }}, ensure_ascii=True), flush=True)
        return int(any(row.status != APPROVED and
                       not (row.status == UNTESTED and row.id in optional_untested)
                       for row in self.scenarios))


def native_pe(path):
    """Lê a máquina COFF do arquivo, sem executar a biblioteca."""
    with path.open('rb') as stream:
        if stream.read(2) != b'MZ':
            raise ValueError('Arquivo sem assinatura MZ.')
        stream.seek(60)
        stream.seek(int.from_bytes(stream.read(4), 'little'))
        if stream.read(4) != b'PE\0\0':
            raise ValueError('Arquivo sem assinatura PE.')
        machine = int.from_bytes(stream.read(2), 'little')
    return {0x014c: 'x86', 0x8664: 'x64', 0xaa64: 'ARM64'}.get(machine, f'0x{machine:04x}')
