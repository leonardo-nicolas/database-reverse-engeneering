"""Testes de roteamento simulados; NENHUMA conexão real ao SQL Server."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dbre.connectors import connect, MissingDriver, sqlserver_driver_name
from dbre.discovery import bootstrap_profile
from dbre.model import Profile


class StubCursor:
    def __init__(self, version):
        self.version = version
        self.closed = False
    def execute(self, query):
        assert "ProductVersion" in query
    def fetchone(self):
        return (self.version,)
    def close(self):
        self.closed = True


class StubConn:
    def __init__(self, version='10.50.6000.34'):
        self.version = version
        self.closed = False
    def cursor(self):
        return StubCursor(self.version)
    def close(self):
        self.closed = True


class TestDriverRouting(unittest.TestCase):
    def make_profile(self, **kwargs):
        p = Profile(kind='sqlserver', host='db.example', database='vendas', user='sa',
                    password='s;enha{com}caracteres', encryption='yes')
        for name, value in kwargs.items():
            setattr(p, name, value)
        return p

    def test_standard_only_imports_mssql_python(self):
        backend = Mock(return_value=StubConn())
        with patch('dbre.connectors.require', return_value=SimpleNamespace(connect=backend)) as require:
            conn = connect(self.make_profile())
        require.assert_called_once_with('mssql_python', 'mssql-python')
        self.assertFalse(conn.closed)
        kwargs = backend.call_args.kwargs
        self.assertEqual(kwargs['pwd'], 's;enha{com}caracteres')
        self.assertEqual(kwargs['database'], 'vendas')
        self.assertTrue(kwargs['autocommit'])
        self.assertEqual(kwargs['trust_server_certificate'], 'no')

    def test_master_discovery_uses_primary_driver(self):
        p = bootstrap_profile(self.make_profile())
        self.assertEqual(p.database, 'master')
        with patch('dbre.connectors.require', return_value=SimpleNamespace(connect=Mock(return_value=StubConn()))) as require:
            connect(p)
        require.assert_called_once_with('mssql_python', 'mssql-python')

    def test_no_fallback_without_optin(self):
        api = SimpleNamespace(connect=Mock(side_effect=RuntimeError('unsupported TDS protocol version')))
        with patch('dbre.connectors.require', return_value=api) as require:
            with self.assertRaisesRegex(RuntimeError, 'unsupported TDS'):
                connect(self.make_profile())
        require.assert_called_once_with('mssql_python', 'mssql-python')

    def test_do_not_retry_auth_certificate_or_network(self):
        for message in ('Login failed for user', 'certificate chain was issued by an authority',
                        'connection timeout expired'):
            with self.subTest(message=message):
                with patch('dbre.connectors.require', return_value=SimpleNamespace(connect=Mock(side_effect=RuntimeError(message)))) as require:
                    with self.assertRaisesRegex(RuntimeError, message):
                        connect(self.make_profile(allow_legacy_fallback=True))
                require.assert_called_once()

    def test_legacy_protocol_exception_fallback_2008r2(self):
        primary = Mock(side_effect=RuntimeError('unsupported TDS protocol version'))
        legacy_conn = StubConn('10.50.6000.34')
        legacy = Mock(return_value=legacy_conn)
        def require(name, label):
            return SimpleNamespace(connect=primary if name=='mssql_python' else legacy)
        with patch('dbre.connectors.require', side_effect=require) as required:
            result = connect(self.make_profile(allow_legacy_fallback=True))
        self.assertIs(result, legacy_conn)
        self.assertEqual(required.call_count, 2)
        self.assertEqual(legacy.call_count, 1)

    def test_fallback_rejects_sql_2012_plus(self):
        primary = Mock(side_effect=RuntimeError('unsupported TDS protocol version'))
        newer = StubConn('15.0.4312.2')
        def require(name, label):
            return SimpleNamespace(connect=primary if name=='mssql_python' else Mock(return_value=newer))
        with patch('dbre.connectors.require', side_effect=require):
            with self.assertRaisesRegex(RuntimeError, 'fallback legado falhou ou foi bloqueado'):
                connect(self.make_profile(allow_legacy_fallback=True))
        self.assertTrue(newer.closed)

    def test_no_fallback_if_missing_primary_package(self):
        with patch('dbre.connectors.require', side_effect=MissingDriver('Instale mssql-python')) as require:
            with self.assertRaises(MissingDriver):
                connect(self.make_profile(allow_legacy_fallback=True))
        require.assert_called_once()

    def test_windows_auth_without_uid_password(self):
        # Plataforma simulada só para testar os argumentos, sem driver real.
        with patch('dbre.connectors.os.name', 'nt'), patch('dbre.connectors.require', return_value=SimpleNamespace(connect=Mock(return_value=StubConn()))) as require:
            connect(self.make_profile(windows_auth=True))
        kwargs = require.return_value.connect.call_args.kwargs
        self.assertEqual(kwargs['trusted_connection'], 'yes')
        self.assertNotIn('uid', kwargs)
        self.assertNotIn('pwd', kwargs)


if __name__=='__main__':
    unittest.main()
