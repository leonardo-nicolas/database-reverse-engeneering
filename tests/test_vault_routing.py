"""Contratos de segurança/testes simulados (não substituem SQLCipher e SSH reais)."""
import json
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from dbre.model import Profile
from dbre.settings import Vault, VaultUnavailable
from dbre.tunnels import RouteSession, RoutedConnection, validate_route, has_route


class Backend:
    def __init__(self):
        self.values = {}
        self.available = True
    def get_password(self, service, account):
        if not self.available:
            raise RuntimeError('cofre bloqueado')
        return self.values.get((service, account))
    def set_password(self, service, account, secret):
        self.values[service, account] = secret


class Cursor:
    def __init__(self, row):
        self.row = row
    def fetchone(self):
        return self.row


class SimulatedCipherDb:
    def __init__(self, conn):
        self.conn = conn
    def execute(self, statement, *args):
        if statement.startswith('PRAGMA key'):
            return Cursor(None)
        if statement.startswith('PRAGMA cipher_version'):
            return Cursor(('4.0-mock',))
        return self.conn.execute(statement, *args)
    def commit(self):
        self.conn.commit()
    def close(self):
        self.conn.close()


class SimulatedCipherModule:
    """Somente teste: SQLite sem criptografia real com PRAGMAs simulados."""
    @staticmethod
    def connect(*args, **kwargs):
        return SimulatedCipherDb(sqlite3.connect(*args, **kwargs))


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend()
    def vault(self):
        return Vault(self.tmp.name, backend=self.backend, sqlcipher_module=SimulatedCipherModule)

    def test_settings_secrets_route_and_theme_roundtrip(self):
        vault=self.vault()
        vault.put('preferences',{'theme':'light','engine':'sqlserver','output':'/tmp/report'})
        profile=Profile(kind='sqlserver',host='192.0.2.33',port=1433,database='erp',user='ana',
                        password='DB_SECRET_128',trust_server_certificate=True,
                        ssh_hops=[{'host':'jump1','port':22,'user':'bob','password':'JUMP_SECRET_449',
                                   'auth':'password','key_passphrase':'KEY_SECRET_299'},
                                  {'host':'jump2','port':2222,'user':'jo','password':'',
                                   'auth':'agent'}],
                        proxy={'kind':'socks5','host':'proxy','port':1080,'user':'alice',
                               'password':'PROXY_SECRET_773'})
        vault.remember(profile,True)
        raw=vault.db.execute('SELECT payload FROM settings WHERE name=?',('history',)).fetchone()[0]
        for phrase in ('DB_SECRET_128','JUMP_SECRET_449','PROXY_SECRET_773','KEY_SECRET_299'):
            self.assertNotIn(phrase,raw)
        vault.close()
        opened=self.vault()
        data=opened.profiles()[0]
        self.assertEqual(data['password'],'DB_SECRET_128')
        self.assertEqual(data['ssh_hops'][0]['password'],'JUMP_SECRET_449')
        self.assertEqual(data['proxy']['password'],'PROXY_SECRET_773')
        self.assertEqual(opened.get('preferences')['theme'],'light')
        opened.close()

    def test_missing_native_key_does_not_destroy_existing_file(self):
        vault=self.vault()
        path=vault.path
        vault.close()
        before=path.read_bytes()
        self.backend.values.clear()
        with self.assertRaises(VaultUnavailable):
            self.vault()
        self.assertEqual(path.read_bytes(),before)

    def test_locked_system_key_does_not_delete_vault(self):
        vault=self.vault();path=vault.path;vault.close()
        self.backend.available=False
        with self.assertRaises(VaultUnavailable):
            self.vault()
        self.assertTrue(path.exists())
        self.backend.available=True
        reopened=self.vault();reopened.close()

    def test_corrupted_cipher_db_is_quarantined_and_reset(self):
        vault=self.vault();path=vault.path;vault.put('last','prior-data');vault.close()
        path.write_bytes(b'INVALID_SQLITE_DATABASE'*4)
        before=path.read_bytes()
        with self.assertRaises(VaultUnavailable):
            self.vault()  # Sem confirmação não substitui o cofre
        self.assertEqual(path.read_bytes(),before)
        repaired=Vault(self.tmp.name, backend=self.backend, sqlcipher_module=SimulatedCipherModule,
                       recover_corrupt=True)
        self.assertEqual(repaired.get('last'),None)
        self.assertIn('quarentena',repaired.recovery_notice)
        self.assertTrue(list(path.parent.glob('config.db.corrupt-*')))
        repaired.close()

    def test_corrupt_json_row_also_recovers(self):
        vault=self.vault()
        vault.db.execute('INSERT INTO settings VALUES (?,?)',('bad','{INVALID'))
        vault.db.commit();vault.close()
        with self.assertRaises(VaultUnavailable):
            self.vault()
        repaired=Vault(self.tmp.name, backend=self.backend, sqlcipher_module=SimulatedCipherModule,
                       recover_corrupt=True)
        self.assertIsNone(repaired.get('bad'))
        repaired.close()


class RouteTest(unittest.TestCase):
    def test_invalid_hops_and_sqlite_route_rejected(self):
        with self.assertRaisesRegex(ValueError,'SQLite'):
            validate_route(Profile(kind='sqlite',ssh_hops=[{'host':'jump','user':'me'}]))
        with self.assertRaisesRegex(ValueError,'sem host'):
            validate_route(Profile(kind='postgresql',ssh_hops=[{'user':'me'}]))
        with self.assertRaisesRegex(ValueError,'Porta'):
            validate_route(Profile(kind='sqlserver',proxy={'kind':'socks5','host':'proxy','port':99000}))
        self.assertFalse(has_route(Profile(kind='sqlite')))

    def test_http_proxy_mode_relays_over_loopback_and_closes(self):
        echo=socket.socket();echo.bind(('127.0.0.1',0));echo.listen()
        self.addCleanup(echo.close)
        running=True
        def server():
            sock,_=echo.accept()
            with sock:
                data=sock.recv(100)
                sock.sendall(b'OK:'+data)
        t=threading.Thread(target=server,daemon=True);t.start()
        p=Profile(kind='postgresql',host='remote.example',port=5432,
                  proxy={'kind':'http','host':'proxy.example','port':8080})
        def mock_connect(host,port,proxy):
            self.assertEqual(proxy['kind'],'http')
            self.assertEqual(host,'remote.example')
            return socket.create_connection(echo.getsockname(),timeout=3)
        with patch('dbre.tunnels._tcp_socket',mock_connect):
            route=RouteSession(p)
            routed=route.open()
            self.assertEqual(routed.host,'127.0.0.1')
            self.assertFalse(has_route(routed))
            with socket.create_connection((routed.host,routed.port),timeout=3) as s:
                s.sendall(b'query')
                self.assertEqual(s.recv(100),b'OK:query')
            route.close()
            t.join(timeout=2)
            self.assertTrue(route._closed)

    def test_close_connection_also_closes_tunnel(self):
        class Db:
            closed=False
            def close(self): self.closed=True
            def cursor(self): return 'db-cursor'
        class Tunnel:
            closed=False
            def close(self): self.closed=True
        db,tunnel=Db(),Tunnel()
        conn=RoutedConnection(db,tunnel)
        self.assertEqual(conn.cursor(),'db-cursor')
        conn.close()
        self.assertTrue(db.closed and tunnel.closed)

if __name__=='__main__':
    unittest.main()
