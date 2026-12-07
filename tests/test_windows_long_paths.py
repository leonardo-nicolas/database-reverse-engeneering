"""Focused regressions for the Windows path-length failure; no network or vault."""
from __future__ import annotations

import errno
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from xml.dom import minidom

from dbre.optional_drivers import filesystem_path, _inventory, operation_error
from scripts.enable_windows_long_paths import ASM3, SETTINGS, enable_manifest, long_path_enabled

ORIGINAL = b'''<?xml version="1.0" encoding="UTF-8"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security><requestedPrivileges>
      <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
    </requestedPrivileges></security>
  </trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings><dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true</dpiAware></windowsSettings>
  </application>
</assembly>'''


class LongPathTests(unittest.TestCase):
    def test_manifest_preserves_existing_settings_and_privileges(self):
        self.assertFalse(long_path_enabled(ORIGINAL))
        updated = enable_manifest(ORIGINAL)
        self.assertTrue(long_path_enabled(updated))
        self.assertEqual(enable_manifest(updated), updated)
        doc = minidom.parseString(updated)
        self.assertEqual(doc.getElementsByTagNameNS(ASM3, 'requestedExecutionLevel')[0].getAttribute('level'), 'asInvoker')
        self.assertEqual(doc.getElementsByTagNameNS('http://schemas.microsoft.com/SMI/2005/WindowsSettings', 'dpiAware')[0].firstChild.data, 'true')
        self.assertEqual(len(doc.getElementsByTagNameNS(SETTINGS, 'longPathAware')), 1)

    def test_manifest_can_add_missing_application(self):
        raw = b'<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0"/>'
        self.assertTrue(long_path_enabled(enable_manifest(raw)))

    def test_error_reports_only_safe_fields(self):
        exc = OSError(errno.ENAMETOOLONG, 'private diagnostic', 'private-fixture')
        result = operation_error(exc)
        self.assertIn('errno=', result)
        self.assertIn('comprimento do caminho=', result)
        self.assertNotIn('private-fixture', result)
        self.assertNotIn('private diagnostic', result)

    @unittest.skipUnless(os.name == 'nt', 'Windows extended paths')
    def test_long_notice_preserves_contents_and_relative_inventory(self):
        root = Path(tempfile.mkdtemp(prefix='dbre-path-'))
        try:
            relative = Path('site-packages') / ('fixture_' + 'a' * 100) / ('licenses_' + 'b' * 100) / ('NOTICE_' + 'c' * 100 + '.txt')
            path = filesystem_path(root / relative)
            self.assertGreater(len(str(root / relative)), 260)
            path.parent.mkdir(parents=True)
            path.write_bytes(b'original notice')
            self.assertEqual(path.read_bytes(), b'original notice')
            self.assertIn(relative.as_posix(), _inventory(root))
            self.assertEqual(filesystem_path(path), path)
        finally:
            shutil.rmtree(filesystem_path(root))


if __name__ == '__main__':
    unittest.main()
