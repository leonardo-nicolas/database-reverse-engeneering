"""Introspecção SQLite 3.37+, incluindo tabelas STRICT e generated.

Não tenta extrair expressões arbitrárias de CREATE TABLE via regex: retorna o
DDL completo como evidência e marca a expressão pontual como não analisada.
"""
from __future__ import annotations
import sqlite3
from pathlib import Path
from .model import Dataset, Profile, BASE_COLS
from .connectors import query, quote_name
from .catalogs import collapse_newlines


def _pragma(conn, sql: str):
    return query(conn, sql)


def _tables(conn):
    return [r for r in _pragma(conn, 'PRAGMA table_list')
            if r.get('schema') == 'main' and r.get('type') in ('table','virtual','view')
            and not str(r.get('name','')).startswith('sqlite_')]


def _names(conn):
    return {r['name']:r for r in _pragma(conn, "SELECT name,type,sql FROM main.sqlite_master")}


def _pk_position(col):
    return int(col.get('pk') or 0)


def _is_not_null(col, tab):
    declared = bool(col.get('notnull'))
    pk = _pk_position(col)>0
    if declared or (pk and (tab.get('wr') or tab.get('strict'))):
        return True
    return False


def fetch_sqlite(conn, p: Profile, kind: str) -> Dataset:
    data = Dataset(kind)
    tables = _tables(conn)
    sqls = _names(conn)
    encoding = conn.execute('PRAGMA encoding').fetchone()[0]
    if kind == 'banco':
        data.append({'Banco':Path(p.database).name,'Arquivo':str(Path(p.database).resolve()),
                     'CharsetBanco':encoding,'CollationBanco':None,
                     'VersaoSGBD':sqlite3.sqlite_version,
                     'ComentarioBanco':None})
    elif kind == 'tabelas':
        for tab in tables:
            if tab['type']=='view':
                continue
            name = tab['name']
            ddl = (sqls.get(name) or {}).get('sql')
            for col in _pragma(conn, 'PRAGMA main.table_xinfo(' + quote_name('sqlite',name) + ')'):
                generated = col.get('hidden') in (2,3)
                row = {k:None for k in BASE_COLS}
                row.update(Banco=Path(p.database).name,CharsetBanco=encoding,
                           Schema='main',Tabela=name,TipoObjeto=('TABELA VIRTUAL' if tab['type']=='virtual' else 'TABELA'),
                           OrdemColuna=col['cid']+1,Coluna=col['name'],
                           TipoColuna=col['type'],TipoInterno='AFFINITY (ver declaracao)',
                           PermiteNulo=not _is_not_null(col,tab),ChavePrimaria=bool(col['pk']),
                           PosicaoPK=col['pk'] or None,ValorPadrao=col['dflt_value'],
                           ColunaComputada=bool(generated),ComputadaPersistida=(col['hidden']==3 if generated else None),
                           ExpressaoComputada=None,DefinicaoTabela=ddl,
                           WithoutRowid=bool(tab.get('wr')),Strict=bool(tab.get('strict')),
                           Observacao=('Expressao gerada: consultar DefinicaoTabela' if generated else None))
                # SQLite não tem CHARSET/COLLATION por tabela nem colunas por metadados PRAGMA.
                data.append(row)
        data.warnings.append('SQLite: collation por coluna pode estar no DDL, mas não existe PRAGMA canônico que a exponha.')
    elif kind == 'views':
        for tab in tables:
            if tab['type'] != 'view':
                continue
            name=tab['name']
            ddl=(sqls.get(name) or {}).get('sql')
            cols=_pragma(conn,'PRAGMA main.table_xinfo(' + quote_name('sqlite',name) + ')')
            for idx,col in enumerate(cols):
                data.append({'Banco':Path(p.database).name,'Schema':'main','Tabela':name,'TipoObjeto':'VIEW',
                             'OrdemColuna':idx+1,'Coluna':col['name'],'TipoColuna':col['type'],
                             'PermiteNulo':None,'DefinicaoView':collapse_newlines(ddl) if idx==0 and ddl else None,
                             'CodigoDisponivel':int(bool(ddl))})
        data.warnings.append('SQLite: definição SQL aparece somente na primeira linha por view.')
    elif kind == 'indices':
        for tab in tables:
            if tab['type'] not in ('table','virtual'):
                continue
            name=tab['name']
            for ix in _pragma(conn,'PRAGMA main.index_list(' + quote_name('sqlite',name) + ')'):
                ixname=ix['name']
                detail=_pragma(conn,'PRAGMA main.index_xinfo(' + quote_name('sqlite',ixname) + ')')
                ddl=(sqls.get(ixname) or {}).get('sql')
                for seg in detail:
                    if not seg.get('key'):
                        continue
                    data.append({'Schema':'main','Tabela':name,'Indice':ixname,
                                 'TipoIndice':'BTREE','ChavePrimaria':int(ix['origin']=='pk'),
                                 'Unico':int(ix['unique']),'OrigemIndice':ix['origin'],
                                 'IndiceParcial':int(ix['partial']),
                                 'OrdemColunaIndice':seg['seqno']+1,'Coluna':seg['name'],
                                 'ColunaOuExpressao':('[EXPRESSAO]' if seg['cid']==-2 else seg['name']),
                                 'Descendente':int(seg['desc']),'CollationColuna':seg['coll'],
                                 'DefinicaoSQL':ddl})
    elif kind == 'fks':
        for tab in tables:
            if tab['type'] not in ('table','virtual'):
                continue
            name=tab['name']
            for k in _pragma(conn,'PRAGMA main.foreign_key_list(' + quote_name('sqlite',name) + ')'):
                dest=k['table']
                pk={int(c['pk']):c['name'] for c in _pragma(conn,'PRAGMA main.table_xinfo(' + quote_name('sqlite',dest) + ')')
                    if c['pk']}
                data.append({'SchemaOrigem':'main','TabelaOrigem':name,'ForeignKey':f'FK_{name}_{k["id"]}',
                             'NomeFKOrigem':'SINTETICO','SchemaDestino':'main','TabelaDestino':dest,
                             'PosicaoPar':k['seq']+1,'ColunaOrigem':k['from'],
                             'ColunaDestino':k.get('to') or pk.get(k['seq']+1),
                             'OnUpdate':k['on_update'],'OnDelete':k['on_delete'],'MatchType':k['match'],
                             'Deferrable':None,'InitiallyDeferred':None})
        data.warnings.append('SQLite: FK_<tabela>_<id> é identificador sintético; PRAGMA não fornece nome nem DEFERRED.')
    elif kind == 'rotinas':
        for t in tables:
            # SQLite não possui stored procedures/functions persistentes em schema.
            pass
        for row in _pragma(conn,"SELECT name,tbl_name,sql FROM main.sqlite_master WHERE type='trigger' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            data.append({'Schema':'main','NomeObjeto':row['name'],'TipoObjeto':'TRIGGER',
                         'TabelaVinculada':row['tbl_name'],'CodigoFonte':row['sql'],
                         'CodigoDisponivel':int(row['sql'] is not None)})
        data.warnings.append('SQLite: stored procedures e funções SQL persistidas não existem no catálogo SQLite padrão.')
    return data
