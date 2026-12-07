"""Create a disposable PostgreSQL cluster on loopback and run DBRE as restricted roles."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import ipaddress
import os
import secrets
import shutil
import socket
import subprocess

import psycopg2
from psycopg2 import sql
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from dbre.connectors import connect, query
from dbre.discovery import discover_databases, discover_schemas
from dbre.model import Profile
from dbre.service import load
from .apoio import Report, case_dir, check, make_root


def certificate(directory):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'DBRE PostgreSQL lab')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address('127.0.0.1'))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    path = directory / 'server.key'
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(0o600)
    (directory / 'server.crt').write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def fixture(connection, passwords):
    with connection.cursor() as cursor:
        for role, secret in passwords.items():
            cursor.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD %s').format(sql.Identifier(role)), (secret,))
        cursor.execute('CREATE SCHEMA qa_visible')
        cursor.execute('CREATE SCHEMA qa_hidden')
        cursor.execute("""
            CREATE TYPE qa_visible.state AS ENUM ('aberto', 'concluído');
            CREATE TABLE qa_visible.parent (id int PRIMARY KEY);
            CREATE TABLE qa_visible.item (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                parent_id int REFERENCES qa_visible.parent(id),
                label text NOT NULL, state qa_visible.state NOT NULL DEFAULT 'aberto'
            );
            CREATE INDEX qa_item_label ON qa_visible.item(label);
            CREATE SEQUENCE qa_visible.ticket;
            INSERT INTO qa_visible.parent VALUES (1);
            INSERT INTO qa_visible.item(parent_id,label) VALUES (1,'São João');
            CREATE VIEW qa_visible.v_item AS SELECT label FROM qa_visible.item;
            CREATE MATERIALIZED VIEW qa_visible.m_item AS SELECT label FROM qa_visible.item;
            CREATE FUNCTION qa_visible.identity_lab(i int) RETURNS int LANGUAGE sql AS 'SELECT i';
            CREATE TABLE qa_hidden.exclusive (value text);
            REVOKE ALL ON SCHEMA qa_hidden FROM PUBLIC;
            GRANT USAGE ON SCHEMA qa_visible TO qa_reader, qa_catalog;
            GRANT SELECT ON ALL TABLES IN SCHEMA qa_visible TO qa_reader;
            GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA qa_visible TO qa_reader;
            GRANT USAGE ON TYPE qa_visible.state TO qa_reader;
        """)


def verify(report, profile, passwords):
    mode = 'REAL (PostgreSQL, psycopg2/libpq, TCP loopback)'

    def tls():
        with closing(connect(profile)) as conn:
            rows = query(conn, 'SELECT ssl AS "tls", version AS "protocol" FROM pg_stat_ssl WHERE pid=pg_backend_pid()')
            check(rows and rows[0]['tls'], 'A sessão não negociou TLS.')
            check(query(conn, 'SELECT label FROM qa_visible.item')[0]['label'] == 'São João', 'Unicode divergente.')
            version = conn.server_version
        with closing(connect(replace(profile, user='qa_catalog', password=passwords['qa_catalog']))) as conn:
            try:
                query(conn, 'SELECT label FROM qa_visible.item')
            except psycopg2.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError('O papel limitado conseguiu acessar os dados.')
        return f'Server {version}; {rows[0]["protocol"]}; verify-full; Unicode e limitação confirmados.'

    def discovery():
        databases = [option.name for option in discover_databases(profile)]
        check('postgres' in databases and 'qa_restricted' not in databases, 'Descoberta ignorou a permissão CONNECT.')
        schemas = discover_schemas(profile)
        check('qa_visible' in schemas and 'qa_hidden' not in schemas, 'Escopo de schemas divergiu.')
        return 'Descoberta de bancos e schemas limitada pelas permissões do papel.'

    def catalogs():
        scoped = replace(profile, schema='qa_visible')
        datasets = {key: load(scoped, key) for key in ('tabelas', 'views', 'indices', 'fks', 'rotinas', 'contagens')}
        for kind in ('tabelas', 'views', 'indices', 'fks', 'rotinas', 'contagens'):
            check(bool(datasets[kind].rows), f'Inventário vazio: {kind}.')
            check(all(row.get('Schema') != 'qa_hidden' for row in datasets[kind].rows), 'Schema privado apareceu.')
        check(any(r.get('Tabela') == 'item' and r.get('TotalRegistros') == 1 for r in datasets['contagens'].rows),
              'A contagem exata da amostra divergiu.')
        return 'Tabelas, views, índices, constraints, função e contagem disponíveis no catálogo.'

    report.run('postgresql-tls-charset-acl', mode, tls)
    report.run('postgresql-descoberta-escopo', mode, discovery)
    report.run('postgresql-catalogos', mode, catalogs)


def main():
    tools = {name: shutil.which(name) for name in ('initdb', 'pg_ctl')}
    if not all(tools.values()):
        raise RuntimeError('initdb e pg_ctl são necessários para criar um cluster descartável.')
    root = make_root()
    passwords = {role: secrets.token_hex(20) for role in ('qa_reader', 'qa_catalog')}
    work = case_dir(root, 'postgresql')
    cluster, log = work / 'db', work / 'server.log'
    report = Report('postgresql-real', root)
    # Strip inherited libpq settings before the synthetic endpoint is created.
    for key in tuple(os.environ):
        if key.startswith('PG'):
            os.environ.pop(key)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    admin = 'qa_admin'
    command = [tools['initdb'], '-D', str(cluster), '-U', admin, '--encoding=UTF8', '--locale=C',
               '--auth-local=trust', '--auth-host=scram-sha-256']
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, timeout=60)
    certificate(cluster)
    options = f'-h 127.0.0.1 -p {port} -k {work} -c ssl=on'
    ctl = [tools['pg_ctl'], '-D', str(cluster), '-w', '-t', '30']
    subprocess.run(ctl + ['-l', str(log), '-o', options, 'start'], check=True, stdout=subprocess.DEVNULL, timeout=40)
    try:
        with closing(psycopg2.connect(host=str(work), port=port, user=admin, dbname='postgres')) as conn:
            conn.autocommit = True
            fixture(conn, passwords)
            with conn.cursor() as cursor:
                cursor.execute('CREATE DATABASE qa_restricted')
                cursor.execute('REVOKE CONNECT ON DATABASE qa_restricted FROM PUBLIC')
        os.environ['PGSSLMODE'] = 'verify-full'
        os.environ['PGSSLROOTCERT'] = str(cluster / 'server.crt')
        profile = Profile(kind='postgresql', host='127.0.0.1', port=port, database='postgres',
                          user='qa_reader', password=passwords['qa_reader'], charset='UTF8')
        verify(report, profile, passwords)
    finally:
        subprocess.run(ctl + ['-m', 'fast', 'stop'], check=True, stdout=subprocess.DEVNULL, timeout=40)
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
