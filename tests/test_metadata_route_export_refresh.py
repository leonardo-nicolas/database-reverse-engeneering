"""Regressões: NULL verdadeiro, metadados suportados e probes sem acesso DB."""
import csv
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from dbre.catalogs import SQL, normalized_sql_rows, normalize_optional_metadata, to_text
from dbre.connectors import connect
from dbre.exports import export_dataset, spreadsheet_val
from dbre.model import Dataset, Profile, KINDS
from dbre.service import load
from dbre.tunnels import probe_proxy, probe_ssh_hop


class MetadataTests(unittest.TestCase):
    def test_metadata_nullable_fields_every_relevant_inventory(self):
        for kind in ('sqlserver','mysql','postgresql','firebird25','firebird3','oracle','db2'):
            for section in ('tabelas','views','indices','fks','rotinas'):
                ds=Dataset(section)
                ds.append({'Schema':'public','Tabela':'x'})
                normalize_optional_metadata(ds)
                if section in ('tabelas','views'):
                    for field in ('CharsetBanco','CollationBanco','CharsetTabela','CollationTabela',
                                  'CharsetColuna','CollationColuna','ComentarioSchema','ComentarioTabela','ComentarioColuna'):
                        self.assertIn(field,ds.columns,(kind,section,field))
                        self.assertIsNone(ds.rows[0][field])
                elif section=='indices':
                    self.assertIsNone(ds.rows[0]['ComentarioIndice'])
                elif section=='fks':
                    self.assertIsNone(ds.rows[0]['ComentarioForeignKey'])
                else:
                    self.assertIsNone(ds.rows[0]['ComentarioObjeto'])

    def test_catalog_comments_are_real_columns_or_null(self):
        self.assertIn('ROUTINE_COMMENT AS ComentarioObjeto',SQL['mysql']['rotinas'])
        self.assertIn('INDEX_COMMENT AS ComentarioIndice',SQL['mysql']['indices'])
        self.assertIn('TABLE_COLLATION AS CollationTabela',SQL['mysql']['tabelas'])
        self.assertIn('shobj_description',SQL['postgresql']['banco'])
        self.assertIn("obj_description(i.oid,'pg_class') AS \"ComentarioIndice\"",SQL['postgresql']['indices'])
        self.assertIn('tc.REMARKS AS "ComentarioForeignKey"',SQL['db2']['fks'])
        self.assertIn('s.REMARKS AS "ComentarioSchema"',SQL['db2']['tabelas'])
        self.assertIn('CAST(esp.value AS nvarchar(max)) AS ComentarioSchema',SQL['sqlserver']['tabelas'])
        self.assertIn('CAST(ep.value AS nvarchar(max)) AS ComentarioIndice',SQL['sqlserver']['indices'])
        self.assertIn('RDB$DESCRIPTION AS "ComentarioIndice"',SQL['firebird25']['indices'])
        self.assertNotIn('RDB$DESCRIPTION AS "ComentarioForeignKey"',SQL['firebird25']['fks'])
        self.assertIn('cc.COMMENTS AS "ComentarioColuna"',SQL['oracle']['tabelas'])
        self.assertNotIn('Comment on Schema',SQL['oracle']['tabelas'])

    def test_comment_blob_and_missing_are_not_fake_strings(self):
        ds=Dataset('tabelas')
        ds.append({'Tabela':'Teste','ComentarioTabela':b'\xc3\x89 um teste','ComentarioColuna':None})
        normalize_optional_metadata(ds)
        self.assertEqual(ds.rows[0]['ComentarioTabela'],'É um teste')
        self.assertIsNone(ds.rows[0]['ComentarioColuna'])
        self.assertEqual(to_text(memoryview('texto'.encode())),'texto')

    def test_csv_null_text_json_null_and_xlsx_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            ds=Dataset('tabelas')
            ds.append({'Tabela':'Cliente','CollationTabela':None,'ComentarioTabela':None})
            csvpath=Path(tmp)/'inventory.csv'
            export_dataset(ds,csvpath,'csv')
            with csvpath.open(encoding='utf8',newline='') as handle:
                row=next(csv.DictReader(handle))
            self.assertEqual(row['CollationTabela'],'NULL')
            self.assertEqual(row['ComentarioTabela'],'NULL')
            self.assertEqual(spreadsheet_val(None,True),'NULL')
            import json
            jsonpath=Path(tmp)/'inventory.json'
            export_dataset(ds,jsonpath,'json')
            self.assertIsNone(json.loads(jsonpath.read_text())['registros'][0]['CollationTabela'])

    def test_count_does_not_gain_comments(self):
        ds=Dataset('contagens')
        ds.append({'Schema':'main','Tabela':'t','TotalRegistros':2,'Erro':None})
        normalize_optional_metadata(ds)
        self.assertNotIn('ComentarioTabela',ds.columns)
        self.assertNotIn('ComentarioSchema',ds.columns)

    def test_real_sqlite_missing_metadata_is_null_but_bank_charset_is_real(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        src=Path(directory.name)/'demo.sqlite'
        fixture=Path(__file__).resolve().parents[1]/'examples'/'demo.sql'
        with closing(sqlite3.connect(src)) as database:
            database.executescript(fixture.read_text(encoding='utf-8'))
        tables=load(Profile(kind='sqlite',database=str(src)),'tabelas')
        self.assertGreater(len(tables.rows),0)
        self.assertTrue(all(r['CollationTabela'] is None for r in tables.rows))
        self.assertTrue(all(r['ComentarioTabela'] is None for r in tables.rows))
        self.assertTrue(all(r['ComentarioSchema'] is None for r in tables.rows))
        self.assertTrue(all(r['CharsetBanco'] for r in tables.rows))
        ix=load(Profile(kind='sqlite',database=str(src)),'indices')
        self.assertTrue(all(r['ComentarioIndice'] is None for r in ix.rows))


class RouteProbeTests(unittest.TestCase):
    def test_proxy_connects_to_selected_target_then_closes(self):
        socket=Mock()
        with patch('dbre.tunnels._tcp_socket',return_value=socket) as conn:
            msg=probe_proxy({'kind':'socks5','host':'prox','port':1080},'dest.example',3050)
        self.assertIn('dest.example:3050',msg)
        conn.assert_called_once()
        socket.close.assert_called_once()

    def test_proxy_without_proxy_fails(self):
        with self.assertRaisesRegex(ValueError,'Escolha primeiro'):
            probe_proxy({'kind':'none'},'destination',5432)

    def test_hop_probe_tests_predecessors_and_closes_route(self):
        profile=Profile(kind='postgresql',host='db',ssh_hops=[
            {'host':'hop1','user':'u1','port':22},{'host':'hop2','user':'u2','port':2222},
            {'host':'hop3','user':'u3','port':2200}])
        with patch('dbre.tunnels.RouteSession') as klass:
            session=klass.return_value
            session.clients=[Mock(),Mock()]
            msg=probe_ssh_hop(profile,2)
        self.assertIn('Salto 2 autenticado',msg)
        self.assertEqual(len(klass.call_args.args[0].ssh_hops),2)
        session.open.assert_called_once()
        session.close.assert_called_once()
        self.assertEqual(len(profile.ssh_hops),3)

    def test_hop_probe_rejects_invalid_index(self):
        with self.assertRaises(ValueError):
            probe_ssh_hop(Profile(kind='postgresql'),1)

    def test_hop_probe_closes_route_even_on_error(self):
        profile=Profile(kind='postgresql',host='db',ssh_hops=[{'host':'hop','user':'u'}])
        with patch('dbre.tunnels.RouteSession') as klass:
            klass.return_value.open.side_effect=ConnectionError('sem resposta')
            with self.assertRaisesRegex(ConnectionError,'sem resposta'):
                probe_ssh_hop(profile,1)
            klass.return_value.close.assert_called_once()


class UiSourceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source=(Path(__file__).resolve().parents[1]/'app.py').read_text(encoding='utf8')

    def test_grid_combobox_and_preference(self):
        self.assertIn('page_size_choice=ft.Dropdown',self.source)
        self.assertIn("'grid_page_size':int(grid_default.value",self.source)
        self.assertIn('page_size=int(page_size_choice.value',self.source)

    def test_export_choice_and_atomic_refresh(self):
        self.assertIn("async def confirm_export_origin(_):",self.source)
        self.assertIn('Reconectar e consultar dados atualizados',self.source)
        self.assertIn("if refresh:\n                # Cada load() cria uma conexão nova",self.source)
        self.assertIn('fresh: dict[str, Dataset]={}',self.source)
        self.assertIn('results.update(fresh)',self.source)
        self.assertIn('Dados ainda não carregados:',self.source)
        self.assertIn('on_click=confirm_export_origin',self.source)

    def test_proxy_and_each_hop_buttons(self):
        self.assertIn("ft.Button('Testar proxy'",self.source)
        self.assertIn("ft.Button(f'Testar salto {index+1}'",self.source)
        self.assertIn('route_button,route_status',self.source)


if __name__=='__main__':
    unittest.main()
