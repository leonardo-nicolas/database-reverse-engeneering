"""Exercise MySQL, MariaDB or Firebird from an extracted, disposable Windows ZIP."""
import argparse
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
import secrets
import socket
import subprocess
import time

from dbre.connectors import connect, query
from dbre.discovery import discover_databases
from dbre.exports import export_dataset
from dbre.model import Profile
from dbre.service import load
from .apoio import Report, case_dir, check, make_root


@contextmanager
def launch(command, directory):
    with (directory / 'servidor.log').open('wb') as output:
        server = subprocess.Popen([str(arg) for arg in command], cwd=directory, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            yield server
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=10)


def mysql_fixture(connection, passwords):
    with connection.cursor() as cursor:
        cursor.execute('CREATE DATABASE dbre_qa CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
        cursor.execute('CREATE DATABASE dbre_private')
        for user, secret in passwords.items():
            cursor.execute(f"CREATE USER '{user}'@'127.0.0.1' IDENTIFIED BY %s", (secret,))
        cursor.execute("GRANT SELECT ON dbre_qa.* TO 'qa_reader'@'127.0.0.1'")
        cursor.execute("GRANT SHOW VIEW ON dbre_qa.* TO 'qa_catalog'@'127.0.0.1'")
        cursor.execute('USE dbre_qa')
        statements = (
            'CREATE TABLE parent (id int PRIMARY KEY)',
            'CREATE TABLE item (id int PRIMARY KEY, parent_id int, label varchar(50), '
            'FOREIGN KEY (parent_id) REFERENCES parent(id))',
            'CREATE INDEX idx_label ON item(label)',
            'INSERT INTO parent VALUES (1)',
            "INSERT INTO item VALUES (1, 1, 'São João')",
            'CREATE VIEW v_item AS SELECT id, label FROM item',
            'CREATE PROCEDURE show_item() SELECT id, label FROM item',
            'CREATE FUNCTION qa_identity(i INT) RETURNS INT DETERMINISTIC RETURN i',
            'CREATE TRIGGER qa_clean BEFORE INSERT ON item FOR EACH ROW SET NEW.label = TRIM(NEW.label)',
        )
        for statement in statements:
            cursor.execute(statement)


def mysql_probe(kind, base, work, report):
    import pymysql

    data = work / 'data'
    server = base / 'bin' / ('mariadbd.exe' if kind == 'mariadb' else 'mysqld.exe')
    init = ([base / 'bin/mariadb-install-db.exe', '--datadir=' + str(data), '--skip-networking']
            if kind == 'mariadb' else [server, '--no-defaults', '--initialize-insecure',
                                       '--basedir=' + str(base), '--datadir=' + str(data)])
    with (work / 'init.log').open('wb') as output:
        subprocess.run(init, cwd=work, stdout=output, stderr=subprocess.STDOUT, check=True, timeout=90)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    arguments = [server, '--no-defaults', '--console', '--basedir=' + str(base), '--datadir=' + str(data),
                 '--bind-address=127.0.0.1', '--port=' + str(port)]
    if kind == 'mysql':
        arguments += ['--mysqlx=OFF']
    else:
        arguments += ['--skip-name-resolve']
    passwords = {user: secrets.token_hex(18) for user in ('qa_reader', 'qa_catalog')}
    mode = 'REAL (PyMySQL, servidor ZIP, TCP loopback)'
    with launch(arguments, work) as process:
        deadline = time.monotonic() + 45
        while True:
            try:
                admin = pymysql.connect(host='127.0.0.1', port=port, user='root', autocommit=True,
                                        connect_timeout=2, charset='utf8mb4')
                break
            except pymysql.MySQLError:
                check(process.poll() is None and time.monotonic() < deadline, 'Servidor isolado não ficou pronto.')
                time.sleep(0.25)
        with closing(admin):
            version = query(admin, 'SELECT VERSION() AS versao')[0]['versao']
            mysql_fixture(admin, passwords)
        profile = Profile(kind=kind, host='127.0.0.1', port=port, user='qa_reader',
                          password=passwords['qa_reader'], database='dbre_qa', charset='utf8mb4')

        def login():
            with closing(connect(profile)) as connection:
                row = query(connection, 'SELECT label FROM item')[0]
                check(row['label'] == 'São João', 'Texto Unicode divergente.')
                charset = query(connection, 'SELECT @@collation_database AS collation')[0]['collation']
                check(charset == 'utf8mb4_unicode_ci', 'Collation divergente.')
                tls = query(connection, "SHOW STATUS LIKE 'Ssl_cipher'")[0]['Value']
            with closing(connect(replace(profile, user='qa_catalog', password=passwords['qa_catalog']))) as connection:
                try:
                    query(connection, 'SELECT label FROM item')
                except pymysql.MySQLError as error:
                    check(error.args[0] in (1044, 1142, 1143), 'O erro não confirmou falta de acesso.')
                else:
                    raise AssertionError('O papel restrito conseguiu ler os dados.')
            return f'{version}; Unicode, collation e restrição de leitura; TLS negociado={bool(tls)}.'

        def inventories():
            options = [entry.name for entry in discover_databases(profile)]
            check('dbre_qa' in options and 'dbre_private' not in options, 'Descoberta ignorou as permissões.')
            scoped = replace(profile, schema='dbre_qa')
            for kind in ('tabelas', 'views', 'indices', 'fks', 'contagens'):
                dataset = load(scoped, kind)
                check(bool(dataset.rows), f'Inventário vazio: {kind}.')
            export_dataset(load(scoped, 'tabelas'), work / 'amostra.xlsx', 'xlsx')
            check((work / 'amostra.xlsx').is_file(), 'Exportação não foi gravada.')
            return 'Schemas autorizados, tabelas, views, índices, FKs, contagens e XLSX.'

        report.run(kind + '-autenticacao', mode, login)
        report.run(kind + '-inventario-exportacao', mode, inventories)


def firebird_probe(base, work, report):
    legacy = (base / 'fbembed.dll').is_file()
    library = base / ('fbembed.dll' if legacy else 'fbclient.dll')
    database = work / 'lab.fdb'
    if legacy:
        import fdb
        creation = fdb.create_database(database=str(database), user='SYSDBA', charset='UTF8',
                                       fb_library_name=str(library))
    else:
        from firebird.driver import create_database, driver_config
        driver_config.fb_client_library.value = str(library)
        creation = create_database(str(database), user='SYSDBA', charset='UTF8')
    with closing(creation) as connection:
        for statement in (
            'CREATE TABLE item (id INT NOT NULL PRIMARY KEY, label VARCHAR(50))',
            'CREATE INDEX idx_item_label ON item(label)',
            'CREATE SEQUENCE seq_item',
        ):
            connection.execute_immediate(statement)
        connection.commit()
        for statement in (
            "INSERT INTO item VALUES (NEXT VALUE FOR seq_item, 'São João')",
            'CREATE VIEW v_item AS SELECT id, label FROM item',
            'CREATE PROCEDURE sample RETURNS (n INT) AS BEGIN n=1; SUSPEND; END',
            'CREATE TRIGGER trim_label FOR item ACTIVE BEFORE INSERT POSITION 0 AS BEGIN NEW.label = TRIM(NEW.label); END',
        ):
            connection.execute_immediate(statement)
        connection.commit()
    profile = Profile(kind='firebird25' if legacy else 'firebird3', database=str(database), embedded=True,
                      client_library=str(library), charset='UTF8', user='SYSDBA')
    mode = 'REAL (Firebird embedded, fbclient do ZIP)'

    def checks():
        with closing(connect(profile)) as connection:
            check(query(connection, 'SELECT LABEL FROM ITEM')[0]['LABEL'] == 'São João', 'Unicode divergente.')
            version = query(connection, "SELECT RDB$GET_CONTEXT('SYSTEM','ENGINE_VERSION') AS V FROM RDB$DATABASE")[0]['V']
        for kind in ('tabelas', 'views', 'indices', 'rotinas', 'contagens'):
            check(bool(load(profile, kind).rows), f'Inventário vazio: {kind}.')
        return f'Firebird {version}; {library.name} x64; Unicode, views, índices, rotinas e contagem.'

    report.run('firebird-embedded-catalogos', mode, checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('mysql', 'mariadb', 'firebird'))
    parser.add_argument('zip_root', type=Path)
    parser.add_argument('--on-demand', action='store_true', help='Instala PyMySQL no processo de teste antes de conectar.')
    args = parser.parse_args()
    base = args.zip_root.resolve(strict=True)
    root = make_root()
    work = case_dir(root, args.kind)
    report = Report(args.kind + '-windows-real', root)
    if args.on_demand:
        if args.kind not in ('mysql', 'mariadb'):
            parser.error('--on-demand nesta fixture se aplica ao PyMySQL.')
        from dbre.optional_drivers import MANAGER, MissingDriver
        MANAGER.root = work / 'drivers'
        try:
            MANAGER.require('pymysql')
        except MissingDriver:
            pass
        else:
            raise RuntimeError('Use uma venv do núcleo sem PyMySQL.')
        MANAGER.install(MANAGER.prepare('mysql'), accepted=True)
        MANAGER.require('pymysql')
        report.environment['on_demand_enquanto_processo_ativo'] = True
    if args.kind == 'firebird':
        firebird_probe(base, work, report)
    else:
        mysql_probe(args.kind, base, work, report)
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
