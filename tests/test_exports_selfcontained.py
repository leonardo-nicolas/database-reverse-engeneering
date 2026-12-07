"""Validação real de exportação com dados SQLite; nenhuma conexão externa."""
from __future__ import annotations
import base64
import csv
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dbre.model import Dataset
from dbre.exports import export_dataset, export_routines_folder
from dbre.export_selection import select_routines, choose_inventories, missing_inventories
from dbre.self_contained import export_self_contained, SELF_CONTAINED_DESCRIPTIONS
from dbre.prompts import first_stage


class TestStandaloneExport(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.tables=Dataset(kind='tabelas')
        self.tables.append({'Schema':'main', 'Tabela':'produto', 'Coluna':'descrição',
                            'TipoColuna':'TEXT', 'ComentarioColuna':None})
        self.routines=Dataset(kind='rotinas')
        self.routines.append({'Schema':'dbo', 'TipoObjeto':'SQL_PROCEDURE', 'NomeObjeto':'sp_preco',
            'Assinatura':'(a int)', 'CodigoFonte': 'CREATE PROCEDURE sp_preco AS\nSELECT N\'Ação\';\n-- ```\nSELECT N\'fim\';'})
        self.routines.append({'Schema':'dbo', 'TipoObjeto':'SQL_FUNCTION', 'NomeObjeto':'fn_preco',
            'Assinatura':'()', 'CodigoFonte':'CREATE FUNCTION fn_preco() RETURNS INT AS BEGIN RETURN 3; END;'})
        self.routines.append({'Schema':'dbo', 'TipoObjeto':'SQL_TRIGGER', 'NomeObjeto':'tg_produto',
            'Assinatura':None, 'CodigoFonte':'CREATE TRIGGER tg_produto ON produto AFTER INSERT AS SELECT 1;'})
        self.routines.append({'Schema':'dbo', 'TipoObjeto':'SQL_PROCEDURE', 'NomeObjeto':'sp_preco',
            'Assinatura':'(a varchar(10))', 'CodigoFonte':'CREATE PROCEDURE sp_preco @a varchar(10) AS SELECT @a;'})
        self.routines.append({'Schema':'dbo', 'TipoObjeto':'SQL_FUNCTION', 'NomeObjeto':'fn_criptografada',
            'Assinatura':'()', 'CodigoFonte':None})
        self.available={'tabelas':self.tables,'rotinas':self.routines}
        self.prompt=first_stage(self.available,'sqlserver')

    def tearDown(self):
        self.tmp.cleanup()

    def test_markdown_selfcontained_all(self):
        path=self.root/'documento.md'
        export_self_contained(self.available,path,'md',self.prompt,'sqlserver')
        content=path.read_text(encoding='utf-8')
        self.assertIn('## Prompt prioritário',content)
        self.assertLess(content.index('## Prompt prioritário'),content.index('## Inventário:'))
        self.assertIn('CREATE PROCEDURE sp_preco',content)
        self.assertIn('Ação',content)
        self.assertIn('```sql',content)
        self.assertIn('````sql',content) # fonte contem ```; fence dinamico
        self.assertNotIn('GALERIA DE LAYOUTS UNIVERSAIS',content)
        self.assertNotIn('CodigoFonteBase64',content)
        self.assertIn('"CodigoFonte": null',content) # codigo indisponivel explicitamente

    def test_markdown_view_sql_and_pilcrow(self):
        ds=Dataset(kind='views')
        ds.append({'Schema':'dbo','Tabela':'vw_produtos','DefinicaoView':'CREATE VIEW vw_produtos ¶ AS SELECT 1'})
        target=self.root/'views.md'
        export_self_contained({'views':ds},target,'md',first_stage({'views':ds},'sqlserver'),'sqlserver')
        self.assertIn('CREATE VIEW vw_produtos ¶ AS SELECT 1',target.read_text(encoding='utf-8'))

    def test_txt_complete(self):
        target=self.root/'unico.txt'
        export_self_contained({'rotinas':self.routines},target,'txt',self.prompt,'sqlserver')
        text=target.read_text(encoding='utf-8')
        self.assertIn('PROMPT - ETAPA 1',text)
        self.assertIn('INICIO CodigoFonte',text)
        self.assertIn('FIM CodigoFonte',text)
        self.assertIn('SHA256=',text)
        self.assertIn('CREATE FUNCTION',text)
        self.assertNotIn('CodigoFonteBase64',text)

    def test_sql_documental_safe_comments(self):
        target=self.root/'auto.sql'
        export_self_contained({'rotinas':self.routines},target,'sql',self.prompt,'sqlserver')
        content=target.read_text(encoding='utf-8')
        self.assertTrue(content.startswith('-- '))
        self.assertTrue(all(not line or line.startswith('--') for line in content.splitlines()))
        self.assertIn('--| CREATE TRIGGER tg_produto',content)
        self.assertNotIn('\nCREATE PROCEDURE',content)

    def test_invalid_selfcontained_format(self):
        with self.assertRaises(ValueError):
            export_self_contained(self.available,self.root/'xx.zip','zip',self.prompt,'sqlserver')
        with self.assertRaises(ValueError):
            export_self_contained(self.available,self.root/'xx.txt','md',self.prompt,'sqlserver')
        with self.assertRaises(ValueError):
            export_self_contained({},self.root/'xx.md','md',self.prompt,'sqlserver')

    def test_subselection_independent_of_grid(self):
        chosen=choose_inventories(self.available,'tabelas')
        self.assertEqual(list(chosen),['tabelas'])
        with self.assertRaisesRegex(ValueError,'incompleto'):
            choose_inventories(self.available,'todos')
        self.assertEqual(len(missing_inventories(self.available)),5)
        with self.assertRaises(ValueError):
            choose_inventories(self.available,'indices')

    def test_routine_category_filter(self):
        tr=select_routines(self.routines,'triggers')
        self.assertEqual(len(tr.rows),1)
        self.assertEqual(len(select_routines(self.routines,'procedures').rows),2)
        self.assertEqual(len(select_routines(self.routines,'functions').rows),2)
        self.assertEqual(len(self.routines.rows),5) # original não alterado
        self.assertEqual(len(choose_inventories(self.available,'rotinas','triggers')['rotinas'].rows),1)

    def test_routines_folder_without_zip_and_name_collision(self):
        path=self.root/'Fontes'
        export_routines_folder(self.routines,path,self.prompt)
        self.assertTrue(path.is_dir())
        self.assertFalse(any(f.suffix=='.zip' for f in path.rglob('*')))
        sqls=list(path.rglob('*.sql'))
        self.assertEqual(len(sqls),4)
        manifest=json.loads((path/'MANIFESTO.json').read_text(encoding='utf-8'))
        self.assertEqual(len(manifest),5)
        self.assertEqual(len({m['Arquivo'] for m in manifest if m['Arquivo']}),4)
        self.assertTrue(all(len(m['SHA256'])==64 for m in manifest if m['SHA256']))
        self.assertEqual(len([m for m in manifest if not m['CodigoDisponivel']]),1)
        self.assertIn('ETAPA 1',(path/'PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md').read_text(encoding='utf-8'))
        with self.assertRaises(FileExistsError):
            export_routines_folder(self.routines,path,self.prompt)

    def test_plain_csv_routines_carries_source(self):
        p=self.root/'rotinas.csv'
        export_dataset(self.routines,p,'csv',source_mode='texto')
        with p.open('r',encoding='utf-8',newline='') as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),5)
        self.assertEqual(rows[0]['CodigoFonte'].count('\n'),3)
        self.assertNotIn('CodigoFonteBase64',rows[0])

    def test_base64_csv_remains_available(self):
        p=self.root/'rotinas_b64.csv'
        export_dataset(self.routines,p,'csv',source_mode='base64')
        with p.open('r',encoding='utf-8',newline='') as f:
            row=next(csv.DictReader(f))
        self.assertIn('CREATE PROCEDURE',base64.b64decode(row['CodigoFonteBase64']).decode())
        self.assertEqual(len(row['CodigoSHA256']),64)

    def test_routine_spreadsheet_plain(self):
        for fmt in ('xlsx','ods'):
            path=self.root/f'rotinas.{fmt}'
            export_dataset(self.routines,path,fmt,source_mode='texto')
            self.assertTrue(zipfile.is_zipfile(path))
            with zipfile.ZipFile(path) as z:
                content=b''.join(z.read(n) for n in z.namelist() if n.endswith('.xml'))
                self.assertIn(b'CREATE PROCEDURE',content)

    def test_xlsx_long_code_rejected_not_truncated(self):
        ds=Dataset('rotinas')
        ds.append({'NomeObjeto':'longa','CodigoFonte':'A'*40000})
        with self.assertRaisesRegex(ValueError,'32.767'):
            export_dataset(ds,self.root/'longo.xlsx','xlsx',source_mode='texto')
        self.assertFalse((self.root/'longo.xlsx').exists())
        with self.assertRaisesRegex(ValueError,'32.767'):
            export_dataset(ds,self.root/'longo.ods','ods',source_mode='texto')

    def test_ui_has_exports_and_descriptions(self):
        source=(Path(__file__).resolve().parents[1]/'app.py').read_text(encoding='utf-8')
        self.assertIn('export_inventory=ft.Dropdown',source)
        self.assertIn('selfcontained=ft.Checkbox',source)
        self.assertIn('routine_delivery=ft.Dropdown',source)
        self.assertIn('choose_inventories(results,selection',source)
        self.assertIn('export_self_contained,chosen',source)
        self.assertEqual(len(SELF_CONTAINED_DESCRIPTIONS),3)


if __name__=='__main__':
    unittest.main()
