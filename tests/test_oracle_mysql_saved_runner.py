import io
import unittest
from unittest.mock import patch

from paramiko.ssh_exception import ChannelException
from pymysql.err import OperationalError

from homologacao_local.protocolos_laboratorio import LABS, OracleListenerChannel, error_record
from homologacao_local.protocolos_laboratorio import fixture_list, make_fixture
from dbre.cancellation import InventoryCancelled
from dbre.catalogs import _mysql_create_sources
from dbre.model import Profile


class SampleChannel:
    def __init__(self, stream):
        self.stream = io.BytesIO(stream)
        self.closed = False

    def recv(self, size):
        return self.stream.read(min(size, 3))

    def close(self):
        self.closed = True


def header(kind):
    return bytes((0, 8, 0, 0, kind, 0, 0, 0))


class SavedOracleMySQLTests(unittest.TestCase):
    def test_targets_are_only_the_three_literal_profiles(self):
        self.assertEqual({(p[0], p[1], p[2], p[3]) for p in LABS}, {
            ('oracle', '127.0.0.1', 1521, 'LAB_PDB'),
            ('oracle', '127.0.0.1', 1521, 'LAB_PDB_LEGACY'),
            ('mysql', '127.0.0.1', 3306, 'sample_db'),
        })

    def test_listener_forwards_accept_and_refuse_without_changing_bytes(self):
        for kind, name in ((2, 'ACCEPT'), (4, 'REFUSE')):
            result = {}
            channel = OracleListenerChannel(SampleChannel(header(kind) + b'abc'), result)
            self.assertEqual(channel.recv(8192), header(kind))
            self.assertEqual(channel.recv(8192), b'abc')
            self.assertEqual(result['resposta_tns'], name)

    def test_listener_blocks_redirect_even_after_resend_and_split_header(self):
        result = {}
        raw = SampleChannel(header(11) + header(5))
        channel = OracleListenerChannel(raw, result)
        self.assertEqual(channel.recv(8192), header(11))
        self.assertEqual(channel.recv(8192), b'')
        self.assertTrue(raw.closed)
        self.assertEqual(result['resposta_tns'], 'REDIRECT')

    def test_protocol_and_service_diagnostics_are_distinct(self):
        refused = error_record(RuntimeError('ORA-12514: mensagem interna'), 'AUTENTICACAO')
        self.assertEqual(refused['categoria'], 'SERVICO_AUSENTE')
        redirect = error_record(RuntimeError('ORA-12537'), 'AUTENTICACAO', 'REDIRECT')
        self.assertEqual(redirect['categoria'], 'PROTOCOLO')
        self.assertEqual(redirect['codigo'], 'REDIRECIONAMENTO_ORACLE_FORA_DO_TUNEL')
        self.assertNotIn('mensagem interna', str(refused))

    def test_auth_permissions_and_tcp_diagnostics_are_distinct(self):
        self.assertEqual(error_record(OperationalError(1045, 'sintético'), 'AUTENTICACAO')['categoria'],
                         'AUTENTICACAO')
        deny = error_record(OperationalError(1142, 'sintético'), 'tabelas')
        self.assertEqual(deny['categoria'], 'PERMISSAO_CATALOGO')
        self.assertEqual(error_record(ChannelException(2, 'sintético'), 'TCP')['categoria'], 'TCP')
        self.assertEqual(error_record(ChannelException(1, 'sintético'), 'TCP')['categoria'],
                         'ENCAMINHAMENTO_NEGADO')

    def test_mysql_count_uses_exact_fixture_table_names_only(self):
        profile = Profile('mysql', database='sample_db')
        fixture = make_fixture(profile)
        expected = ('sample_db', fixture.name('PARENT'))

        def listed(conn, _):
            return [expected, ('outra_base', expected[1]),
                    ('sample_db', expected[1] + '_ANTERIOR'), ('sample_db', 'comercial')]

        self.assertEqual(fixture_list(fixture, listed)(None, profile), [expected])

    def test_mysql_full_view_source_is_qualified_and_reused_for_its_columns(self):
        rows = [
            {'Schema': 'banco', 'Tabela': 'vis`ao', 'Coluna': 'x', 'DefinicaoView': 'select 1'},
            {'Schema': 'banco', 'Tabela': 'vis`ao', 'Coluna': 'y', 'DefinicaoView': 'select 1'},
        ]
        full = 'CREATE VIEW `vis``ao` AS SELECT 1'
        conn = object()
        with patch('dbre.catalogs.query', return_value=[{'Create View': full}]) as read:
            self.assertEqual(_mysql_create_sources(conn, Profile('mysql'), 'views', rows), 0)
        read.assert_called_once_with(conn, 'SHOW CREATE VIEW `banco`.`vis``ao`')
        self.assertEqual([row['DefinicaoView'] for row in rows], [full, full])

    def test_show_create_null_or_denied_uses_catalog_body(self):
        rows = [
            {'Schema': 'banco', 'NomeObjeto': 'f', 'TipoObjeto': 'FUNCTION', 'CodigoFonte': 'RETURN 1'},
            {'Schema': 'banco', 'NomeObjeto': 'p', 'TipoObjeto': 'PROCEDURE', 'CodigoFonte': None},
        ]
        with patch('dbre.catalogs.query', side_effect=[OperationalError(1142, 'simulado'),
                                                      [{'Create Procedure': None}]]):
            self.assertEqual(_mysql_create_sources(object(), Profile('mysql'), 'rotinas', rows), 2)
        self.assertEqual([row['CodigoFonte'] for row in rows], ['RETURN 1', None])

    def test_mariadb_trigger_source_and_cancellation(self):
        rows = [{'Schema': 'banco', 'NomeObjeto': 'trg', 'TipoObjeto': 'TRIGGER', 'CodigoFonte': 'BEGIN END'}]
        with patch('dbre.catalogs.query', return_value=[{'SQL Original Statement': 'CREATE TRIGGER trg ...'}]):
            self.assertEqual(_mysql_create_sources(object(), Profile('mariadb'), 'rotinas', rows), 0)
        self.assertEqual(rows[0]['CodigoFonte'], 'CREATE TRIGGER trg ...')
        with patch('dbre.catalogs.query', side_effect=InventoryCancelled):
            with self.assertRaises(InventoryCancelled):
                _mysql_create_sources(object(), Profile('mysql'), 'rotinas', rows)
