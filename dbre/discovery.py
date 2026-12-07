"""Descoberta de bancos e seus charsets declarados, sem mutar dados.

A listagem é executada no banco administrativo/padrão. O banco final só
é aberto quando o usuário seleciona explicitamente uma das opções.
"""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from typing import Any

from .connectors import connect, query
from .model import Profile

DISCOVERABLE = frozenset({'sqlserver', 'mysql', 'mariadb', 'postgresql'})

@dataclass(frozen=True)
class DatabaseOption:
    name: str
    charset: str | None = None
    collation: str | None = None

SQL_DISCOVERY = {
    'sqlserver': """
        SELECT d.name AS Banco, d.collation_name AS CollationBanco,
            CASE WHEN COLLATIONPROPERTY(d.collation_name, 'CodePage') IS NOT NULL
                 THEN 'CP' + CONVERT(varchar(10), COLLATIONPROPERTY(d.collation_name, 'CodePage'))
                 ELSE NULL END AS CharsetBanco
        FROM sys.databases d
        WHERE d.state = 0 AND HAS_DBACCESS(d.name) = 1
        ORDER BY d.name
    """,
    'mysql': """
        SELECT SCHEMA_NAME AS Banco,
            DEFAULT_CHARACTER_SET_NAME AS CharsetBanco,
            DEFAULT_COLLATION_NAME AS CollationBanco
        FROM information_schema.SCHEMATA
        ORDER BY SCHEMA_NAME
    """,
    'postgresql': """
        SELECT datname AS "Banco", pg_encoding_to_char(encoding) AS "CharsetBanco",
               datcollate AS "CollationBanco"
        FROM pg_catalog.pg_database
        WHERE datallowconn AND NOT datistemplate
          AND has_database_privilege(datname, 'CONNECT')
        ORDER BY datname
    """,
}


def bootstrap_profile(profile: Profile, *, pg_db: str = 'postgres') -> Profile:
    """O probe nunca deve ser feito no banco final informado no formulário."""
    if profile.kind == 'sqlserver':
        return replace(profile, database='master', charset='')
    if profile.kind in ('mysql', 'mariadb'):
        return replace(profile, database='', charset='utf8mb4')
    if profile.kind == 'postgresql':
        return replace(profile, database=pg_db, charset='')
    raise ValueError('A listagem de bancos não se aplica a este SGBD.')


def discover_databases(profile: Profile) -> list[DatabaseOption]:
    if profile.kind not in DISCOVERABLE:
        raise ValueError('Este SGBD exige que o usuário informe o banco diretamente.')
    sql = SQL_DISCOVERY['mysql' if profile.kind == 'mariadb' else profile.kind]
    candidates = ['postgres', 'template1'] if profile.kind == 'postgresql' else [None]
    errors: list[Exception] = []
    rows: list[dict[str, Any]] | None = None
    for database in candidates:
        p = bootstrap_profile(profile, pg_db=database or 'postgres')
        try:
            conn = connect(p)
        except Exception as exc:
            from .optional_drivers import MissingDriver
            if isinstance(exc, MissingDriver):
                raise
            errors.append(exc)
            # Caso 'postgres' não exista ou CONNECT seja negado, tenta template1.
            continue
        try:
            rows = query(conn, sql)
            break
        except Exception as exc:
            errors.append(exc)
        finally:
            conn.close()
    if rows is None:
        raise RuntimeError('Não foi possível acessar o banco administrativo padrão. '
                           'Verifique credenciais/permissões ou disponibilidade. '
                           'Detalhe do último erro: ' + str(errors[-1] if errors else 'indisponível'))
    # Defensivo: nomes de cursor variam em caixa conforme driver/dialeto.
    def field(row: dict[str, Any], name: str):
        return next((v for k, v in row.items() if str(k).casefold() == name.casefold()), None)
    return [DatabaseOption(str(field(r, 'Banco')),
                           str(field(r, 'CharsetBanco')) if field(r, 'CharsetBanco') else None,
                           str(field(r, 'CollationBanco')) if field(r, 'CollationBanco') else None)
            for r in rows if field(r, 'Banco')]


def read_firebird_default_charset(profile: Profile) -> str | None:
    """Abre uma sessão curta com charset NONE para ler a definição do banco.

    Não copia NONE para a conexão final; esta usará o charset declarado.
    """
    if profile.kind not in ('firebird25','firebird3'):
        raise ValueError('Consulta exclusiva do Firebird.')
    conn = connect(replace(profile, charset='NONE'))
    try:
        rows = query(conn, 'SELECT RDB$CHARACTER_SET_NAME AS CHARSET_BANCO FROM RDB$DATABASE')
        value = rows[0].get('CHARSET_BANCO') if rows else None
        return str(value).strip() if value else None
    finally:
        conn.close()


def effective_charset(kind: str, *, use_default: bool, declared: str | None,
                      manual: str | None) -> str:
    """Não confunde charset de catálogo com codificação ajustável no driver."""
    if kind in ('sqlserver', 'oracle', 'db2', 'sqlite'):
        return ''  # Driver/engine gerenciam encoding; não criar configuração fictícia.
    if use_default:
        if not declared:
            raise ValueError('Charset padrão não identificado. Desmarque a opção automática '
                             'e informe manualmente um charset de conexão compatível.')
        return declared.strip()
    if not (manual or '').strip():
        raise ValueError('Informe o charset manual ou use o padrão declarado pelo banco.')
    return manual.strip()


SCHEMA_CAPABLE = frozenset({'oracle', 'sqlserver', 'postgresql', 'mysql', 'mariadb'})

SCHEMA_SQL = {
    'oracle': """SELECT DISTINCT OWNER AS "Schema" FROM ALL_OBJECTS
        WHERE OBJECT_TYPE IN ('TABLE','VIEW','MATERIALIZED VIEW','PROCEDURE',
              'FUNCTION','PACKAGE','PACKAGE BODY','TRIGGER','TYPE','TYPE BODY')
        ORDER BY OWNER""",
    'sqlserver': """SELECT DISTINCT s.name AS [Schema] FROM sys.schemas s
        JOIN sys.objects o ON o.schema_id=s.schema_id
        WHERE o.is_ms_shipped=0 ORDER BY s.name""",
    'postgresql': """SELECT n.nspname AS "Schema" FROM pg_catalog.pg_namespace n
        WHERE has_schema_privilege(n.oid,'USAGE')
        ORDER BY n.nspname""",
    'mysql': """SELECT SCHEMA_NAME AS `Schema` FROM information_schema.SCHEMATA
        ORDER BY SCHEMA_NAME""",
}
SCHEMA_SQL['mariadb'] = SCHEMA_SQL['mysql']


def list_schemas(conn, profile: Profile) -> list[str]:
    """Schemas visíveis à sessão. Não promete SELECT em todos os objetos."""
    if profile.kind not in SCHEMA_CAPABLE:
        return []
    rows=query(conn, SCHEMA_SQL[profile.kind])
    values=set()
    for row in rows:
        value=next((v for key,v in row.items() if str(key).casefold()=='schema'),None)
        if isinstance(value,str) and value:
            values.add(value)
    return sorted(values,key=str.casefold)


def discover_schemas(profile: Profile) -> list[str]:
    """Sessão própria: não altera o default schema nem a conexão de inventário."""
    if profile.kind not in SCHEMA_CAPABLE:
        return []
    conn=connect(profile)
    try:
        return list_schemas(conn,profile)
    finally:
        conn.close()
