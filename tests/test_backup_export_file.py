"""Focused disk-level backup tests: synthetic settings, no real vault or database."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dbre import backup_format as fmt
from dbre import portable_backup as backup


class ExportFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.preferences = {
            'engine': 'firebird3', 'theme': 'dark', 'grid_page_size': 30,
            'host': 'modelo.invalid', 'output': r'C:\Modelo\exportacoes',
            'cache': True, 'restore_last_connection': False,
        }
        self.prompts = tuple(fmt.PublicPrompt(
            f'Etapa {number:02d}',
            ('# Modelo SQL\r\n/* PIS/COFINS; grupo/subgrupo; 1/0 */\r\n'
             'SELECT p.codigo FROM produtos p WHERE p.filial = {{IDFILIAL}};\r\n')
            + ('/* comentário fictício */\r\n' * 800 if number == 18 else '')
        ) for number in range(1, 19))
        self.snapshot = {
            'preferences': self.preferences | {'future_field': 'NUNCA_EXPORTAR'},
            'library_paths': {'sqlserver_odbc': list(fmt.ODBC_DRIVERS), 'oracle': ['NUNCA_EXPORTAR']},
            'stages': [{'title': p.title, 'body': p.body, 'private': 'NUNCA_EXPORTAR'} for p in self.prompts],
            'history': [{'password': 'NUNCA_EXPORTAR'}],
        }
        vault = SimpleNamespace(backup_writable=True, path=self.root / 'synthetic.db',
                                backup_settings_snapshot=lambda: self.snapshot)
        self.service = backup.PortableBackup(vault, log_path=self.root / 'audit.log')
        self.data = fmt.BackupData(tuple(sorted(self.preferences.items())), fmt.ODBC_DRIVERS, self.prompts)

    def export(self, name='complete', **kwargs):
        return self.service.export(self.root, name, self.data, approved_reviews=self.prompts, **kwargs)

    def test_all_seven_preferences_two_drivers_eighteen_prompts_exact_on_disk(self):
        review = self.service.prepare_export()
        self.assertEqual(dict(review.preferences), self.preferences)
        self.assertCountEqual(review.odbc_drivers, fmt.ODBC_DRIVERS)
        self.assertEqual(len(review.prompts), 18)
        self.assertEqual(tuple((p.local_title, p.local_body) for p in review.prompts),
                         tuple((p.title, p.body) for p in self.prompts))
        result = self.export()
        self.assertEqual((result.preferences, result.odbc_drivers, result.prompts), (7, 2, 18))
        raw = (self.root / 'complete.dbrebackup').read_bytes()
        document = json.loads(raw)
        checksum = document.pop('sha256')
        canonical = json.dumps(document, ensure_ascii=False, sort_keys=True,
                               separators=(',', ':'), allow_nan=False).encode('utf-8')
        self.assertEqual(hashlib.sha256(canonical).hexdigest(), checksum)
        self.assertEqual(document['data'], self.data.payload())
        self.assertEqual(fmt.decode_backup(raw), self.data)
        self.assertNotIn(b'NUNCA_EXPORTAR', raw)
        self.assertGreater(len(self.prompts[-1].body), 16_000)

    def test_sparse_and_invalid_preferences_are_not_fabricated(self):
        self.snapshot['preferences'] = {
            'engine': 'firebird3', 'grid_page_size': 30, 'theme': 'dark',
            'cache': 0, 'future_field': 'NUNCA_EXPORTAR',
        }
        review = self.service.prepare_export()
        expected = {'engine': 'firebird3', 'grid_page_size': 30, 'theme': 'dark'}
        self.assertEqual(dict(review.preferences), expected)
        self.assertCountEqual(review.missing_preferences, ('host', 'output', 'restore_last_connection'))
        self.assertEqual(review.invalid_preferences, ('cache',))
        self.assertEqual(review.omitted, 2)
        data = fmt.BackupData(review.preferences, review.odbc_drivers)
        self.service.export(self.root, 'sparse', data)
        raw = (self.root / 'sparse.dbrebackup').read_bytes()
        self.assertEqual(dict(fmt.decode_backup(raw).preferences), expected)
        self.assertNotIn(b'NUNCA_EXPORTAR', raw)

    def test_missing_consent_never_creates_destination(self):
        with self.assertRaises(fmt.BackupError) as failure:
            self.service.export(self.root, 'unapproved', self.data)
        self.assertEqual(failure.exception.code, 'REVISAO')
        self.assertFalse((self.root / 'unapproved.dbrebackup').exists())

    def test_checksum_rejects_tampered_prompt(self):
        self.export()
        raw = (self.root / 'complete.dbrebackup').read_bytes()
        with self.assertRaises(fmt.BackupError) as failure:
            fmt.decode_backup(raw.replace(b'p.codigo', b'p.altera', 1))
        self.assertEqual(failure.exception.code, 'INTEGRIDADE')

    def test_staged_corruption_is_not_published(self):
        read = backup._read

        def corrupt(path):
            return read(path) + b'corruption'

        with patch.object(backup, '_read', side_effect=corrupt):
            with self.assertRaises(fmt.BackupError) as failure:
                self.export('corrupt')
        self.assertEqual(failure.exception.code, 'INTEGRIDADE')
        self.assertFalse((self.root / 'corrupt.dbrebackup').exists())
        self.assertFalse(list(self.root.glob('.dbre-backup-*.tmp')))

    def test_cancel_and_existing_file_are_not_overwritten(self):
        self.export()
        path = self.root / 'complete.dbrebackup'
        original = path.read_bytes()
        with self.assertRaises(fmt.BackupError) as failure:
            self.export()
        self.assertEqual(failure.exception.code, 'ARQUIVO_EXISTENTE')
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(fmt.BackupError) as failure:
            self.export('cancelled', cancel=cancel)
        self.assertEqual(failure.exception.code, 'CANCELADO')
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.root / 'cancelled.dbrebackup').exists())

    def test_preference_types_are_strict_and_old_backups_remain_readable(self):
        self.assertFalse(fmt.valid_preference('cache', 1))
        self.assertFalse(fmt.valid_preference('grid_page_size', True))
        self.assertFalse(fmt.valid_preference('host', {'password': 'fixture'}))
        self.assertFalse(fmt.valid_preference('output', '\x00'))
        self.assertFalse(fmt.valid_preference('unknown', 'fixture'))
        old = fmt.BackupData((('engine', 'sqlite'), ('theme', 'light')), (), ())
        encoded, _ = fmt.encode_backup(old)
        self.assertEqual(fmt.decode_backup(encoded), old)


if __name__ == '__main__':
    unittest.main()
