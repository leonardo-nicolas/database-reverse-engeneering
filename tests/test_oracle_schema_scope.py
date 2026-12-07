"""Regressões de schema e Oracle: não executam conexões remotas."""
from __future__ import annotations
from pathlib import Path
import unittest
from unittest.mock import patch

from dbre.model import Profile
from dbre.catalogs import SQL, scope_catalog_sql, fetch_catalog, schema_literal
from dbre.discovery import list_schemas, SCHEMA_CAPABLE
from dbre.service import _list_count_tables
from dbre.errors import public_error


class OracleScopeTests(unittest.TestCase):
    def test_oracle_default_length_actual_dictionary_column(self):
        sql = SQL['oracle']['tabelas']
        self.assertIn('c.DEFAULT_LENGTH AS "ComprimentoDefault"',sql)
        self.assertNotIn('DATA_DEFAULT_LENGTH',sql)

    def test_oracle_single_schema_filters_each_catalog_without_dba(self):
        profile=Profile(kind='oracle',schema='Meu"Schema')
        aliases={'tabelas':'t.OWNER','views':'v.OWNER','indices':'i.TABLE_OWNER',
                 'fks':'fk.OWNER','rotinas':'s.OWNER'}
        for section,alias in aliases.items():
            with self.subTest(section=section):
                sql=scope_catalog_sql(profile,section,SQL['oracle'][section])
                self.assertIn(f"AND {alias} = 'Meu\"Schema'",sql)
                self.assertNotIn('OWNER NOT IN',sql)
                self.assertNotIn('DBA_',sql)

    def test_oracle_regular_all_excludes_system_explicit_all_does_not(self):
        base=SQL['oracle']['tabelas']
        self.assertIn("t.OWNER NOT IN ('SYS'",scope_catalog_sql(Profile(kind='oracle'), 'tabelas', base))
        self.assertNotIn('OWNER NOT IN',scope_catalog_sql(Profile(kind='oracle',schema='*'),'tabelas',base))

    def test_oracle_literal_escaped_without_sql_injection(self):
        sql=scope_catalog_sql(Profile(kind='oracle',schema="X' OR 1=1 --"), 'views', SQL['oracle']['views'])
        self.assertIn("v.OWNER = 'X'' OR 1=1 --'",sql)

    def test_collation_probe_only_uses_oracle_12_2_column_when_available(self):
        p=Profile(kind='oracle',schema='HR')
        for available in (True,False):
            captured=[]
            def fake_query(conn,sql):
                captured.append(sql)
                if 'SELECT COLLATION FROM ALL_TAB_COLS WHERE 1=0' in sql:
                    if not available:
                        raise RuntimeError('ORA-00904')
                    return []
                if 'DATA_DEFAULT AS' in sql:
                    return []
                return [{'Schema':'HR','Tabela':'T1','Coluna':'C','TipoColuna':'VARCHAR2'}]
            with self.subTest(available=available):
                with patch('dbre.catalogs.query',side_effect=fake_query):
                    fetch_catalog(None,p,'tabelas')
                self.assertIn('c.COLLATION AS "CollationColuna"' if available
                              else 'CAST(NULL AS VARCHAR2(100)) AS "CollationColuna"',
                              captured[1])

    def test_oracle_source_join_and_defaults_scope(self):
        p=Profile(kind='oracle',schema='PROD')
        captured=[]
        def fake_query(conn,sql):
            captured.append(sql)
            if 'SELECT COLLATION FROM ALL_TAB_COLS WHERE 1=0' in sql:
                return []
            if 'DATA_DEFAULT AS' in sql:
                return [{'Schema':'PROD','Tabela':'T1','Coluna':'ID','DefaultOuExpressao':'42'}]
            return [{'Schema':'PROD','Tabela':'T1','Coluna':'ID','TipoColuna':'NUMBER','ColunaComputada':0}]
        with patch('dbre.catalogs.query',side_effect=fake_query):
            result=fetch_catalog(object(),p,'tabelas')
        self.assertEqual(result.rows[0]['ValorPadrao'],'42')
        self.assertEqual(len(captured),3)
        self.assertIn("t.OWNER = 'PROD'",captured[1])
        self.assertIn("OWNER = 'PROD'",captured[2])

    def test_count_catalog_is_filtered_at_server(self):
        for kind in SCHEMA_CAPABLE:
            captured=[]
            def q(conn,sql):
                captured.append(sql)
                return [{'Schema':'S','Tabela':'T'}]
            p=Profile(kind=kind,schema='S')
            with patch('dbre.service.query',side_effect=q):
                self.assertEqual(_list_count_tables(None,p), [('S','T')])
            self.assertEqual(len(captured),1)
            if kind in ('mysql','mariadb','postgresql'):
                self.assertIn('AND',captured[0])
            else:
                self.assertIn("'S'",captured[0])

    def test_postgres_and_mysql_scope_guarded_against_backslash(self):
        for kind in ('postgresql','mysql','mariadb'):
            sql=scope_catalog_sql(Profile(kind=kind,schema="a'\\;DROP TABLE t;--"),
                                  'rotinas',SQL[kind]['rotinas'])
            self.assertEqual(sql.count('UNION ALL'),1)
            self.assertNotIn('DROP TABLE',sql)
            literal= schema_literal(kind,"a'\\;DROP TABLE t;--")
            self.assertEqual(sql.count(literal),2)

    def test_mysql_and_postgres_specific_system_schema_not_hidden(self):
        for kind,schema in [('postgresql','pg_catalog'),('mysql','mysql')]:
            sql=scope_catalog_sql(Profile(kind=kind,schema=schema),'tabelas',SQL[kind]['tabelas'])
            self.assertNotIn('NOT IN',sql)

    def test_mysql_selected_schema_reports_its_own_database_metadata(self):
        queries=[]
        def fake_query(conn,sql):
            queries.append(sql)
            return [{'Banco':'comercial','CharsetBanco':'utf8mb4',
                     'CollationBanco':'utf8mb4_unicode_ci'}]
        with patch('dbre.catalogs.query',side_effect=fake_query):
            ds=fetch_catalog(None,Profile(kind='mysql',schema='comercial'), 'banco')
        self.assertIn('SCHEMA_NAME=CONVERT(0x', queries[0])
        self.assertEqual(ds.rows[0]['CharsetBanco'],'utf8mb4')

    def test_schema_listing_only_visible_owners(self):
        for kind in SCHEMA_CAPABLE:
            p=Profile(kind=kind)
            with patch('dbre.discovery.query',return_value=[{'Schema':'SCOTT'},{'Schema':'HR'},{'Schema':'HR'}]):
                self.assertEqual(list_schemas(None,p),['HR','SCOTT'])

    def test_ui_scope_cache_and_reconnect_contract(self):
        source=(Path(__file__).parents[1]/'app.py').read_text(encoding='utf-8')
        for text in ("schema_choice.on_select=schema_selected",'results.clear()',
                     "p.database,p.user,p.schema",'discover_schemas,p)',
                     "schema_choice.visible=schema_reload.visible=schema_status.visible=False"):
            self.assertIn(text,source)

    def test_oracle_error_code_has_no_raw_message(self):
        class Ora:
            code=904
            message='password=fake'
        # oracledb code is obtained from exception.args[0], mocked below
        class FakeOracleError(Exception):
            __module__='oracledb.exceptions'
        msg=public_error(FakeOracleError(Ora()))
        self.assertIn('ORA-00904',msg)
        self.assertNotIn('password',msg)


if __name__=='__main__': unittest.main()
