"""Regressões dos históricos reais observados em E11/E12/C03.

Não substituem a suíte de homologação Windows feita pelo Codex.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from dbre.credential_binding import (
    SecretBinding, database_identity, route_identity, ssh_identity,
)
from dbre.settings import Vault
from test_hkdf_ssh_proxy_library import FakeCipher, NativeKeyring


class ExactAutocompleteIdentity(unittest.TestCase):
    def test_default_database_ports_match_explicit_port(self):
        for kind, default_port in (
            ('sqlserver', 1433), ('postgresql', 5432), ('mysql', 3306),
            ('mariadb', 3306), ('firebird25', 3050), ('firebird3', 3050),
            ('oracle', 1521), ('db2', 50000),
        ):
            with self.subTest(kind=kind):
                a = database_identity(kind, 'DB.EXAMPLE', None, 'db-user')
                b = database_identity(kind, 'db.example', str(default_port), 'db-user')
                self.assertEqual(a, b)
                self.assertNotEqual(b, database_identity(kind, 'db.example', default_port + 1, 'db-user'))

    def test_named_sql_instance_does_not_assume_tcp_1433(self):
        implied = database_identity('sqlserver', r'SRV\SQLEXPRESS', None, 'alice')
        explicit = database_identity('sqlserver', r'SRV\SQLEXPRESS', 1433, 'alice')
        self.assertNotEqual(implied, explicit)

    def test_db_secret_is_never_reused_on_host_user_auth_or_route_change(self):
        origin = database_identity('postgresql', 'db', 5432, 'ExactUser', False, route_identity([], {}))
        secret = SecretBinding()
        secret.bind(origin, 'SECRET_DB')
        self.assertEqual(secret.get(database_identity('postgresql', 'DB', '', 'ExactUser', False,
                                                     route_identity([], {'kind': 'none'}))), 'SECRET_DB')
        for other in (
            database_identity('postgresql', 'other', 5432, 'ExactUser', False, route_identity([], {})),
            database_identity('postgresql', 'db', 5432, 'exactuser', False, route_identity([], {})),
            database_identity('postgresql', 'db', 5432, 'ExactUser', True, route_identity([], {})),
            database_identity('postgresql', 'db', 5432, 'ExactUser', False,
                              route_identity([{'host': 'jump', 'user': 'ssh'}], {})),
        ):
            with self.subTest(other=other):
                self.assertEqual(secret.get(other), '')

    def test_unused_key_path_does_not_break_ssh_password_match(self):
        stored = ssh_identity('JUMP', 22, 'Bob', 'password', '')
        chosen = ssh_identity('jump', '22', 'Bob', 'password', '/previous/ssh/key')
        self.assertEqual(stored, chosen)
        self.assertEqual(route_identity([{'host': 'jump', 'port': 22, 'user': 'Bob', 'auth': 'password'}], {}),
                         route_identity([{'host': 'JUMP', 'port': '22', 'user': 'Bob', 'auth': 'password',
                                          'key_file': '/previous/ssh/key'}], {'kind': 'none'}))

    def test_key_authentication_requires_exact_key_path_and_username(self):
        origin = ssh_identity('jump', 22, 'Bob', 'key', '/fixture/Bob/.ssh/Key')
        self.assertNotEqual(origin, ssh_identity('jump', 22, 'Bob', 'key', '/fixture/Bob/.ssh/key'))
        self.assertNotEqual(origin, ssh_identity('jump', 22, 'bob', 'key', '/fixture/Bob/.ssh/Key'))
        self.assertNotEqual(origin, ssh_identity('jump', 22, 'Bob', 'password', '/fixture/Bob/.ssh/Key'))


class VaultHistorySeparation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Vault(temp.name, backend=NativeKeyring(), sqlcipher_module=FakeCipher())
        self.addCleanup(self.vault.close)

    def test_ssh_accounts_with_different_case_do_not_overwrite_secrets(self):
        for username, password in (('Bob', 'PASS_UPPER'), ('bob', 'PASS_LOWER')):
            self.vault.remember_ssh({'host': 'jump', 'port': 22, 'user': username,
                                     'auth': 'password', 'password': password})
        profiles = self.vault.ssh_profiles()
        self.assertEqual({p['user']: p['password'] for p in profiles},
                         {'Bob': 'PASS_UPPER', 'bob': 'PASS_LOWER'})

    def test_proxy_accounts_with_different_case_do_not_overwrite_secrets(self):
        for username, password in (('Bob', 'PROXY_UPPER'), ('bob', 'PROXY_LOWER')):
            self.vault.remember_proxy({'kind': 'socks5', 'host': 'proxy', 'port': 1080,
                                       'user': username, 'password': password})
        profiles = self.vault.proxy_profiles()
        self.assertEqual({p['user']: p['password'] for p in profiles},
                         {'Bob': 'PROXY_UPPER', 'bob': 'PROXY_LOWER'})

    def test_c03_options_must_be_opaque_token_not_raw_dictionary(self):
        marker = 'TEST_C03_SECRET'
        self.vault.remember_proxy({'kind': 'http', 'host': 'proxy', 'port': 8080,
                                   'user': 'tester', 'password': 'proxy-secret',
                                   'options': {'token': marker}})
        raw = self.vault.get('proxy_history')[0]
        self.assertIsInstance(raw['options'], str)
        self.assertTrue(raw['options'].startswith('encjson:'))
        self.assertNotIn(marker, json.dumps(raw))
        self.assertEqual(self.vault.proxy_profiles()[0]['options']['token'], marker)


if __name__ == '__main__':
    unittest.main()
