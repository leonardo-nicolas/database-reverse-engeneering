"""Diagnósticos seguros: nunca repassar str(exc) bruto dos drivers para GUI/log.

A exceção original permanece disponível via encadeamento Python para
instrumentação depurada e conscientemente controlada, nunca na UI.
"""
from __future__ import annotations
import re

_SQLSTATE = re.compile(r'^[A-Z0-9]{5}$', re.ASCII)


def diagnostic_code(exc: Exception) -> str:
    """Aceita somente código estruturado curto, sem mensagens/segredos do driver."""
    for attr in ('sqlstate', 'sql_state', 'pgcode'):
        value = getattr(exc, attr, None)
        if isinstance(value, str) and _SQLSTATE.fullmatch(value.upper()):
            return value.upper()
    module = type(exc).__module__.lower()
    args = getattr(exc, 'args', ())
    if 'oracledb' in module:
        candidate = getattr(args[0], 'code', None) if args else getattr(exc, 'code', None)
        if isinstance(candidate, int) and 0 < candidate < 100000:
            return f'ORA-{candidate:05d}'
    if args and isinstance(args[0], str) and _SQLSTATE.fullmatch(args[0].upper()):
        return args[0].upper()
    return ''


def public_error(exc: Exception) -> str:
    """Somente mensagens fixas e códigos validados: não inclui host, SQL, senha."""
    from .optional_drivers import MissingDriver
    if isinstance(exc, MissingDriver):
        return 'Driver Python indisponível. Abra Configurações > Drivers Python para baixar ou diagnosticar.'
    code = diagnostic_code(exc)
    module = type(exc).__module__.lower()
    cls = type(exc).__name__.lower()
    if 'vault' in cls:
        label = ('Não foi possível acessar o cofre criptografado. '
                 'As configurações anteriores foram preservadas.')
    elif isinstance(exc, (PermissionError, FileNotFoundError, OSError)) and 'sql' not in module:
        label = 'Falha ao acessar arquivo ou recurso local.'
    elif any(m in module for m in ('pymysql', 'psycopg', 'mssql', 'pyodbc', 'fdb', 'firebird',
                                  'oracledb', 'ibm_db', 'paramiko', 'socks')):
        label = 'Falha no driver, na rede ou na autenticação.'
    elif isinstance(exc, (ValueError, TypeError, RuntimeError)):
        label = 'A operação foi recusada por validação ou falha de execução.'
    else:
        label = 'Não foi possível concluir a operação.'
    return label + (f' Código: {code}.' if code else '')
