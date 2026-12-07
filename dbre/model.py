from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

KINDS = {
    'banco': 'Banco / configuração',
    'tabelas': 'Tabelas e colunas',
    'views': 'Views e definição SQL',
    'indices': 'Índices / PK / UNIQUE',
    'fks': 'Foreign keys',
    'contagens': 'Contagem exata por tabela',
    'rotinas': 'Procedures / functions / triggers',
}

@dataclass
class Profile:
    kind: str = 'sqlite'
    host: str = 'localhost'
    port: int | None = None
    database: str = ''
    database_charset: str = ''
    database_collation: str = ''
    schema: str | None = None  # None: schemas de usuário; '*': inclui sistema; nome: somente schema
    user: str = ''
    password: str = field(default='', repr=False)
    charset: str = ''
    odbc_driver: str = 'ODBC Driver 17 for SQL Server'  # usado SOMENTE no fallback legado
    allow_legacy_fallback: bool = False
    windows_auth: bool = False
    encryption: str = 'yes'
    trust_server_certificate: bool = False
    embedded: bool = False
    sql_dialect: int = 3
    client_library: str = ''
    oracle_thick: bool = False
    oracle_identifier: str = 'service'
    sqlite_encrypted: bool = False
    sqlite_key: str = field(default='', repr=False)
    ssh_hops: list[dict[str, Any]] = field(default_factory=list, repr=False)
    proxy: dict[str, Any] = field(default_factory=dict, repr=False)

@dataclass
class Dataset:
    kind: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def append(self, row: dict[str, Any]) -> None:
        if not self.columns:
            self.columns = list(row)
        for name in row:
            if name not in self.columns:
                self.columns.append(name)
        self.rows.append(row)

    def extend(self, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            self.append(row)

    @property
    def count(self) -> int:
        return len(self.rows)

    def copy(self) -> 'Dataset':
        return Dataset(self.kind, [r.copy() for r in self.rows], self.columns.copy(), self.warnings.copy(), self.metadata.copy())

CODE_KEYS = ('CodigoFonte', 'DefinicaoView', 'ExpressaoComputada', 'DefinicaoSQL')

BASE_COLS = [
    'Banco', 'ComentarioBanco', 'CharsetBanco', 'CollationBanco', 'Schema',
    'ComentarioSchema', 'Tabela', 'ComentarioTabela', 'CharsetTabela',
    'CollationTabela', 'TipoObjeto', 'OrdemColuna', 'Coluna', 'ComentarioColuna',
    'TipoColuna', 'TipoInterno', 'TamanhoMaximo', 'TamanhoBytes', 'Precisao',
    'EscalaDecimal', 'PermiteNulo', 'ChavePrimaria', 'PosicaoPK', 'ValorPadrao',
    'ColunaComputada', 'ExpressaoComputada', 'ComputadaPersistida', 'Identity',
    'AutoIncremento', 'CharsetColuna', 'CollationColuna', 'Dominio', 'Observacao',
]

BOOL_KEYS = {
    'PermiteNulo', 'ChavePrimaria', 'ColunaComputada', 'ComputadaPersistida',
    'Identity', 'AutoIncremento', 'Unico', 'ChaveEstrangeira', 'Deferrable',
    'InitiallyDeferred', 'Habilitada', 'Validada', 'IndiceAtivo', 'IndiceParcial',
    'IndiceClusterizado', 'NaoConfiavel', 'IsEncrypted', 'IsSystemObject',
    'Autorreferenciada', 'CodigoDisponivel',
}
