"""Testes do contrato de exportação total e navegação após integração com Explorar.

Apenas SQLite e funções de arquivo são executados de verdade.
Os outros conectores continuam sem homologação externa.
"""
from __future__ import annotations
import base64
from contextlib import closing
import csv
import hashlib
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from dbre.model import Dataset, KINDS
from dbre.export_selection import choose_inventories, missing_inventories
from dbre.self_contained import export_self_contained
from dbre.exports import export_bundle
from dbre.prompts import first_stage
from dbre.service import load
from dbre.model import Profile


class TestExplorerIntegration(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.root=Path(self.t.name)
        self.all={name:Dataset(name) for name in KINDS}
        self.all['banco'].append({'Banco':'Exemplo','CharsetBanco':'UTF-8'})
        self.all['tabelas'].append({'Schema':'dbo','Tabela':'Produto','Coluna':'Nome','TipoColuna':'NVARCHAR(100)'})
        source_view='CREATE VIEW dbo.[VW_venda] AS\nSELECT N\'PÃO\' AS Nome\nFROM dbo.Produto;'
        self.all['views'].append({'Schema':'dbo','Tabela':'VW_venda','OrdemColuna':1,
                                  'Coluna':'Nome','TipoColuna':'nvarchar',
                                  'DefinicaoView':source_view,'ComentarioTabela':'View com fonte integral'})
        self.all['views'].append({'Schema':'dbo','Tabela':'VW_venda','OrdemColuna':2,
                                  'Coluna':'ProdutoId','DefinicaoView':None})
        self.all['indices'].append({'Schema':'dbo','Tabela':'Produto','Indice':'IX_Produto','ChavePrimaria':True})
        self.all['fks'].append({'SchemaOrigem':'dbo','TabelaOrigem':'Venda','ForeignKey':'FK_venda'})
        self.all['contagens'].append({'Schema':'dbo','Tabela':'Produto','TotalRegistros':123,'Erro':None})
        routines=[('SQL_PROCEDURE','proc','CREATE PROC proc AS\nSELECT 1;'),
                  ('SQL_FUNCTION','func','CREATE FUNCTION func() RETURNS INT AS BEGIN RETURN 1; END;'),
                  ('SQL_TRIGGER','trig','CREATE TRIGGER trig ON dbo.Produto AFTER UPDATE AS SELECT 1;')]
        for typ,name,code in routines:
            self.all['rotinas'].append({'Schema':'dbo','TipoObjeto':typ,'NomeObjeto':name,
                                        'Assinatura':'()','CodigoFonte':code,'Descricao':'definição completa'})
        self.sources=[code for typ,name,code in routines]
        self.source_view=source_view
    def tearDown(self):
        self.t.cleanup()

    def test_todos_requires_7_categories_and_returns_exact_all(self):
        self.assertEqual(len(missing_inventories(self.all)),0)
        self.assertEqual(list(choose_inventories(self.all,'todos')),list(KINDS))
        partial={k:v for k,v in self.all.items() if k!='contagens'}
        self.assertEqual(missing_inventories(partial),['contagens'])
        with self.assertRaisesRegex(ValueError,'contagens'):
            choose_inventories(partial,'todos')

    def test_selfcontained_all_formats_include_complete_ddl_and_all_categories(self):
        prompt=first_stage(self.all,'sqlserver')
        for fmt in ('md','txt','sql'):
            with self.subTest(fmt=fmt):
                p=self.root/f'todos.{fmt}'
                export_self_contained(self.all,p,fmt,prompt,'sqlserver')
                raw=p.read_text(encoding='utf8')
                self.assertIn('ENGENHARIA REVERSA',raw.upper())
                self.assertIn('VW_venda',raw)
                self.assertIn(self.source_view.splitlines()[0],raw)
                self.assertIn("SELECT N'PÃO' AS Nome",raw)
                for source in self.sources:
                    self.assertIn(source.splitlines()[0],raw)
                self.assertNotIn('CodigoFonteBase64',raw)
                self.assertNotIn('GALERIA DE LAYOUTS UNIVERSAIS',raw)
                self.assertIn('Contagens' if False else 'contagens',raw.lower())
                self.assertIn('123',raw)
                self.assertNotIn('RELATORIO_COMPLETO_PRODUTOS.csv',raw)

    def test_base64_source_decoded_and_validated_for_selfcontained(self):
        ds=Dataset('rotinas')
        source='CREATE PROCEDURE x AS SELECT N\'AÇÃO\';\nGO'
        raw=source.encode('utf-8')
        ds.append({'TipoObjeto':'PROCEDURE','NomeObjeto':'x',
                   'CodigoFonteBase64':base64.b64encode(raw).decode('ascii'),
                   'CodigoSHA256':hashlib.sha256(raw).hexdigest(),
                   'CodigoCharset':'UTF-8'})
        path=self.root/'encoded.md'
        export_self_contained({'rotinas':ds},path,'md','PROMPT ETAPA 1','sqlserver')
        doc=path.read_text(encoding='utf-8')
        self.assertIn(source,doc)
        self.assertNotIn('CodigoFonteBase64',doc)
        ds.rows[0]['CodigoSHA256']='00000000000000'
        with self.assertRaisesRegex(ValueError,'SHA256'):
            export_self_contained({'rotinas':ds},self.root/'corrupt.md','md','PROMPT','sqlserver')
        self.assertFalse((self.root/'corrupt.md').exists())

    def test_bundle_includes_views_and_routines_as_plain_sql(self):
        dest=self.root/'full.zip'
        export_bundle(self.all,dest,'PROMPT ETAPA 1')
        with zipfile.ZipFile(dest) as z:
            names=z.namelist()
            for kind in KINDS:
                self.assertIn(f'Metadados/{kind}.csv',names)
            source_files=[n for n in names if n.endswith('.sql')]
            self.assertEqual(len(source_files),4)
            alltext='\n'.join(z.read(n).decode('utf-8') for n in source_files)
            self.assertIn(self.source_view,alltext)
            for src in self.sources:
                self.assertIn(src,alltext)
            self.assertIn('MANIFESTO.json',names)
            manifest=json.loads(z.read('MANIFESTO.json'))
            self.assertTrue(all('sha256' in v for v in manifest['arquivos']))

    def test_gui_has_two_navigation_steps_and_modal_actions(self):
        source=(ROOT/'app.py').read_text(encoding='utf-8')
        self.assertIn('export_trigger=ft.Button(',source)
        self.assertIn('prompt_trigger=ft.Button(',source)
        self.assertIn('def open_export_dialog(',source)
        self.assertIn('def open_prompt_dialog(',source)
        self.assertIn('confirm_fetch_all(',source)
        self.assertIn('Incluir contagens' if False else 'incluir contagens?',source.lower())
        self.assertIn('confirmed_count=True',source)
        self.assertIn('missing_inventories(results)',source)
        self.assertIn('panels={1:connect_panel,2:inventory_panel}',source)
        self.assertNotIn("(3,'3  Exportar')",source)
        self.assertNotIn("(4,'4  Prompt IA')",source)

    def test_really_load_sqlite_and_export_both_source_types(self):
        source_db=self.root/'demo.sqlite'
        with closing(sqlite3.connect(source_db)) as database:
            database.executescript((ROOT/'examples'/'demo.sql').read_text(encoding='utf-8'))
        profile=Profile(kind='sqlite',database=str(source_db))
        views=load(profile,'views')
        self.assertTrue(any(r.get('DefinicaoView') for r in views.rows))
        to_export={'views':views,'rotinas':load(profile,'rotinas')}
        file=self.root/'sqlite_sources.md'
        export_self_contained(to_export,file,'md',first_stage(to_export,'sqlite'),'sqlite')
        self.assertIn('CREATE VIEW',file.read_text(encoding='utf-8').upper())


if __name__=='__main__':
    unittest.main()
