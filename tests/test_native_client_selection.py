from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio
import tempfile
import unittest

from dbre import connectors, native_updates as updates

WIN64=updates.Target('Windows','x64',64)
WIN32=updates.Target('Windows','x86',32)


def fixture(root,kind,version,name=None,target=WIN64):
    path=Path(root)/'native_clients'/target.key/kind/version/'runtime'/'client'/ (name or ('oci.dll' if kind=='oracle' else 'fbclient.dll'))
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(b'fixture')
    return path


class ClientSelectionTests(unittest.TestCase):
    def test_managed_only_extracted_compatible_clients(self):
        with tempfile.TemporaryDirectory() as root:
            old=fixture(root,'firebird','3.0.12')
            new=fixture(root,'firebird','5.0.4.1812')
            bad=fixture(root,'firebird','4.0.5')
            fixture(root,'firebird','2.5.9',target=WIN32)
            (Path(root)/'native_clients'/WIN64.key/'firebird'/'6.0.0').mkdir()
            with patch.object(updates,'_pe_matches',side_effect=lambda p,t:p!=bad):
                items=updates.managed_clients(root,WIN64,'firebird')
                self.assertEqual([(i.version,i.path) for i in items],[('5.0.4.1812',str(new)),('3.0.12',str(old))])
                self.assertEqual(updates.managed_paths(root,WIN64,'firebird'),[str(new),str(old)])

    def test_oracle_accepts_directory_or_oci_file(self):
        with tempfile.TemporaryDirectory() as root:
            dll=fixture(root,'oracle','23.26.4.0.0')
            with patch.object(updates,'_pe_matches',return_value=True):
                for value in (str(dll),str(dll.parent)):
                    self.assertEqual(updates.validate_client_path('oracle',value,WIN64),str(dll.parent.resolve()))
            self.assertEqual(updates.validate_client_path('oracle','',WIN64),'')
            with self.assertRaisesRegex(updates.NativeLibraryError,'não encontrado'):
                updates.validate_client_path('oracle',str(dll.parent/'absent'),WIN64)

    def test_manual_dll_invalid_or_wrong_arch(self):
        with tempfile.TemporaryDirectory() as root:
            dll=Path(root)/'my-client.dll'; dll.write_bytes(b'test')
            with patch.object(updates,'_pe_matches',return_value=False):
                with self.assertRaisesRegex(updates.NativeLibraryError,'incompatível'):
                    updates.validate_client_path('firebird',str(dll),WIN64)
            with patch.object(updates,'_pe_matches',return_value=True):
                self.assertEqual(updates.validate_client_path('firebird',str(dll),WIN64),str(dll.resolve()))
            with self.assertRaisesRegex(updates.NativeLibraryError,'não encontrado'):
                updates.validate_client_path('firebird',str(dll)+'missing',WIN64)

    def test_pe_arch_and_dll_flag(self):
        import sys
        fake=SimpleNamespace(PE=MagicMock(),PEFormatError=ValueError)
        pe=fake.PE.return_value
        with patch.dict(sys.modules,{'pefile':fake}):
            for machine,flags,expected in [(0x8664,0x2000,True),(0x14c,0x2000,False),(0xaa64,0x2000,False),(0x8664,0x0002,False)]:
                pe.FILE_HEADER=SimpleNamespace(Machine=machine,Characteristics=flags)
                self.assertEqual(updates._pe_matches('file',WIN64),expected)

    def test_firebird_prevents_silent_library_switch(self):
        driver=MagicMock()
        with patch.object(connectors,'_firebird_clients',{}):
            connectors._prepare_firebird_client(driver,'firebird3','a.dll')
            connectors._prepare_firebird_client(driver,'firebird3','a.dll')
            driver.load_api.assert_called_once_with('a.dll')
            with self.assertRaisesRegex(updates.NativeLibraryError,'Reinicie'):
                connectors._prepare_firebird_client(driver,'firebird3','b.dll')
            with self.assertRaisesRegex(updates.NativeLibraryError,'Reinicie'):
                connectors._prepare_firebird_client(driver,'firebird25','')

    def test_oracle_revalidates_init_and_refuses_thin_after_thick(self):
        driver=MagicMock();driver.is_thin_mode.return_value=False
        connectors._prepare_oracle_client(driver,True,'client-a')
        driver.init_oracle_client.assert_called_once_with(lib_dir='client-a')
        driver.init_oracle_client.side_effect=RuntimeError('different args')
        with self.assertRaisesRegex(updates.NativeLibraryError,'Reinicie'):
            connectors._prepare_oracle_client(driver,True,'client-b')
        with self.assertRaisesRegex(updates.NativeLibraryError,'Reinicie'):
            connectors._prepare_oracle_client(driver,False,'')

try:
    import flet as ft
    import app
except ImportError:
    ft=None

@unittest.skipIf(ft is None,'Flet não instalado')
class ClientSelectionUITests(unittest.TestCase):
    def test_visible_choices_and_manual_path_not_overwritten(self):
        class Page:
            def __init__(self):
                self.controls=[];self.dialogs=[];self.window=SimpleNamespace();self.width=1450;self.height=920
            def update(self): pass
            def add(self,*controls): self.controls.extend(controls)
            def show_dialog(self,dialog): self.dialogs.append(dialog)
            def pop_dialog(self): self.dialogs.pop()
        class FakeVault:
            recovery_notice=''
            def __init__(self,root): self.path=Path(root)/'config.db'
            def get(self,key,default=None): return {'engine':'firebird3'} if key=='preferences' else default
            def saved_connections(self,category): return []
            def library_paths(self,category): return []
        def walk(control):
            yield control
            for child in getattr(control,'controls',[]) or []:
                yield from walk(child)
            content=getattr(control,'content',None)
            if isinstance(content,ft.Control): yield from walk(content)
        with tempfile.TemporaryDirectory() as root:
            fb=fixture(root,'firebird','5.0.4.1812')
            ora=fixture(root,'oracle','23.26.4.0.0')
            page=Page()
            with patch.object(app,'Vault',return_value=FakeVault(root)),patch.object(app,'current_target',return_value=WIN64),patch.object(updates,'_pe_matches',return_value=True):
                app.main(page)
                nodes=list(walk(page.controls[0]))
                group=next(c for c in nodes if isinstance(c,ft.Column) and c.controls and isinstance(c.controls[0],ft.Text) and c.controls[0].value=='Biblioteca Firebird (DLL / SO / dylib)')
                dropdown,status,buttons,field=group.controls[1],group.controls[2],group.controls[3],group.controls[5]
                self.assertTrue(group.visible)
                self.assertEqual([o.key for o in dropdown.options],[str(fb)])
                self.assertIn('5.0.4.1812',status.value)
                dropdown.value=str(fb);dropdown.on_select(None)
                self.assertEqual(field.value,str(fb))
                field.value='my-own.dll';field.on_change(SimpleNamespace(control=field))
                self.assertIsNone(dropdown.value)
                buttons.controls[0].on_click(None)
                self.assertEqual(field.value,'my-own.dll')
                newer=fixture(root,'firebird','5.0.5.1')
                buttons.controls[0].on_click(None)
                self.assertEqual([o.key for o in dropdown.options],[str(newer),str(fb)])
                self.assertEqual(field.value,'my-own.dll')
                buttons.controls[1].on_click(None)
                self.assertEqual(field.value,'')
                self.assertIsNone(dropdown.value)
                group.controls[6].controls[1].on_click(None)
                dialog=page.dialogs[-1]
                url=dialog.content.controls[0]
                launcher=SimpleNamespace(launch_url=AsyncMock())
                with patch.object(ft,'UrlLauncher',return_value=launcher):
                    url.value='file:///tmp/client.dll'
                    asyncio.run(dialog.actions[1].on_click(None))
                    launcher.launch_url.assert_not_awaited()
                    self.assertIsNotNone(url.error_text)
                    url.value='https://example.invalid/client.zip'
                    asyncio.run(dialog.actions[1].on_click(None))
                    launcher.launch_url.assert_awaited_once_with(url.value)
                    self.assertNotIn(dialog,page.dialogs)
                oracle_group=next(c for c in nodes if isinstance(c,ft.Column) and c.controls and isinstance(c.controls[0],ft.Text) and c.controls[0].value=='Diretório Oracle Instant Client (Thick)')
                self.assertFalse(oracle_group.visible)
                self.assertEqual(oracle_group.controls[1].options,[])
                engine=next(c for c in nodes if isinstance(c,ft.Dropdown) and c.label=='SGBD')
                engine.value='oracle';engine.on_select(None)
                self.assertTrue(oracle_group.visible)
                self.assertEqual([o.key for o in oracle_group.controls[1].options],[str(ora.parent)])
                oracle_group.controls[1].value=str(ora.parent);oracle_group.controls[1].on_select(None)
                self.assertEqual(oracle_group.controls[5].value,str(ora.parent))
                engine.value='firebird3';engine.on_select(None)
                self.assertEqual(field.value,'')

if __name__=='__main__': unittest.main()
