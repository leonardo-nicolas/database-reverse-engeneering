import asyncio
from dataclasses import asdict
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

import flet as ft

import app
from dbre.model import Profile
from dbre.startup import boot


def controls_in(control):
    yield control
    for child in getattr(control, 'controls', []) or []:
        yield from controls_in(child)
    content = getattr(control, 'content', None)
    if isinstance(content, ft.Control):
        yield from controls_in(content)


class RecordingPage:
    def __init__(self):
        self.window = SimpleNamespace()
        self.controls = []
        self.frames = []

    def update(self):
        nodes = list(controls_in(self.controls[0]))
        self.frames.append(SimpleNamespace(
            labels={node.value for node in nodes if isinstance(node, ft.Text) and node.visible},
            loading=any(isinstance(node, ft.ProgressRing) and node.visible for node in nodes),
            appbar=self.appbar,
            window_visible=self.window.visible,
            thread_id=threading.get_ident(),
        ))


class StartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log_path = self.root / 'PosInstalacao' / 'inicializacao.log'
        self.page = RecordingPage()

    async def test_splash_before_worker_then_main_with_restored_preferences(self):
        ui_thread = threading.get_ident()
        profile = Profile(kind='oracle', host='boot-lab.invalid', database='LAB')
        record = {**asdict(profile), 'auto_charset': True}
        loop = asyncio.get_running_loop()
        worker_entered = asyncio.Event()
        release_worker = threading.Event()
        reads = []

        class Vault:
            path = self.root / 'config.db'
            recovery_notice = ''

            def get(self, name, default=None):
                reads.append((name, threading.get_ident()))
                if name == 'preferences':
                    return {'theme': 'light', 'restore_last_connection': True}
                return default

            def saved_connections(self, category):
                return [{**asdict(profile), 'id': 'boot-profile', 'label': 'Banco de teste'}]

            def saved_profile(self, category, saved_id, *, include_secrets):
                reads.append((saved_id, threading.get_ident()))
                return record

            def library_paths(self, category):
                reads.append((category, threading.get_ident()))
                return []

        def open_vault():
            reads.append(('Vault', threading.get_ident()))
            loop.call_soon_threadsafe(worker_entered.set)
            if not release_worker.wait(10):
                raise TimeoutError('Fixture não recebeu liberação da UI')
            return Vault()

        with patch.object(app, 'Vault', side_effect=open_vault), \
                patch.object(app, 'managed_clients', return_value=[]) as native, \
                patch.object(app, 'connect') as connect, patch.object(app, 'available_packages') as online:
            task = asyncio.create_task(boot(self.page, log_path=self.log_path))
            try:
                await asyncio.wait_for(worker_entered.wait(), timeout=10)
                first = self.page.frames[0]
                self.assertIn('Assistente de Engenharia Reversa', first.labels)
                self.assertIn('Iniciando aplicação...', first.labels)
                self.assertTrue(first.loading)
                self.assertTrue(first.window_visible)
                self.assertIsNone(first.appbar)
            finally:
                release_worker.set()
                await task

            native.assert_called_once_with(self.root, ANY, 'oracle')
            connect.assert_not_called()
            online.assert_not_called()

        self.assertTrue(all(thread != ui_thread for _, thread in reads))
        self.assertIn('boot-profile', {name for name, _ in reads})
        self.assertTrue(all(frame.thread_id == ui_thread for frame in self.page.frames))
        self.assertTrue(any(any(x.startswith('Versão ') for x in frame.labels)
                            for frame in self.page.frames if frame.loading))
        self.assertTrue(any('Carregando conexões salvas...' in frame.labels
                            for frame in self.page.frames if frame.loading))
        self.assertTrue(all(frame.loading for frame in self.page.frames[:-1]))
        self.assertFalse(self.page.frames[-1].loading)
        self.assertIsNotNone(self.page.frames[-1].appbar)
        self.assertEqual(len(self.page.controls), 1)
        self.assertEqual(self.page.theme_mode, ft.ThemeMode.LIGHT)
        self.assertTrue(any(isinstance(c, ft.AutoComplete) and c.value == profile.host
                            for c in controls_in(self.page.controls[0])))
        log = self.log_path.read_text(encoding='utf-8')
        self.assertRegex(log, r'Tempo total de boot = [0-9]+\.[0-9]{3} s')
        self.assertIn('Inicialização concluída.', log)

    async def test_failure_keeps_window_open_and_sanitizes_diagnostics(self):
        secret = 'segredo-sintético-de-boot'

        def read_preferences(*_):
            raise RuntimeError(secret)

        vault = SimpleNamespace(get=read_preferences, close=Mock())
        with patch.object(app, 'Vault', return_value=vault):
            await boot(self.page, log_path=self.log_path)

        last = self.page.frames[-1]
        self.assertFalse(last.loading)
        self.assertIsNone(last.appbar)
        self.assertEqual(len(self.page.controls), 1)
        self.assertIn('Não foi possível iniciar o Assistente.', last.labels)
        self.assertTrue(any('Carregando preferências... (RuntimeError' in text for text in last.labels))
        self.assertTrue(all(secret not in text for text in last.labels))
        vault.close.assert_called_once_with()
        log = self.log_path.read_text(encoding='utf-8')
        self.assertIn('ERRO | Carregando preferências... | RuntimeError', log)
        self.assertIn('Inicialização interrompida.', log)
        self.assertNotIn(secret, log)

    async def test_unavailable_vault_preserves_session_without_persistence(self):
        with patch.object(app, 'Vault', side_effect=app.VaultUnavailable('Indisponível')):
            await boot(self.page, log_path=self.log_path)

        last = self.page.frames[-1]
        self.assertFalse(last.loading)
        self.assertIsNotNone(last.appbar)
        self.assertTrue(any('Cofre indisponível' in label for label in last.labels))
        self.assertIn('A sessão poderá ser usada sem persistência.',
                      self.log_path.read_text(encoding='utf-8'))


class DesktopEntrypointTests(unittest.TestCase):
    def test_entrypoint_calls_flet_before_importing_app_components(self):
        script = """
import runpy
import sys
import flet

def verify(main, **kwargs):
    modules = {'app', 'dbre.settings', 'dbre.connectors', 'dbre.native_updates',
               'sqlcipher3', 'oracledb', 'firebird', 'fdb', 'ibm_db', 'mssql_python',
               'paramiko', 'requests', 'bs4'}
    assert modules.isdisjoint(sys.modules), modules.intersection(sys.modules)
    assert kwargs['view'] == flet.AppView.FLET_APP_HIDDEN
    print('Flet iniciado com imports adiados')

flet.run = verify
runpy.run_path('app.py', run_name='__main__')
"""
        result = subprocess.run(
            [sys.executable, '-B', '-c', script],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertIn(b'Flet iniciado com imports adiados', result.stdout)
