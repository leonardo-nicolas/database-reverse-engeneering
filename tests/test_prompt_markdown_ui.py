from types import SimpleNamespace
from unittest.mock import patch
import unittest
from pathlib import Path
import tempfile

try:
    import flet as ft
    import app
except ImportError:
    ft=None

@unittest.skipIf(ft is None,'Flet não instalado neste ambiente')
class PromptMarkdownUITests(unittest.TestCase):
    def test_tabs_markdown_edit_preview_cancel_and_save(self):
        class Page:
            def __init__(self):
                self.controls=[]; self.dialogs=[]; self.window=SimpleNamespace(); self.width=1450; self.height=920
            def update(self): pass
            def add(self,*controls): self.controls.extend(controls)
            def show_dialog(self,dialog): self.dialogs.append(dialog)
            def pop_dialog(self): self.dialogs.pop()
        class FakeVault:
            recovery_notice=''
            def __init__(self,root):
                self.path=Path(root)/'config.db'; self.values={'stages':[{'title':'**Título**','body':'# Corpo\n\n```sql\nSELECT 1;\n```'}]}
            def get(self,key,default=None): return self.values.get(key,default)
            def put(self,key,value): self.values[key]=value
            def saved_connections(self,category): return []
            def library_paths(self,category): return []
        with tempfile.TemporaryDirectory() as root:
            page=Page(); vault=FakeVault(root)
            with patch.object(app,'Vault',return_value=vault): app.main(page)
            page.appbar.actions[0].on_click(None)
            settings=page.dialogs[-1]
            tabs=settings.content.content
            bar,views=tabs.content.controls
            self.assertEqual([t.label for t in bar.tabs],['Geral','Prompt IA','Conexões salvas','Atualizações','Drivers Python','Backup'])
            self.assertGreater(settings.content.width,850)
            prompts=views.controls[1].content
            card=prompts.controls[2].controls[0].content
            title,title_button=card.controls[0].controls
            body,body_button=card.controls[1].controls
            self.assertEqual(title.value,'**Título**')
            body_button.on_click(None)
            dialog=page.dialogs[-1]
            edit,preview=dialog.content.content.content.controls[1].controls
            source=edit.controls[0]; markdown=preview.controls[0]
            self.assertIsInstance(markdown,ft.Markdown)
            source.value='# Modificado\n\n| A | B |\n|---|---|\n|1|2|'
            source.on_change(SimpleNamespace(control=source))
            self.assertEqual(markdown.value,source.value)
            dialog.actions[0].on_click(None)
            self.assertNotEqual(body.value,source.value)
            body_button.on_click(None)
            dialog=page.dialogs[-1]
            source=dialog.content.content.content.controls[1].controls[0].controls[0]
            source.value='**Novo**\n\n`SQL`'
            dialog.actions[1].on_click(None)
            self.assertEqual(body.value,source.value)
            self.assertNotEqual(vault.values['stages'][0]['body'],source.value)
            settings.actions[1].on_click(None)
            self.assertEqual(vault.values['stages'][0]['body'],source.value)
            self.assertEqual(vault.values['stages'][0]['title'],'**Título**')

if __name__=='__main__': unittest.main()
