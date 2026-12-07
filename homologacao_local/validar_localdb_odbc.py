"""Homologa SQL Server e ODBC somente em uma instância LocalDB de propriedade do runner."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from decimal import Decimal
from importlib import metadata
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
import traceback
from unittest.mock import patch
from zipfile import ZipFile

from dbre import connectors, service
from dbre.cancellation import CancellationController, InventoryCancelled, active_controller
from dbre.exports import export_bundle
from dbre.model import KINDS, Profile
from dbre.prompts import first_stage
from dbre.self_contained import export_self_contained

from .apoio import (
    APPROVED, BLOCKED, UNTESTED, Blocked, CheckFailed, Report, check,
    make_root, native_pe, safe_error, sha256,
)

ODBC_DRIVERS = ('ODBC Driver 17 for SQL Server', 'ODBC Driver 18 for SQL Server')
PIPE_PATTERN = re.compile(r'np:\\\\\.\\pipe\\LOCALDB#[a-zA-Z0-9]+\\tsql\\query', re.I)
INSTANCE_PATTERN = re.compile(r'ER_HOMOLOG_[0-9a-f]{32}\Z')
LAB_TEXT = 'Ação 漢字'
DDL = (
    'CREATE TABLE dbo.QAParent (id int NOT NULL CONSTRAINT QA_PK PRIMARY KEY, '
    'nome nvarchar(64) NOT NULL CONSTRAINT QA_UQ UNIQUE)',
    'CREATE TABLE dbo.QAChild (id int NOT NULL CONSTRAINT QA_Child_PK PRIMARY KEY, '
    'parent_id int NOT NULL CONSTRAINT QA_FK REFERENCES dbo.QAParent(id), '
    'unidades int NOT NULL CONSTRAINT QA_DF DEFAULT (2), total AS (unidades * 3) PERSISTED, '
    'texto nvarchar(64) NULL)',
    'CREATE INDEX QA_IX ON dbo.QAChild (parent_id) INCLUDE (unidades)',
    'CREATE VIEW dbo.QAView AS' + '\n' +
    'SELECT c.id, p.nome, c.total FROM dbo.QAChild c JOIN dbo.QAParent p ON p.id=c.parent_id',
    'CREATE PROCEDURE dbo.QAProc AS' + '\n' + 'SELECT COUNT(*) AS total FROM dbo.QAChild',
    'CREATE FUNCTION dbo.QAFn(@v int) RETURNS int AS' + '\n' + 'BEGIN RETURN @v + 1; END',
    'CREATE TRIGGER dbo.QATrigger ON dbo.QAChild AFTER INSERT AS' + '\n' + 'BEGIN SET NOCOUNT ON; END',
    "EXEC sys.sp_addextendedproperty @name=N'MS_Description', @value=N'Inventário laboratório'",
    "EXEC sys.sp_addextendedproperty @name=N'MS_Description', @value=N'Texto ação 漢字', "
    "@level0type=N'SCHEMA', @level0name=N'dbo', @level1type=N'TABLE', @level1name=N'QAChild', "
    "@level2type=N'COLUMN', @level2name=N'texto'",
)


def sqlstate(exc):
    first = getattr(exc, 'sqlstate', None) or (exc.args[0] if exc.args else None)
    if isinstance(first, str) and re.fullmatch(r'[0-9A-Z]{5}', first):
        return first
    match = re.search(r'\[([0-9A-Z]{5})\]', str(exc))
    return match[1] if match else 'indefinido'


def diagnostic(exc):
    message = str(exc).casefold()
    flags = {
        'named-pipe': ('named pipes', 'named pipe', 'provedor de pipes'),
        'TLS': ('ssl', 'certificate', 'certificado', 'tls'),
        'autenticação': ('login failed', 'falha de logon', 'sspi context'),
        'LocalDB': ('localdb', 'local database runtime'),
        'timeout': ('timeout', 'tempo limite'),
        'acesso negado': ('access is denied', 'access denied', 'acesso negado'),
        'configuração/endpoint': ('server is not found', 'server was not found', 'invalid connection',
                                 'specified sql server', 'servidor n\u00e3o foi encontrado'),
    }
    groups = [label for label, phrases in flags.items() if any(phrase in message for phrase in phrases)]
    code = getattr(exc, 'native_error', None)
    if code is None:
        match = re.search(r'\((\d{1,6})\)\s*\(SQLDriverConnect\)', str(exc))
        code = int(match[1]) if match else None
    native = f', código nativo {code}' if isinstance(code, int) else ''
    return f'{safe_error(exc)}, SQLSTATE {sqlstate(exc)}{native}, indicadores {", ".join(groups) or "nenhum"}'


def one(conn, sql, *params):
    with closing(conn.cursor()) as cur:
        cur.execute(sql, params) if params else cur.execute(sql)
        return tuple(cur.fetchone())


def run_sql(conn, sql, *params):
    with closing(conn.cursor()) as cur:
        cur.execute(sql, params) if params else cur.execute(sql)


def verify_local(conn, database):
    info = one(conn, """
        SELECT CONVERT(varchar(32), SERVERPROPERTY('ProductVersion')), DB_NAME(),
          CONVERT(int, SERVERPROPERTY('IsLocalDB')), auth_scheme, net_transport
        FROM sys.dm_exec_connections WHERE session_id=@@SPID
    """)
    version, current, is_local, auth, transport = info
    check(current == database and is_local == 1, 'Endpoint não comprovou ser o banco LocalDB solicitado.')
    check(auth in ('NTLM', 'KERBEROS', 'NEGOTIATE'), 'Sessão não comprovou autenticação integrada.')
    check(transport in ('Named pipe', 'Shared memory'), 'Transporte da sessão não é local.')
    return version, auth, transport


def sample(conn):
    actual = one(conn, 'SELECT CAST(? AS nvarchar(64)), CAST(12.340 AS decimal(9,3)), CAST(NULL AS int), CAST(1 AS bit)', LAB_TEXT)
    check(actual == (LAB_TEXT, Decimal('12.340'), None, True), 'Unicode, decimal, NULL ou bit divergiram.')
    return actual


class LocalDB:
    def __init__(self, report):
        self.report = report
        self.util = shutil.which('SqlLocalDB.exe')
        identity = secrets.token_hex(16)
        self.name = 'ER_HOMOLOG_' + identity
        self.database = 'ER_QA_' + identity
        self.initial = set()
        self.created = False
        self.db_created = False
        self.pipe = None
        self.setup = None
        self.route = None
        self.catalog = {}
        self.reference = {}
        self.version = None

    def cli(self, *args):
        return subprocess.run([self.util, *args], capture_output=True, check=False, timeout=55)

    @staticmethod
    def output(result):
        return (result.stdout + result.stderr).decode('oem', errors='replace')

    def instances(self):
        result = self.cli('info')
        if result.returncode != 0:
            raise Blocked(f'SqlLocalDB info falhou, saída {result.returncode}.')
        return {line.strip() for line in self.output(result).splitlines() if line.strip()}

    def owned_info(self):
        check(INSTANCE_PATTERN.fullmatch(self.name) and self.name not in self.initial
              and self.name in self.instances(), 'Instância temporária não pôde ser confirmada.')
        result = self.cli('info', self.name)
        check(result.returncode == 0 and self.name in self.output(result), 'Identidade LocalDB não confirmada.')
        return self.output(result)

    def create(self):
        if not self.util:
            raise Blocked('SqlLocalDB.exe não encontrado no PATH.')
        self.initial = self.instances()
        versions = self.cli('versions')
        self.report.environment['localdb_cli'] = str(Path(self.util).resolve())
        self.report.environment['localdb_pe'] = native_pe(Path(self.util))
        self.report.environment['localdb_versions'] = self.output(versions).strip()
        self.report.environment['localdb_instances_preexistentes'] = len(self.initial)
        check(self.name not in self.initial and INSTANCE_PATTERN.fullmatch(self.name),
              'Nome de laboratório não é exclusivo.')
        result = self.cli('create', self.name)
        self.created = self.name in self.instances()
        if result.returncode or not self.created:
            raise Blocked(f'Criação isolada recusada, saída {result.returncode}.')
        self.owned_info()
        result = self.cli('start', self.name)
        if result.returncode:
            raise Blocked(f'LocalDB não iniciou a instância exclusiva, saída {result.returncode}.')
        match = PIPE_PATTERN.search(self.owned_info())
        check(match, 'LocalDB não informou um pipe local no formato esperado.')
        self.pipe = match.group()
        self.report.environment.update(instance=self.name, pipe=self.pipe, database=self.database)
        return f'{self.name} iniciada; pipe {self.pipe}; {len(self.initial)} instâncias preexistentes.'

    def profile(self, database, host=None, **kwargs):
        check(self.created and self.pipe and database in ('master', self.database),
              'Destino SQL Server fora da instância descartável.')
        host = host or self.pipe
        check(host in (self.pipe, '(localdb)\\' + self.name), 'Endereço fora da instância descartável.')
        return Profile(kind='sqlserver', host=host, database=database, windows_auth=True,
                       trust_server_certificate=True, **kwargs)

    def pyodbc(self, driver, database, host=None, *, encrypt='yes'):
        import pyodbc
        p = self.profile(database, host)
        check(driver in ODBC_DRIVERS and encrypt in ('yes', 'no'),
              'Driver ODBC ou opção de criptografia fora do cenário controlado.')
        return pyodbc.connect(f'DRIVER={{{driver}}};SERVER={p.host};DATABASE={database};'
                              f'Trusted_Connection=yes;Encrypt={encrypt};TrustServerCertificate=yes;',
                              autocommit=True, timeout=8)

    def odbc_probe(self, driver, address, *, encrypt='yes'):
        import pyodbc
        if driver not in pyodbc.drivers():
            raise Blocked(f'{driver} não registrado para o Python em execução.')
        try:
            with closing(self.pyodbc(driver, 'master', address, encrypt=encrypt)) as conn:
                version, auth, transport = verify_local(conn, 'master')
                banner = one(conn, 'SELECT @@VERSION')[0]
                check(version in banner, 'SELECT @@VERSION diverge de ProductVersion.')
                sample(conn)
                odbc_version = conn.getinfo(pyodbc.SQL_DRIVER_VER)
                dll = conn.getinfo(pyodbc.SQL_DRIVER_NAME)
        except pyodbc.Error as exc:
            raise Blocked(f'Conexão local ODBC indisponível ({diagnostic(exc)}).') from None
        self.version = version
        if self.setup is None or encrypt == 'yes':
            self.setup = lambda database: self.pyodbc(driver, database, address, encrypt=encrypt)
            self.selected_driver = driver
            self.odbc_address = address
            self.odbc_encrypt = encrypt
        self.report.environment[driver] = {'driver_version': odbc_version, 'dll': dll, 'server_version': version}
        return f'{dll} {odbc_version}; servidor {version}; DB_NAME=master; {auth}, {transport}; parâmetro Unicode, decimal, NULL e bit.'

    def primary(self, address, *, direct=False):
        p = self.profile('master', address)
        try:
            if direct:
                import mssql_python
                connection = mssql_python.connect(
                    f'SERVER={p.host};DATABASE=master;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;',
                    timeout=8, autocommit=True,
                )
            else:
                connection = connectors.connect(p)
            with closing(connection) as conn:
                version, auth, transport = verify_local(conn, 'master')
                sample(conn)
                banner = one(conn, 'SELECT @@VERSION')[0]
                check(version in banner, 'SELECT @@VERSION diverge de ProductVersion.')
        except (CheckFailed, Blocked):
            raise
        except Exception as exc:
            label = 'pipe explícito' if address == self.pipe else 'alias LocalDB'
            raise Blocked(f'{label}: {diagnostic(exc)}.') from None
        if not direct:
            self.route = address
        self.version = version
        return f'mssql-python comprovado; {version}; DB_NAME=master; {auth}, {transport}; tipos e parâmetro conferidos.'

    def missing_driver(self):
        import pyodbc
        driver = 'DBRE_TEST_ABSENT_' + secrets.token_hex(16)
        check(driver not in pyodbc.drivers(), 'O nome sintético colidiu com um driver registrado.')
        p = self.profile('master', odbc_driver=driver)
        try:
            with closing(connectors._sqlserver_legacy_fallback(p)):
                raise CheckFailed('ODBC aceitou um driver inexistente.')
        except pyodbc.Error as exc:
            state = sqlstate(exc)
            check(state in ('IM002', 'IM003'), f'Diagnóstico ODBC inesperado: SQLSTATE {state}.')
        return f'ODBC Driver Manager real recusou o driver não registrado com SQLSTATE {state}.'

    def reject_modern(self):
        p = self.profile('master', self.odbc_address, odbc_driver=self.selected_driver, encryption=self.odbc_encrypt)
        try:
            with closing(connectors._sqlserver_legacy_fallback(p)):
                raise CheckFailed('Serviço moderno aceito pelo fallback legado.')
        except RuntimeError as exc:
            check('Fallback ODBC bloqueado' in str(exc) and self.version in str(exc),
                  'Erro ocorreu antes da regra de validação ou sem a versão real.')
        return f'Consulta de ProductVersion real retornou {self.version}; regra 2008 R2 rejeitou a sessão.'

    def catalog_connection(self, database):
        if self.route:
            return connectors.connect(self.profile(database, self.route))
        return self.setup(database)

    def fixture(self):
        root = self.report.root
        mdf = str(root / 'fixture.mdf').replace("'", "''")
        ldf = str(root / 'fixture_log.ldf').replace("'", "''")
        with closing(self.catalog_connection('master')) as conn:
            verify_local(conn, 'master')
            run_sql(conn, f"CREATE DATABASE [{self.database}] ON PRIMARY "
                    f"(NAME=N'fixture', FILENAME=N'{mdf}') LOG ON (NAME=N'fixture_log', FILENAME=N'{ldf}')")
            self.db_created = True
        with closing(self.catalog_connection(self.database)) as conn:
            version, _, _ = verify_local(conn, self.database)
            for statement in DDL:
                run_sql(conn, statement)
            run_sql(conn, 'INSERT INTO dbo.QAParent VALUES (1, ?), (2, ?)', LAB_TEXT, 'Item 2')
            run_sql(conn, 'INSERT INTO dbo.QAChild (id,parent_id,texto) VALUES (1,1,NULL),(2,2,?)', LAB_TEXT)
            check(one(conn, 'EXEC dbo.QAProc') == (2,), 'Procedure retornou total inesperado.')
            check(one(conn, 'SELECT dbo.QAFn(3)') == (4,), 'Function retornou valor inesperado.')
            banner = one(conn, "SELECT CAST(DATABASEPROPERTYEX(DB_NAME(),'Collation') AS nvarchar(128)), "
                         "COLLATIONPROPERTY(CAST(DATABASEPROPERTYEX(DB_NAME(),'Collation') AS nvarchar(128)),'CodePage')")
            self.reference['banco'] = (self.database, *banner)
            self.reference['tabelas'] = connectors.query(conn, """
                SELECT OBJECT_NAME(c.object_id) AS nome, c.name AS coluna, c.is_computed AS computada,
                  c.is_nullable AS anulavel, c.collation_name AS collation
                FROM sys.columns c WHERE c.object_id IN (OBJECT_ID('dbo.QAChild'), OBJECT_ID('dbo.QAParent'))
            """)
            self.reference['indices'] = {
                row['name'] for row in connectors.query(conn, "SELECT name FROM sys.indexes WHERE name LIKE 'QA[_]%'")}
            self.reference['fks'] = one(conn, """
                SELECT name, OBJECT_NAME(parent_object_id), OBJECT_NAME(referenced_object_id)
                FROM sys.foreign_keys WHERE name='QA_FK'
            """)
            self.reference['modules'] = {
                row['name']: row['definition'] for row in connectors.query(conn, """
                    SELECT OBJECT_NAME(object_id) AS name, definition FROM sys.sql_modules
                    WHERE OBJECT_NAME(object_id) LIKE 'QA%'
                """)}
        return f'{self.database}; SQL Server {version}; {len(DDL)} DDL/propriedades e 4 linhas aplicadas; procedure e função executadas.'

    def inventory_context(self):
        if self.route:
            return nullcontext()
        return patch('dbre.service.connect', side_effect=self.odbc_inventory_connection)

    def odbc_inventory_connection(self, profile):
        check(profile.kind == 'sqlserver' and profile.host == self.pipe and profile.port is None
              and profile.database == self.database and profile.windows_auth and not profile.ssh_hops
              and not profile.proxy, 'Perfil de inventário fora do destino descartável.')
        return self.setup(profile.database)

    def load(self, kind):
        with self.inventory_context():
            return service.load(self.profile(self.database, self.route), kind)

    def inventory(self, kind):
        ds = self.load(kind)
        check(ds.count > 0, f'{kind}: nenhum registro retornado.')
        warnings = [warning for warning in ds.warnings
                    if not (kind == 'contagens' and warning.startswith('COUNT(*) exato.'))]
        check(not warnings, f'{kind}: inventário com {len(warnings)} advertências inesperadas.')
        rows = ds.rows
        if kind == 'banco':
            name, collation, codepage = self.reference['banco']
            got = rows[0]
            check((got['Banco'], got['CollationBanco'], got['CharsetBanco']) == (name, collation, f'CP{codepage}')
                  and got['ComentarioBanco'] == 'Inventário laboratório', 'Metadados do banco divergem do catálogo.')
        if kind == 'tabelas':
            actual = {(row['Tabela'], row['Coluna'], row['ColunaComputada'], row['PermiteNulo'], row.get('CollationColuna'))
                      for row in rows}
            expected = {(row['nome'], row['coluna'], row['computada'], row['anulavel'], row['collation'])
                        for row in self.reference['tabelas']}
            check(actual == expected, 'Colunas, NULL, cálculo ou collation divergem de sys.columns.')
            by_name = {row['Coluna']: row for row in rows}
            check(by_name['texto']['ComentarioColuna'] == 'Texto ação 漢字'
                  and by_name['texto']['CharsetColuna'] == 'UTF-16'
                  and str(by_name['unidades']['ValorPadrao']).strip('()') == '2'
                  and 'unidades' in by_name['total']['ExpressaoComputada'],
                  'Propriedade Unicode, charset, coluna calculada ou DEFAULT divergente.')
        if kind == 'views':
            definitions = [row['DefinicaoView'] for row in rows if row.get('DefinicaoView')]
            reference = self.reference['modules']['QAView'].replace('\r\n', '\n')
            check(len(definitions) == 1 and definitions[0].replace(' ¶ ', '\n') == reference,
                  'Definição de view difere de sys.sql_modules após restaurar as quebras.')
        if kind == 'indices':
            check({row['Indice'] for row in rows} == self.reference['indices']
                  and any(row['Indice'] == 'QA_UQ' and row['Unico'] for row in rows)
                  and any(row['Indice'] == 'QA_PK' and row['ChavePrimaria'] for row in rows)
                  and any(row['Indice'] == 'QA_IX' and row['ColunaInclude'] for row in rows),
                  'Chave primária, unique, include ou nomes de índices divergentes.')
        if kind == 'fks':
            check([(row['ForeignKey'], row['TabelaOrigem'], row['TabelaDestino']) for row in rows]
                  == [self.reference['fks']], 'FK diverge do resultado independente em sys.foreign_keys.')
        if kind == 'rotinas':
            check({row['NomeObjeto']: row['CodigoFonte'] for row in rows}
                  == {name: self.reference['modules'][name] for name in ('QAProc', 'QAFn', 'QATrigger')},
                  'Fonte de procedure/function/trigger divergente de sys.sql_modules.')
        if kind == 'contagens':
            check({row['Tabela']: row['TotalRegistros'] for row in rows} == {'QAParent': 2, 'QAChild': 2}
                  and all(row['Erro'] is None for row in rows),
                  'Contagem de uma tabela de laboratório incorreta.')
        self.catalog[kind] = ds
        return f'{ds.count} registros; comparação com sys.*, objetos/contagens da amostra.'

    def compare_drivers(self):
        query = """SELECT c.id, p.nome, c.total, c.texto, c.unidades
                   FROM dbo.QAChild c JOIN dbo.QAParent p ON p.id=c.parent_id ORDER BY c.id"""
        with closing(self.catalog_connection(self.database)) as primary, \
             closing(self.setup(self.database)) as odbc:
            primary_rows = connectors.query(primary, query)
            odbc_rows = connectors.query(odbc, query)
            check(primary_rows == odbc_rows and len(primary_rows) == 2 and
                  primary_rows[0]['texto'] is None and primary_rows[1]['texto'] == LAB_TEXT,
                  'Linhas de laboratório divergem entre os drivers.')
            check(sample(primary) == sample(odbc), 'Tipos de laboratório divergem entre os drivers.')
        return 'mssql-python e pyodbc concordaram em linhas, Unicode, NULL, colunas e parâmetros tipados.'

    def cancel(self):
        with closing(self.catalog_connection(self.database)) as conn:
            controller = CancellationController()
            started = time.monotonic()

            def query_wait():
                with active_controller(controller, 'sqlserver'):
                    return connectors.query(conn, "WAITFOR DELAY '00:00:08'; SELECT 1 AS probe")

            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(query_wait)
                time.sleep(0.8)
                requested = controller.request_cancel()
                try:
                    future.result(timeout=10)
                except Exception as exc:
                    check(requested and time.monotonic() - started < 7.5 and
                          (isinstance(exc, InventoryCancelled) or sqlstate(exc) in ('HY008', 'HY018', 'HY010')
                           or 'cancel' in str(exc).casefold()), 'Consulta não confirmou cancelamento nativo a tempo.')
                else:
                    raise CheckFailed('Consulta concluiu sem diagnóstico de cancelamento.')
            check(one(conn, 'SELECT 1') == (1,), 'A sessão não permaneceu utilizável após cancelar.')
        return 'WAITFOR de 8 s cancelado pelo driver, com resposta antes do prazo; sessão aceitou SELECT 1 em seguida.'

    def export(self):
        if self.catalog.keys() != KINDS.keys():
            raise Blocked('Inventários exigidos para exportação não foram validados.')
        root = self.report.root
        cached = dict(self.catalog)
        cached_count = {r['Tabela']: r['TotalRegistros'] for r in cached['contagens'].rows}
        with closing(self.catalog_connection(self.database)) as conn:
            verify_local(conn, self.database)
            run_sql(conn, "INSERT INTO dbo.QAChild (id,parent_id,texto) VALUES (3,1,N'Atualização')")
        updated = dict(cached)
        updated['contagens'] = self.load('contagens')
        update_count = {r['Tabela']: r['TotalRegistros'] for r in updated['contagens'].rows}
        check(cached_count['QAChild'] == 2 and update_count['QAChild'] == 3, 'O cache não preservou a versão anterior ou refresh divergiu.')
        artifacts = []
        for label, data in (('cache', cached), ('refresh', updated)):
            doc, archive = root / f'{label}.md', root / f'{label}.zip'
            prompt = first_stage(data, 'sqlserver')
            export_self_contained(data, doc, 'md', prompt, 'sqlserver')
            export_bundle(data, archive, prompt)
            text = doc.read_text(encoding='utf-8')
            check(all(name in text for name in ('QAChild', 'QAProc', 'QAFn', 'QATrigger', 'QAView')),
                  'Artefato Markdown sem todos os objetos esperados.')
            with ZipFile(archive) as zip_file:
                check(zip_file.testzip() is None and any(name.endswith('.sql') for name in zip_file.namelist()),
                      'ZIP inválido ou sem fontes.')
            artifacts.append(f'{doc.name} {sha256(doc)}; {archive.name} {sha256(archive)}')
        return 'QAChild cache=2 e refresh=3; ' + '; '.join(artifacts)

    def cleanup(self):
        if not self.created:
            return 'O runner não criou uma instância confirmada.'
        self.owned_info()
        problem = None
        if self.db_created:
            try:
                if self.route:
                    import mssql_python
                    mssql_python.pooling(enabled=False)
                with closing(self.catalog_connection('master')) as conn:
                    verify_local(conn, 'master')
                    run_sql(conn, f'DROP DATABASE [{self.database}]')
            except Exception as exc:
                problem = diagnostic(exc)
        self.cli('stop', self.name)
        result = self.cli('delete', self.name)
        remaining = self.instances()
        check(result.returncode == 0 and self.name not in remaining and self.initial <= remaining,
              f'Limpeza não confirmada; revisar somente a instância de teste {self.name}.')
        check(problem is None, f'Instância removida, porém DROP DATABASE falhou ({problem}).')
        check(not any((self.report.root / name).exists() for name in ('fixture.mdf', 'fixture_log.ldf')),
              'Arquivos MDF/LDF de laboratório ainda presentes na pasta temporária.')
        return f'{self.name} ausente após stop/delete; {len(self.initial)} nomes preexistentes preservados.'


def simulated_tds():
    profile = Profile(kind='sqlserver', host='offline.invalid', database='lab', allow_legacy_fallback=True)
    cases = ('Unsupported TDS version', 'Login failed for user', 'Certificate verify failed',
             'TCP connection timed out', 'TLS handshake failed: unsupported protocol version')
    failures = []
    for index, message in enumerate(cases):
        sentinel = object()
        with patch('dbre.connectors._sqlserver_primary', side_effect=RuntimeError(message)), \
             patch('dbre.connectors._sqlserver_legacy_fallback', return_value=sentinel) as fallback:
            try:
                returned = connectors.connect(profile)
            except RuntimeError:
                returned = None
            expected = index == 0
            if fallback.called != expected or (returned is sentinel) != expected:
                failures.append(index)
    check(not failures, f'{len(cases) - len(failures)}/{len(cases)} corretos; '
          + ('diagnóstico TLS com versão de protocolo acionou fallback.' if failures == [4]
             else 'classificação divergiu nas posições ' + str(failures)))
    return f'{len(cases)} resultados esperados com drivers interceptados, sem rede.'


def simulated_odbc_arch():
    import pyodbc
    from dbre.errors import public_error

    profile = Profile(kind='sqlserver', host='offline.invalid', database='lab', allow_legacy_fallback=True)
    primary_marker, fallback_marker = (secrets.token_hex(24) for _ in range(2))
    with patch('dbre.connectors._sqlserver_primary',
               side_effect=RuntimeError('Unsupported TDS ' + primary_marker)), \
         patch.object(pyodbc, 'connect',
                      side_effect=pyodbc.InterfaceError('IM014', fallback_marker)) as mocked:
        try:
            connectors.connect(profile)
        except RuntimeError as exc:
            check(mocked.call_count == 1 and 'IM014' in str(exc) and 'fallback legado' in str(exc)
                  and 'IM014' in public_error(exc),
                  'A incompatibilidade de arquitetura não foi propagada com contexto.')
            public = (str(exc), public_error(exc), ''.join(traceback.format_exception(exc)))
            check(all(marker not in message for marker in (primary_marker, fallback_marker) for message in public),
                  'O diagnóstico público ou traceback expôs a mensagem bruta do driver.')
        else:
            raise CheckFailed('Erro IM014 injetado foi ignorado.')
    return 'IM014 injetado permaneceu no erro, na UI e no traceback redigido. Nenhum marcador apareceu na saída.'


def main():
    report = Report('localdb', make_root())
    try:
        import pyodbc
        pyodbc.pooling = False
    except ImportError:
        pass
    for distribution in ('mssql-python', 'pyodbc'):
        try:
            report.environment[distribution] = metadata.version(distribution)
        except metadata.PackageNotFoundError:
            report.environment[distribution] = 'ausente'
    report.run('F01 Classificação de TDS, login, TLS e rede', 'SIMULADO', simulated_tds)
    report.run('F02 Arquitetura ODBC incompatível IM014', 'SIMULADO', simulated_odbc_arch)
    report.add('F03 Compatibilidade com SQL Server 2008 R2', 'REAL', UNTESTED, 'Nenhuma instância dessa versão foi utilizada.')
    lab = LocalDB(report)
    try:
        report.run('F04 Instância exclusiva LocalDB', 'REAL', lab.create)
        if report.scenarios[-1].status == APPROVED:
            for driver in ODBC_DRIVERS:
                for label, address in (('pipe explícito', lab.pipe), ('alias', '(localdb)\\' + lab.name)):
                    report.run(f'F05 pyodbc / {driver} / {label}', 'REAL',
                               lambda: lab.odbc_probe(driver, address))
                if report.scenarios[-1].status == BLOCKED and driver == ODBC_DRIVERS[0]:
                    report.run(f'F05 pyodbc / {driver} / alias com Encrypt=no', 'REAL',
                               lambda: lab.odbc_probe(driver, address, encrypt='no'))
            report.run('F06 mssql-python via aplicativo / alias', 'REAL',
                       lambda: lab.primary('(localdb)\\' + lab.name))
            report.run('F07 mssql-python via aplicativo / pipe', 'REAL', lambda: lab.primary(lab.pipe))
            if not lab.route:
                report.run('F08 mssql-python API direta / pipe', 'REAL', lambda: lab.primary(lab.pipe, direct=True))
            report.run('F09 Driver ODBC ausente', 'REAL', lab.missing_driver)
            if lab.setup:
                report.run('F10 Fallback ODBC rejeita LocalDB moderno', 'REAL', lab.reject_modern)
            else:
                report.add('F10 Fallback ODBC rejeita LocalDB moderno', 'REAL', BLOCKED, 'Sem sessão pyodbc validada.')
            if lab.route or lab.setup:
                mode = 'REAL (mssql-python)' if lab.route else 'MISTO (SQL real via pyodbc e conexão injetada)'
                report.run('F11 Banco e objetos de laboratório', mode, lab.fixture)
                if report.scenarios[-1].status == APPROVED:
                    if lab.route and lab.setup:
                        report.run('F15 Comparação de tipos e metadados entre drivers', 'REAL', lab.compare_drivers)
                    else:
                        report.add('F15 Comparação de tipos e metadados entre drivers', 'REAL', BLOCKED,
                                   'Precisa de mssql-python e pyodbc na mesma fixture.')
                    for kind in KINDS:
                        report.run(f'F12 Inventário {kind}', mode, lambda: lab.inventory(kind))
                    report.run('F13 Cancelamento de consulta', mode, lab.cancel)
                    report.run('F14 Exportação de cache e atualização', mode, lab.export)
            else:
                report.add('F11–F14 Objetos, inventários, cancelamento e exportações', 'REAL', BLOCKED,
                           'Nenhum driver estabeleceu sessão validada com o endpoint exclusivo.')
        else:
            report.add('F05–F14 Conexões e verificações LocalDB', 'REAL', BLOCKED, 'Instância isolada indisponível.')
    finally:
        report.run('Z02 Limpeza LocalDB', 'REAL', lab.cleanup)
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
