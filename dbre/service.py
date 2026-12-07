"""Orquestra consultas e contagens sem executar mutações na origem."""
from __future__ import annotations
from collections import defaultdict
from typing import Callable
from contextlib import nullcontext
from .errors import public_error
from .model import Dataset, Profile
from .connectors import connect, quote_name, query, table_ref
from .catalogs import fetch_catalog, to_text, normalize_optional_metadata, schema_literal
from .cancellation import CancellationController, InventoryCancelled, active_controller

Progress = Callable[[int,int,str],None]


def _close(conn):
    try:
        conn.close()
    except Exception:
        pass


def load(p: Profile, kind: str, progress: Progress | None = None,
         cancel: CancellationController | None = None) -> Dataset:
    with active_controller(cancel, p.kind):
        return _load_under_context(p, kind, progress, cancel)


def _load_under_context(p: Profile, kind: str, progress: Progress | None,
                        cancel: CancellationController | None) -> Dataset:
    if cancel:
        cancel.check()
    conn=connect(p)
    try:
        if kind == 'contagens':
            return count_tables(conn,p,progress,cancel)
        if progress:
            progress(0,1,f'Consultando {kind}...')
        result=fetch_catalog(conn,p,kind)
        if p.kind in ('oracle','sqlserver','postgresql','mysql','mariadb'):
            result.metadata['schema_scope']=p.schema if p.schema is not None else 'SCHEMAS_USUARIO'
        if kind == 'views' and p.kind in ('firebird25','firebird3','oracle','db2'):
            _enrich_view_columns(conn,p,result)
        if kind not in ('banco',):
            try:
                info=fetch_catalog(conn,p,'banco')
                if info.rows:
                    info_row=info.rows[0]
                    result.metadata['banco']=info_row
                    for row in result.rows:
                        for name in ('Banco','ComentarioBanco','CharsetBanco','CollationBanco','VersaoSGBD'):
                            if row.get(name) is None:
                                row[name]=info_row.get(name)
                        if p.kind == 'oracle' and kind in ('tabelas','views') and _oracle_text_type(row.get('TipoColuna')):
                            national = str(row.get('TipoColuna')).upper() in ('NCHAR','NVARCHAR2','NCLOB')
                            row['CharsetColuna']=(info_row.get('CharsetNacional') if national
                                                  else info_row.get('CharsetBanco'))
                        if p.kind == 'postgresql' and kind in ('tabelas','views'):
                            row['CharsetColuna']=info_row.get('CharsetBanco') if row.get('TipoColuna') and _pg_text_type(row['TipoColuna']) else None
            except Exception as exc:
                result.warnings.append('Metadados de banco indisponíveis: '+public_error(exc))
        if p.kind in ('mysql','mariadb') and kind not in ('banco',):
            # No MySQL/MariaDB, SCHEMA == DATABASE. Um inventário que atravessa
            # schemas não pode copiar o charset/collation da base da conexão
            # para tabelas pertencentes a outro schema.
            try:
                rows_schemas=query(conn, "SELECT SCHEMA_NAME AS Banco, "
                    "DEFAULT_CHARACTER_SET_NAME AS CharsetBanco, "
                    "DEFAULT_COLLATION_NAME AS CollationBanco "
                    "FROM information_schema.SCHEMATA")
                details={r.get('Banco'):r for r in rows_schemas}
                for row in result.rows:
                    owner=row.get('Schema') or row.get('SchemaOrigem')
                    if owner in details:
                        row['Banco']=owner
                        row['CharsetBanco']=details[owner].get('CharsetBanco')
                        row['CollationBanco']=details[owner].get('CollationBanco')
            except Exception as exc:
                result.warnings.append('Charsets por schema indisponíveis: '+public_error(exc))
        if kind == 'views':
            # Definição só na primeira linha; preserva um único código por view no CSV.
            seen=set()
            for row in result.rows:
                key=(row.get('Schema'),row.get('Tabela'))
                if key in seen:
                    row['DefinicaoView']=None
                else:
                    seen.add(key)
        if kind == 'fks':
            _augment_fks(result)
        normalize_optional_metadata(result)
        if cancel:
            cancel.check()
        if progress:
            progress(1,1,f'{kind}: {len(result.rows)} registro(s)')
        return result
    finally:
        _close(conn)



def _enrich_view_columns(conn, p: Profile, ds: Dataset):
    """Uma linha por coluna de view sem duplicar a definição SQL.

    A consulta principal lê definição LONG/BLOB separadamente. Esta consulta
    lê somente tipos/colunas, para não agregar nem operar sobre os LOBs.
    """
    if p.kind in ('firebird25','firebird3'):
        sql = """SELECT CAST(rf.RDB$RELATION_NAME AS VARCHAR(63)) AS "Tabela",rf.RDB$FIELD_POSITION+1 AS "OrdemColuna",
                CAST(rf.RDB$FIELD_NAME AS VARCHAR(63)) AS "Coluna",rf.RDB$DESCRIPTION AS "ComentarioColuna",
                f.RDB$FIELD_TYPE AS "TipoInterno",f.RDB$FIELD_LENGTH AS "TamanhoBytes",
                f.RDB$CHARACTER_LENGTH AS "TamanhoMaximo",CAST(cs.RDB$CHARACTER_SET_NAME AS VARCHAR(63)) AS "CharsetColuna",
                CAST(co.RDB$COLLATION_NAME AS VARCHAR(63)) AS "CollationColuna"
            FROM RDB$RELATIONS r JOIN RDB$RELATION_FIELDS rf
              ON rf.RDB$RELATION_NAME=r.RDB$RELATION_NAME
            JOIN RDB$FIELDS f ON f.RDB$FIELD_NAME=rf.RDB$FIELD_SOURCE
            LEFT JOIN RDB$CHARACTER_SETS cs ON cs.RDB$CHARACTER_SET_ID=f.RDB$CHARACTER_SET_ID
            LEFT JOIN RDB$COLLATIONS co ON co.RDB$CHARACTER_SET_ID=f.RDB$CHARACTER_SET_ID
              AND co.RDB$COLLATION_ID=f.RDB$COLLATION_ID
            WHERE (r.RDB$SYSTEM_FLAG=0 OR r.RDB$SYSTEM_FLAG IS NULL)
              AND r.RDB$VIEW_BLR IS NOT NULL
            ORDER BY rf.RDB$RELATION_NAME,rf.RDB$FIELD_POSITION"""
    elif p.kind == 'oracle':
        sql = """SELECT c.OWNER AS "Schema",c.TABLE_NAME AS "Tabela",
                c.COLUMN_ID AS "OrdemColuna",c.COLUMN_NAME AS "Coluna",
                c.DATA_TYPE AS "TipoColuna",c.DATA_LENGTH AS "TamanhoBytes",
                c.CHAR_LENGTH AS "TamanhoMaximo",c.NULLABLE AS "NulidadeDeclarada",
                CAST(NULL AS VARCHAR2(100)) AS "CollationColuna",
                cc.COMMENTS AS "ComentarioColuna",tc.COMMENTS AS "ComentarioTabela"
            FROM ALL_TAB_COLUMNS c JOIN ALL_VIEWS v ON v.OWNER=c.OWNER
              AND v.VIEW_NAME=c.TABLE_NAME
            LEFT JOIN ALL_COL_COMMENTS cc ON cc.OWNER=c.OWNER
              AND cc.TABLE_NAME=c.TABLE_NAME AND cc.COLUMN_NAME=c.COLUMN_NAME
            LEFT JOIN ALL_TAB_COMMENTS tc ON tc.OWNER=c.OWNER AND tc.TABLE_NAME=c.TABLE_NAME
            WHERE c.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
            ORDER BY c.OWNER,c.TABLE_NAME,c.COLUMN_ID"""
    else:
        sql = """SELECT c.TABSCHEMA AS "Schema",c.TABNAME AS "Tabela",
                c.COLNO+1 AS "OrdemColuna",c.COLNAME AS "Coluna",
                c.TYPENAME AS "TipoColuna",c.LENGTH AS "TamanhoMaximo",
                c.SCALE AS "EscalaDecimal",c.CODEPAGE AS "CodepageColuna",
                c.NULLS AS "NulidadeDeclarada",c.REMARKS AS "ComentarioColuna",
                t.REMARKS AS "ComentarioTabela",s.REMARKS AS "ComentarioSchema"
            FROM SYSCAT.COLUMNS c JOIN SYSCAT.VIEWS v
              ON v.VIEWSCHEMA=c.TABSCHEMA AND v.VIEWNAME=c.TABNAME
            LEFT JOIN SYSCAT.TABLES t ON t.TABSCHEMA=c.TABSCHEMA AND t.TABNAME=c.TABNAME
            LEFT JOIN SYSCAT.SCHEMATA s ON s.SCHEMANAME=c.TABSCHEMA
            WHERE c.TABSCHEMA NOT LIKE 'SYS%'
            ORDER BY c.TABSCHEMA,c.TABNAME,c.COLNO"""
    if p.kind == 'oracle':
        try:
            query(conn,'SELECT COLLATION FROM ALL_TAB_COLS WHERE 1=0')
        except Exception:
            pass
        else:
            sql=sql.replace('CAST(NULL AS VARCHAR2(100)) AS "CollationColuna"',
                            'c.COLLATION AS "CollationColuna"')
    if p.schema and p.kind == 'oracle':
        if p.schema == '*':
            sql=sql.replace("c.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')", '1=1')
        else:
            sql=sql.replace("c.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')", '1=1')
            sql=sql.replace('ORDER BY c.OWNER,c.TABLE_NAME,c.COLUMN_ID',
                            'AND c.OWNER = '+schema_literal('oracle',p.schema)+' ORDER BY c.OWNER,c.TABLE_NAME,c.COLUMN_ID')
    try:
        details=query(conn,sql)
    except Exception as exc:
        ds.warnings.append('Detalhes das colunas de views indisponíveis: '+public_error(exc))
        return
    source_by_key={(r.get('Schema'),str(r.get('Tabela') or '').strip()):r
                   for r in ds.rows}
    grouped=defaultdict(list)
    for c in details:
        schema=c.get('Schema')
        table=str(c.get('Tabela') or '').strip()
        if schema is not None and isinstance(schema,str):
            schema=schema.strip()
        c['Schema']=schema
        c['Tabela']=table
        c['Coluna']=str(c.get('Coluna') or '').strip()
        if p.kind.startswith('firebird'):
            c['TipoColuna']=_fb_view_type(c.get('TipoInterno'),c.get('TamanhoMaximo'))
            for field in ('CharsetColuna','CollationColuna'):
                if c.get(field) is not None:
                    c[field]=str(c[field]).strip()
        elif p.kind=='db2':
            cp=c.get('CodepageColuna')
            c['CharsetColuna']=f'CODEPAGE {cp}' if cp is not None and int(cp)>0 else None
            c['PermiteNulo']=1 if c.get('NulidadeDeclarada')=='Y' else 0
        elif p.kind=='oracle':
            c['PermiteNulo']=1 if c.get('NulidadeDeclarada')=='Y' else 0
        grouped[(schema,table)].append(c)
    new_rows=[]
    for key,head in source_by_key.items():
        cols=sorted(grouped.pop(key,[]),key=lambda x:int(x.get('OrdemColuna') or 0))
        if not cols:
            new_rows.append(head)
            continue
        for idx,col in enumerate(cols):
            row={**head,**col}
            if idx:
                row['DefinicaoView']=None
            new_rows.append(row)
    for cols in grouped.values():
        new_rows.extend(cols)
    ds.rows=[]
    ds.columns=[]
    ds.extend(new_rows)


def _fb_view_type(value, length):
    mapping={7:'SMALLINT',8:'INTEGER',10:'FLOAT',12:'DATE',13:'TIME',14:'CHAR',
             16:'BIGINT',23:'BOOLEAN',27:'DOUBLE PRECISION',35:'TIMESTAMP',37:'VARCHAR',261:'BLOB'}
    result=mapping.get(int(value or 0),f'TIPO_{value}')
    if result in ('CHAR','VARCHAR') and length:
        return f'{result}({length})'
    return result

def _pg_text_type(typ: str) -> bool:
    typ=typ.lower()
    return any(x in typ for x in ('char','text','citext','name'))


def _augment_fks(data: Dataset):
    # Constrói a relação por grupo com os pares na ordem, sem cross-product.
    groups=defaultdict(list)
    for r in data.rows:
        groups[(r.get('SchemaOrigem'),r.get('TabelaOrigem'),r.get('ForeignKey'))].append(r)
    for group in groups.values():
        group.sort(key=lambda r:int(r.get('PosicaoPar') or 0))
        cols_orig=[r.get('ColunaOrigem') for r in group]
        cols_dest=[r.get('ColunaDestino') for r in group]
        quoted=lambda x:'"'+str(x or '').replace('"','""')+'"'
        joined=' AND '.join(quoted(r.get('TabelaOrigem'))+'.'+quoted(r.get('ColunaOrigem'))+' = '+quoted(r.get('TabelaDestino'))+'.'+quoted(r.get('ColunaDestino')) for r in group)
        for r in group:
            r['TotalColunas']=len(group)
            r['ColunasOrigem']=', '.join(quoted(c) for c in cols_orig)
            r['ColunasDestino']=', '.join(quoted(c) for c in cols_dest)
            r['RelacionamentoCompleto']=joined
            for col in ('TotalColunas','ColunasOrigem','ColunasDestino','RelacionamentoCompleto'):
                if col not in data.columns:
                    data.columns.append(col)


# SQL dinâmico do Firebird >=2.0. Um único EXECUTE BLOCK percorre
# o catálogo e retorna erros por tabela, sem criar tabelas/procedures.
# NÃO incluir SET TERM, que só pertence ao ISQL.
FIREBIRD_COUNT_BLOCK = r'''
EXECUTE BLOCK RETURNS (
    "Schema" VARCHAR(63),
    "Tabela" VARCHAR(63),
    "TotalRegistros" BIGINT,
    "Erro" VARCHAR(200)) AS
    DECLARE VARIABLE v_tabela VARCHAR(63);
    DECLARE VARIABLE v_sql VARCHAR(512);
BEGIN
    FOR SELECT TRIM(r.RDB$RELATION_NAME)
        FROM RDB$RELATIONS r
        WHERE (r.RDB$SYSTEM_FLAG=0 OR r.RDB$SYSTEM_FLAG IS NULL)
          AND r.RDB$VIEW_BLR IS NULL
          {relation_filter}
        ORDER BY r.RDB$RELATION_NAME
        INTO :v_tabela
    DO
    BEGIN
        "Schema" = NULL;
        "Tabela" = :v_tabela;
        "TotalRegistros" = NULL;
        "Erro" = NULL;
        v_sql = 'SELECT COUNT(*) FROM "' || REPLACE(v_tabela, '"', '""') || '"';
        BEGIN
            EXECUTE STATEMENT v_sql INTO :"TotalRegistros";
            WHEN ANY DO
            BEGIN
                "Erro" = 'Falha na contagem. SQLCODE=' || CAST(SQLCODE AS VARCHAR(20));
            END
        END
        SUSPEND;
    END
END
'''


def firebird_count_block(with_relation_type: bool) -> str:
    # RDB$RELATION_TYPE só existe a partir do FB 2.1; no 2.0
    # excluímos views e tabelas externas pelo RDB$EXTERNAL_FILE.
    predicate = ('AND COALESCE(r.RDB$RELATION_TYPE,0) IN (0,4,5)'
                 if with_relation_type else 'AND r.RDB$EXTERNAL_FILE IS NULL')
    return FIREBIRD_COUNT_BLOCK.format(relation_filter=predicate)


def _list_count_tables(conn, p: Profile) -> list[tuple[str | None, str]]:
    """Nomes DISTINCT do catálogo, sem carregar milhares de colunas."""
    statements = {
        'sqlserver': """SELECT s.name AS [Schema],t.name AS [Tabela]
            FROM sys.tables t JOIN sys.schemas s ON s.schema_id=t.schema_id
            WHERE t.is_ms_shipped=0 AND s.name NOT IN (N'sys',N'INFORMATION_SCHEMA')
            ORDER BY s.name,t.name""",
        'postgresql': """SELECT n.nspname AS "Schema",c.relname AS "Tabela"
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema')
              AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'
            ORDER BY n.nspname,c.relname""",
        'mysql': """SELECT TABLE_SCHEMA AS `Schema`,TABLE_NAME AS `Tabela`
            FROM information_schema.TABLES WHERE TABLE_TYPE='BASE TABLE'
            AND TABLE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
            ORDER BY TABLE_SCHEMA,TABLE_NAME""",
        'oracle': """SELECT OWNER AS "Schema",TABLE_NAME AS "Tabela" FROM ALL_TABLES
            WHERE OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
            ORDER BY OWNER,TABLE_NAME""",
        'db2': """SELECT TABSCHEMA AS "Schema",TABNAME AS "Tabela" FROM SYSCAT.TABLES
            WHERE TYPE IN ('T','U') AND TABSCHEMA NOT LIKE 'SYS%'
              AND TABSCHEMA NOT IN ('NULLID','SQLJ') ORDER BY TABSCHEMA,TABNAME""",
        'sqlite': """SELECT 'main' AS "Schema",name AS "Tabela" FROM main.sqlite_master
            WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name""",
        'firebird25': """SELECT CAST(NULL AS VARCHAR(31)) AS "Schema",
             CAST(RDB$RELATION_NAME AS VARCHAR(63)) AS "Tabela" FROM RDB$RELATIONS
             WHERE (RDB$SYSTEM_FLAG=0 OR RDB$SYSTEM_FLAG IS NULL)
             AND RDB$VIEW_BLR IS NULL AND RDB$EXTERNAL_FILE IS NULL
             ORDER BY RDB$RELATION_NAME""",
    }
    statements['mariadb']=statements['mysql']
    statements['firebird3']=statements['firebird25']
    statement=statements[p.kind]
    if p.schema and p.kind in ('oracle','sqlserver','postgresql','mysql','mariadb'):
        if p.kind=='oracle':
            statement=statement.replace("OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')", '1=1')
        if p.kind in ('mysql','mariadb'):
            statement=statement.replace("TABLE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')", '1=1')
        if p.kind=='postgresql':
            statement=statement.replace("n.nspname NOT IN ('pg_catalog','information_schema')", '1=1')
            statement=statement.replace("n.nspname NOT LIKE 'pg_toast%'", '1=1')
            statement=statement.replace("n.nspname NOT LIKE 'pg_temp_%'", '1=1')
        if p.schema != '*':
            aliases={'oracle':'OWNER','sqlserver':'s.name','postgresql':'n.nspname',
                     'mysql':'TABLE_SCHEMA','mariadb':'TABLE_SCHEMA'}
            cut=statement.upper().rfind('ORDER BY')
            statement=statement[:cut].rstrip()+' AND '+aliases[p.kind]+' = '+schema_literal(p.kind,p.schema)+'\n'+statement[cut:]
    rows=query(conn,statement)
    # DISTINCT na aplicação protege contra nomes repetidos no catálogo/driver.
    pairs=set()
    for row in rows:
        schema=row.get('Schema') or None
        table=row.get('Tabela')
        if table:
            pairs.add((str(schema).strip() if schema else None,str(table).strip()))
    return sorted(pairs,key=lambda x:((x[0] or '').casefold(),x[1].casefold()))


def make_count_union(kind: str, tables: list[tuple[str | None, str]]) -> str:
    """Cada ramo lê uma única tabela: COUNT(*) real e nomes escapados."""
    if kind not in ('sqlserver','postgresql','mysql','mariadb'):
        raise ValueError('UNION ALL de contagem não disponível para '+kind)
    def literal(s: str) -> str:
        # SQL Server e PostgreSQL: aspas simples duplicadas.
        # MySQL/MariaDB: literal via hexadecimal UTF-8, sem depender de NO_BACKSLASH_ESCAPES.
        if kind in ('mysql','mariadb'):
            return 'CONVERT(0x'+s.encode('utf-8').hex()+' USING utf8mb4)'
        return "'"+s.replace("'","''")+"'"
    branches=[]
    for schema,table in tables:
        ref=table_ref(kind,schema,table)
        schema_val = literal(schema) if schema is not None else 'NULL'
        col_schema = '[Schema]' if kind=='sqlserver' else ('`Schema`' if kind in ('mysql','mariadb') else '"Schema"')
        col_table = '[Tabela]' if kind=='sqlserver' else ('`Tabela`' if kind in ('mysql','mariadb') else '"Tabela"')
        col_count = '[TotalRegistros]' if kind=='sqlserver' else ('`TotalRegistros`' if kind in ('mysql','mariadb') else '"TotalRegistros"')
        branches.append(f'SELECT {schema_val} AS {col_schema}, {literal(table)} AS {col_table}, COUNT(*) AS {col_count} FROM {ref}')
    return '\nUNION ALL\n'.join(branches)


def _append_count(data: Dataset, schema: str | None, table: str,
                  total, error: str | None = None) -> None:
    data.append({'Schema':schema,'Tabela':table,
                 'TotalRegistros':int(total) if total is not None else None,
                 'Erro':error})


def _count_sequential(conn, p, data, tables, progress, cancel):
    for i,(schema,table) in enumerate(tables,1):
        if cancel:
            cancel.check()
        if progress:
            progress(i-1,len(tables),f'COUNT {schema+"." if schema else ""}{table}')
        try:
            counted=query(conn,'SELECT COUNT(*) AS "TotalRegistros" FROM '+table_ref(p.kind,schema,table))
            val=next(iter(counted[0].values()))
            _append_count(data,schema,table,val)
        except InventoryCancelled:
            raise
        except Exception as exc:
            if cancel:
                cancel.check()
            _append_count(data,schema,table,None,public_error(exc))
        if progress:
            progress(i,len(tables),f'{i}/{len(tables)} tabelas')


def count_tables(conn, p: Profile, progress: Progress | None = None,
                 cancel: CancellationController | None = None) -> Dataset:
    """Contagem exata, retornando erro por tabela quando possível."""
    data=Dataset('contagens')
    if p.kind in ('oracle','sqlserver','postgresql','mysql','mariadb'):
        data.metadata['schema_scope']=p.schema if p.schema is not None else 'SCHEMAS_USUARIO'
    data.columns=['Schema','Tabela','TotalRegistros','Erro']
    if cancel:
        cancel.check()

    if p.kind.startswith('firebird'):
        # Prova de recurso, evita inferir versão pelo nome do driver.
        try:
            query(conn,'EXECUTE BLOCK AS BEGIN END')
            supports_block=True
        except Exception:
            supports_block=False
        if supports_block:
            # REPLACE foi incorporado depois de 2.0; sem ele, não é seguro
            # escapar identificadores arbitrários no bloco dinâmico.
            try:
                query(conn,"SELECT REPLACE('a','a','b') FROM RDB$DATABASE")
            except Exception:
                supports_block=False
        if supports_block:
            from .catalogs import _firebird_columns
            relation_type='RDB$RELATION_TYPE' in _firebird_columns(conn,'RDB$RELATIONS')
            n=[0]
            def receive(row):
                if cancel:
                    cancel.check()
                _append_count(data,row.get('Schema'),str(row.get('Tabela') or '').strip(),
                              row.get('TotalRegistros'),row.get('Erro'))
                n[0]+=1
                if progress:
                    progress(n[0],n[0],f'Firebird EXECUTE BLOCK: {n[0]} tabela(s)')
            if progress:
                progress(0,0,'Executando EXECUTE BLOCK no servidor Firebird...')
            query(conn,firebird_count_block(relation_type),on_row=receive)
            data.warnings.append('Contagem via EXECUTE BLOCK/EXECUTE STATEMENT; erro individual registrado no grid.')
            return data
        # Firebird 1.0/1.5: EXECUTE BLOCK não existe; fallback Python.
        data.warnings.append('Firebird legado sem EXECUTE BLOCK/REPLACE compatível: contagem individual via Python.')

    tables=_list_count_tables(conn,p)
    if progress:
        progress(0,len(tables),f'Encontradas {len(tables)} tabelas distintas para contar')
    if p.kind in ('sqlserver','postgresql','mysql','mariadb'):
        # Lotes pequenos: uma chamada por 16 tabelas. Evita batch SQL gigante,
        # limita impacto de uma tabela inacessível e permite cancelamento entre lotes.
        size=16
        for offset in range(0,len(tables),size):
            if cancel:
                cancel.check()
            batch=tables[offset:offset+size]
            if progress:
                progress(offset,len(tables),f'Contando tabelas {offset+1}–{offset+len(batch)}')
            try:
                rows=query(conn,make_count_union(p.kind,batch))
                found={(str(r.get('Schema')) if r.get('Schema') is not None else None,
                        str(r['Tabela'])):r['TotalRegistros'] for r in rows}
                for schema,table in batch:
                    value=found.get((schema,table))
                    if value is None:
                        _append_count(data,schema,table,None,'Tabela não retornada pelo lote')
                    else:
                        _append_count(data,schema,table,value)
            except InventoryCancelled:
                raise
            except Exception:
                if cancel:
                    cancel.check()
                # Falha numa tabela não deve ocultar as contagens das demais.
                _count_sequential(conn,p,data,batch,None,cancel)
            if progress:
                progress(min(offset+size,len(tables)),len(tables),'Lote concluído')
    else:
        _count_sequential(conn,p,data,tables,progress,cancel)
    data.warnings.append('COUNT(*) exato. Tabelas grandes podem provocar leituras extensas; contagens em momentos diferentes não compõem snapshot global.')
    return data


_ORACLE_TEXT_TYPES = frozenset({'CHAR','VARCHAR','VARCHAR2','NCHAR','NVARCHAR2',
                                'CLOB','NCLOB','LONG'})

def _oracle_text_type(value: object) -> bool:
    return str(value or '').upper() in _ORACLE_TEXT_TYPES
