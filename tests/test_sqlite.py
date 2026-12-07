"""Testes reais apenas com SQLite, conforme preferência do usuário."""
import base64
import csv
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dbre.model import Dataset,Profile
from dbre.service import load
from dbre.connectors import connect,table_ref
from dbre.exports import export_dataset,safe_filename
from dbre.prompts import first_stage, custom_stage


class TestSqliteBackend(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.file=self.root/'legado.sqlite'
        c=sqlite3.connect(self.file)
        c.executescript('''
          CREATE TABLE filial(codigo TEXT PRIMARY KEY, nome TEXT NOT NULL);
          CREATE TABLE produto(
            id INTEGER PRIMARY KEY, filial TEXT,
            codigo TEXT NOT NULL, preco NUMERIC(12,2) NOT NULL,
            preco_duplicado NUMERIC GENERATED ALWAYS AS (preco*2) STORED,
            CONSTRAINT fk_prod_fil FOREIGN KEY(filial) REFERENCES filial(codigo));
          CREATE TABLE grupo_filial(a INTEGER,b INTEGER,nome TEXT,PRIMARY KEY(a,b)) WITHOUT ROWID;
          CREATE TABLE vinculo(a INTEGER,b INTEGER,FOREIGN KEY(a,b) REFERENCES grupo_filial(a,b));
          CREATE INDEX ix_prod_codigo ON produto(codigo COLLATE NOCASE DESC);
          CREATE VIEW vw_produto AS
              SELECT p.id, p.codigo,
                     f.nome AS fantasia
              FROM produto p LEFT JOIN filial f ON f.codigo=p.filial;
          CREATE TRIGGER trg_prod AFTER INSERT ON produto BEGIN
            UPDATE produto SET codigo=UPPER(codigo) WHERE id=NEW.id;
          END;
          INSERT INTO filial VALUES ('01','Fábrica A');
          INSERT INTO produto(id,filial,codigo,preco) VALUES(1,'01','a-01',2.25);
          INSERT INTO grupo_filial VALUES (1,2,'filial grupo');
          INSERT INTO vinculo VALUES (1,2);
        ''')
        c.close()
        self.profile=Profile(kind='sqlite', database=str(self.file))

    def tearDown(self):
        self.tmp.cleanup()

    def test_database_encoding(self):
        d=load(self.profile,'banco')
        self.assertEqual(d.rows[0]['CharsetBanco'],'UTF-8')
        self.assertEqual(d.rows[0]['Banco'],'legado.sqlite')

    def test_columns_stored_generated(self):
        d=load(self.profile,'tabelas')
        r=next(r for r in d.rows if r['Tabela']=='produto' and r['Coluna']=='preco_duplicado')
        self.assertTrue(r['ColunaComputada'])
        self.assertTrue(r['ComputadaPersistida'])
        self.assertIn('preco*2',r['DefinicaoTabela'])

    def test_comments_charset_not_fabricated(self):
        d=load(self.profile,'tabelas')
        self.assertTrue(all(r['CharsetTabela'] is None for r in d.rows))
        self.assertTrue(all(r['ComentarioColuna'] is None for r in d.rows))

    def test_view_newlines(self):
        d=load(self.profile,'views')
        code=[r['DefinicaoView'] for r in d.rows if r.get('DefinicaoView')]
        self.assertEqual(len(code),1)
        self.assertIn(' ¶ ',code[0])
        self.assertNotIn('\n',code[0])

    def test_indexes(self):
        d=load(self.profile,'indices')
        ix=next(r for r in d.rows if r['Indice']=='ix_prod_codigo')
        self.assertEqual(ix['Unico'],0)
        self.assertEqual(ix['Descendente'],1)
        self.assertEqual(ix['CollationColuna'],'NOCASE')

    def test_foreign_key_composite_position(self):
        d=load(self.profile,'fks')
        pairs=[r for r in d.rows if r['TabelaOrigem']=='vinculo']
        self.assertEqual(len(pairs),2)
        self.assertEqual([r['ColunaDestino'] for r in pairs],['a','b'])
        self.assertEqual([r['PosicaoPar'] for r in pairs],[1,2])
        self.assertEqual(pairs[0]['TotalColunas'],2)
        self.assertIn('"a"',pairs[0]['RelacionamentoCompleto'])

    def test_exact_count(self):
        d=load(self.profile,'contagens')
        row=next(r for r in d.rows if r['Tabela']=='produto')
        self.assertEqual(row['TotalRegistros'],1)
        self.assertIsNone(row['Erro'])

    def test_sqlite_query_only(self):
        c=connect(self.profile)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                c.execute('DELETE FROM filial')
        finally:
            c.close()

    def test_csv_utf8_and_formula_protection(self):
        d=Dataset('teste')
        d.append({'A':'Ação','B':'=HYPERLINK("https://fake.invalid")','C':None})
        dest=self.root/'saida.csv'
        export_dataset(d,dest,'csv')
        text=dest.read_text(encoding='utf-8')
        self.assertNotIn('\ufeff',text)
        with dest.open(encoding='utf-8',newline='') as f:
            row=list(csv.DictReader(f))[0]
        self.assertEqual(row['A'],'Ação')
        self.assertTrue(row['B'].startswith("'="))
        self.assertEqual(row['C'],'NULL')

    def test_xlsx_and_ods(self):
        d=Dataset('teste')
        d.append({'Nome':'João','Ativo':True,'Inativo':False})
        for fmt in ('xlsx','ods'):
            dest=self.root/f'out.{fmt}'
            export_dataset(d,dest,fmt)
            self.assertTrue(zipfile.is_zipfile(dest))
            with zipfile.ZipFile(dest) as z:
                self.assertTrue(z.namelist())
                allxml=b''.join(z.read(n) for n in z.namelist() if n.endswith('.xml'))
                self.assertIn('VERDADEIRO'.encode(),allxml)
                self.assertIn('FALSO'.encode(),allxml)

    def test_json_xml(self):
        d=load(self.profile,'rotinas')
        for fmt in ('json','xml'):
            dest=self.root/f'out.{fmt}'
            export_dataset(d,dest,fmt)
            self.assertTrue(dest.exists())
            self.assertIn('trg_prod',dest.read_text(encoding='utf-8'))
        self.assertEqual(json.loads((self.root/'out.json').read_text(encoding='utf-8'))['total'],1)

    def test_zip_routines_hash(self):
        d=load(self.profile,'rotinas')
        dest=self.root/'code.zip'
        export_dataset(d,dest,'sqlzip')
        with zipfile.ZipFile(dest) as z:
            sqls=[name for name in z.namelist() if name.endswith('.sql')]
            self.assertEqual(len(sqls),1)
            self.assertIn(b'CREATE TRIGGER',z.read(sqls[0]))
            manifest=json.loads(z.read('MANIFESTO.json'))
            self.assertEqual(len(manifest[0]['SHA256']),64)

    def test_csv_source_in_base64(self):
        d=load(self.profile,'rotinas')
        dest=self.root/'rotinas.csv'
        export_dataset(d,dest,'csv')
        with dest.open(encoding='utf-8',newline='') as f:
            row=list(csv.DictReader(f))[0]
        self.assertIn('CodigoFonteBase64',row)
        self.assertIn('CREATE TRIGGER',base64.b64decode(row['CodigoFonteBase64']).decode())

    def test_ai_bundle_export_and_prompt_order(self):
        from dbre.exports import export_bundle
        sources={'banco':load(self.profile,'banco'),
                 'tabelas':load(self.profile,'tabelas'),
                 'views':load(self.profile,'views'),
                 'rotinas':load(self.profile,'rotinas')}
        destination=self.root/'pacote_ia.zip'
        export_bundle(sources,destination,first_stage(sources,'sqlite'))
        with zipfile.ZipFile(destination) as z:
            names=z.namelist()
            self.assertIn('MANIFESTO.json',names)
            self.assertIn('Metadados/tabelas.csv',names)
            self.assertIn('PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md',names)
            self.assertTrue(any(n.endswith('.sql') for n in names))
            root_files = {name for name in names if '/' not in name}
            self.assertLessEqual(root_files, {
                'MANIFESTO.json', 'PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md', 'COMO_USAR.txt',
            })
            manifesto=json.loads(z.read('MANIFESTO.json'))
            self.assertTrue(all('sha256' in m for m in manifesto['arquivos']))
            first=z.read('PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md').decode()
            self.assertNotIn('GALERIA DE LAYOUTS UNIVERSAIS',first)

    def test_prompt_steps_separated(self):
        data={'banco':load(self.profile,'banco'),'tabelas':load(self.profile,'tabelas')}
        first=first_stage(data,'sqlite')
        second=custom_stage(2,"Personalizada","Contrato de exemplo")
        self.assertIn('ENGENHARIA REVERSA',first)
        self.assertNotIn('GALERIA DE LAYOUTS UNIVERSAIS',first)
        self.assertIn('Personalizada',second)
        self.assertIn('Contrato de exemplo',second)

    def test_name_escaping_and_safe_zip(self):
        self.assertEqual(table_ref('sqlite','main','x"; drop'), '"main"."x""; drop"')
        self.assertNotIn('../', safe_filename('../perigoso.sql'))

    def test_charset_selection_rules_without_external_connection(self):
        from dbre.discovery import effective_charset, bootstrap_profile
        from dataclasses import replace
        probe=bootstrap_profile(replace(self.profile,kind='mysql',database='origem'),pg_db='postgres')
        self.assertEqual(probe.database,'')
        self.assertEqual(probe.charset,'utf8mb4')
        self.assertEqual(effective_charset('mysql',use_default=True,declared='latin1',manual='utf8mb4'),'latin1')
        self.assertEqual(effective_charset('postgresql',use_default=True,declared='UTF8',manual=''),'UTF8')
        self.assertEqual(effective_charset('firebird25',use_default=False,declared='NONE',manual='WIN1252'),'WIN1252')
        self.assertEqual(effective_charset('sqlserver',use_default=True,declared='CP1252',manual=''), '')
        with self.assertRaises(ValueError):
            effective_charset('mysql',use_default=True,declared=None,manual='')
        with self.assertRaises(ValueError):
            effective_charset('firebird3',use_default=False,declared='UTF8',manual='')

    def test_invalid_encrypted_missing_key(self):
        p=Profile(kind='sqlite',database=str(self.file),sqlite_encrypted=True,sqlite_key='')
        with self.assertRaises((RuntimeError,ValueError)):
            connect(p)


if __name__=='__main__':
    unittest.main()
