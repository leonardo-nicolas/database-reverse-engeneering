"""Offline tests. No real bank, network, vault, or installed driver is accessed."""
from __future__ import annotations

import csv
import io
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
import tomllib
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from dbre import optional_drivers as od
from scripts.auditar_publicacao import Audit, optional_driver_payload, scan

ROOT = Path(__file__).resolve().parents[1]
KEY = 'fixture'
NAME = 'dbre-fixture-optional'
MODULE = 'dbre_fixture_optional'
VERSION = '1.0.0'

def fixture_wheel(folder, unsafe=False):
    path = folder / (MODULE + '-' + VERSION + '-py3-none-any.whl')
    info = MODULE + '-' + VERSION + '.dist-info/'
    files = {
        MODULE + '.py': b'VALUE = 314\n',
        info + 'METADATA': ('Metadata-Version: 2.4\nName: ' + NAME + '\nVersion: ' + VERSION + '\nLicense-Expression: MIT\n').encode(),
        info + 'WHEEL': b'Wheel-Version: 1.0\nGenerator: dbre-fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
        info + 'licenses/LICENSE': b'Synthetic test notice; not a real vendor license.\n',
    }
    record = io.StringIO()
    writer = csv.writer(record, lineterminator='\n')
    for name in [*files, info + 'RECORD']:
        writer.writerow([name, '', ''])
    files[info + 'RECORD'] = record.getvalue().encode()
    if unsafe:
        files['../outside.txt'] = b'not allowed'
    with ZipFile(path, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    return path

class OptionalDriverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manager = od.DriverManager(self.root / 'drivers')
        self.original_path = sys.path[:]
        self.original_bytecode = sys.dont_write_bytecode
        self.driver = od.Driver('Synthetic', NAME + '==' + VERSION, MODULE, 'test', 'MIT', 'https://example.com')
        self.registry = patch.dict(od.DRIVERS, {KEY: self.driver})
        self.modules = patch.dict(od.BY_MODULE, {MODULE: KEY})
        self.context = patch.object(od, '_check_user_context')
        self.registry.start()
        self.modules.start()
        self.context.start()
        self.addCleanup(self.registry.stop)
        self.addCleanup(self.modules.stop)
        self.addCleanup(self.context.stop)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for lease in self.manager.leases.values():
            lease.close()
        sys.path[:] = self.original_path
        sys.dont_write_bytecode = self.original_bytecode
        sys.modules.pop(MODULE, None)
        importlib.invalidate_caches()
        self.temp.cleanup()

    def inspect(self, wheel):
        official = {wheel.name: {'digests': {'sha256': od.digest(wheel)}}}
        with patch.object(od, '_pypi_files', return_value=official):
            return od.inspect_wheel(wheel)

    def test_core_does_not_require_optional_wheels(self):
        project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        self.assertEqual(len(project['project']['optional-dependencies']['drivers']), 10)
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name
        core = {canonicalize_name(Requirement(x).name) for x in project['project']['dependencies']}
        for driver in od.DRIVERS.values():
            self.assertNotIn(canonicalize_name(Requirement(driver.requirement).name), core)
        self.assertIn('sqlcipher3', core)

    def test_launchers_can_coexist_with_the_packaged_bin(self):
        core = self.root / 'core'
        core_bin = core / 'bin'
        core_bin.mkdir(parents=True)
        (core_bin / 'export.py').touch()
        sys.path.insert(0, str(core))

        site = self.root / 'optional'
        optional_bin = site / 'bin'
        optional_bin.mkdir(parents=True)
        (optional_bin / 'invoke.exe').touch()
        (optional_bin / 'invoke').touch()
        od._assert_imports(site)

        module = optional_bin / 'export.py'
        module.touch()
        with self.assertRaises(od.DriverSetupError):
            od._assert_imports(site)
        module.unlink()
        (optional_bin / 'nested').mkdir()
        with self.assertRaises(od.DriverSetupError):
            od._assert_imports(site)

    def test_missing_driver_does_not_write_or_download(self):
        with self.assertRaises(od.MissingDriver) as err:
            self.manager.require(MODULE)
        self.assertEqual(err.exception.key, KEY)
        self.assertFalse(self.manager.root.exists())

    def test_unsafe_archive_and_wrong_hash_rejected(self):
        with self.assertRaises(od.DriverSetupError):
            self.inspect(fixture_wheel(self.root, unsafe=True))
        path = fixture_wheel(self.root)
        with patch.object(od, '_pypi_files', return_value={path.name: {'digests': {'sha256': '0' * 64}}}):
            with self.assertRaises(od.DriverSetupError):
                od.inspect_wheel(path)

    def test_wheel_rejects_startup_files_and_ambiguous_names(self):
        for name in ('fixture.pth', 'AUX.txt', 'foo /fixture.txt', 'root/FILE.txt'):
            with self.subTest(name=name):
                path = fixture_wheel(self.root)
                with ZipFile(path, 'a') as archive:
                    archive.writestr('root/file.txt', 'text fixture only')
                    archive.writestr(name, 'text fixture only')
                with self.assertRaises(od.DriverSetupError):
                    self.inspect(path)

    def test_resolver_rejects_new_distribution_before_requesting_it(self):
        requested = self.inspect(fixture_wheel(self.root))
        from dataclasses import replace
        wheel = replace(requested, requirements=('unreviewed-fixture==1.0',))
        with patch.object(od, '_select_wheel', return_value=wheel) as request:
            with self.assertRaisesRegex(od.DriverSetupError, 'catálogo'):
                od._resolve_wheels(self.driver.requirement, self.root, {}, None)
        self.assertEqual(request.call_count, 1)

    def test_resolver_keeps_core_instead_of_installing_incompatible_version(self):
        requested = self.inspect(fixture_wheel(self.root))
        from dataclasses import replace
        wheel = replace(requested, requirements=('cryptography<1',))
        with patch.object(od, '_select_wheel', return_value=wheel) as request:
            with self.assertRaisesRegex(od.DriverSetupError, 'cryptography'):
                od._resolve_wheels(self.driver.requirement, self.root, {'cryptography': '50.0.2'}, None)
        self.assertEqual(request.call_count, 1)

    def test_kernel_lock_is_reusable_without_removing_lock_file(self):
        root = self.manager._root()
        with od._install_lock(root):
            with self.assertRaises(od.DriverSetupError), od._install_lock(root):
                self.fail('Concurrent lock unexpectedly acquired.')
        with od._install_lock(root):
            self.assertTrue((root / '.install-lock-v2').is_file())

    def test_group_lease_blocks_maintenance_until_released(self):
        root = self.manager._root()
        with od._lease(root, KEY):
            self.assertIsNone(od._lease(root, KEY, exclusive=True))
        with od._lease(root, KEY, exclusive=True):
            self.assertIsNone(od._lease(root, KEY))

    def test_cancelled_preparation_does_not_contact_the_index(self):
        cancel = Event()
        cancel.set()
        with patch.object(od, '_pypi_files') as index:
            with self.assertRaisesRegex(od.DriverSetupError, 'cancelada'):
                self.manager.prepare(KEY, cancel=cancel)
        index.assert_not_called()
        self.assertFalse(list(self.manager.root.glob('.download-*')))
        self.assertNotIn(KEY, self.manager.preparing)

    def test_archive_expansion_budget_rejects_inert_fixture(self):
        path = fixture_wheel(self.root)
        with patch.object(od, 'MAX_EXPANDED', 8):
            with self.assertRaisesRegex(od.DriverSetupError, 'expansão'):
                self.inspect(path)

    @unittest.skipUnless(shutil.which('git'), 'Git required to exercise tracked ignored files')
    def test_tracked_ignored_input_is_reported(self):
        git = ['git', '-C', str(self.root)]
        subprocess.run(git + ['init', '-q'], check=True, capture_output=True, timeout=15)
        (self.root / '.gitignore').write_text('ignored-fixture.txt\n', encoding='utf-8')
        (self.root / 'ignored-fixture.txt').write_text('inert data', encoding='utf-8')
        subprocess.run(git + ['add', '-f', 'ignored-fixture.txt'], check=True, capture_output=True, timeout=15)
        self.assertIn('arquivo_ignorado_rastreado', {finding.category for finding in scan(self.root, 'source').findings})

    def test_local_offline_pip_hot_activation_and_integrity(self):
        if not importlib.util.find_spec('pip'):
            self.skipTest('pip not present in laboratory interpreter')
        root = self.manager._root()
        work = root / '.fixture'
        work.mkdir()
        wheel = self.inspect(fixture_wheel(work))
        prepared = od.Prepared(KEY, work, (wheel,), od._installed_versions(), od._pip_command(sys.executable))
        self.manager.pending[KEY] = prepared
        with self.assertRaises(od.DriverSetupError):
            self.manager.install(prepared, accepted=False)
        self.assertFalse((root / KEY).exists())
        self.manager.install(prepared, accepted=True)
        self.assertEqual(self.manager.require(MODULE).VALUE, 314)
        self.assertIn(KEY, self.manager.active)
        self.assertFalse(work.exists())
        site = root / KEY / 'site-packages'
        self.assertFalse(list(site.rglob('*.pyc')))
        original = json.loads((root / KEY / 'manifest.json').read_text(encoding='utf-8'))
        self.assertTrue(original['user_confirmed'])
        self.assertTrue(original['legal_files'])
        # Simulate another process without reusing the current sys.path.
        sys.path.remove(str(site))
        sys.modules.pop(MODULE, None)
        other = od.DriverManager(root)
        try:
            self.assertEqual(other.require(MODULE).VALUE, 314)
        finally:
            for lease in other.leases.values():
                lease.close()
        sys.path.remove(str(site))
        sys.modules.pop(MODULE, None)
        (site / (MODULE + '.py')).write_text('VALUE = 999', encoding='utf-8')
        third = od.DriverManager(root)
        with self.assertRaises(od.MissingDriver):
            third.require(MODULE)
        self.assertIn(KEY, third.activation_errors)

    def test_optional_driver_payload_is_rejected_even_in_archive(self):
        for name in ('site-packages/ibm_db.pyd', 'site-packages/clidriver/bin/db2cli.dll',
                     'site-packages/mssql_python_odbc/msodbcsql18.dll',
                     'site-packages/mssql_python_rs/_rs.pyd',
                     'site-packages/pyodbc-5.5.0.dist-info/METADATA',
                     'site-packages/paramiko/__init__.py', 'site-packages/firebird/driver/__init__.py'):
            self.assertTrue(optional_driver_payload(name), name)
        self.assertFalse(optional_driver_payload('site-packages/sqlcipher3/_sqlite3.pyd'))
        self.assertFalse(optional_driver_payload('assets/AJUDA.md'))
        self.assertFalse(optional_driver_payload('app/sql/Firebird_2_0_Contagem_Exata.sql'))
        self.assertFalse(optional_driver_payload('site-packages/urllib3/contrib/socks.py'))
        self.assertFalse(optional_driver_payload('site-packages/httpcore/_async/socks_proxy.py'))
        data = io.BytesIO()
        with ZipFile(data, 'w') as z:
            z.writestr('site-packages/ibm_db.pyd', b'fixture')
        data.seek(0)
        audit = Audit()
        audit.archive('app.zip', data, 'zip', payload=True, vendor=False)
        self.assertIn('driver_opcional_no_payload', {item.category for item in audit.findings})

    def test_publication_scan_rejects_nested_objects_and_private_data(self):
        wheel = io.BytesIO()
        with ZipFile(wheel, 'w') as archive:
            archive.writestr('package/ibm_db.pyd', b'synthetic binary fixture')
        data = io.BytesIO()
        with ZipFile(data, 'w') as archive:
            archive.writestr('subfolder/component.whl', wheel.getvalue())
            archive.writestr('asset.txt', wheel.getvalue())
            archive.writestr('app/config.db.fake', b'database fixture')
            archive.writestr('app/example.toml', 'password = "' + 'synthetic' + '-fixture"')
            archive.writestr('app/notes.txt', 'C:/Users/' + 'SyntheticProfile/fixture')
        audit = Audit()
        data.seek(0)
        audit.archive('app.zip', data, 'zip', payload=True, vendor=False)
        self.assertTrue({
            'driver_opcional_no_payload', 'arquivo_compactado_com_tipo_divergente', 'arquivo_privado',
            'credencial_ou_material_de_autenticacao', 'caminho_pessoal_ou_host_interno'
        } <= {item.category for item in audit.findings})

if __name__ == '__main__':
    unittest.main()
