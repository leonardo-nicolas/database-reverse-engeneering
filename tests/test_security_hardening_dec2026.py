"""Regressões pós-homologação; simuladores NÃO substituem teste Windows real."""
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from dbre.credential_binding import SecretBinding, database_identity, ssh_identity, proxy_identity
from dbre.connectors import _sqlserver_protocol_incompatible
from dbre.errors import public_error
from dbre.exports import export_dataset, spreadsheet_val
from dbre.model import Dataset, Profile
from dbre.settings import Vault, VaultUnavailable, SERVICE
from test_hkdf_ssh_proxy_library import FakeCipher, NativeKeyring


class CriticalVaultTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory=temp.name
        self.driver=FakeCipher()
        self.backend=NativeKeyring()

    def vault(self, **kwargs):
        return Vault(self.directory, backend=self.backend, sqlcipher_module=self.driver, **kwargs)

    def test_D03_wrong_master_preserves_valid_cofre_and_native_key(self):
        v=self.vault()
        v.put('sentinel', 'profile-preserved')
        path=v.path
        account=str(path.resolve())
        original_key=self.backend.get_password(SERVICE,account)
        v.close()
        prior=path.read_bytes()
        digest=hashlib.sha256(prior).hexdigest()
        prior_verifier=path.with_name('config.db.keycheck').read_bytes()
        self.backend.set_password(SERVICE,account, 'a1'*32)
        with self.assertRaises(VaultUnavailable):
            self.vault()
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),digest)
        self.assertEqual(path.with_name('config.db.keycheck').read_bytes(),prior_verifier)
        self.assertFalse(list(path.parent.glob('config.db.corrupt-*')))
        self.assertEqual(self.backend.get_password(SERVICE,account),'a1'*32)
        self.backend.set_password(SERVICE,account,original_key)
        reopened=self.vault()
        self.assertEqual(reopened.get('sentinel'),'profile-preserved')
        reopened.close()

    def test_no_keycheck_wrong_key_still_preserves_existing_vault(self):
        v=self.vault();v.put('sentinel','KEEP');path=v.path
        account=str(path.resolve());v.close()
        path.with_name('config.db.keycheck').unlink()
        original=path.read_bytes()
        previous_master=self.backend.get_password(SERVICE,account)
        self.backend.set_password(SERVICE,account,'c3'*32)
        with self.assertRaises(VaultUnavailable):
            self.vault()
        self.assertEqual(path.read_bytes(),original)
        self.assertFalse(list(path.parent.glob('config.db.corrupt-*')))
        self.backend.set_password(SERVICE,account,previous_master)
        reopened=self.vault()
        self.assertEqual(reopened.get('sentinel'),'KEEP')
        reopened.close()

    def test_D03_wrong_key_cannot_quarantine_even_when_requested(self):
        v=self.vault();v.put('keep','yes');path=v.path;v.close()
        original=path.read_bytes()
        self.backend.set_password(SERVICE,str(path.resolve()),'b2'*32)
        with self.assertRaises(VaultUnavailable):
            self.vault(recover_corrupt=True)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(path.parent.glob('config.db.corrupt-*')),[])

    def test_corruption_requires_explicit_recovery_and_preserves_quarantine(self):
        v=self.vault();path=v.path;v.put('data','before');v.close()
        # JSON inválido em páginas do SQLite SIMULADO, não SQLCipher real.
        import sqlite3
        c=sqlite3.connect(path)
        c.execute('INSERT INTO settings(name,payload) VALUES (?,?)',('bad','{INVALID'))
        c.commit();c.close()
        corrupted=path.read_bytes()
        with self.assertRaises(VaultUnavailable):
            self.vault()
        self.assertEqual(path.read_bytes(),corrupted)
        repaired=self.vault(recover_corrupt=True)
        self.assertIsNone(repaired.get('bad'))
        repaired.close()
        backup=list(path.parent.glob('config.db.corrupt-*'))
        self.assertEqual(len([x for x in backup if not x.name.endswith('.keycheck')]),1)
        self.assertEqual(next(x for x in backup if not x.name.endswith('.keycheck')).read_bytes(),corrupted)

    def test_free_fields_are_encrypted_in_the_correct_domain(self):
        v=self.vault()
        v.remember_proxy({'kind':'socks5','host':'proxy','port':1080,'user':'u','password':'proxy-pass',
                          'options':{'token':'SENSITIVE-MARKER-2026','nested':{'secret':'NESTED-SECRET'}}})
        raw=v.db.execute("SELECT payload FROM settings WHERE name='proxy_history'").fetchone()[0]
        self.assertNotIn('SENSITIVE-MARKER-2026',raw)
        self.assertNotIn('NESTED-SECRET',raw)
        self.assertIn('encjson:',raw)
        obj=v.proxy_profiles()[0]
        self.assertEqual(obj['options']['token'],'SENSITIVE-MARKER-2026')
        self.assertEqual(obj['password'],'proxy-pass')
        v.close()

    def test_rehardens_preexisting_plaintext_options_without_new_key(self):
        v=self.vault()
        v.remember_proxy({'kind':'socks5','host':'proxy','port':1080,'user':'u','password':'p'})
        saved=v.get('proxy_history')
        saved[0]['options']={'token':'LEGACY-UNPROTECTED'}
        v.put('proxy_history',saved)
        v.close()
        reopened=self.vault()
        raw=reopened.db.execute("SELECT payload FROM settings WHERE name='proxy_history'").fetchone()[0]
        self.assertNotIn('LEGACY-UNPROTECTED',raw)
        self.assertEqual(reopened.proxy_profiles()[0]['options']['token'],'LEGACY-UNPROTECTED')
        reopened.close()


class BindingErrorsExportsTests(unittest.TestCase):
    def test_connection_identities_invalidate_passwords(self):
        cases=[
            (database_identity('sqlserver','srv',1433,'alice'),
             database_identity('sqlserver','srv2',1433,'alice')),
            (database_identity('sqlserver','srv',1433,'alice'),
             database_identity('sqlserver','srv',1433,'alice',True)),
            (ssh_identity('jump',22,'bob','password',''),
             ssh_identity('jump',22,'carl','password','')),
            (ssh_identity('jump',22,'bob','key','/first/key'),
             ssh_identity('jump',22,'bob','key','/second/key')),
            (proxy_identity('socks5','proxy',1080,'u'),
             proxy_identity('http','proxy',1080,'u')),
            (proxy_identity('socks5','proxy',1080,'u'),
             proxy_identity('socks5','proxy',1081,'u')),
        ]
        for old,new in cases:
            with self.subTest(old=old,new=new):
                credential=SecretBinding()
                credential.bind(old,'CONFIDENTIAL')
                self.assertEqual(credential.get(old),'CONFIDENTIAL')
                self.assertEqual(credential.get(new),'')
                self.assertTrue(credential.invalidate_if_changed(new))
                self.assertEqual(credential.secret,'')

    def test_profile_and_binding_repr_do_not_expose_secrets(self):
        profile=Profile(kind='sqlserver',password='PASS-SQL',sqlite_key='KEY-SQLITE',
            ssh_hops=[{'password':'PASS-SSH','key_passphrase':'PASSPHRASE'}],
            proxy={'password':'PASS-PROXY'})
        rendered=repr(profile)
        for secret in ('PASS-SQL','KEY-SQLITE','PASS-SSH','PASSPHRASE','PASS-PROXY'):
            self.assertNotIn(secret,rendered)
        binding=SecretBinding();binding.bind(('db',),'PASS-BINDING')
        self.assertNotIn('PASS-BINDING',repr(binding))

    def test_public_error_never_renders_sensitive_driver_text(self):
        marker='secret-in-exception-body-SUPERSECRET'
        classes=(RuntimeError,ValueError,OSError)
        for cls in classes:
            with self.subTest(cls=cls):
                text=public_error(cls(f'Login failed: {marker}'))
                self.assertNotIn(marker,text)
                self.assertIn('Falha' if cls is OSError else 'operação',text)
        class FakeDB(Exception):
            sqlstate='28000'
        text=public_error(FakeDB(marker))
        self.assertEqual(text.count('28000'),1)
        self.assertNotIn(marker,text)

    def test_tls_and_ambiguous_protocol_do_not_fallback(self):
        rejected=(
            'TLS handshake failed: unsupported protocol version',
            'SSL certificate: TDS protocol version unsupported',
            'pre-login unsupported TDS protocol version',
            'protocol version not supported',
            'Login failed: unsupported TDS',
        )
        for msg in rejected:
            with self.subTest(msg=msg):
                self.assertFalse(_sqlserver_protocol_incompatible(RuntimeError(msg)))
        self.assertTrue(_sqlserver_protocol_incompatible(RuntimeError('unsupported TDS protocol version')))

    def test_cell_limit_after_formula_escape_is_transactional(self):
        for fmt in ('xlsx','ods'):
            with self.subTest(fmt=fmt):
                with tempfile.TemporaryDirectory() as directory:
                    target=Path(directory)/('output.'+fmt)
                    target.write_bytes(b'EXISTING-ARTIFACT')
                    ds=Dataset('tabelas')
                    ds.append({'Coluna':'='+'A'*32766})
                    with self.assertRaisesRegex(ValueError,'32.767'):
                        export_dataset(ds,target,fmt)
                    self.assertEqual(target.read_bytes(),b'EXISTING-ARTIFACT')
                    self.assertEqual(sorted(p.name for p in target.parent.iterdir()),[target.name])
                    self.assertEqual(len(spreadsheet_val('='+'A'*32765,True)),32767)

    def test_app_does_not_render_raw_driver_exceptions(self):
        code=(Path(__file__).resolve().parents[1]/'app.py').read_text(encoding='utf-8')
        for invalid in ('error(str(exc))','conn_status.value=\'Falha na conexão final: \'+str(exc)',
                        "status.value=f'❌ Salto {upto}: {exc}'"):
            self.assertNotIn(invalid,code)
        self.assertIn('SecretBinding()',code)
        self.assertIn('public_error(exc)',code)

if __name__=='__main__': unittest.main()
