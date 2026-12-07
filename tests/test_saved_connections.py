import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from homologacao_local.validar_cofre_nativo import MemoryCredential
from dbre.model import Profile
from dbre.saved_connections import ENTRY_ID, ENTRY_LABEL, HISTORIES, identity, metadata_sql
from dbre.settings import SERVICE, Vault, VaultUnavailable


class SavedConnectionsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='dbre-saved-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.backend = MemoryCredential()
        self.vault = Vault(self.directory, backend=self.backend)
        self.addCleanup(lambda: self.vault.close())

    def reopen(self):
        self.vault.close()
        self.vault = Vault(self.directory, backend=self.backend)

    def test_rename_keeps_ciphertext_identity_and_label_on_reauthentication(self):
        profile = Profile('oracle', host='lab.example.test', database='qa', user='qa', password='synthetic')
        self.vault.remember(profile, True)
        entry = self.vault.saved_connections('database')[0]
        ciphertext = self.vault.get('history')[0]
        self.assertTrue(self.vault.rename_saved_connection('database', entry['id'], '  QA · São João 🧪  '))
        updated = self.vault.get('history')[0]
        self.assertEqual(updated, dict(ciphertext, **{ENTRY_LABEL: 'QA · São João 🧪'}))
        self.reopen()
        self.vault.remember(profile, True)
        row, = self.vault.saved_connections('database')
        self.assertEqual(row, dict(entry, label='QA · São João 🧪'))
        self.assertEqual(self.vault.saved_profile('database', row['id'])['password'], 'synthetic')
        self.assertFalse(self.vault.rename_saved_connection('database', 'ausente', 'Outro'))
        with self.assertRaises(ValueError):
            self.vault.rename_saved_connection('database', row['id'], 'Invisível\nx')

    def test_route_deletion_removes_embedded_secrets_only_for_exact_identity(self):
        ssh = dict(host='jump.test', port=22, user='Bob', auth='key', key_file='qa.key',
                   key_passphrase='dummy-ssh', options={'nested': {'api_token': 'dummy-api'}})
        other = dict(ssh, user='bob', key_passphrase='dummy-ssh-other')
        proxy = dict(kind='http', host='proxy.test', user='qa', password='dummy-proxy')
        profile = Profile('mysql', host='db.test', database='qa', user='qa', password='dummy-db',
                          ssh_hops=[ssh, other], proxy=proxy)
        self.vault.remember(profile, True)
        db, = self.vault.saved_connections('database')
        jump = next(row for row in self.vault.saved_connections('ssh') if row['user'] == 'Bob')
        self.assertTrue(self.vault.rename_saved_connection('ssh', jump['id'], 'Salto laboratório'))
        self.assertEqual(self.vault.saved_connections('database'), [db])
        self.assertTrue(self.vault.delete_saved_connection('ssh', jump['id']))
        self.vault.remember_proxy(dict(proxy, port=1080))
        proxy_row, = self.vault.saved_connections('proxy')
        self.assertTrue(self.vault.delete_saved_connection('proxy', proxy_row['id']))
        self.reopen()
        persisted = self.vault.saved_profile('database', db['id'])
        self.assertEqual(persisted['password'], profile.password)
        self.assertEqual(persisted['ssh_hops'][1], other)
        self.assertFalse({'key_passphrase', 'options'} & persisted['ssh_hops'][0].keys())
        self.assertNotIn('password', persisted['proxy'])
        self.assertEqual(identity('database', persisted), identity('database', self.vault.saved_connections('database')[0]))
        self.assertEqual([row['user'] for row in self.vault.saved_connections('ssh')], ['bob'])
        self.assertEqual(self.vault.saved_connections('proxy'), [])
        self.assertTrue(self.vault.delete_saved_connection('database', db['id']))
        self.assertIsNone(self.vault.get('last_connection_id', 'não ajustado'))
        self.assertFalse(self.vault.delete_saved_connection('database', db['id']))
        self.assertEqual(self.vault.saved_connections('database'), [])
        self.assertEqual(len(self.vault.saved_connections('ssh')), 1)

    def test_existing_entries_get_stable_ids_once_without_rekey(self):
        profile = Profile('mysql', host='db.test', database='qa', user='qa', password='synthetic')
        self.vault.remember(profile, True)
        old = self.vault.get('history')[0]
        old.pop(ENTRY_ID)
        self.vault.put('history', [old, old.copy()])
        verifier = self.vault.path.with_suffix('.db.keycheck').read_bytes()
        self.reopen()
        ids = [row['id'] for row in self.vault.saved_connections('database')]
        self.assertEqual(len(set(ids)), 2)
        self.assertTrue(self.vault.delete_saved_connection('database', ids[0]))
        self.reopen()
        self.assertEqual([row['id'] for row in self.vault.saved_connections('database')], ids[1:])
        self.assertEqual(self.vault.path.with_suffix('.db.keycheck').read_bytes(), verifier)

    def test_read_only_projection_never_fetches_or_decrypts_unselected_secrets(self):
        fixtures = (
            Profile('postgresql', host='excluded.example.test', port=5432, database='outside',
                    user='excluded', password='synthetic-excluded', ssh_hops=[
                        dict(host='jump.test', port=22, user='qa', password='synthetic-jump')],
                    proxy=dict(kind='socks5', host='proxy.test', port=1080, user='qa', password='synthetic-proxy')),
            Profile('mysql', host='127.0.0.1', port=3307, database='qa', user='qa', password='synthetic-permitted'),
        )
        for item in fixtures:
            self.vault.remember(item, True)
        path = self.vault.path
        digest = lambda: hashlib.sha256(path.read_bytes()).hexdigest()
        before = digest()
        with patch.object(Vault, '_unprotect', side_effect=AssertionError('Fernet durante projeção')), \
                patch.object(Vault, 'get', side_effect=AssertionError('Leitura integral durante projeção')):
            read_only = Vault(self.directory, backend=self.backend, read_only=True)
            self.addCleanup(read_only.close)
            rows = read_only.saved_connections('database')
            for domain, table in HISTORIES.items():
                sql_result = read_only.db.execute(metadata_sql(domain), (table,)).fetchall()
                text = json.dumps(sql_result)
                self.assertNotIn('enc:', text)
                self.assertNotIn('synthetic-', text)
            allowed = next(row for row in rows if row['database'] == 'qa')
            with self.assertRaises(VaultUnavailable):
                read_only.saved_profile('database', allowed['id'])
            with self.assertRaises(VaultUnavailable):
                read_only.saved_profile('database', allowed['id'], expected=dict(allowed, user='outro'))
            self.assertEqual(read_only.db.execute('PRAGMA query_only').fetchone(), (1,))
        self.assertEqual(read_only.saved_profile('database', allowed['id'], expected=allowed)['password'],
                         'synthetic-permitted')
        with self.assertRaises(VaultUnavailable):
            read_only.get('history')
        self.assertEqual(digest(), before)
        self.assertFalse(path.with_name('config.db-journal').exists())

    def test_read_only_rejects_wrong_key_without_mutation(self):
        path = self.vault.path
        content = path.read_bytes()
        self.backend.set_password(SERVICE, str(path.resolve()), '01' * 32)
        with self.assertRaises(VaultUnavailable):
            Vault(self.directory, backend=self.backend, read_only=True)
        self.assertEqual(path.read_bytes(), content)
