-- APENAS LEITURA. Rode na MESMA conexao (PDB/servico e usuario) do assistente.
-- Nao exige DBA_*, ALTER SESSION, grants, DBMS_METADATA ou escrita.
-- 1. Confirma qual PDB e usuario estao realmente ativos.
SELECT SYS_CONTEXT('USERENV','DB_NAME') AS "Banco",
       SYS_CONTEXT('USERENV','SESSION_USER') AS "Usuario",
       SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS "SchemaAtual"
FROM DUAL;

-- 2. Proprietarios de objetos visiveis ao usuario da sessao.
SELECT DISTINCT OWNER AS "Schema"
FROM ALL_OBJECTS
WHERE OBJECT_TYPE IN ('TABLE','VIEW','MATERIALIZED VIEW','PROCEDURE',
                      'FUNCTION','PACKAGE','PACKAGE BODY','TRIGGER','TYPE','TYPE BODY')
ORDER BY OWNER;

-- 3. Verifica as colunas reais do dicionario Oracle.
-- DATA_DEFAULT_LENGTH nao existe; a coluna valida chama-se DEFAULT_LENGTH.
SELECT COLUMN_NAME, DATA_TYPE
FROM ALL_TAB_COLUMNS
WHERE OWNER = 'SYS' AND TABLE_NAME = 'ALL_TAB_COLS'
  AND COLUMN_NAME IN ('DEFAULT_LENGTH','DATA_DEFAULT_LENGTH','COLLATION','VIRTUAL_COLUMN')
ORDER BY COLUMN_NAME;

-- 4. Confirma que o catalogo de tabelas pode ser lido sem usar DBA_*.
-- Altere o OWNER apenas para um schema listado no item 2.
SELECT t.OWNER AS "Schema", t.TABLE_NAME AS "Tabela",
       c.COLUMN_NAME AS "Coluna", c.DATA_TYPE AS "TipoColuna",
       c.DEFAULT_LENGTH AS "ComprimentoDefault",
       c.VIRTUAL_COLUMN AS "ColunaVirtual"
FROM ALL_TABLES t JOIN ALL_TAB_COLS c
  ON c.OWNER=t.OWNER AND c.TABLE_NAME=t.TABLE_NAME
WHERE t.OWNER = 'SYSTEM' AND ROWNUM <= 20;

-- 5. Oracle 12.2+: este teste SOMENTE nesse caso, para a collation.
-- SELECT COLLATION FROM ALL_TAB_COLS WHERE ROWNUM <= 5;
