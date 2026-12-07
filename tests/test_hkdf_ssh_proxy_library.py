"""HKDF e segregação de credenciais. SQLCipher simulado para regressões de migração.

Não é teste de criptografia de páginas em SQLCipher nativo. O fake rejeita
chave incorreta e acompanha PRAGMA rekey, com SQLite para validar transações.
"""
from __future__ import annotations
import base64
import json
import re
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from cryptography.fernet import Fernet, InvalidToken

from dbre.model import Profile
from dbre.settings import Vault, VaultUnavailable, VaultCorrupt, derive_key, KEY_CONTEXT


class _Cursor:
    def __init__(self, value): self.value = value
    def fetchone(self): return self.value


class FakeCipherConnection:
    def __init__(self, module, path, conn):
        self.module, self.path, self.conn = module, str(path), conn
        self.key = None
    def execute(self, sql, *args):
        if sql.startswith('PRAGMA key ='):
            self.key = re.search(r"x'([0-9a-f]+)'", sql).group(1)
            return _Cursor(None)
        if sql.startswith('PRAGMA cipher_version'):
            return _Cursor(('4.21.0-fake',))
        if sql.startswith('PRAGMA quick_check'):
            if self.path in self.module.keys and self.module.keys[self.path] != self.key:
                raise sqlite3.DatabaseError('file is not a database')
            self.module.keys.setdefault(self.path, self.key)
        if sql.startswith('PRAGMA rekey'):
            if self.module.fail_rekey:
                raise sqlite3.DatabaseError('Rekey test failure')
            if self.module.keys[self.path] != self.key:
                raise sqlite3.DatabaseError('file is not a database')
            self.module.keys[self.path] = re.search(r"x'([0-9a-f]+)'", sql).group(1)
            self.key = self.module.keys[self.path]
            return _Cursor(None)
        return self.conn.execute(sql, *args)
    def __getattr__(self, name): return getattr(self.conn, name)
    def __enter__(self): self.conn.__enter__(); return self
    def __exit__(self,*args): return self.conn.__exit__(*args)


class FakeCipher:
    def __init__(self):
        self.keys = {}
        self.fail_rekey = False
    def connect(self, path, **kwargs):
        return FakeCipherConnection(self, path, sqlite3.connect(path, **kwargs))


class NativeKeyring:
    def __init__(self): self.data = {}
    def get_password(self,service,account): return self.data.get(service+'@'+account)
    def set_password(self,service,account,value): self.data[service+'@'+account]=value


class SecurityRegression(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=tmp.name
        self.backend=NativeKeyring()
        self.driver=FakeCipher()

    def vault(self):
        return Vault(self.dir, backend=self.backend, sqlcipher_module=self.driver)

    def test_hkdf_purposes_are_distinct_deterministic_and_32_bytes(self):
        master=bytes(range(32))
        keys={purpose:derive_key(master,purpose) for purpose in ('sqlcipher','database','ssh','proxy')}
        self.assertEqual(len(set(keys.values())),4)
        self.assertTrue(all(len(value)==32 for value in keys.values()))
        self.assertEqual(derive_key(master,'database'),keys['database'])
        self.assertNotEqual(derive_key(bytes(reversed(master)),'database'),keys['database'])
        self.assertIn(b'/v2/',KEY_CONTEXT)
        with self.assertRaises(ValueError): derive_key(master,'unknown')

    def test_distinct_encryption_domains_and_separate_autocompletion(self):
        vault=self.vault()
        profile=Profile(kind='postgresql',host='db.example.test',user='same',password='PASS_IDENTICAL',database='warehouse',
              ssh_hops=[{'host':'db.example.test','port':22,'user':'same','password':'PASS_IDENTICAL',
                         'auth':'password','key_file':'/keys/bastion_ed25519','key_passphrase':'PHRASE'}],
              proxy={'kind':'socks5','host':'db.example.test','port':1080,'user':'same','password':'PASS_IDENTICAL'})
        vault.remember(profile, True)
        rows=vault.db.execute('SELECT name,payload FROM settings').fetchall()
        payload=str(rows)
        self.assertNotIn('PASS_IDENTICAL', payload)
        self.assertNotIn('PHRASE', payload)
        saved = {name:json.loads(item) for name,item in rows}
        dbtoken=saved['history'][0]['password'][4:]
        sshtoken=saved['ssh_history'][0]['password'][4:]
        proxytoken=saved['proxy_history'][0]['password'][4:]
        for token,correct,wrong in [(dbtoken,vault.fernet,vault.ssh_fernet),
                                    (sshtoken,vault.ssh_fernet,vault.proxy_fernet),
                                    (proxytoken,vault.proxy_fernet,vault.fernet)]:
            self.assertEqual(correct.decrypt(token.encode()).decode(), 'PASS_IDENTICAL')
            with self.assertRaises(InvalidToken): wrong.decrypt(token.encode())
        self.assertEqual(vault.profiles()[0]['password'],'PASS_IDENTICAL')
        self.assertEqual(vault.ssh_profiles()[0]['password'],'PASS_IDENTICAL')
        self.assertEqual(vault.proxy_profiles()[0]['password'],'PASS_IDENTICAL')
        self.assertEqual(vault.library_paths('ssh_key'),['/keys/bastion_ed25519'])
        self.assertEqual(vault.library_paths('oracle'),[])
        vault.close()
        reopened=self.vault()
        self.assertEqual(reopened.proxy_profiles()[0]['password'],'PASS_IDENTICAL')
        self.assertEqual(reopened.ssh_profiles()[0]['key_passphrase'],'PHRASE')
        reopened.close()

    def test_library_paths_by_driver_and_duplicate_rotation(self):
        v=self.vault()
        v.remember_library('firebird','C:/firebird/fbclient.dll')
        v.remember_library('oracle','C:/instantclient_21')
        v.remember_library('sqlserver_odbc','ODBC Driver 17 for SQL Server')
        v.remember_library('firebird','c:/FIREBIRD/FbClient.dll')
        self.assertEqual(len(v.library_paths('firebird')),1)
        self.assertEqual(v.library_paths('oracle'),['C:/instantclient_21'])
        self.assertEqual(v.library_paths('sqlserver_odbc'),['ODBC Driver 17 for SQL Server'])
        self.assertEqual(v.library_paths('ssh_key'),[])
        with self.assertRaises(ValueError): v.remember_library('my_made_up_driver','unsafe')
        v.close()

    def test_distinct_route_historic_identities(self):
        v=self.vault()
        v.remember_ssh({'host':'jump','port':22,'user':'a','auth':'password','password':'A'})
        v.remember_ssh({'host':'jump','port':22,'user':'b','auth':'password','password':'B'})
        v.remember_ssh({'host':'jump','port':22,'user':'a','auth':'password','password':'NEW_A'})
        v.remember_proxy({'kind':'http','host':'jump','port':8080,'user':'a','password':'PROXY'})
        self.assertEqual(len(v.ssh_profiles()),2)
        self.assertEqual(v.ssh_profiles()[0]['password'],'NEW_A')
        self.assertEqual(v.proxy_profiles()[0]['password'],'PROXY')
        v.clear_history()
        self.assertEqual(v.ssh_profiles(),[])
        self.assertEqual(v.proxy_profiles(),[])
        self.assertEqual(v.library_paths('ssh_key'),[])
        v.close()

    def _make_legacy(self):
        path=Path(self.dir)/'config.db'
        key=bytes(range(32))
        account=str(path.resolve())
        from dbre.settings import SERVICE
        self.backend.set_password(SERVICE,account,key.hex())
        legacy=Fernet(base64.urlsafe_b64encode(key))
        secret=lambda value:'enc:'+legacy.encrypt(value.encode()).decode()
        data={'kind':'firebird25','host':'host','port':3050,'database':'old-db','user':'user',
              'password':secret('DATABASE-OLD'), 'client_library':'/lib/libfbclient.so',
              'ssh_hops':[{'host':'jump','port':22,'user':'root','auth':'password',
                          'password':secret('SSH-OLD'),'key_file':'/fixture/user/.ssh/id_rsa',
                          'key_passphrase':secret('SSH-PHRASE')}],
              'proxy':{'kind':'socks5','host':'proxy','port':1080,'user':'proxyuser',
                       'password':secret('PROXY-OLD')}}
        conn=sqlite3.connect(path)
        conn.execute('CREATE TABLE settings (name TEXT PRIMARY KEY,payload TEXT NOT NULL)')
        conn.execute('CREATE TABLE info (version INTEGER NOT NULL)')
        conn.execute('INSERT INTO info VALUES (1)')
        conn.execute('INSERT INTO settings VALUES (?,?)',('history',json.dumps([data])))
        conn.execute('INSERT INTO settings VALUES (?,?)',('preferences',json.dumps({'theme':'light'})))
        conn.commit(); conn.close()
        self.driver.keys[str(path)]=key.hex()
        return path,key

    def test_legacy_db_migrates_and_imports_existing_route_and_paths(self):
        path,key=self._make_legacy()
        v=self.vault()
        self.assertEqual(self.driver.keys[str(path)],derive_key(key,'sqlcipher').hex())
        self.assertEqual(v.profiles()[0]['password'],'DATABASE-OLD')
        self.assertEqual(v.ssh_profiles()[0]['password'],'SSH-OLD')
        self.assertEqual(v.proxy_profiles()[0]['password'],'PROXY-OLD')
        self.assertEqual(v.library_paths('firebird'),['/lib/libfbclient.so'])
        self.assertEqual(v.library_paths('ssh_key'),['/fixture/user/.ssh/id_rsa'])
        self.assertEqual(v.get('preferences')['theme'],'light')
        self.assertEqual(v.db.execute('SELECT version FROM info').fetchone()[0],2)
        self.assertTrue(list(path.parent.glob('config.db.pre-hkdf-*')))
        v.close()
        reopened=self.vault()
        self.assertEqual(reopened.profiles()[0]['ssh_hops'][0]['key_passphrase'],'SSH-PHRASE')
        self.assertEqual(len(reopened.proxy_profiles()),1)
        reopened.close()

    def test_failed_rekey_restores_old_bytes_and_legacy_key(self):
        path,key=self._make_legacy()
        prior=path.read_bytes()
        self.driver.fail_rekey=True
        with self.assertRaises(VaultUnavailable): self.vault()
        self.assertEqual(path.read_bytes(),prior)
        self.assertEqual(self.driver.keys[str(path)],key.hex())
        self.assertTrue(list(path.parent.glob('config.db.pre-hkdf-*')))
        self.driver.fail_rekey=False
        success=self.vault()
        self.assertEqual(success.profiles()[0]['password'],'DATABASE-OLD')
        success.close()

    def test_corrupted_old_fernet_token_prevents_migration_and_preserves_original(self):
        path,key=self._make_legacy()
        c=sqlite3.connect(path)
        raw=c.execute('SELECT payload FROM settings WHERE name="history"').fetchone()[0]
        obj=json.loads(raw);obj[0]['password']='enc:INVALID'
        c.execute('UPDATE settings SET payload=? WHERE name="history"',(json.dumps(obj),))
        c.commit();c.close()
        original=path.read_bytes()
        with self.assertRaises(VaultUnavailable): self.vault()
        self.assertEqual(path.read_bytes(),original)
        self.assertTrue(list(path.parent.glob('config.db.pre-hkdf-*')))

    def test_ui_source_does_not_mix_password_suggestions(self):
        app=(Path(__file__).parents[1]/'app.py').read_text(encoding='utf8')
        self.assertIn("vault.saved_connections('ssh')",app)
        self.assertIn("vault.saved_connections('proxy')",app)
        self.assertIn("vault.library_paths('ssh_key')",app)
        self.assertIn("native_fields={'firebird':fbclient,'oracle':oracle_client}",app)
        self.assertIn('vault.library_paths(category)',app)
        self.assertIn('ft.AutoComplete(value=hop.get',app)
        self.assertIn('ft.AutoComplete(value=draft_proxy.get',app)
        self.assertIn('vault.remember_ssh(validated)',app)
        self.assertIn('vault.remember_proxy(draft_proxy)',app)


if __name__=='__main__':
    unittest.main()
