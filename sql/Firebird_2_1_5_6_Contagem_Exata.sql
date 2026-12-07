-- Execute diretamente como UMA instrução no driver Python/DBeaver.
-- NÃO acrescente SET TERM: isso é específico do ISQL.
-- Leitura completa das tabelas: evite produção em horário de pico.
-- Retorna: Schema, Tabela, TotalRegistros, Erro.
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
          AND COALESCE(r.RDB$RELATION_TYPE,0) IN (0,4,5)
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
