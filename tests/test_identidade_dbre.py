from contextlib import closing
import importlib
import io
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from zipfile import ZipFile

from dbre.app_info import APP_TITLE, APP_TITLE_EN, ASSETS_DIR, SERVICE
from dbre.backup_format import IMPORT_EXTENSIONS, PRODUCT, BackupData
from dbre.portable_backup import PortableBackup
from dbre.prompts import first_stage
from dbre.settings import KEY_CONTEXT, Vault
from homologacao_local.validar_cofre_nativo import MemoryCredential
from scripts.auditar_publicacao import Audit, prepare, scan

ROOT = Path(__file__).resolve().parents[1]


class IdentityTests(unittest.TestCase):
    def test_package_and_product(self):
        config = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        self.assertEqual(config['project']['name'], 'dbre')
        self.assertEqual(config['project']['gui-scripts']['dbre'], 'dbre.startup:run_desktop')
        self.assertEqual((APP_TITLE, APP_TITLE_EN),
                         ('Assistente de Engenharia Reversa', 'Database Reverse Engineering Assistant'))
        self.assertNotEqual(config['tool']['flet']['app']['path'], '.')
        self.assertTrue((ASSETS_DIR / 'database.ico').is_file())
        for name in ('connectors', 'prompts', 'settings', 'backup_ui', 'native_updates', 'startup'):
            self.assertEqual(importlib.import_module(f'dbre.{name}').__package__, 'dbre')

    def test_builtin_prompt_and_public_tree(self):
        prompt = first_stage({}, 'sqlite')
        self.assertIn('ENGENHARIA REVERSA DO BANCO DE ORIGEM', prompt)
        self.assertIn('relacionamentos verificados', prompt)
        audit = Audit()
        audit.content('prompt.md', prompt.encode())
        self.assertEqual(audit.findings, [])
        source = scan(ROOT, 'source')
        blocked = [(item.name, item.location, item.category)
                   for item in source.findings if item.severity == 'ERRO']
        self.assertEqual(blocked, [])

    def test_staging_and_audit_ignore_rules_are_independent(self):
        with tempfile.TemporaryDirectory() as name:
            stage = Path(name)
            self.assertEqual(prepare(ROOT, stage).findings, [])
            self.assertTrue((stage / 'dbre' / 'startup.py').is_file())
            for name, asset in (('LICENSE', 'PROJECT-LICENSE.txt'),
                                ('NOTICE', 'PROJECT-NOTICE.txt'),
                                ('THIRD_PARTY_NOTICES.md', 'THIRD-PARTY-NOTICES.md')):
                self.assertEqual((stage / name).read_bytes(), (ROOT / name).read_bytes())
                self.assertEqual((stage / 'assets' / asset).read_bytes(), (ROOT / name).read_bytes())
            self.assertEqual(tomllib.loads((stage / 'pyproject.toml').read_text(encoding='utf-8'))['project']['license'], 'Apache-2.0')
            (stage / '.env.fixture').write_text('IGNORED_LOCALLY', encoding='utf-8')
            output = scan(stage, 'stage')
            self.assertIn('arquivo_fora_do_manifesto_do_aplicativo',
                          {item.category for item in output.findings})
            self.assertFalse((stage / 'scripts').exists())

    def test_archive_checks_nested_content_without_printing_secret(self):
        inner = io.BytesIO()
        marker = 'gh' + 'p_' + ('a' * 30)
        literal = 'fixture' + ('z' * 12)
        with ZipFile(inner, 'w') as nested:
            nested.writestr('settings.txt', marker)
        data = io.BytesIO()
        with ZipFile(data, 'w') as archive:
            archive.writestr('nested.zip', inner.getvalue())
            archive.writestr('../outside.txt', 'fixture')
            archive.writestr('config.db.keycheck', 'fixture')
            archive.writestr('theme.png', inner.getvalue())
            archive.writestr('profile.json', json.dumps({'api_key': literal, 'host': 'fd00' + '::1'}))
        data.seek(0)
        audit = Audit()
        audit.archive('fixture.zip', data, 'zip', payload=False, vendor=False)
        self.assertEqual(audit.archives, 2)
        self.assertEqual({item.category for item in audit.findings}, {
            'arquivo_compactado_caminho_ambiguo', 'arquivo_privado', 'credencial_ou_material_de_autenticacao',
            'arquivo_compactado_com_tipo_divergente', 'rede_privada',
        })
        self.assertNotIn(marker, repr(audit.findings))
        self.assertNotIn(literal, repr(audit.findings))
        self.assertTrue(any(item.name.endswith('!profile.json') for item in audit.findings))

    def test_macos_payload_checks_the_application_inside_the_framework(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            contents = root / 'database_reverse_engineering.app' / 'Contents'
            framework = contents / 'Frameworks' / 'App.framework'
            assets = framework / 'Versions' / 'A' / 'Resources' / 'flutter_assets' / 'app'
            assets.mkdir(parents=True)
            (assets / 'app.py').write_text('pass', encoding='utf-8')
            (contents / 'Info.plist').write_bytes(plistlib.dumps(
                {'CFBundleIdentifier': 'org.dbre.assistant'}, fmt=plistlib.FMT_BINARY))
            alias = framework / 'Versions' / 'Current'
            try:
                alias.symlink_to('A', target_is_directory=True)
            except OSError:
                # A política de desktop Windows pode restringir a criação de symlinks.
                pass
            self.assertEqual(scan(root, 'payload').findings, [])
            (assets / 'config.db').write_bytes(b'fixture')
            self.assertIn('arquivo_privado', {item.category for item in scan(root, 'payload').findings})

    @unittest.skipUnless(shutil.which('git'), 'Git não está instalado.')
    def test_staged_blob_is_checked_even_after_working_file_is_cleaned(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            subprocess.run(['git', '-c', 'init.templateDir=', 'init', '-q'], cwd=root, check=True,
                           capture_output=True)
            fixture = root / 'preferences.json'
            fixture.write_text(json.dumps({'api_key': 'fixture' + 'v' * 12}), encoding='utf-8')
            subprocess.run(['git', 'add', '--', fixture.name], cwd=root, check=True, capture_output=True)
            fixture.write_text(json.dumps({'theme': 'dark'}), encoding='utf-8')
            findings = scan(root, 'source').findings
            self.assertEqual([(item.name, item.category) for item in findings], [
                ('índice Git!preferences.json', 'credencial_ou_material_de_autenticacao'),
            ])

    def test_storage_identity_and_portable_version_are_unchanged(self):
        self.assertEqual(SERVICE, 'AssistenteEngenhariaReversa')
        self.assertEqual(KEY_CONTEXT, b'AssistenteEngenhariaReversa/keystore/v2/')
        self.assertEqual(PRODUCT, 'assistente-engenharia-reversa/backup-portatil')
        self.assertEqual(IMPORT_EXTENSIONS, ('dbrebackup', 'sdrebackup'))
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            source = folder / 'source'
            target = folder / 'target'
            keys = MemoryCredential()
            with closing(Vault(source, backend=keys)) as origin, closing(Vault(target, backend=keys)) as dest:
                PortableBackup(origin).export(folder, 'portable', BackupData((('theme', 'light'),)))
                file = (folder / 'portable.dbrebackup').rename(folder / 'portable.sdrebackup')
                data = json.loads(file.read_text(encoding='utf-8'))
                self.assertEqual(data['version'], 1)
                consumer = PortableBackup(dest)
                for expected in (1, 0, 0):
                    review = consumer.analyze(file)
                    self.assertEqual(consumer.restore(review, {0}).applied, expected)
                self.assertEqual(dest.get('preferences'), {'theme': 'light'})
