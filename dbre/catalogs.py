"""Consultas de catálogo somente leitura para cada SGBD.

A consulta de detalhes usa uma linha por coluna/segmento/par de FK. Isso evita
agregações truncadas e preserva ordem para índices e FKs compostas.
"""
from __future__ import annotations
from typing import Any
from .cancellation import InventoryCancelled
from .connectors import query, table_ref
from .model import Dataset, Profile, BASE_COLS

SQL: dict[str, dict[str, str]] = {}

SQL['sqlserver'] = {
 'banco': """
SELECT DB_NAME() AS Banco, CAST(ep.value AS nvarchar(max)) AS ComentarioBanco,
 CAST(DATABASEPROPERTYEX(DB_NAME(),'Collation') AS nvarchar(128)) AS CollationBanco,
 CASE WHEN COLLATIONPROPERTY(CAST(DATABASEPROPERTYEX(DB_NAME(),'Collation') AS nvarchar(128)),'CodePage') IS NOT NULL
 THEN 'CP'+CONVERT(varchar(10),COLLATIONPROPERTY(CAST(DATABASEPROPERTYEX(DB_NAME(),'Collation') AS nvarchar(128)),'CodePage')) END AS CharsetBanco,
 CONVERT(varchar(100),SERVERPROPERTY('ProductVersion')) AS VersaoSGBD
FROM (SELECT 1 AS X) seed LEFT JOIN sys.extended_properties ep
 ON ep.class=0 AND ep.major_id=0 AND ep.minor_id=0 AND ep.name='MS_Description'
""",
 'tabelas': """
SELECT s.name AS [Schema],t.name AS Tabela,CAST(ep.value AS nvarchar(max)) AS ComentarioTabela,
 CAST(esp.value AS nvarchar(max)) AS ComentarioSchema,CAST(cp.value AS nvarchar(max)) AS ComentarioColuna,
 'TABELA' AS TipoObjeto,c.column_id AS OrdemColuna,c.name AS Coluna,ty.name AS TipoInterno,
 CASE WHEN ty.name IN ('varchar','char','nvarchar','nchar','varbinary','binary')
 THEN ty.name+'('+CASE WHEN c.max_length=-1 THEN 'MAX' ELSE CONVERT(varchar(10),CASE WHEN ty.name IN ('nvarchar','nchar') THEN c.max_length/2 ELSE c.max_length END) END+')'
 WHEN ty.name IN ('numeric','decimal') THEN ty.name+'('+CONVERT(varchar(10),c.precision)+','+CONVERT(varchar(10),c.scale)+')'
 ELSE ty.name END AS TipoColuna,
 CASE WHEN c.max_length=-1 THEN NULL WHEN ty.name IN ('nvarchar','nchar') THEN c.max_length/2 ELSE c.max_length END AS TamanhoMaximo,
 c.max_length AS TamanhoBytes,c.precision AS Precisao,c.scale AS EscalaDecimal,
 c.is_nullable AS PermiteNulo, CAST(CASE WHEN pk.column_id IS NOT NULL THEN 1 ELSE 0 END AS bit) AS ChavePrimaria,
 pk.key_ordinal AS PosicaoPK,dc.definition AS ValorPadrao,c.is_computed AS ColunaComputada,
 cc.definition AS ExpressaoComputada,cc.is_persisted AS ComputadaPersistida,c.is_identity AS [Identity],
 c.is_identity AS AutoIncremento,ic.seed_value AS IdentitySeed,ic.increment_value AS IdentityIncrement,
 CAST(NULL AS nvarchar(50)) AS CharsetTabela,CAST(NULL AS nvarchar(128)) AS CollationTabela,
 c.collation_name AS CollationColuna,
 CASE WHEN ty.name IN ('nchar','nvarchar','ntext') THEN 'UTF-16'
 WHEN ty.name IN ('varchar','char','text') AND COLLATIONPROPERTY(c.collation_name,'CodePage') IS NOT NULL
 THEN 'CP'+CONVERT(varchar(10),COLLATIONPROPERTY(c.collation_name,'CodePage')) END AS CharsetColuna,
 ty.is_user_defined AS TipoPersonalizado,c.is_rowguidcol AS RowGuid,
 c.is_filestream AS FileStream,c.is_sparse AS Sparse,t.create_date AS DataCriacaoTabela,t.modify_date AS DataAlteracaoTabela,
 s.name AS SchemaIdentificador
FROM sys.tables t JOIN sys.schemas s ON s.schema_id=t.schema_id
JOIN sys.columns c ON c.object_id=t.object_id JOIN sys.types ty ON ty.user_type_id=c.user_type_id
LEFT JOIN sys.computed_columns cc ON cc.object_id=c.object_id AND cc.column_id=c.column_id
LEFT JOIN sys.default_constraints dc ON dc.object_id=c.default_object_id
LEFT JOIN sys.identity_columns ic ON ic.object_id=c.object_id AND ic.column_id=c.column_id
OUTER APPLY (
 SELECT TOP (1) p.column_id,p.key_ordinal
 FROM sys.indexes i
 JOIN sys.index_columns p ON p.object_id=i.object_id AND p.index_id=i.index_id
 WHERE i.object_id=c.object_id AND i.is_primary_key=1 AND p.column_id=c.column_id AND p.key_ordinal>0
) pk
LEFT JOIN sys.extended_properties ep ON ep.class=1 AND ep.major_id=t.object_id AND ep.minor_id=0 AND ep.name='MS_Description'
LEFT JOIN sys.extended_properties esp ON esp.class=3 AND esp.major_id=s.schema_id AND esp.minor_id=0 AND esp.name='MS_Description'
LEFT JOIN sys.extended_properties cp ON cp.class=1 AND cp.major_id=t.object_id AND cp.minor_id=c.column_id AND cp.name='MS_Description'
WHERE t.is_ms_shipped=0
OPTION (LOOP JOIN, MAXDOP 1)
""",
 'views': """
SELECT s.name AS [Schema],v.name AS Tabela,'VIEW' AS TipoObjeto,
 c.column_id AS OrdemColuna,c.name AS Coluna,ty.name AS TipoColuna,ty.name AS TipoInterno,
 c.max_length AS TamanhoMaximo,c.precision AS Precisao,c.scale AS EscalaDecimal,
 c.is_nullable AS PermiteNulo,c.collation_name AS CollationColuna,
 CASE WHEN ty.name IN ('nchar','nvarchar','ntext') THEN 'UTF-16'
 WHEN ty.name IN ('varchar','char','text') AND COLLATIONPROPERTY(c.collation_name,'CodePage') IS NOT NULL
 THEN 'CP'+CONVERT(varchar(10),COLLATIONPROPERTY(c.collation_name,'CodePage')) END AS CharsetColuna,
 CAST(esp.value AS nvarchar(max)) AS ComentarioSchema,
 CAST(ep.value AS nvarchar(max)) AS ComentarioTabela,CAST(cp.value AS nvarchar(max)) AS ComentarioColuna,
 sm.definition AS DefinicaoView,sm.uses_ansi_nulls AS UsesAnsiNulls,sm.uses_quoted_identifier AS UsesQuotedIdentifier,
 v.create_date AS DataCriacao,v.modify_date AS DataAlteracao,
 CAST(CASE WHEN sm.definition IS NULL THEN 0 ELSE 1 END AS bit) AS CodigoDisponivel
FROM sys.views v JOIN sys.schemas s ON s.schema_id=v.schema_id
JOIN sys.columns c ON c.object_id=v.object_id JOIN sys.types ty ON ty.user_type_id=c.user_type_id
LEFT JOIN sys.sql_modules sm ON sm.object_id=v.object_id
LEFT JOIN sys.extended_properties esp ON esp.class=3 AND esp.major_id=s.schema_id AND esp.minor_id=0 AND esp.name='MS_Description'
LEFT JOIN sys.extended_properties ep ON ep.class=1 AND ep.major_id=v.object_id AND ep.minor_id=0 AND ep.name='MS_Description'
LEFT JOIN sys.extended_properties cp ON cp.class=1 AND cp.major_id=v.object_id AND cp.minor_id=c.column_id AND cp.name='MS_Description'
WHERE v.is_ms_shipped=0
OPTION (LOOP JOIN, MAXDOP 1)
""",
 'indices': """
SELECT s.name AS [Schema],t.name AS Tabela,i.name AS Indice,i.type_desc AS TipoIndice,
 i.is_primary_key AS ChavePrimaria,i.is_unique AS Unico,i.is_unique_constraint AS ConstraintUnica,
 i.is_disabled AS Desabilitado,i.is_hypothetical AS Hipotetico,i.has_filter AS IndiceParcial,
 i.filter_definition AS CondicaoWhere,i.fill_factor AS [FillFactor],i.is_padded AS PadIndex,
 i.allow_row_locks AS AllowRowLocks,i.allow_page_locks AS AllowPageLocks,
 i.ignore_dup_key AS IgnoreDupKey,ic.key_ordinal AS OrdemColunaIndice,
 ic.index_column_id AS OrdemFisicaIndice,ic.is_descending_key AS Descendente,
 ic.is_included_column AS ColunaInclude,c.name AS Coluna,
 c.is_computed AS ColunaComputada,cc.definition AS ExpressaoComputada,
 CAST(ep.value AS nvarchar(max)) AS ComentarioIndice,
 ds.name AS DataSpace,
 CASE WHEN i.type=1 THEN 'CLUSTERED' WHEN i.type=2 THEN 'NONCLUSTERED' END AS TipoRowstore
FROM sys.indexes i JOIN sys.tables t ON t.object_id=i.object_id
JOIN sys.schemas s ON s.schema_id=t.schema_id
LEFT JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id
LEFT JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
LEFT JOIN sys.computed_columns cc ON cc.object_id=c.object_id AND cc.column_id=c.column_id
LEFT JOIN sys.data_spaces ds ON ds.data_space_id=i.data_space_id
LEFT JOIN sys.extended_properties ep ON ep.class=7 AND ep.major_id=i.object_id AND ep.minor_id=i.index_id AND ep.name='MS_Description'
WHERE t.is_ms_shipped=0 AND i.index_id>0 AND i.is_hypothetical=0
ORDER BY s.name,t.name,i.name,ic.index_column_id
""",
 'fks': """
SELECT so.name AS SchemaOrigem,ot.name AS TabelaOrigem,fk.name AS ForeignKey,
 sd.name AS SchemaDestino,dt.name AS TabelaDestino,
 fkc.constraint_column_id AS PosicaoPar,oc.name AS ColunaOrigem,dc.name AS ColunaDestino,
 oty.name AS TipoOrigem,dty.name AS TipoDestino,oc.is_nullable AS PermiteNuloOrigem,
 dc.is_nullable AS PermiteNuloDestino,
 fk.update_referential_action_desc AS OnUpdate,fk.delete_referential_action_desc AS OnDelete,
 fk.is_disabled AS Desabilitada,fk.is_not_trusted AS NaoConfiavel,
 fk.is_not_for_replication AS NotForReplication,
 fk.key_index_id AS IdIndiceReferenciado,ix.name AS IndiceReferenciado,
 CASE WHEN fk.parent_object_id=fk.referenced_object_id THEN 1 ELSE 0 END AS Autorreferenciada,
 fk.object_id AS IdForeignKey,
 CAST(ep.value AS nvarchar(max)) AS ComentarioForeignKey
FROM sys.foreign_keys fk JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id=fk.object_id
JOIN sys.tables ot ON ot.object_id=fk.parent_object_id JOIN sys.schemas so ON so.schema_id=ot.schema_id
JOIN sys.tables dt ON dt.object_id=fk.referenced_object_id JOIN sys.schemas sd ON sd.schema_id=dt.schema_id
JOIN sys.columns oc ON oc.object_id=fkc.parent_object_id AND oc.column_id=fkc.parent_column_id
JOIN sys.columns dc ON dc.object_id=fkc.referenced_object_id AND dc.column_id=fkc.referenced_column_id
JOIN sys.types oty ON oty.user_type_id=oc.user_type_id
JOIN sys.types dty ON dty.user_type_id=dc.user_type_id
LEFT JOIN sys.indexes ix ON ix.object_id=dt.object_id AND ix.index_id=fk.key_index_id
LEFT JOIN sys.extended_properties ep ON ep.class=1 AND ep.major_id=fk.object_id AND ep.minor_id=0 AND ep.name='MS_Description'
WHERE ot.is_ms_shipped=0
OPTION (LOOP JOIN, MAXDOP 1)
""",
 'rotinas': """
SELECT s.name AS [Schema],o.name AS NomeObjeto,o.type_desc AS TipoObjeto,
 o.type AS TipoInterno,o.create_date AS DataCriacao,o.modify_date AS DataAlteracao,
 sm.definition AS CodigoFonte,sm.execute_as_principal_id AS ExecuteAs,
 sm.uses_ansi_nulls AS UsesAnsiNulls,sm.uses_quoted_identifier AS UsesQuotedIdentifier,
 CAST(CASE WHEN sm.definition IS NULL THEN 0 ELSE 1 END AS bit) AS CodigoDisponivel,
 CAST(ep.value AS nvarchar(max)) AS ComentarioObjeto,
 ts.name AS TabelaVinculada
FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id
LEFT JOIN sys.sql_modules sm ON sm.object_id=o.object_id
LEFT JOIN sys.triggers trg ON trg.object_id=o.object_id
LEFT JOIN sys.tables ts ON ts.object_id=trg.parent_id
LEFT JOIN sys.extended_properties ep ON ep.class=1 AND ep.major_id=o.object_id AND ep.minor_id=0 AND ep.name='MS_Description'
WHERE o.is_ms_shipped=0 AND o.type IN ('P','PC','FN','IF','TF','FS','FT','TR','TA')
OPTION (LOOP JOIN, MAXDOP 1)
""",
}

SQL['mysql'] = {
 'banco': """SELECT SCHEMA_NAME AS Banco,DEFAULT_CHARACTER_SET_NAME AS CharsetBanco,
 DEFAULT_COLLATION_NAME AS CollationBanco,VERSION() AS VersaoSGBD
 FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME=DATABASE()""",
 'tabelas': """
SELECT t.TABLE_SCHEMA AS `Schema`,t.TABLE_NAME AS Tabela,'TABELA' AS TipoObjeto,
 t.TABLE_COMMENT AS ComentarioTabela,t.TABLE_COLLATION AS CollationTabela,
 ca.CHARACTER_SET_NAME AS CharsetTabela,
 c.ORDINAL_POSITION AS OrdemColuna,c.COLUMN_NAME AS Coluna,c.COLUMN_COMMENT AS ComentarioColuna,
 c.COLUMN_TYPE AS TipoColuna,c.DATA_TYPE AS TipoInterno,c.CHARACTER_MAXIMUM_LENGTH AS TamanhoMaximo,
 c.CHARACTER_OCTET_LENGTH AS TamanhoBytes,c.NUMERIC_PRECISION AS Precisao,c.NUMERIC_SCALE AS EscalaDecimal,
 CASE WHEN c.IS_NULLABLE='YES' THEN 1 ELSE 0 END AS PermiteNulo,
 CASE WHEN c.COLUMN_KEY='PRI' THEN 1 ELSE 0 END AS ChavePrimaria,
 c.COLUMN_DEFAULT AS ValorPadrao,
 CASE WHEN c.EXTRA LIKE '%GENERATED%' THEN 1 ELSE 0 END AS ColunaComputada,
 c.GENERATION_EXPRESSION AS ExpressaoComputada,
 CASE WHEN c.EXTRA LIKE '%STORED GENERATED%' THEN 1 WHEN c.EXTRA LIKE '%VIRTUAL GENERATED%' THEN 0 ELSE NULL END AS ComputadaPersistida,
 CASE WHEN c.EXTRA LIKE '%auto_increment%' THEN 1 ELSE 0 END AS AutoIncremento,
 c.CHARACTER_SET_NAME AS CharsetColuna,c.COLLATION_NAME AS CollationColuna,
 c.EXTRA AS Extras, t.ENGINE AS Engine,t.TABLE_ROWS AS LinhasEstimadas,
 t.CREATE_TIME AS DataCriacaoTabela,t.UPDATE_TIME AS DataAlteracaoTabela
FROM information_schema.TABLES t JOIN information_schema.COLUMNS c
 ON c.TABLE_SCHEMA=t.TABLE_SCHEMA AND c.TABLE_NAME=t.TABLE_NAME
LEFT JOIN information_schema.COLLATION_CHARACTER_SET_APPLICABILITY ca ON ca.COLLATION_NAME=t.TABLE_COLLATION
WHERE t.TABLE_TYPE='BASE TABLE' AND t.TABLE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
ORDER BY t.TABLE_SCHEMA,t.TABLE_NAME,c.ORDINAL_POSITION
""",
 'views': """
SELECT v.TABLE_SCHEMA AS `Schema`,v.TABLE_NAME AS Tabela,'VIEW' AS TipoObjeto,
 c.ORDINAL_POSITION AS OrdemColuna,c.COLUMN_NAME AS Coluna,
 c.COLUMN_COMMENT AS ComentarioColuna,c.COLUMN_TYPE AS TipoColuna,c.DATA_TYPE AS TipoInterno,
 c.CHARACTER_MAXIMUM_LENGTH AS TamanhoMaximo,c.NUMERIC_PRECISION AS Precisao,c.NUMERIC_SCALE AS EscalaDecimal,
 c.IS_NULLABLE AS NulidadeDeclarada,c.CHARACTER_SET_NAME AS CharsetColuna,c.COLLATION_NAME AS CollationColuna,
 v.VIEW_DEFINITION AS DefinicaoView,v.CHECK_OPTION AS CheckOption,v.IS_UPDATABLE AS Atualizavel,
 v.SECURITY_TYPE AS SecurityType,v.DEFINER AS Definer
FROM information_schema.VIEWS v JOIN information_schema.COLUMNS c
 ON c.TABLE_SCHEMA=v.TABLE_SCHEMA AND c.TABLE_NAME=v.TABLE_NAME
WHERE v.TABLE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
ORDER BY v.TABLE_SCHEMA,v.TABLE_NAME,c.ORDINAL_POSITION
""",
 'indices': """
SELECT x.TABLE_SCHEMA AS `Schema`,x.TABLE_NAME AS Tabela,x.INDEX_NAME AS Indice,x.INDEX_TYPE AS TipoIndice,
 x.SEQ_IN_INDEX AS OrdemColunaIndice,x.COLUMN_NAME AS Coluna,x.COLLATION AS Ordenacao,
 x.SUB_PART AS ComprimentoPrefixo,x.NON_UNIQUE AS NaoUnico,
 CASE WHEN x.NON_UNIQUE=0 THEN 1 ELSE 0 END AS Unico,
 CASE WHEN x.INDEX_NAME='PRIMARY' THEN 1 ELSE 0 END AS ChavePrimaria,
 x.NULLABLE AS PermiteNulo,x.CARDINALITY AS CardinalidadeEstimada,
 x.COMMENT AS ComentarioTecnico,x.INDEX_COMMENT AS ComentarioIndice
FROM information_schema.STATISTICS x
WHERE x.TABLE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
ORDER BY x.TABLE_SCHEMA,x.TABLE_NAME,x.INDEX_NAME,x.SEQ_IN_INDEX
""",
 'fks': """
SELECT k.CONSTRAINT_SCHEMA AS SchemaOrigem,k.TABLE_NAME AS TabelaOrigem,k.CONSTRAINT_NAME AS ForeignKey,
 k.REFERENCED_TABLE_SCHEMA AS SchemaDestino,k.REFERENCED_TABLE_NAME AS TabelaDestino,
 k.ORDINAL_POSITION AS PosicaoPar,k.COLUMN_NAME AS ColunaOrigem,k.REFERENCED_COLUMN_NAME AS ColunaDestino,
 rc.UPDATE_RULE AS OnUpdate,rc.DELETE_RULE AS OnDelete,rc.MATCH_OPTION AS MatchType,
 k.POSITION_IN_UNIQUE_CONSTRAINT AS PosicaoChaveDestino
FROM information_schema.KEY_COLUMN_USAGE k
LEFT JOIN information_schema.REFERENTIAL_CONSTRAINTS rc ON rc.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA
 AND rc.CONSTRAINT_NAME=k.CONSTRAINT_NAME AND rc.TABLE_NAME=k.TABLE_NAME
WHERE k.REFERENCED_TABLE_NAME IS NOT NULL
 AND k.TABLE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
ORDER BY k.CONSTRAINT_SCHEMA,k.TABLE_NAME,k.CONSTRAINT_NAME,k.ORDINAL_POSITION
""",
 'rotinas': """
SELECT ROUTINE_SCHEMA AS `Schema`,ROUTINE_NAME AS NomeObjeto,ROUTINE_TYPE AS TipoObjeto,
 ROUTINE_DEFINITION AS CodigoFonte,DATA_TYPE AS TipoRetorno,DTD_IDENTIFIER AS TipoRetornoCompleto,
 IS_DETERMINISTIC AS Deterministica,SQL_DATA_ACCESS AS AcessoDados,
 SECURITY_TYPE AS SecurityType,DEFINER AS Definer,CREATED AS DataCriacao,LAST_ALTERED AS DataAlteracao,
 ROUTINE_COMMENT AS ComentarioObjeto
FROM information_schema.ROUTINES
WHERE ROUTINE_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
UNION ALL
SELECT TRIGGER_SCHEMA AS `Schema`,TRIGGER_NAME AS NomeObjeto,'TRIGGER' AS TipoObjeto,
 ACTION_STATEMENT AS CodigoFonte,NULL AS TipoRetorno,NULL AS TipoRetornoCompleto,
 NULL AS Deterministica,NULL AS AcessoDados,NULL AS SecurityType,DEFINER AS Definer,
 CREATED AS DataCriacao,NULL AS DataAlteracao,CAST(NULL AS CHAR(255)) AS ComentarioObjeto
FROM information_schema.TRIGGERS
WHERE TRIGGER_SCHEMA NOT IN ('mysql','information_schema','performance_schema','sys')
ORDER BY `Schema`,TipoObjeto,NomeObjeto
""",
}
SQL['mariadb'] = SQL['mysql']

SQL['postgresql'] = {
 'banco': """
SELECT current_database() AS "Banco",pg_encoding_to_char(d.encoding) AS "CharsetBanco",
 d.datcollate AS "CollationBanco",shobj_description(d.oid,'pg_database') AS "ComentarioBanco",
 current_setting('server_version') AS "VersaoSGBD"
FROM pg_database d WHERE d.datname=current_database()
""",
 'tabelas': """
SELECT n.nspname AS "Schema",c.relname AS "Tabela",'TABELA' AS "TipoObjeto",
 obj_description(n.oid,'pg_namespace') AS "ComentarioSchema",
 obj_description(c.oid,'pg_class') AS "ComentarioTabela",
 a.attnum AS "OrdemColuna",a.attname AS "Coluna",
 col_description(c.oid,a.attnum) AS "ComentarioColuna",
 format_type(a.atttypid,a.atttypmod) AS "TipoColuna",t.typname AS "TipoInterno",
 a.attlen AS "TamanhoBytes",NULLIF(a.atttypmod,-1) AS "TamanhoMaximo",
 NOT a.attnotnull AS "PermiteNulo",
 (pk.attnum IS NOT NULL) AS "ChavePrimaria",pk.ord AS "PosicaoPK",
 CASE WHEN a.attidentity='a' THEN 'IDENTITY ALWAYS'
 WHEN a.attidentity='d' THEN 'IDENTITY BY DEFAULT'
 WHEN a.attgenerated='s' THEN NULL ELSE pg_get_expr(ad.adbin,ad.adrelid) END AS "ValorPadrao",
 (a.attgenerated='s') AS "ColunaComputada",
 CASE WHEN a.attgenerated='s' THEN pg_get_expr(ad.adbin,ad.adrelid) END AS "ExpressaoComputada",
 (a.attgenerated='s') AS "ComputadaPersistida",
 (a.attidentity<>'') AS "Identity",
 CASE WHEN a.attcollation<>0 THEN co.collname END AS "CollationColuna",
 t.typcategory AS "CategoriaTipo",
 c.reltuples AS "LinhasEstimadas"
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
JOIN pg_type t ON t.oid=a.atttypid
LEFT JOIN pg_attrdef ad ON ad.adrelid=c.oid AND ad.adnum=a.attnum
LEFT JOIN pg_collation co ON co.oid=a.attcollation
LEFT JOIN LATERAL (SELECT unnest(con.conkey) AS attnum,generate_subscripts(con.conkey,1) AS ord
 FROM pg_constraint con WHERE con.conrelid=c.oid AND con.contype='p') pk ON pk.attnum=a.attnum
WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema')
 AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'
ORDER BY n.nspname,c.relname,a.attnum
""",
 'views': """
SELECT n.nspname AS "Schema",c.relname AS "Tabela",
 CASE c.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END AS "TipoObjeto",
 obj_description(n.oid,'pg_namespace') AS "ComentarioSchema",
 obj_description(c.oid,'pg_class') AS "ComentarioTabela",
 a.attnum AS "OrdemColuna",a.attname AS "Coluna",
 col_description(c.oid,a.attnum) AS "ComentarioColuna",
 format_type(a.atttypid,a.atttypmod) AS "TipoColuna",
 NOT a.attnotnull AS "PermiteNulo",
 co.collname AS "CollationColuna",
 pg_get_viewdef(c.oid,true) AS "DefinicaoView"
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
LEFT JOIN pg_collation co ON co.oid=a.attcollation
WHERE c.relkind IN ('v','m') AND n.nspname NOT IN ('pg_catalog','information_schema')
ORDER BY n.nspname,c.relname,a.attnum
""",
 'indices': """
SELECT n.nspname AS "Schema",t.relname AS "Tabela",i.relname AS "Indice",
 am.amname AS "TipoIndice",ix.indisprimary AS "ChavePrimaria",
 ix.indisunique AS "Unico",ix.indisvalid AS "IndiceValido",ix.indisready AS "IndicePronto",
 ix.indisclustered AS "IndiceClusterizado",
 ix.indpred IS NOT NULL AS "IndiceParcial",pg_get_expr(ix.indpred,ix.indrelid) AS "CondicaoWhere",
 k.pos AS "OrdemColunaIndice",pg_get_indexdef(i.oid,k.pos,true) AS "ColunaOuExpressao",
 (k.pos>ix.indnkeyatts) AS "ColunaInclude",
 pg_relation_size(i.oid) AS "TamanhoBytes",pg_get_indexdef(i.oid) AS "DefinicaoSQL",
 obj_description(i.oid,'pg_class') AS "ComentarioIndice"
FROM pg_index ix JOIN pg_class t ON t.oid=ix.indrelid
JOIN pg_namespace n ON n.oid=t.relnamespace JOIN pg_class i ON i.oid=ix.indexrelid
JOIN pg_am am ON am.oid=i.relam JOIN LATERAL generate_series(1,ix.indnatts) k(pos) ON TRUE
WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%'
ORDER BY n.nspname,t.relname,i.relname,k.pos
""",
 'fks': """
SELECT no.nspname AS "SchemaOrigem",o.relname AS "TabelaOrigem",co.conname AS "ForeignKey",
 nr.nspname AS "SchemaDestino",r.relname AS "TabelaDestino",
 k.ord AS "PosicaoPar",ao.attname AS "ColunaOrigem",ar.attname AS "ColunaDestino",
 co.condeferrable AS "Deferrable",co.condeferred AS "InitiallyDeferred",
 co.convalidated AS "Validada",pg_get_constraintdef(co.oid,true) AS "DefinicaoSQL",
 co.confupdtype AS "CodigoOnUpdate",co.confdeltype AS "CodigoOnDelete",co.confmatchtype AS "CodigoMatch",
 obj_description(co.oid,'pg_constraint') AS "ComentarioForeignKey"
FROM pg_constraint co JOIN pg_class o ON o.oid=co.conrelid JOIN pg_namespace no ON no.oid=o.relnamespace
JOIN pg_class r ON r.oid=co.confrelid JOIN pg_namespace nr ON nr.oid=r.relnamespace
JOIN LATERAL unnest(co.conkey,co.confkey) WITH ORDINALITY k(orig,dest,ord) ON TRUE
JOIN pg_attribute ao ON ao.attrelid=o.oid AND ao.attnum=k.orig
JOIN pg_attribute ar ON ar.attrelid=r.oid AND ar.attnum=k.dest
WHERE co.contype='f' AND no.nspname NOT IN ('pg_catalog','information_schema')
ORDER BY no.nspname,o.relname,co.conname,k.ord
""",
 'rotinas': """
SELECT n.nspname AS "Schema",p.proname AS "NomeObjeto",
 CASE p.prokind WHEN 'p' THEN 'PROCEDURE' WHEN 'a' THEN 'AGGREGATE' WHEN 'w' THEN 'WINDOW FUNCTION' ELSE 'FUNCTION' END AS "TipoObjeto",
 pg_get_function_identity_arguments(p.oid) AS "Assinatura",
 pg_get_functiondef(p.oid) AS "CodigoFonte",
 obj_description(p.oid,'pg_proc') AS "ComentarioObjeto"
FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND p.prokind IN ('f','p')
UNION ALL
SELECT n.nspname AS "Schema",tg.tgname AS "NomeObjeto",'TRIGGER' AS "TipoObjeto",
 c.relname AS "Assinatura",pg_get_triggerdef(tg.oid,true) AS "CodigoFonte",
 obj_description(tg.oid,'pg_trigger') AS "ComentarioObjeto"
FROM pg_trigger tg JOIN pg_class c ON c.oid=tg.tgrelid
JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE NOT tg.tgisinternal AND n.nspname NOT IN ('pg_catalog','information_schema')
ORDER BY "Schema","TipoObjeto","NomeObjeto"
""",
}

SQL['oracle'] = {
 'banco': """
SELECT SYS_CONTEXT('USERENV','DB_NAME') AS "Banco",
 (SELECT VALUE FROM NLS_DATABASE_PARAMETERS WHERE PARAMETER='NLS_CHARACTERSET') AS "CharsetBanco",
 (SELECT VALUE FROM NLS_DATABASE_PARAMETERS WHERE PARAMETER='NLS_NCHAR_CHARACTERSET') AS "CharsetNacional",
 (SELECT VALUE FROM NLS_DATABASE_PARAMETERS WHERE PARAMETER='NLS_SORT') AS "OrdenacaoNLS",
 (SELECT BANNER FROM V$VERSION WHERE ROWNUM=1) AS "VersaoSGBD"
FROM DUAL
""",
 'tabelas': """
SELECT t.OWNER AS "Schema",t.TABLE_NAME AS "Tabela",'TABELA' AS "TipoObjeto",
 tc.COMMENTS AS "ComentarioTabela",c.COLUMN_ID AS "OrdemColuna",c.COLUMN_NAME AS "Coluna",
 cc.COMMENTS AS "ComentarioColuna",c.DATA_TYPE AS "TipoColuna",c.DATA_TYPE AS "TipoInterno",
 c.CHAR_LENGTH AS "TamanhoMaximo",c.DATA_LENGTH AS "TamanhoBytes",
 c.DATA_PRECISION AS "Precisao",c.DATA_SCALE AS "EscalaDecimal",
 CASE WHEN c.NULLABLE='Y' THEN 1 ELSE 0 END AS "PermiteNulo",
 CASE WHEN pk.COLUMN_NAME IS NOT NULL THEN 1 ELSE 0 END AS "ChavePrimaria",
 pk.POSITION AS "PosicaoPK",
 c.DEFAULT_LENGTH AS "ComprimentoDefault",
 CASE WHEN c.VIRTUAL_COLUMN='YES' THEN 1 ELSE 0 END AS "ColunaComputada",
 CASE WHEN c.DATA_TYPE IN ('NCHAR','NVARCHAR2','NCLOB') THEN 'NACIONAL' ELSE 'DATABASE' END AS "GrupoCharsetColuna",
 CAST(NULL AS VARCHAR2(100)) AS "CollationColuna",
 c.CHAR_USED AS "SemanticaTamanho",c.CHAR_LENGTH AS "TamanhoCaracteres",
 t.NUM_ROWS AS "LinhasEstimadas",t.LAST_ANALYZED AS "DataEstatisticas"
FROM ALL_TABLES t JOIN ALL_TAB_COLS c ON c.OWNER=t.OWNER AND c.TABLE_NAME=t.TABLE_NAME
LEFT JOIN ALL_TAB_COMMENTS tc ON tc.OWNER=t.OWNER AND tc.TABLE_NAME=t.TABLE_NAME
LEFT JOIN ALL_COL_COMMENTS cc ON cc.OWNER=c.OWNER AND cc.TABLE_NAME=c.TABLE_NAME AND cc.COLUMN_NAME=c.COLUMN_NAME
LEFT JOIN (SELECT cons.OWNER,cons.TABLE_NAME,cols.COLUMN_NAME,cols.POSITION
 FROM ALL_CONSTRAINTS cons JOIN ALL_CONS_COLUMNS cols ON cols.OWNER=cons.OWNER AND cols.CONSTRAINT_NAME=cons.CONSTRAINT_NAME
 WHERE cons.CONSTRAINT_TYPE='P') pk ON pk.OWNER=t.OWNER AND pk.TABLE_NAME=t.TABLE_NAME AND pk.COLUMN_NAME=c.COLUMN_NAME
WHERE t.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
ORDER BY t.OWNER,t.TABLE_NAME,c.COLUMN_ID
""",
 # ALL_VIEWS.TEXT is LONG: select it directly, fetch LOB in Python (no JOIN on LONG).
 'views': """
SELECT v.OWNER AS "Schema",v.VIEW_NAME AS "Tabela",'VIEW' AS "TipoObjeto",
 v.TEXT AS "DefinicaoView" FROM ALL_VIEWS v
WHERE v.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
ORDER BY v.OWNER,v.VIEW_NAME
""",
 'indices': """
SELECT i.TABLE_OWNER AS "Schema",i.TABLE_NAME AS "Tabela",i.OWNER AS "SchemaIndice",i.INDEX_NAME AS "Indice",
 i.INDEX_TYPE AS "TipoIndice",i.UNIQUENESS AS "RegraUnicidade",i.STATUS AS "Estado",
 i.TABLESPACE_NAME AS "Tablespace",i.PCT_FREE AS "PctFree",i.BLEVEL AS "BLevel",
 i.LEAF_BLOCKS AS "BlocosFolha",i.DISTINCT_KEYS AS "ChavesDistintas",
 c.COLUMN_POSITION AS "OrdemColunaIndice",c.COLUMN_NAME AS "Coluna",
 c.DESCEND AS "Ordenacao",i.LAST_ANALYZED AS "DataEstatisticas"
FROM ALL_INDEXES i LEFT JOIN ALL_IND_COLUMNS c ON c.INDEX_OWNER=i.OWNER AND c.INDEX_NAME=i.INDEX_NAME
WHERE i.TABLE_OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
ORDER BY i.TABLE_OWNER,i.TABLE_NAME,i.INDEX_NAME,c.COLUMN_POSITION
""",
 'fks': """
SELECT fk.OWNER AS "SchemaOrigem",fk.TABLE_NAME AS "TabelaOrigem",fk.CONSTRAINT_NAME AS "ForeignKey",
 ref.OWNER AS "SchemaDestino",ref.TABLE_NAME AS "TabelaDestino",
 c.POSITION AS "PosicaoPar",c.COLUMN_NAME AS "ColunaOrigem",d.COLUMN_NAME AS "ColunaDestino",
 fk.DELETE_RULE AS "OnDelete",fk.DEFERRABLE AS "Deferrable",
 fk.DEFERRED AS "InitiallyDeferred",fk.STATUS AS "Estado",fk.VALIDATED AS "Validada",
 fk.RELY AS "Rely",fk.R_OWNER AS "ProprietarioChaveDestino",
 fk.R_CONSTRAINT_NAME AS "ConstraintReferenciada"
FROM ALL_CONSTRAINTS fk JOIN ALL_CONSTRAINTS ref
 ON ref.OWNER=fk.R_OWNER AND ref.CONSTRAINT_NAME=fk.R_CONSTRAINT_NAME
JOIN ALL_CONS_COLUMNS c ON c.OWNER=fk.OWNER AND c.CONSTRAINT_NAME=fk.CONSTRAINT_NAME AND c.TABLE_NAME=fk.TABLE_NAME
JOIN ALL_CONS_COLUMNS d ON d.OWNER=ref.OWNER AND d.CONSTRAINT_NAME=ref.CONSTRAINT_NAME
 AND d.TABLE_NAME=ref.TABLE_NAME AND d.POSITION=c.POSITION
WHERE fk.CONSTRAINT_TYPE='R' AND fk.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
ORDER BY fk.OWNER,fk.TABLE_NAME,fk.CONSTRAINT_NAME,c.POSITION
""",
 'rotinas': """
SELECT s.OWNER AS "Schema",s.NAME AS "NomeObjeto",s.TYPE AS "TipoObjeto",
 s.LINE AS "LinhaCodigo",s.TEXT AS "TrechoFonte"
FROM ALL_SOURCE s
WHERE s.TYPE IN ('PROCEDURE','FUNCTION','PACKAGE','PACKAGE BODY','TRIGGER','TYPE','TYPE BODY')
 AND s.OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')
ORDER BY s.OWNER,s.TYPE,s.NAME,s.LINE
""",
}

SQL['db2'] = {
 'banco': """SELECT CURRENT SERVER AS "Banco",CURRENT SCHEMA AS "SchemaAtual" FROM SYSIBM.SYSDUMMY1""",
 'tabelas': """
SELECT t.TABSCHEMA AS "Schema",t.TABNAME AS "Tabela",t.REMARKS AS "ComentarioTabela",
 s.REMARKS AS "ComentarioSchema",t.TYPE AS "TipoInternoObjeto",
 c.COLNO+1 AS "OrdemColuna",c.COLNAME AS "Coluna",c.REMARKS AS "ComentarioColuna",
 c.TYPENAME AS "TipoColuna",c.TYPENAME AS "TipoInterno",c.LENGTH AS "TamanhoMaximo",
 c.LENGTH AS "TamanhoBytes",c.SCALE AS "EscalaDecimal",
 CASE WHEN c.NULLS='Y' THEN 1 ELSE 0 END AS "PermiteNulo",
 CASE WHEN pk.COLNAME IS NOT NULL THEN 1 ELSE 0 END AS "ChavePrimaria",
 pk.COLSEQ AS "PosicaoPK",c.DEFAULT AS "ValorPadrao",
 CASE WHEN c.GENERATED IN ('A','D') AND c.TEXT IS NOT NULL AND c.IDENTITY<>'Y' THEN 1 ELSE 0 END AS "ColunaComputada",
 c.TEXT AS "ExpressaoComputada",c.IDENTITY AS "IdentityDeclarada",c.GENERATED AS "ModoGeracao",
 c.CODEPAGE AS "CodepageColuna",t.CODEPAGE AS "CodepageTabela",t.CARD AS "LinhasEstimadas",t.STATS_TIME AS "DataEstatisticas"
FROM SYSCAT.TABLES t JOIN SYSCAT.COLUMNS c ON c.TABSCHEMA=t.TABSCHEMA AND c.TABNAME=t.TABNAME
LEFT JOIN SYSCAT.SCHEMATA s ON s.SCHEMANAME=t.TABSCHEMA
LEFT JOIN (SELECT k.TABSCHEMA,k.TABNAME,k.COLNAME,k.COLSEQ FROM SYSCAT.KEYCOLUSE k
 JOIN SYSCAT.TABCONST x ON x.TABSCHEMA=k.TABSCHEMA AND x.TABNAME=k.TABNAME
 AND x.CONSTNAME=k.CONSTNAME AND x.TYPE='P') pk
 ON pk.TABSCHEMA=c.TABSCHEMA AND pk.TABNAME=c.TABNAME AND pk.COLNAME=c.COLNAME
WHERE t.TYPE IN ('T','U','S') AND t.TABSCHEMA NOT LIKE 'SYS%'
ORDER BY t.TABSCHEMA,t.TABNAME,c.COLNO
""",
 'views': """
SELECT v.VIEWSCHEMA AS "Schema",v.VIEWNAME AS "Tabela",'VIEW' AS "TipoObjeto",
 v.TEXT AS "DefinicaoView"
FROM SYSCAT.VIEWS v WHERE v.VIEWSCHEMA NOT LIKE 'SYS%'
ORDER BY v.VIEWSCHEMA,v.VIEWNAME
""",
 'indices': """
SELECT i.TABSCHEMA AS "Schema",i.TABNAME AS "Tabela",i.INDSCHEMA AS "SchemaIndice",
 i.INDNAME AS "Indice",i.INDEXTYPE AS "TipoIndice",i.UNIQUERULE AS "RegraUnicidade",
 i.COLCOUNT AS "TotalAtributos",i.REMARKS AS "ComentarioIndice",
 c.COLSEQ AS "OrdemColunaIndice",c.COLNAME AS "Coluna",
 c.COLORDER AS "Ordenacao",c.TEXT AS "ExpressaoIndice",
 i.CREATE_TIME AS "DataCriacao"
FROM SYSCAT.INDEXES i LEFT JOIN SYSCAT.INDEXCOLUSE c
 ON c.INDSCHEMA=i.INDSCHEMA AND c.INDNAME=i.INDNAME
WHERE i.TABSCHEMA NOT LIKE 'SYS%'
ORDER BY i.TABSCHEMA,i.TABNAME,i.INDNAME,c.COLSEQ
""",
 'fks': """
SELECT f.TABSCHEMA AS "SchemaOrigem",f.TABNAME AS "TabelaOrigem",f.CONSTNAME AS "ForeignKey",
 f.REFTABSCHEMA AS "SchemaDestino",f.REFTABNAME AS "TabelaDestino",
 o.COLSEQ AS "PosicaoPar",o.COLNAME AS "ColunaOrigem",d.COLNAME AS "ColunaDestino",
 f.UPDATERULE AS "CodigoOnUpdate",f.DELETERULE AS "CodigoOnDelete",
 f.REFKEYNAME AS "ConstraintReferenciada",f.COLCOUNT AS "TotalColunas",
 tc.REMARKS AS "ComentarioForeignKey"
FROM SYSCAT.REFERENCES f LEFT JOIN SYSCAT.TABCONST tc
 ON tc.TABSCHEMA=f.TABSCHEMA AND tc.TABNAME=f.TABNAME AND tc.CONSTNAME=f.CONSTNAME
JOIN SYSCAT.KEYCOLUSE o
 ON o.TABSCHEMA=f.TABSCHEMA AND o.TABNAME=f.TABNAME AND o.CONSTNAME=f.CONSTNAME
JOIN SYSCAT.KEYCOLUSE d ON d.TABSCHEMA=f.REFTABSCHEMA AND d.TABNAME=f.REFTABNAME
 AND d.CONSTNAME=f.REFKEYNAME AND d.COLSEQ=o.COLSEQ
WHERE f.TABSCHEMA NOT LIKE 'SYS%'
ORDER BY f.TABSCHEMA,f.TABNAME,f.CONSTNAME,o.COLSEQ
""",
 'rotinas': """
SELECT ROUTINESCHEMA AS "Schema",ROUTINENAME AS "NomeObjeto",ROUTINETYPE AS "TipoObjeto",
 SPECIFICNAME AS "Assinatura",TEXT AS "CodigoFonte",REMARKS AS "ComentarioObjeto"
FROM SYSCAT.ROUTINES WHERE ROUTINESCHEMA NOT LIKE 'SYS%'
UNION ALL
SELECT TRIGSCHEMA AS "Schema",TRIGNAME AS "NomeObjeto",'TRIGGER' AS "TipoObjeto",
 TABNAME AS "Assinatura",TEXT AS "CodigoFonte",REMARKS AS "ComentarioObjeto"
FROM SYSCAT.TRIGGERS WHERE TRIGSCHEMA NOT LIKE 'SYS%'
ORDER BY "Schema","TipoObjeto","NomeObjeto"
""",
}

SQL['firebird25'] = {
 'banco': """SELECT CURRENT_USER AS "UsuarioAtual",TRIM(db.RDB$CHARACTER_SET_NAME) AS "CharsetBanco",
 db.RDB$DESCRIPTION AS "ComentarioBanco",TRIM(cs.RDB$DEFAULT_COLLATE_NAME) AS "CollationBanco"
 FROM RDB$DATABASE db LEFT JOIN RDB$CHARACTER_SETS cs ON cs.RDB$CHARACTER_SET_NAME=db.RDB$CHARACTER_SET_NAME""",
 'tabelas': """
SELECT CAST(NULL AS VARCHAR(31)) AS "Schema",TRIM(r.RDB$RELATION_NAME) AS "Tabela",
 r.RDB$DESCRIPTION AS "ComentarioTabela",'TABELA' AS "TipoObjeto",
 rf.RDB$FIELD_POSITION+1 AS "OrdemColuna",TRIM(rf.RDB$FIELD_NAME) AS "Coluna",
 rf.RDB$DESCRIPTION AS "ComentarioColuna",f.RDB$FIELD_TYPE AS "TipoInterno",
 f.RDB$FIELD_LENGTH AS "TamanhoBytes",f.RDB$CHARACTER_LENGTH AS "TamanhoMaximo",
 f.RDB$FIELD_PRECISION AS "Precisao",f.RDB$FIELD_SCALE AS "EscalaDecimal",
 IIF(COALESCE(rf.RDB$NULL_FLAG,f.RDB$NULL_FLAG,0)=1,0,1) AS "PermiteNulo",
 IIF(pkseg.RDB$FIELD_NAME IS NULL,0,1) AS "ChavePrimaria",
 pkseg.RDB$FIELD_POSITION+1 AS "PosicaoPK",
 rf.RDB$DEFAULT_SOURCE AS "ValorPadrao",
 IIF(f.RDB$COMPUTED_BLR IS NULL,0,1) AS "ColunaComputada",
 f.RDB$COMPUTED_SOURCE AS "ExpressaoComputada",
 TRIM(cs.RDB$CHARACTER_SET_NAME) AS "CharsetColuna",
 TRIM(co.RDB$COLLATION_NAME) AS "CollationColuna",
 TRIM(rf.RDB$FIELD_SOURCE) AS "Dominio"
FROM RDB$RELATIONS r JOIN RDB$RELATION_FIELDS rf ON rf.RDB$RELATION_NAME=r.RDB$RELATION_NAME
JOIN RDB$FIELDS f ON f.RDB$FIELD_NAME=rf.RDB$FIELD_SOURCE
LEFT JOIN RDB$CHARACTER_SETS cs ON cs.RDB$CHARACTER_SET_ID=f.RDB$CHARACTER_SET_ID
LEFT JOIN RDB$COLLATIONS co ON co.RDB$CHARACTER_SET_ID=f.RDB$CHARACTER_SET_ID
 AND co.RDB$COLLATION_ID=COALESCE(rf.RDB$COLLATION_ID,f.RDB$COLLATION_ID,0)
LEFT JOIN RDB$RELATION_CONSTRAINTS pk ON pk.RDB$RELATION_NAME=r.RDB$RELATION_NAME
 AND pk.RDB$CONSTRAINT_TYPE='PRIMARY KEY'
LEFT JOIN RDB$INDEX_SEGMENTS pkseg ON pkseg.RDB$INDEX_NAME=pk.RDB$INDEX_NAME
 AND pkseg.RDB$FIELD_NAME=rf.RDB$FIELD_NAME
WHERE COALESCE(r.RDB$SYSTEM_FLAG,0)=0 AND r.RDB$VIEW_BLR IS NULL
ORDER BY r.RDB$RELATION_NAME,rf.RDB$FIELD_POSITION
""",
 'views': """
SELECT TRIM(r.RDB$RELATION_NAME) AS "Tabela",'VIEW' AS "TipoObjeto",
 r.RDB$DESCRIPTION AS "ComentarioTabela",r.RDB$VIEW_SOURCE AS "DefinicaoView"
FROM RDB$RELATIONS r WHERE COALESCE(r.RDB$SYSTEM_FLAG,0)=0 AND r.RDB$VIEW_BLR IS NOT NULL
ORDER BY r.RDB$RELATION_NAME
""",
 'indices': """
SELECT TRIM(i.RDB$RELATION_NAME) AS "Tabela",TRIM(i.RDB$INDEX_NAME) AS "Indice",
 seg.RDB$FIELD_POSITION+1 AS "OrdemColunaIndice",TRIM(seg.RDB$FIELD_NAME) AS "Coluna",
 i.RDB$SEGMENT_COUNT AS "TotalAtributos",i.RDB$UNIQUE_FLAG AS "Unico",
 i.RDB$INDEX_TYPE AS "IndiceDescendente",i.RDB$INDEX_INACTIVE AS "IndiceInativo",
 i.RDB$EXPRESSION_SOURCE AS "ExpressaoIndice",i.RDB$DESCRIPTION AS "ComentarioIndice",
 TRIM(rc.RDB$CONSTRAINT_TYPE) AS "ConstraintTipo"
FROM RDB$INDICES i JOIN RDB$RELATIONS r ON r.RDB$RELATION_NAME=i.RDB$RELATION_NAME
LEFT JOIN RDB$INDEX_SEGMENTS seg ON seg.RDB$INDEX_NAME=i.RDB$INDEX_NAME
LEFT JOIN RDB$RELATION_CONSTRAINTS rc ON rc.RDB$INDEX_NAME=i.RDB$INDEX_NAME
WHERE COALESCE(r.RDB$SYSTEM_FLAG,0)=0
ORDER BY i.RDB$RELATION_NAME,i.RDB$INDEX_NAME,seg.RDB$FIELD_POSITION
""",
 'fks': """
SELECT TRIM(fk.RDB$RELATION_NAME) AS "TabelaOrigem",TRIM(fk.RDB$CONSTRAINT_NAME) AS "ForeignKey",
 TRIM(pk.RDB$RELATION_NAME) AS "TabelaDestino",
 o.RDB$FIELD_POSITION+1 AS "PosicaoPar",TRIM(o.RDB$FIELD_NAME) AS "ColunaOrigem",
 TRIM(d.RDB$FIELD_NAME) AS "ColunaDestino",
 TRIM(ref.RDB$UPDATE_RULE) AS "OnUpdate",TRIM(ref.RDB$DELETE_RULE) AS "OnDelete"
FROM RDB$RELATION_CONSTRAINTS fk JOIN RDB$REF_CONSTRAINTS ref
 ON ref.RDB$CONSTRAINT_NAME=fk.RDB$CONSTRAINT_NAME
JOIN RDB$RELATION_CONSTRAINTS pk ON pk.RDB$CONSTRAINT_NAME=ref.RDB$CONST_NAME_UQ
JOIN RDB$INDEX_SEGMENTS o ON o.RDB$INDEX_NAME=fk.RDB$INDEX_NAME
JOIN RDB$INDEX_SEGMENTS d ON d.RDB$INDEX_NAME=pk.RDB$INDEX_NAME
 AND d.RDB$FIELD_POSITION=o.RDB$FIELD_POSITION
WHERE fk.RDB$CONSTRAINT_TYPE='FOREIGN KEY'
ORDER BY fk.RDB$RELATION_NAME,fk.RDB$CONSTRAINT_NAME,o.RDB$FIELD_POSITION
""",
 'rotinas': """
SELECT TRIM(p.RDB$PROCEDURE_NAME) AS "NomeObjeto",'PROCEDURE' AS "TipoObjeto",
 p.RDB$PROCEDURE_SOURCE AS "CodigoFonte",p.RDB$DESCRIPTION AS "ComentarioObjeto",
 CAST(NULL AS VARCHAR(31)) AS "TabelaVinculada"
FROM RDB$PROCEDURES p WHERE COALESCE(p.RDB$SYSTEM_FLAG,0)=0
UNION ALL
SELECT TRIM(t.RDB$TRIGGER_NAME) AS "NomeObjeto",'TRIGGER' AS "TipoObjeto",
 t.RDB$TRIGGER_SOURCE AS "CodigoFonte",t.RDB$DESCRIPTION AS "ComentarioObjeto",
 TRIM(t.RDB$RELATION_NAME) AS "TabelaVinculada"
FROM RDB$TRIGGERS t WHERE COALESCE(t.RDB$SYSTEM_FLAG,0)=0
ORDER BY 2,1
""",
}
SQL['firebird3'] = SQL['firebird25']


def normalized_sql_rows(p: Profile, section: str, rows: list[dict[str, Any]]) -> Dataset:
    data = Dataset(section)
    native_booleans = p.kind in ('firebird3', 'postgresql')
    for raw in rows:
        row = dict(raw)
        if p.kind.startswith('firebird'):
            for label,value in list(row.items()):
                if isinstance(value,str) and label in ('Tabela','Coluna','Schema','NomeObjeto','TipoObjeto',
                    'ForeignKey','Indice','TabelaOrigem','TabelaDestino','ColunaOrigem','ColunaDestino',
                    'CharsetColuna','CollationColuna','Dominio','TabelaVinculada'):
                    row[label] = value.strip()
        if p.kind == 'firebird3':
            for key in ('PermiteNulo','ChavePrimaria','ColunaComputada','Unico','IndiceParcial',
                        'IndiceAtivo','Habilitada','Validada'):
                if row.get(key) is not None:
                    row[key] = bool(row[key])
        if section == 'tabelas':
            for name in BASE_COLS:
                row.setdefault(name, None)
            if p.kind in ('firebird3', 'firebird25'):
                row['TipoColuna'] = fb_type(row.get('TipoInterno'), row.get('TamanhoMaximo'), row.get('Precisao'), row.get('EscalaDecimal'))
            if p.kind == 'db2':
                codepage = row.get('CodepageColuna')
                row['CharsetColuna'] = f'CODEPAGE {codepage}' if codepage is not None and int(codepage)>0 else None
                tab_cp=row.get('CodepageTabela')
                row['CharsetTabela'] = f'CODEPAGE {tab_cp}' if tab_cp is not None and int(tab_cp)>0 else None
                row['ColunaComputada'] = row.get('ColunaComputada') or 0
            if p.kind == 'oracle':
                row['ColunaComputada'] = bool(row.get('ColunaComputada'))
            if native_booleans:
                for key in ('PermiteNulo','ChavePrimaria','ColunaComputada','ComputadaPersistida','Identity','AutoIncremento'):
                    if row.get(key) is not None:
                        row[key] = bool(row[key])
        if section == 'views':
            row.setdefault('TipoObjeto','VIEW')
            source = row.get('DefinicaoView')
            if source is not None:
                row['DefinicaoView'] = collapse_newlines(to_text(source))
                row['CodigoDisponivel'] = True if native_booleans else 1
        if section == 'rotinas':
            source = row.get('CodigoFonte')
            row['CodigoFonte'] = to_text(source) if source is not None else None
            if 'CodigoDisponivel' not in row:
                row['CodigoDisponivel'] = bool(source is not None) if native_booleans else int(source is not None)
        data.append(row)
    return data


def fb_type(value: Any, char_len: Any, precision: Any, scale: Any) -> str:
    try:
        numeric = int(value)
    except (ValueError,TypeError):
        return str(value or 'DESCONHECIDO')
    typ = {7:'SMALLINT',8:'INTEGER',10:'FLOAT',12:'DATE',13:'TIME',14:'CHAR',16:'BIGINT',23:'BOOLEAN',
           24:'DECFLOAT(16)',25:'DECFLOAT(34)',26:'INT128',27:'DOUBLE PRECISION',28:'TIME WITH TIME ZONE',
           29:'TIMESTAMP WITH TIME ZONE',35:'TIMESTAMP',37:'VARCHAR',261:'BLOB'}.get(numeric, f'TIPO_{numeric}')
    if typ in ('CHAR','VARCHAR') and char_len is not None:
        return f'{typ}({char_len})'
    return typ


def to_text(value: Any) -> str:
    if hasattr(value, 'read') and callable(value.read):
        value=value.read()
    if isinstance(value, memoryview):
        value=value.tobytes()
    if isinstance(value, bytes):
        for charset in ('utf-8','cp1252','latin-1'):
            try:
                return value.decode(charset)
            except UnicodeDecodeError:
                continue
        return value.decode('utf-8','replace')
    return str(value)


def collapse_newlines(value: str) -> str:
    import re
    return re.sub(r'\r\n|\r|\n|\u0085|\u2028|\u2029', ' ¶ ', value)


def _firebird_columns(conn, table: str) -> set[str]:
    return {r['COLUNA'].strip().upper() for r in query(conn,
        "SELECT CAST(RDB$FIELD_NAME AS VARCHAR(63)) AS COLUNA FROM RDB$RELATION_FIELDS "
        "WHERE RDB$RELATION_NAME='" + table + "'")}


def _firebird_is_legacy(conn) -> bool:
    return 'RDB$RELATION_TYPE' not in _firebird_columns(conn, 'RDB$RELATIONS')


# O Firebird 1.0 não tem TRIM, COALESCE, CASE ou IIF internos.
# O fallback consulta atributos brutos e calcula as flags em Python.
# VARCHAR evita o corte de identificadores CHAR pelo FDB com UNICODE_FSS.
SQL_FB10 = {
 'banco': 'SELECT CAST(RDB$CHARACTER_SET_NAME AS VARCHAR(31)) AS "CharsetBanco", '
          'RDB$DESCRIPTION AS "ComentarioBanco" FROM RDB$DATABASE',
 'tabelas': """
SELECT CAST(r.RDB$RELATION_NAME AS VARCHAR(31)) AS "Tabela",r.RDB$DESCRIPTION AS "ComentarioTabela",
 rf.RDB$FIELD_POSITION+1 AS "OrdemColuna",CAST(rf.RDB$FIELD_NAME AS VARCHAR(31)) AS "Coluna",
 rf.RDB$DESCRIPTION AS "ComentarioColuna",f.RDB$FIELD_TYPE AS "TipoInterno",
 f.RDB$FIELD_LENGTH AS "TamanhoBytes",f.RDB$CHARACTER_LENGTH AS "TamanhoMaximo",
 f.RDB$FIELD_SCALE AS "EscalaDecimal",rf.RDB$NULL_FLAG AS "NullFlagRelacao",
 f.RDB$NULL_FLAG AS "NullFlagDominio",CAST(pkseg.RDB$FIELD_NAME AS VARCHAR(31)) AS "CampoPKRaw",
 pkseg.RDB$FIELD_POSITION+1 AS "PosicaoPK",
 rf.RDB$DEFAULT_SOURCE AS "ValorPadrao",f.RDB$COMPUTED_SOURCE AS "ExpressaoComputada",
 CAST(cs.RDB$CHARACTER_SET_NAME AS VARCHAR(31)) AS "CharsetColuna",
 CAST(co.RDB$COLLATION_NAME AS VARCHAR(31)) AS "CollationColuna",
 CAST(rf.RDB$FIELD_SOURCE AS VARCHAR(31)) AS "Dominio"
FROM RDB$RELATIONS r JOIN RDB$RELATION_FIELDS rf ON rf.RDB$RELATION_NAME=r.RDB$RELATION_NAME
JOIN RDB$FIELDS f ON f.RDB$FIELD_NAME=rf.RDB$FIELD_SOURCE
LEFT JOIN RDB$CHARACTER_SETS cs ON cs.RDB$CHARACTER_SET_ID=f.RDB$CHARACTER_SET_ID
LEFT JOIN RDB$COLLATIONS co ON co.RDB$CHARACTER_SET_ID=f.RDB$CHARACTER_SET_ID
 AND co.RDB$COLLATION_ID=f.RDB$COLLATION_ID
LEFT JOIN RDB$RELATION_CONSTRAINTS pk ON pk.RDB$RELATION_NAME=r.RDB$RELATION_NAME
 AND pk.RDB$CONSTRAINT_TYPE='PRIMARY KEY'
LEFT JOIN RDB$INDEX_SEGMENTS pkseg ON pkseg.RDB$INDEX_NAME=pk.RDB$INDEX_NAME
 AND pkseg.RDB$FIELD_NAME=rf.RDB$FIELD_NAME
WHERE (r.RDB$SYSTEM_FLAG=0 OR r.RDB$SYSTEM_FLAG IS NULL) AND r.RDB$VIEW_BLR IS NULL
ORDER BY r.RDB$RELATION_NAME,rf.RDB$FIELD_POSITION
""",
 'views': """SELECT CAST(RDB$RELATION_NAME AS VARCHAR(31)) AS "Tabela",RDB$DESCRIPTION AS "ComentarioTabela",
 RDB$VIEW_SOURCE AS "DefinicaoView" FROM RDB$RELATIONS
 WHERE (RDB$SYSTEM_FLAG=0 OR RDB$SYSTEM_FLAG IS NULL) AND RDB$VIEW_BLR IS NOT NULL
 ORDER BY RDB$RELATION_NAME""",
 'indices': """
SELECT CAST(i.RDB$RELATION_NAME AS VARCHAR(31)) AS "Tabela",CAST(i.RDB$INDEX_NAME AS VARCHAR(31)) AS "Indice",
 s.RDB$FIELD_POSITION+1 AS "OrdemColunaIndice",CAST(s.RDB$FIELD_NAME AS VARCHAR(31)) AS "Coluna",
 i.RDB$SEGMENT_COUNT AS "TotalAtributos",i.RDB$UNIQUE_FLAG AS "Unico",
 i.RDB$INDEX_TYPE AS "IndiceDescendente",i.RDB$INDEX_INACTIVE AS "IndiceInativo",
 i.RDB$DESCRIPTION AS "ComentarioIndice",CAST(rc.RDB$CONSTRAINT_TYPE AS VARCHAR(31)) AS "ConstraintTipo"
FROM RDB$INDICES i JOIN RDB$RELATIONS r ON r.RDB$RELATION_NAME=i.RDB$RELATION_NAME
LEFT JOIN RDB$INDEX_SEGMENTS s ON s.RDB$INDEX_NAME=i.RDB$INDEX_NAME
LEFT JOIN RDB$RELATION_CONSTRAINTS rc ON rc.RDB$INDEX_NAME=i.RDB$INDEX_NAME
WHERE (r.RDB$SYSTEM_FLAG=0 OR r.RDB$SYSTEM_FLAG IS NULL)
ORDER BY i.RDB$RELATION_NAME,i.RDB$INDEX_NAME,s.RDB$FIELD_POSITION
""",
 'fks': """
SELECT CAST(fk.RDB$RELATION_NAME AS VARCHAR(31)) AS "TabelaOrigem",
 CAST(fk.RDB$CONSTRAINT_NAME AS VARCHAR(31)) AS "ForeignKey",
 CAST(pk.RDB$RELATION_NAME AS VARCHAR(31)) AS "TabelaDestino",o.RDB$FIELD_POSITION+1 AS "PosicaoPar",
 CAST(o.RDB$FIELD_NAME AS VARCHAR(31)) AS "ColunaOrigem",CAST(d.RDB$FIELD_NAME AS VARCHAR(31)) AS "ColunaDestino",
 CAST(ref.RDB$UPDATE_RULE AS VARCHAR(31)) AS "OnUpdate",CAST(ref.RDB$DELETE_RULE AS VARCHAR(31)) AS "OnDelete"
FROM RDB$RELATION_CONSTRAINTS fk JOIN RDB$REF_CONSTRAINTS ref
 ON ref.RDB$CONSTRAINT_NAME=fk.RDB$CONSTRAINT_NAME
JOIN RDB$RELATION_CONSTRAINTS pk ON pk.RDB$CONSTRAINT_NAME=ref.RDB$CONST_NAME_UQ
JOIN RDB$INDEX_SEGMENTS o ON o.RDB$INDEX_NAME=fk.RDB$INDEX_NAME
JOIN RDB$INDEX_SEGMENTS d ON d.RDB$INDEX_NAME=pk.RDB$INDEX_NAME AND d.RDB$FIELD_POSITION=o.RDB$FIELD_POSITION
WHERE fk.RDB$CONSTRAINT_TYPE='FOREIGN KEY'
ORDER BY fk.RDB$RELATION_NAME,fk.RDB$CONSTRAINT_NAME,o.RDB$FIELD_POSITION
""",
 'rotinas': """
SELECT CAST(RDB$PROCEDURE_NAME AS VARCHAR(31)) AS "NomeObjeto",'PROCEDURE' AS "TipoObjeto",
 RDB$PROCEDURE_SOURCE AS "CodigoFonte",RDB$DESCRIPTION AS "ComentarioObjeto",
 CAST(NULL AS VARCHAR(31)) AS "TabelaVinculada"
FROM RDB$PROCEDURES WHERE RDB$SYSTEM_FLAG=0 OR RDB$SYSTEM_FLAG IS NULL
UNION ALL
SELECT CAST(RDB$TRIGGER_NAME AS VARCHAR(31)) AS "NomeObjeto",'TRIGGER' AS "TipoObjeto",
 RDB$TRIGGER_SOURCE AS "CodigoFonte",RDB$DESCRIPTION AS "ComentarioObjeto",
 CAST(RDB$RELATION_NAME AS VARCHAR(31)) AS "TabelaVinculada"
FROM RDB$TRIGGERS WHERE RDB$SYSTEM_FLAG=0 OR RDB$SYSTEM_FLAG IS NULL
"""
}


def fb_needs_legacy_sql(conn) -> bool:
    try:
        query(conn,"SELECT TRIM(' A ') AS RESULTADO FROM RDB$DATABASE")
        query(conn,"SELECT COALESCE(1,0) AS RESULTADO FROM RDB$DATABASE")
        return False
    except Exception:
        return True

# Filtros de schema são aplicados na origem, com literais escapados. Nunca se
# faz SELECT amplo para descartar resultados depois no cliente.
# None = esquema de usuário (mesma exclusão de sistema do legado);
# '*'  = todos os schemas acessíveis, inclusive schemas do sistema;
# nome = um único proprietário/schema, respeitando visibilidade da sessão.


def schema_literal(kind: str, value: str) -> str:
    if kind in ('mysql', 'mariadb'):
        return 'CONVERT(0x' + value.encode('utf-8').hex() + ' USING utf8mb4)'
    if kind == 'postgresql':
        # Evita diferenças de standard_conforming_strings e de backslash.
        return "convert_from(decode('" + value.encode('utf-8').hex() + "','hex'),'UTF8')"
    prefix = 'N' if kind == 'sqlserver' else ''
    return prefix + "'" + value.replace("'", "''") + "'"


_SCOPE_IDENTIFIERS = {
    'oracle': {
        'tabelas': 't.OWNER', 'views': 'v.OWNER', 'indices': 'i.TABLE_OWNER',
        'fks': 'fk.OWNER', 'rotinas': 's.OWNER',
    },
    'sqlserver': {
        'tabelas': 's.name', 'views': 's.name', 'indices': 's.name',
        'fks': 'so.name', 'rotinas': 's.name',
    },
    'postgresql': {
        'tabelas': 'n.nspname', 'views': 'n.nspname', 'indices': 'n.nspname',
        'fks': 'no.nspname', 'rotinas': 'n.nspname',
    },
    'mysql': {
        'tabelas': 't.TABLE_SCHEMA', 'views': 'v.TABLE_SCHEMA',
        'indices': 'x.TABLE_SCHEMA', 'fks': 'k.TABLE_SCHEMA',
        'rotinas': 'ROUTINE_SCHEMA',
    },
}
_SCOPE_IDENTIFIERS['mariadb'] = _SCOPE_IDENTIFIERS['mysql']


def scope_catalog_sql(p: Profile, kind: str, statement: str) -> str:
    scope = p.schema
    if not scope or kind == 'banco' or p.kind not in _SCOPE_IDENTIFIERS:
        return statement
    # Em Oracle, o filtro original exclui objetos mantidos pelo sistema.
    # Um schema selecionado explicitamente ou '*' pode incluí-los.
    if p.kind == 'oracle':
        import re
        statement = re.sub(
            r"\b(?:t|v|i|fk|s)\.(?:OWNER|TABLE_OWNER) NOT IN \(\s*'SYS'[^)]*\)",
            '1=1', statement, flags=re.IGNORECASE,
        )
    if p.kind in ('mysql','mariadb'):
        import re
        statement=re.sub(r"\b(?:t|v|x|k)\.TABLE_SCHEMA NOT IN \(\s*'mysql'[^)]*\)",
                         '1=1',statement,flags=re.IGNORECASE)
        statement=re.sub(r"\b(?:ROUTINE_SCHEMA|TRIGGER_SCHEMA) NOT IN \(\s*'mysql'[^)]*\)",
                         '1=1',statement,flags=re.IGNORECASE)
    if p.kind == 'postgresql':
        import re
        statement=re.sub(r"\b(?:n|no)\.nspname NOT IN \(\s*'pg_catalog'[^)]*\)",
                         '1=1',statement,flags=re.IGNORECASE)
        statement=re.sub(r"\b(?:n|no)\.nspname NOT LIKE 'pg_(?:toast|temp)[^']*'",
                         '1=1',statement,flags=re.IGNORECASE)
    if scope == '*':
        return statement
    column = _SCOPE_IDENTIFIERS[p.kind].get(kind)
    if column is None:
        return statement
    literal = schema_literal(p.kind, scope)
    # A única consulta UNION ALL por schema em cada catálogo é a de rotinas
    # PostgreSQL/MySQL; as duas partes devem ser filtradas na origem.
    parts = statement.split('\nUNION ALL\n')
    for i, part in enumerate(parts):
        order = part.upper().rfind('ORDER BY')
        option = part.upper().rfind('\nOPTION (') if p.kind == 'sqlserver' else -1
        boundaries = [offset for offset in (order, option) if offset >= 0]
        if boundaries:
            boundary = min(boundaries)
            sql, ending = part[:boundary], part[boundary:]
        else:
            sql, ending = part, ''
        selected_column = column
        if len(parts) > 1 and i == 1 and p.kind in ('mysql', 'mariadb'):
            selected_column = 'TRIGGER_SCHEMA'
        # Aplica após o WHERE externo: consultas de catálogo já o possuem.
        # Para UNION, filtra separadamente cada SELECT antes de concatenar.
        if 'WHERE' not in sql.upper():
            raise ValueError('Inventário sem WHERE para aplicar filtro seguro de schema.')
        parts[i] = sql.rstrip() + f' AND {selected_column} = {literal}\n' + ending
    return '\nUNION ALL\n'.join(parts)


def _mysql_create_sources(conn, profile: Profile, kind: str, rows: list[dict]) -> int:
    """Recupera o DDL completo quando a identidade tem acesso a SHOW CREATE."""
    columns = {
        'VIEW': ('create view',),
        'PROCEDURE': ('create procedure',),
        'FUNCTION': ('create function',),
        'TRIGGER': ('sql original statement', 'create trigger'),
    }
    views = kind == 'views'
    destination = 'DefinicaoView' if views else 'CodigoFonte'
    sources = {}
    for row in rows:
        object_type = 'VIEW' if views else row['TipoObjeto']
        name = row['Tabela'] if views else row['NomeObjeto']
        owner = row['Schema']
        key = (object_type, owner, name)
        if key not in sources:
            create_columns = columns[object_type]
            reference = table_ref(profile.kind, owner, name)
            try:
                definition = query(conn, f'SHOW CREATE {object_type} {reference}')
            except InventoryCancelled:
                raise
            except Exception:
                definition = []
            result = {column.casefold(): value for column, value in definition[0].items()} if definition else {}
            sources[key] = next((result[column] for column in create_columns if result.get(column)), None)
        if sources[key] is not None:
            row[destination] = sources[key]
    return sum(source is None for source in sources.values())


def fetch_catalog(conn, profile: Profile, kind: str) -> Dataset:
    if profile.kind == 'sqlite':
        from .sqlite_catalog import fetch_sqlite
        return fetch_sqlite(conn, profile, kind)
    legacy_fb = profile.kind == 'firebird25' and fb_needs_legacy_sql(conn)
    sql = (SQL_FB10 if legacy_fb else SQL[profile.kind]).get(kind)
    if sql is None:
        return Dataset(kind, warnings=[f'Categoria {kind} indisponível no driver {profile.kind}.'])
    # Firebird 1.0 frequentemente não possui coluna RDB$COLLATION_ID em RELATION_FIELDS.
    if profile.kind == 'firebird25' and kind == 'tabelas' and not legacy_fb:
        cols = _firebird_columns(conn, 'RDB$RELATION_FIELDS')
        if 'RDB$COLLATION_ID' not in cols:
            sql = sql.replace('COALESCE(rf.RDB$COLLATION_ID,f.RDB$COLLATION_ID,0)',
                              'COALESCE(f.RDB$COLLATION_ID,0)')
        cols_f = _firebird_columns(conn,'RDB$FIELDS')
        if 'RDB$FIELD_PRECISION' not in cols_f:
            sql = sql.replace('f.RDB$FIELD_PRECISION AS "Precisao"', 'CAST(NULL AS INTEGER) AS "Precisao"')
    if profile.kind == 'firebird25' and kind == 'indices' and not legacy_fb:
        if 'RDB$EXPRESSION_SOURCE' not in _firebird_columns(conn, 'RDB$INDICES'):
            sql = sql.replace('i.RDB$EXPRESSION_SOURCE AS "ExpressaoIndice"',
                              'CAST(NULL AS VARCHAR(1)) AS "ExpressaoIndice"')
    if profile.kind in ('mysql','mariadb') and kind == 'banco' and profile.schema and profile.schema != '*':
        sql=sql.replace('SCHEMA_NAME=DATABASE()',
                        'SCHEMA_NAME='+schema_literal(profile.kind, profile.schema))
    if profile.kind == 'oracle' and kind == 'tabelas':
        # COLLATION é coluna de ALL_TAB_COLS apenas desde Oracle 12.2;
        # probe de capacidade, não supor pela versão do driver.
        try:
            query(conn,'SELECT COLLATION FROM ALL_TAB_COLS WHERE 1=0')
        except Exception:
            pass
        else:
            sql=sql.replace('CAST(NULL AS VARCHAR2(100)) AS "CollationColuna"',
                            'c.COLLATION AS "CollationColuna"')
    if profile.kind == 'oracle' and kind == 'banco':
        # V$VERSION pode ser inacessível ao usuário comum; fallback sem views privilegiadas.
        try:
            return normalized_sql_rows(profile, kind, query(conn,sql))
        except Exception:
            sql = sql.replace('(SELECT BANNER FROM V$VERSION WHERE ROWNUM=1)', "'ORACLE (versao indisponivel)'")
    sql = scope_catalog_sql(profile, kind, sql)
    if profile.kind == 'firebird25' and kind == 'rotinas':
        # Servidores antigos não conciliam os BLOBs de procedures e triggers no UNION.
        procedures, triggers = sql.removesuffix('ORDER BY 2,1\n').split('\nUNION ALL\n')
        rows = query(conn, procedures + '\nORDER BY 1') + query(conn, triggers + '\nORDER BY 1')
    else:
        rows = query(conn, sql)
    if legacy_fb and kind == 'tabelas':
        for row in rows:
            nr=row.get('NullFlagRelacao')
            nd=row.get('NullFlagDominio')
            row['PermiteNulo'] = 0 if nr==1 or nd==1 or row.get('CampoPKRaw') is not None else 1
            row['ChavePrimaria'] = 1 if row.get('CampoPKRaw') is not None else 0
            row['ColunaComputada'] = 1 if row.get('ExpressaoComputada') is not None else 0
    if profile.kind == 'oracle' and kind == 'tabelas':
        try:
            defaults_sql=("SELECT OWNER AS \"Schema\",TABLE_NAME AS \"Tabela\", "
                "COLUMN_NAME AS \"Coluna\", DATA_DEFAULT AS \"DefaultOuExpressao\" "
                "FROM ALL_TAB_COLS WHERE 1=1")
            if profile.schema and profile.schema != '*':
                defaults_sql += ' AND OWNER = ' + schema_literal('oracle',profile.schema)
            elif not profile.schema:
                defaults_sql += " AND OWNER NOT IN ('SYS','SYSTEM','XDB','MDSYS','CTXSYS','ORDSYS','DBSNMP','OUTLN','WMSYS','SYSMAN')"
            defaults=query(conn,defaults_sql)
            by_key={(d.get('Schema'),d.get('Tabela'),d.get('Coluna')):d.get('DefaultOuExpressao') for d in defaults}
            for row in rows:
                literal=by_key.get((row.get('Schema'),row.get('Tabela'),row.get('Coluna')))
                if literal is not None:
                    if row.get('ColunaComputada'):
                        row['ExpressaoComputada']=to_text(literal)
                    else:
                        row['ValorPadrao']=to_text(literal)
        except Exception as exc:
            # Em algumas versões/drivers, LONG não pode ser lido nesta consulta.
            pass
    if profile.kind == 'sqlserver' and kind == 'rotinas' and profile.schema in (None, '*'):
        # Triggers DDL de banco não pertencem a sys.objects; fonte em sys.sql_modules.
        try:
            rows += query(conn, """SELECT CAST(NULL AS nvarchar(128)) AS [Schema],
                    t.name AS NomeObjeto,'DATABASE_DDL_TRIGGER' AS TipoObjeto,
                    'TR' AS TipoInterno,t.create_date AS DataCriacao,t.modify_date AS DataAlteracao,
                    m.definition AS CodigoFonte,CAST(NULL AS int) AS ExecuteAs,
                    m.uses_ansi_nulls AS UsesAnsiNulls,m.uses_quoted_identifier AS UsesQuotedIdentifier,
                    CAST(CASE WHEN m.definition IS NULL THEN 0 ELSE 1 END AS bit) AS CodigoDisponivel,
                    CAST(NULL AS nvarchar(max)) AS ComentarioObjeto,
                    CAST(NULL AS nvarchar(128)) AS TabelaVinculada
                FROM sys.triggers t LEFT JOIN sys.sql_modules m ON m.object_id=t.object_id
                WHERE t.parent_class=0 AND t.is_ms_shipped=0""")
        except Exception:
            pass
    if profile.kind == 'oracle' and kind == 'rotinas':
        groups: dict[tuple, dict] = {}
        for row in rows:
            key = (row['Schema'],row['NomeObjeto'],row['TipoObjeto'])
            g = groups.setdefault(key, {'Schema':row['Schema'],'NomeObjeto':row['NomeObjeto'],
                                         'TipoObjeto':row['TipoObjeto'],'CodigoFonte':''})
            g['CodigoFonte'] += to_text(row.get('TrechoFonte') or '')
        rows = list(groups.values())
    if profile.kind == 'firebird3' and kind == 'rotinas':
        # Functions PSQL do Firebird 3+ ficam em RDB$FUNCTIONS quando presentes.
        cols = _firebird_columns(conn, 'RDB$FUNCTIONS')
        if 'RDB$FUNCTION_SOURCE' in cols:
            rows += query(conn, "SELECT TRIM(RDB$FUNCTION_NAME) AS \"NomeObjeto\", "
                 "'FUNCTION' AS \"TipoObjeto\", RDB$FUNCTION_SOURCE AS \"CodigoFonte\", "
                 "RDB$DESCRIPTION AS \"ComentarioObjeto\" FROM RDB$FUNCTIONS WHERE COALESCE(RDB$SYSTEM_FLAG,0)=0 AND RDB$FUNCTION_SOURCE IS NOT NULL")
    if profile.kind == 'sqlserver':
        # Ordena depois da leitura para evitar grants de memória sobre comentários e fontes NVARCHAR(MAX).
        if kind in ('tabelas', 'views'):
            rows.sort(key=lambda row: (row['Schema'].casefold(), row['Tabela'].casefold(), row['OrdemColuna']))
        elif kind == 'fks':
            rows.sort(key=lambda row: (row['SchemaOrigem'].casefold(), row['TabelaOrigem'].casefold(),
                                       row['ForeignKey'].casefold(), row['PosicaoPar']))
        elif kind == 'rotinas':
            rows.sort(key=lambda row: (row['Schema'] is None, (row['Schema'] or '').casefold(),
                                       row['TipoInterno'], row['NomeObjeto'].casefold()))
    missing_create = 0
    if profile.kind in ('mysql','mariadb') and kind in ('views','rotinas'):
        missing_create = _mysql_create_sources(conn, profile, kind, rows)
    data = normalized_sql_rows(profile, kind, rows)
    if profile.kind == 'oracle' and kind == 'tabelas':
        data.warnings.append('Oracle 11g: valores DATA_DEFAULT/LONG dependem de permissões e do driver; NULL pode significar indisponibilidade. Confira ALL_TAB_COLS isoladamente.')
    if profile.kind in ('firebird25','firebird3') and kind == 'rotinas':
        data.warnings.append('UDFs externas legadas não têm código PSQL exportável; use inventário separado de UDFs se necessário.')
    if missing_create:
        data.warnings.append(f'SHOW CREATE indisponível para {missing_create} objeto(s). '
                             'A fonte do catálogo foi preservada quando disponível.')
    return data


# Colunas estáveis, inclusive quando o SGBD não armazena o conceito.
# A ausência é representada por None (NULL no CSV/JSON), nunca por uma hipótese.
OPTIONAL_METADATA_FIELDS = {
    'banco': ('ComentarioBanco','CharsetBanco','CollationBanco'),
    'tabelas': ('ComentarioSchema','ComentarioTabela','ComentarioColuna',
                'CharsetBanco','CollationBanco','CharsetTabela','CollationTabela',
                'CharsetColuna','CollationColuna'),
    'views': ('ComentarioSchema','ComentarioTabela','ComentarioColuna',
              'CharsetBanco','CollationBanco','CharsetTabela','CollationTabela',
              'CharsetColuna','CollationColuna'),
    'indices': ('ComentarioIndice',),
    'fks': ('ComentarioForeignKey',),
    'rotinas': ('ComentarioObjeto',),
}


def normalize_optional_metadata(data: Dataset) -> Dataset:
    """Expõe os mesmos aliases nas linhas, sem fabricar metadados inexistentes."""
    names=OPTIONAL_METADATA_FIELDS.get(data.kind, ())
    for name in names:
        if name not in data.columns:
            data.columns.append(name)
    for row in data.rows:
        for name in names:
            row.setdefault(name, None)
            # Firebird guarda descrições em BLOB TEXT. Preserve conteúdo integral.
            if name.startswith('Comentario') and row.get(name) is not None:
                row[name]=to_text(row[name])
    return data
