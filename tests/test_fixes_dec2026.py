"""SQLite real + simulação em memória dos catálogos externos.
Não acessa servidores SQL Server/PostgreSQL/Firebird/MySQL reais.
"""
import importlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dbre.model import Profile
from dbre.catalogs import SQL, fetch_catalog
from dbre.discovery import discover_databases
from dbre.service import count_tables, firebird_count_block, make_count_union
from dbre.cancellation import CancellationController, InventoryCancelled, active_controller
from dbre.connectors import query


class Conn:
    def close(self):
        pass


class TestRegression(unittest.TestCase):
    def test_sqlserver_reserved_aliases(self):
        self.assertIn('AS [Identity]', SQL['sqlserver']['tabelas'])
        self.assertNotIn('AS Identity,', SQL['sqlserver']['tabelas'])
        self.assertIn('AS [FillFactor]', SQL['sqlserver']['indices'])
        self.assertNotIn('AS FillFactor,', SQL['sqlserver']['indices'])

    def test_firebird_union_order_by_positions(self):
        for name in ('firebird25','firebird3'):
            self.assertTrue(SQL[name]['rotinas'].strip().endswith('ORDER BY 2,1'))

    def test_fdb_routines_fetch_sources_separately(self):
        profile = Profile(kind='firebird25')
        procedure = {'NomeObjeto': 'DEMONSTRACAO', 'CodigoFonte': 'BEGIN SUSPEND; END'}
        trigger = {'NomeObjeto': 'TRIGGER LONGO', 'CodigoFonte': 'BEGIN NEW.ID = 1; END'}
        for legacy in (False, True):
            with self.subTest(legacy=legacy), \
                    patch('dbre.catalogs.fb_needs_legacy_sql', return_value=legacy), \
                    patch('dbre.catalogs.query', side_effect=[[procedure], [trigger]]) as query_catalog:
                result = fetch_catalog(Conn(), profile, 'rotinas')
                self.assertEqual([row['CodigoFonte'] for row in result.rows],
                                 [procedure['CodigoFonte'], trigger['CodigoFonte']])
                queries = [call.args[1] for call in query_catalog.call_args_list]
                self.assertTrue(all('UNION ALL' not in sql and sql.endswith('ORDER BY 1') for sql in queries))
                self.assertIn('RDB$PROCEDURES', queries[0])
                self.assertIn('RDB$TRIGGERS', queries[1])

    def test_pg_discovery_casefold(self):
        fake=[{'banco':'clientes','charsetbanco':'UTF8','collationbanco':'pt_BR.utf8'}]
        with patch('dbre.discovery.connect',return_value=Conn()), \
             patch('dbre.discovery.query',return_value=fake):
            found=discover_databases(Profile(kind='postgresql',host='localhost'))
        self.assertEqual(found[0].name,'clientes')
        self.assertEqual(found[0].charset,'UTF8')
        self.assertEqual(found[0].collation,'pt_BR.utf8')

    def test_pg_discovery_admin_fallback_on_query_exception(self):
        attempted=[]
        def connector(p):
            attempted.append(p.database)
            return Conn()
        with patch('dbre.discovery.connect',side_effect=connector), \
             patch('dbre.discovery.query',side_effect=[RuntimeError('acesso negado'),
                   [{'Banco':'clientes','CharsetBanco':'UTF8','CollationBanco':'C'}]]):
            found=discover_databases(Profile(kind='postgresql',host='localhost'))
        self.assertEqual(attempted,['postgres','template1'])
        self.assertEqual(found[0].name,'clientes')

    def test_count_union_quotes_and_no_duplicate(self):
        pairs=[('dbo','Pedidos'),('dbo','Nome]A')]
        sql=make_count_union('sqlserver',pairs)
        self.assertIn('FROM [dbo].[Nome]]A]',sql)
        self.assertEqual(sql.count('UNION ALL'),1)
        self.assertNotIn('Identity',sql)
        sql=make_count_union('postgresql',[('público','O\'Hara')])
        self.assertIn('"público"."O\'Hara"',sql)
        self.assertIn("'O''Hara'",sql)
        mysql=make_count_union('mysql',[('base','A\\B')])
        self.assertIn('CONVERT(0x',mysql)
        self.assertIn('`A\\B`',mysql)

    def test_count_independent_of_columns(self):
        captured=[]
        def fake_query(conn,sql,**kw):
            captured.append(sql)
            if 'FROM sys.tables' in sql:
                return [{'Schema':'dbo','Tabela':'A'}, {'Schema':'dbo','Tabela':'B'}]
            return [{'Schema':'dbo','Tabela':'A','TotalRegistros':2},
                    {'Schema':'dbo','Tabela':'B','TotalRegistros':3}]
        with patch('dbre.service.query',side_effect=fake_query), \
             patch('dbre.service.fetch_catalog',side_effect=AssertionError('não leia colunas')):
            ds=count_tables(Conn(),Profile(kind='sqlserver'))
        self.assertEqual([x['TotalRegistros'] for x in ds.rows],[2,3])
        self.assertTrue(any('UNION ALL' in sql for sql in captured))

    def test_firebird_server_dynamic_count_and_error(self):
        captured=[]
        def fake_query(conn,sql,**kw):
            captured.append(sql)
            if 'EXECUTE BLOCK RETURNS' in sql:
                for row in [{'Schema':None,'Tabela':'A','TotalRegistros':19,'Erro':None},
                            {'Schema':None,'Tabela':'B','TotalRegistros':None,'Erro':'SQLCODE=-902'}]:
                    kw['on_row'](row)
            return []
        with patch('dbre.service.query',side_effect=fake_query), \
             patch('dbre.catalogs._firebird_columns',return_value={'RDB$RELATION_TYPE'}):
            ds=count_tables(Conn(),Profile(kind='firebird3'))
        self.assertEqual(len(ds.rows),2)
        self.assertEqual(ds.rows[0]['TotalRegistros'],19)
        self.assertIn('-902',ds.rows[1]['Erro'])
        self.assertIn('EXECUTE STATEMENT v_sql',captured[-1])

    def test_firebird_block_no_relation_type(self):
        sql=firebird_count_block(False)
        self.assertIn('RDB$EXTERNAL_FILE IS NULL',sql)
        self.assertNotIn('RDB$RELATION_TYPE',sql)

    def test_cancel_prevents_sqlite_read(self):
        controller=CancellationController()
        controller.request_cancel()
        with sqlite3.connect(':memory:') as conn:
            with active_controller(controller,'sqlite'):
                with self.assertRaises(InventoryCancelled):
                    query(conn,'SELECT 1')

    def test_cancel_sqlite_interrupt(self):
        controller=CancellationController()
        with sqlite3.connect(':memory:',check_same_thread=False) as conn:
            cursor=conn.cursor()
            controller.register(conn,cursor,'sqlite')
            try:
                self.assertTrue(controller.request_cancel())
                with self.assertRaises(InventoryCancelled):
                    controller.check()
            finally:
                controller.clear_active(cursor)
                cursor.close()


if __name__=='__main__':
    unittest.main()
