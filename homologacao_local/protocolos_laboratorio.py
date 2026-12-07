"""Contratos de diagnóstico usados somente com dados sintéticos de laboratório."""
from dataclasses import dataclass, field
import re
import secrets

from dbre.connectors import MissingDriver, table_ref
from dbre.errors import diagnostic_code
from dbre.model import Profile
from dbre.saved_connections import identity
from .apoio import check

LABS = (
    ('oracle', '127.0.0.1', 1521, 'LAB_PDB'),
    ('oracle', '127.0.0.1', 1521, 'LAB_PDB_LEGACY'),
    ('mysql', '127.0.0.1', 3306, 'sample_db'),
)
TABLES = ('PARENT', 'CHILD', 'PRIVATE')


def denied(row):
    """Exemplo sintético de exclusão por rota ou identidade, inclusive com alias."""
    records = (row, *(row.get('ssh_hops') or ()), row.get('proxy') or {})
    return (any('192.0.2.254' in str(record.get('host') or '') for record in records)
            or (row.get('kind') == 'postgresql' and str(row.get('database') or '').casefold() == 'protected_lab'
                and str(row.get('user') or '').casefold() == 'fixture_user'))


def route_summary(row):
    return {
        'proxy_ativo': (row.get('proxy') or {}).get('kind', 'none') != 'none',
        'chaves_ssh_estritas': not any(hop.get('allow_unknown_host_key') for hop in row.get('ssh_hops') or ()),
    }


def ssh_endpoint(rows, saved_ssh):
    """Vincula o salto a uma identidade igual nos perfis de destino permitidos."""
    routes = []
    for row in rows:
        hops = row.get('ssh_hops') or []
        summary = route_summary(row)
        if len(hops) != 1 or summary['proxy_ativo'] or not summary['chaves_ssh_estritas']:
            return None
        routes.append(identity('ssh', hops[0]))
    if not routes or len(set(routes)) != 1:
        return None
    candidates = [row for row in saved_ssh if identity('ssh', row) == routes[0]
                  and not row.get('allow_unknown_host_key') and not denied(row)]
    return candidates[0] if len(candidates) == 1 else None


def native_sqlserver_on_ssh(evidence):
    """Exige serviço MSSQL nativo no bind IPv4 efetivo e ausência de portproxy concorrente."""
    listeners = [row for row in evidence.get('listeners', ())
                 if row['porta'] == 1433 and row['bind'] in {'127.0.0.1', '0.0.0.0'}]
    return (evidence.get('sistema_salto') == 'Windows' and len(listeners) == 1
            and listeners[0].get('servico_sql_nativo') is True
            and not any(row['porta'] == 1433 for row in evidence.get('portproxy', ())))


ORACLE_ERRORS = {
    'ORA-01017': 'AUTENTICACAO', 'ORA-01031': 'PERMISSAO_CATALOGO', 'ORA-00942': 'PERMISSAO_OU_OBJETO',
    'ORA-01045': 'PERMISSAO_SESSAO', 'ORA-28000': 'AUTENTICACAO', 'ORA-28001': 'AUTENTICACAO',
    'ORA-12505': 'SERVICO_AUSENTE', 'ORA-12514': 'SERVICO_AUSENTE', 'ORA-12528': 'SERVICO_INDISPONIVEL',
    'ORA-12541': 'TCP', 'ORA-12170': 'TIMEOUT', 'ORA-12650': 'PROTOCOLO', 'ORA-12569': 'PROTOCOLO',
    'ORA-12537': 'TRANSPORTE_INTERROMPIDO', 'ORA-12547': 'TRANSPORTE_INTERROMPIDO',
    'DPI-1047': 'DRIVER', 'DPI-1072': 'DRIVER',
}


MYSQL_ERRORS = {
    1044: 'PERMISSAO_BANCO', 1045: 'AUTENTICACAO', 1049: 'BANCO_AUSENTE', 1129: 'ACESSO_SERVIDOR',
    1130: 'ACESSO_SERVIDOR', 1142: 'PERMISSAO_CATALOGO', 1143: 'PERMISSAO_CATALOGO',
    1251: 'PROTOCOLO', 2003: 'TCP', 2006: 'TRANSPORTE_INTERROMPIDO', 2012: 'PROTOCOLO',
    2013: 'TRANSPORTE_INTERROMPIDO', 2026: 'TLS', 2059: 'PROTOCOLO',
}


def error_record(exc, phase, handshake=None):
    code = diagnostic_code(exc)
    if not code:
        # O texto do driver serve apenas para extrair um código padronizado.
        match = re.search(r'\b(?:ORA-\d{5}|DPY-\d{4}|DPI-\d{4})\b', str(exc))
        if match:
            code = match[0]
    args = exc.args
    if 'pymysql' in type(exc).__module__ and args and isinstance(args[0], int):
        code = args[0]
    category = ORACLE_ERRORS.get(code) or MYSQL_ERRORS.get(code)
    if handshake == 'REDIRECT':
        category, code = 'PROTOCOLO', 'REDIRECIONAMENTO_ORACLE_FORA_DO_TUNEL'
    elif handshake == 'INVALIDO':
        category, code = 'PROTOCOLO', 'RESPOSTA_INICIAL_TNS_INVALIDA'
    elif isinstance(exc, MissingDriver):
        category = 'DRIVER'
    elif type(exc).__name__ == 'ChannelException':
        channel_code = getattr(exc, 'code', None)
        category = 'ENCAMINHAMENTO_NEGADO' if channel_code == 1 else 'TCP'
        code = f'SSH-CHANNEL-{channel_code}' if isinstance(channel_code, int) else None
    elif isinstance(exc, TimeoutError):
        category = 'TIMEOUT'
    return {'fase': phase, 'categoria': category or phase, 'codigo': code or None,
            'tipo_erro': type(exc).__name__}


class OracleListenerChannel:
    """Retém a resposta inicial para impedir que o cliente OCI siga um redirect."""

    def __init__(self, channel, result):
        self.channel = channel
        self.result = result
        self.negotiated = False

    def __getattr__(self, attr):
        return getattr(self.channel, attr)

    def recv(self, size):
        if self.negotiated:
            return self.channel.recv(size)
        # A negociação inicial usa o cabeçalho TNS de 8 bytes. RESEND
        # pode preceder ACCEPT/REFUSE e requer uma nova leitura de cabeçalho.
        header = bytearray()
        while len(header) < 8:
            block = self.channel.recv(8 - len(header))
            if not block:
                if header:
                    self.result['resposta_tns'] = 'INVALIDO'
                return b''
            header.extend(block)
        kind = header[4]
        if kind == 5:
            self.result['resposta_tns'] = 'REDIRECT'
            self.channel.close()
            return b''
        if kind not in (2, 4, 11):
            self.result['resposta_tns'] = 'INVALIDO'
            self.channel.close()
            return b''
        if kind in (2, 4):
            self.result['resposta_tns'] = 'ACCEPT' if kind == 2 else 'REFUSE'
            self.negotiated = True
            return bytes(header)
        length = int.from_bytes(header[:2], 'big')
        if length != 8:
            self.result['resposta_tns'] = 'INVALIDO'
            self.channel.close()
            return b''
        return bytes(header)


@dataclass
class Fixture:
    profile: Profile
    prefix: str
    schema: str
    reader: str
    reader_password: str = field(repr=False)
    owner_password: str = field(repr=False)
    mysql_origin: str = ''

    @property
    def oracle(self):
        return self.profile.kind == 'oracle'

    def name(self, name):
        return name + '_QA' if self.oracle else f'{self.prefix}_{name}'.lower()

    def ref(self, name):
        return table_ref(self.profile.kind, self.schema, self.name(name))

    @property
    def reader_account(self):
        check(re.fullmatch(r'[a-zA-Z0-9_.:-]{1,253}', self.mysql_origin or ''),
              'A origem MySQL não admite uma concessão de host exata.')
        return f"'{self.reader}'@'{self.mysql_origin}'"


def make_fixture(profile):
    prefix = 'ER_QA_' + secrets.token_hex(6).upper()
    schema = prefix + '_O' if profile.kind == 'oracle' else profile.database
    return Fixture(profile, prefix, schema, prefix + '_R', 'Qa9_A' + secrets.token_hex(16),
                   'Qa9_B' + secrets.token_hex(16))


def fixture_list(fixture, original_list):
    allowed = {(fixture.schema, fixture.name(name)) for name in TABLES}

    def list_tables(conn, profile):
        return [pair for pair in original_list(conn, profile) if pair in allowed]

    return list_tables
