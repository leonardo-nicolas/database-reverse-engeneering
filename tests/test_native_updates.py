from __future__ import annotations
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from dbre import native_updates as updates

DIGEST = 'a' * 64
WIN64 = updates.Target('Windows','x64',64)
WIN32 = updates.Target('Windows','x86',32)
LINUX = updates.Target('Linux','x64',64)

class NativeUpdateTests(unittest.TestCase):
    def test_process_arch_not_host_arch(self):
        with patch.object(updates.platform,'system',return_value='Windows'), patch.object(updates.platform,'machine',return_value='AMD64'), patch.object(updates.sysconfig,'get_platform',return_value='win32'), patch.object(updates.struct,'calcsize',return_value=4):
            self.assertEqual(updates.current_target(),WIN32)
        self.assertIn('microsoft-windows-32',updates.official_url('oracle',WIN32))
        self.assertIn('winx64-64',updates.official_url('oracle',WIN64))
        self.assertIn('linux-x86-64',updates.official_url('oracle',LINUX))

    def test_oracle_only_basic_official_arch_and_checksum(self):
        def row(name,label='Basic Package',host='download.oracle.com',digest=DIGEST):
            return f'<tr><td><a href="https://{host}/otn/{name}">{label}</a></td><td>{name} SHA256 {digest}</td></tr>'
        good='instantclient-basic-windows.x64-23.26.4.0.0.zip'
        legacy='instantclient-basic-windows.x64-19.33.0.0.0dbru.zip'
        html='<table>'+row(good)+row(legacy)+row('instantclient-basic-nt-21.23.0.0.0.zip')+row('instantclient-basiclite-windows.x64-23.26.4.0.0.zip','Basic Light Package')+row(good,host='untrusted.invalid')+row(good,digest='bad')+'</table>'
        packages=updates.oracle_packages(html,WIN64)
        self.assertEqual([p.version for p in packages],['23.26.4.0.0','19.33.0.0.0'])
        self.assertEqual(len(updates.oracle_packages(html,WIN32)),1)

    def test_oracle_platform_specific_basic_label(self):
        for target,name,label in [(LINUX,'instantclient-basic-linux.x64-23.26.4.0.0.zip','Basic Package (ZIP)'),(updates.Target('Darwin','arm64',64),'instantclient-basic-macos.arm64-23.26.3.0.0.dmg','Basic Package (DMG)')]:
            html=f'<table><tr><td><a href="https://download.oracle.com/otn/{name}">{label}</a></td><td>SHA256 {DIGEST}</td></tr></table>'
            self.assertEqual([p.name for p in updates.oracle_packages(html,target)],[name])

    def test_firebird_releases_filter_platform_and_prerelease(self):
        def asset(name,digest='sha256:'+DIGEST):
            return {'name':name,'digest':digest,'browser_download_url':'https://github.com/FirebirdSQL/firebird/releases/download/v5.0.4/'+name}
        good='Firebird-5.0.4.1812-0-windows-x64.zip'
        other='Firebird-5.0.4.1812-0-windows-x86.zip'
        releases=[{'assets':[asset(good),asset(other),asset('Firebird-5.0.4.1812-0-linux-x64.tar.gz'),asset('Firebird-5.0.4.1812-0-windows-x64.exe'),asset('Firebird-4.0.7.3271-0-x64.zip',None)]},{'prerelease':True,'assets':[asset('Firebird-6.0.0.1234-0-windows-x64.zip')]}]
        self.assertEqual([p.name for p in updates.firebird_packages(releases,WIN64)],[good])
        self.assertEqual([p.name for p in updates.firebird_packages(releases,WIN32)],[other])
        self.assertEqual(len(updates.firebird_packages(releases,LINUX)),1)

    def test_download_integrity_and_no_overwrite(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def iter_content(self,*args): yield b'fixture'
        good=updates.Package('oracle','23.26.4.0.0','instantclient-basic-linux.x64-23.26.4.0.0.zip','https://download.oracle.com/otn/instantclient-basic-linux.x64-23.26.4.0.0.zip',hashlib.sha256(b'fixture').hexdigest())
        bad=updates.Package(good.kind,good.version,good.name,good.url,DIGEST)
        with tempfile.TemporaryDirectory() as root, patch.object(updates,'_get',return_value=Response()):
            with self.assertRaisesRegex(ValueError,'SHA-256'):
                updates.download_package(root,LINUX,bad)
            self.assertEqual(updates.managed_versions(root,LINUX,'oracle'),[])
            path=updates.download_package(root,LINUX,good)
            self.assertEqual(path.read_bytes(),b'fixture')
            self.assertEqual(updates.managed_versions(root,LINUX,'oracle'),[good.version])
            with self.assertRaises(FileExistsError):
                updates.download_package(root,LINUX,good)

    def test_archive_path_traversal_and_arch_check(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root)
            archive=root/'unsafe.zip'
            with zipfile.ZipFile(archive,'w') as z: z.writestr('../oci.dll',b'bad')
            with self.assertRaisesRegex(ValueError,'Caminho inseguro'):
                updates._extract_windows(archive,root/'out','oracle',WIN64)
            self.assertFalse((root/'oci.dll').exists())
            archive=root/'good.zip'
            with zipfile.ZipFile(archive,'w') as z: z.writestr('instantclient/oci.dll',b'fixture')
            with patch.object(updates,'_pe_matches',return_value=False):
                with self.assertRaisesRegex(ValueError,'incompatível'):
                    updates._extract_windows(archive,root/'out2','oracle',WIN64)
            with patch.object(updates,'_pe_matches',return_value=True):
                updates._extract_windows(archive,root/'out3','oracle',WIN64)
                self.assertTrue((root/'out3/instantclient/oci.dll').exists())

    def test_reject_redirect_before_request(self):
        with patch('requests.Session') as session:
            with self.assertRaises(ValueError): updates._get('http://download.oracle.com/file',{'download.oracle.com'})
            session.assert_not_called()

if __name__=='__main__': unittest.main()
