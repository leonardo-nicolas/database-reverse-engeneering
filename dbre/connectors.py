"""Conexões DB-API com drivers instalados, sem persistir credenciais.

A aplicação NÃO expõe console SQL arbitrário. Somente queries geradas pelo catálogo.
"""
from __future__ import annotations
import importlib
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any
from .model import Profile
from .cancellation import current_controller

class MissingDriver(RuntimeError):
    pass


def require(module: str, pip: str):
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise MissingDriver(f'Driver obrigatório {pip} indisponível na instalação (módulo {module}); reinstale requirements.txt') from exc


# Os drivers nativos mantêm estado global no processo. Não fingir que uma
# nova seleção de arquivo muda uma biblioteca já carregada.
_firebird_clients: dict[str, str] = {}
_native_client_lock = threading.RLock()


def _prepare_firebird_client(driver, kind, library):
    from .native_updates import client_path_key, NativeLibraryError
    key = client_path_key(library)
    with _native_client_lock:
        if any(previous != key for previous in _firebird_clients.values()):
            raise NativeLibraryError('Cliente Firebird já carregado neste processo. Reinicie o assistente para selecionar outra biblioteca ou o padrão do driver.')
        if kind not in _firebird_clients:
            # API pública dos drivers: carrega uma vez, antes da conexão.
            if kind == 'firebird3' and library:
                driver.driver_config.fb_client_library.value = library
            driver.load_api(library or None)
            _firebird_clients[kind] = key


def _prepare_oracle_client(driver, thick, library):
    from .native_updates import NativeLibraryError
    with _native_client_lock:
        if thick:
            already_thick = not driver.is_thin_mode()
            try:
                # A API permite chamadas repetidas APENAS com os mesmos argumentos.
                driver.init_oracle_client(lib_dir=library or None)
            except Exception as exc:
                if already_thick or 'DPY-2019' in str(exc):
                    raise NativeLibraryError('Modo ou cliente Oracle já definido neste processo. Reinicie o assistente para trocar o cliente ou o modo Thin/Thick.') from None
                raise
        elif not driver.is_thin_mode():
            raise NativeLibraryError('Oracle Thick já ativo neste processo. Reinicie o assistente para utilizar Thin.')


def sqlite_open(p: Profile):
    if not p.database:
        raise ValueError('Selecione o arquivo SQLite.')
    path = Path(p.database).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f'Arquivo não encontrado: {path}')
    uri = f'{path.as_uri()}?mode=ro'
    if p.sqlite_encrypted:
        sqlcipher = None
        for name in ('sqlcipher3.dbapi2', 'pysqlcipher3.dbapi2'):
            try:
                sqlcipher = importlib.import_module(name)
                break
            except ImportError:
                pass
        if sqlcipher is None:
            raise MissingDriver('SQLite criptografado exige sqlcipher3 ou pysqlcipher3 compilado com SQLCipher.')
        if not p.sqlite_key:
            raise ValueError('Informe a chave do banco SQLite criptografado.')
        conn = sqlcipher.connect(uri, uri=True, timeout=20)
        # A API SQLCipher PRAGMA key não admite parâmetros DB-API. Escapar aspas no literal.
        key = p.sqlite_key.replace("'", "''")
        conn.execute("PRAGMA key = '" + key + "'")
    else:
        conn = sqlite3.connect(uri, uri=True, timeout=20)
    conn.execute('PRAGMA query_only = ON')
    try:
        conn.execute('SELECT name FROM sqlite_master LIMIT 1').fetchall()
    except Exception:
        conn.close()
        raise ValueError('Não foi possível abrir ou descriptografar o banco SQLite.') from None
    return conn


def _clean_conn_part(s: str) -> str:
    # Impede a injeção de novas propriedades ODBC/Db2 via ; ou caracteres de controle.
    if any(ch in s for ch in (';', '\x00', '\n', '\r')):
        raise ValueError('Parâmetro de conexão contém caractere reservado (; ou quebra de linha).')
    return s


def _sqlserver_protocol_incompatible(exc: Exception) -> bool:
    """Fallback só para TDS/protocolo do servidor CONFIRMADO, nunca TLS genérico.

    Prioriza classificação restritiva. SQLSTATE 08xxx, por si só, não prova TDS;
    texto de falha TLS com 'unsupported protocol version' é ambíguo.
    """
    msg = str(exc).lower()  # Somente classificação LOCAL, jamais exibir/logar.
    forbidden = ('tls', 'ssl', 'certificate', 'certificado', 'handshake',
                 'encrypt', 'encryption', 'login', 'password', 'credential',
                 'authentication', 'network', 'socket', 'timeout', 'timed out',
                 'connection refused', 'pre-login', 'prelogin', 'schannel',
                 'trustservercertificate')
    if any(word in msg for word in forbidden):
        return False
    patterns = ('unsupported tds', 'tds version not supported',
                'tds protocol version', 'tds protocol error', 'invalid tds token',
                'sql server version not supported', 'unsupported sql server version')
    return any(pattern in msg for pattern in patterns)


def _sqlserver_primary(p: Profile):
    """mssql-python é a ÚNICA via padrão, inclusive no bootstrap master."""
    mssql = require('mssql_python', 'mssql-python')
    if p.encryption not in ('yes', 'no', 'strict'):
        raise ValueError('Modo Encrypt inválido.')
    server = _clean_conn_part(p.host) + (f',{p.port}' if p.port else '')
    options = dict(
        server=server,
        database=_clean_conn_part(p.database),
        encrypt=p.encryption,
        trust_server_certificate='yes' if p.trust_server_certificate else 'no',
        app='Engenharia-Reversa',
    )
    if p.windows_auth:
        if os.name != 'nt':
            raise ValueError('Autenticação Windows integrada exige Windows nesta aplicação.')
        options['trusted_connection'] = 'yes'
    else:
        options.update(uid=p.user, pwd=p.password)
    # kwargs suportam senhas com ;, chaves e outros caracteres sem injeção de DSN.
    return mssql.connect(timeout=12, autocommit=True, **options)


def _sqlserver_legacy_fallback(p: Profile):
    """Exceção EXCLUSIVA: falha TDS com mssql-python + servidor <= SQL 2008 R2.

    ODBC só é importado neste ramo. Uma falha de certificado/login não autoriza
    fallback. A versão do servidor é conferida numa sessão temporária antes de
    permitir que o aplicativo use a conexão para ler os metadados.
    """
    pyodbc = require('pyodbc', 'pyodbc (somente fallback legado)')
    driver = _clean_conn_part(p.odbc_driver)
    server = _clean_conn_part(p.host) + (f',{p.port}' if p.port else '')
    database = _clean_conn_part(p.database)
    parts = [f'DRIVER={{{driver}}}', f'SERVER={server}', f'DATABASE={database}',
             f'Encrypt={p.encryption}',
             f'TrustServerCertificate={"yes" if p.trust_server_certificate else "no"}',
             'APP=Engenharia Reversa - legado']
    if p.windows_auth:
        parts.append('Trusted_Connection=yes')
    else:
        parts += [f'UID={{{p.user.replace("}", "}}")}}}',
                  f'PWD={{{p.password.replace("}", "}}")}}}']
    conn = pyodbc.connect(';'.join(parts) + ';', timeout=12, autocommit=True)
    try:
        cur = conn.cursor()
        try:
            cur.execute("SELECT CONVERT(varchar(128), SERVERPROPERTY('ProductVersion'))")
            row = cur.fetchone()
        finally:
            cur.close()
        raw_version = str(row[0]) if row and row[0] is not None else ''
        parts_version = raw_version.split('.')
        if len(parts_version) < 2 or not all(x.isdigit() for x in parts_version[:2]):
            raise RuntimeError('Não foi possível validar a versão do SQL Server legado.')
        major, minor = (int(x) for x in parts_version[:2])
        if not (0 < major < 10 or (major == 10 and minor <= 50)):
            raise RuntimeError(
                f'Fallback ODBC bloqueado: SQL Server {raw_version} não é 2008 R2 ou anterior. '
                'Corrija a conexão usando mssql-python.')
        return conn
    except Exception:
        conn.close()
        raise


def sqlserver_driver_name(conn: Any) -> str:
    """Nome do backend real para exibição, sem consultar credenciais."""
    module = type(getattr(conn, "_db_conn", conn)).__module__.lower()
    return ('pyodbc (fallback legado)' if 'pyodbc' in module
            else 'mssql-python')


def connect(p: Profile):
    # Mantém túnel ativo durante toda a vida da conexão, inclusive no bootstrap.
    from .tunnels import RouteSession, RoutedConnection, has_route
    if has_route(p):
        route = RouteSession(p)
        forwarded = route.open()
        try:
            native = _connect_direct(forwarded)
        except Exception:
            route.close()
            raise
        return RoutedConnection(native, route)
    return _connect_direct(p)


def _connect_direct(p: Profile):
    kind = p.kind.lower()
    if kind == 'sqlite':
        return sqlite_open(p)
    if kind == 'sqlserver':
        if not p.database:
            raise ValueError('Escolha um banco SQL Server antes da conexão final.')
        try:
            return _sqlserver_primary(p)
        except (MissingDriver, ValueError):
            raise
        except Exception as exc:
            if not p.allow_legacy_fallback or not _sqlserver_protocol_incompatible(exc):
                raise
            try:
                return _sqlserver_legacy_fallback(p)
            except Exception as fallback_exc:
                # SQLSTATE tem cinco caracteres padronizados e é seguro de
                # apresentar. Nunca propague a descrição bruta do driver.
                from .errors import diagnostic_code
                code = diagnostic_code(fallback_exc)
                detail = f' Código ODBC: {code}.' if code else ''
                safe_failure = RuntimeError(
                    'mssql-python apresentou possível incompatibilidade de protocolo. '
                    'O fallback legado falhou ou foi bloqueado na verificação da versão.'
                    + detail)
                # public_error usa SOMENTE códigos de cinco caracteres validados.
                # Essa propriedade evita que a GUI precise consultar a exceção
                # original, cujo texto pode conter usuário, host ou credenciais.
                if code:
                    safe_failure.sqlstate = code
                raise safe_failure from None
    if kind in ('mysql', 'mariadb'):
        pymysql = require('pymysql', 'PyMySQL')
        return pymysql.connect(host=p.host, port=p.port or 3306, user=p.user,
                               password=p.password, database=p.database or None,
                               charset=p.charset or 'utf8mb4', connect_timeout=12,
                               read_timeout=3600, autocommit=True)
    if kind == 'postgresql':
        if not p.database:
            raise ValueError('Escolha um banco PostgreSQL antes da conexão final.')
        psycopg2 = require('psycopg2', 'psycopg2-binary')
        c = psycopg2.connect(host=p.host, port=p.port or 5432, dbname=p.database,
                             user=p.user, password=p.password, connect_timeout=12)
        c.autocommit = True
        try:
            if p.charset:
                # Usar a codificação declarada pelo banco, não a collation.
                c.set_client_encoding(p.charset)
            c.set_session(readonly=True, autocommit=True)
            return c
        except Exception:
            c.close()
            raise
    if kind in ('firebird25', 'firebird3'):
        if not p.database:
            raise ValueError('Informe o alias ou caminho do banco Firebird.')
        if p.client_library and not Path(p.client_library).expanduser().is_file():
            raise FileNotFoundError('Biblioteca fbclient não encontrada: ' + p.client_library)
        if p.embedded and not p.client_library:
            raise ValueError('No modo embarcado informe a biblioteca/runtime correspondente à versão do Firebird.')
        dsn = (str(Path(p.database).expanduser().resolve()) if p.embedded
               else f'{p.host}/{p.port or 3050}:{p.database}')
        if kind == 'firebird3':
            fb = require('firebird.driver', 'firebird-driver')
            _prepare_firebird_client(fb,kind,p.client_library)
            return fb.connect(dsn, user=p.user or 'SYSDBA', password=p.password,
                              charset=p.charset or 'WIN1252')
        fdb = require('fdb', 'fdb')
        _prepare_firebird_client(fdb,kind,p.client_library)
        return fdb.connect(dsn=dsn, user=p.user or 'SYSDBA', password=p.password,
                           charset=p.charset or 'WIN1252', sql_dialect=p.sql_dialect,
                           fb_library_name=p.client_library or None)
    if kind == 'oracle':
        if not p.database:
            raise ValueError('Informe o serviço/nome do banco Oracle ou SID.')
        oracle = require('oracledb', 'oracledb')
        _prepare_oracle_client(oracle,p.oracle_thick,p.client_library)
        dsn = (oracle.makedsn(p.host, p.port or 1521, sid=p.database) if p.oracle_identifier=='sid'
               else oracle.makedsn(p.host, p.port or 1521, service_name=p.database))
        return oracle.connect(user=p.user, password=p.password, dsn=dsn)
    if kind == 'db2':
        if not p.database:
            raise ValueError('Informe o nome do banco/alias Db2.')
        ibm = require('ibm_db_dbi', 'ibm_db')
        dsn = ('DATABASE=' + _clean_conn_part(p.database) + ';HOSTNAME=' + _clean_conn_part(p.host)
               + ';PORT=' + str(p.port or 50000) + ';PROTOCOL=TCPIP;'
               + 'UID=' + _clean_conn_part(p.user) + ';PWD=' + _clean_conn_part(p.password) + ';')
        return ibm.connect(dsn, '', '')
    raise ValueError(f'SGBD não suportado: {kind}')


def normalize_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, bytes)):
        return value
    if isinstance(value, memoryview):
        return value.tobytes()
    if hasattr(value, 'read') and callable(value.read):
        try:
            return normalize_value(value.read())
        except Exception:
            return '[LOB INDISPONIVEL]'
    try:
        import datetime
        from decimal import Decimal
        if isinstance(value, (datetime.datetime, datetime.date, datetime.time, Decimal)):
            return str(value)
    except Exception:
        pass
    return str(value)


def query(conn, sql: str, *, on_row=None) -> list[dict[str, Any]]:
    """Leitura por lotes; callback permite transmitir linhas sem fetchall()."""
    controller, engine = current_controller()
    if controller:
        controller.check()
    cur = conn.cursor()
    try:
        if controller:
            controller.register(conn, cur, engine)
        cur.execute(sql)
        names = [d[0] for d in cur.description] if cur.description else []
        rows = []
        while names:
            batch = cur.fetchmany(128)
            if not batch:
                break
            for raw in batch:
                if controller:
                    controller.check()
                item = {name: normalize_value(v) for name, v in zip(names, raw)}
                if on_row is not None:
                    on_row(item)
                else:
                    rows.append(item)
        return rows
    finally:
        if controller:
            controller.clear_active(cur)
        cur.close()


def quote_name(kind: str, name: str) -> str:
    if kind == 'sqlserver':
        return '[' + name.replace(']', ']]') + ']'
    if kind in ('mysql', 'mariadb'):
        return '`' + name.replace('`', '``') + '`'
    return '"' + name.replace('"', '""') + '"'


def table_ref(kind: str, schema: str | None, table: str) -> str:
    parts = [quote_name(kind, schema)] if schema else []
    parts.append(quote_name(kind, table))
    return '.'.join(parts)
