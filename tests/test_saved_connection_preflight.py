import unittest

from homologacao_local.protocolos_laboratorio import denied, native_sqlserver_on_ssh, ssh_endpoint
from dbre.catalogs import SQL, scope_catalog_sql
from dbre.model import Profile


class SavedConnectionPreflightTests(unittest.TestCase):
    def test_refuses_excluded_identity_even_if_database_host_is_an_alias(self):
        self.assertTrue(denied(dict(kind='postgresql', host='localhost', database='protected_lab', user='fixture_user')))
        self.assertTrue(denied(dict(kind='mysql', host='127.0.0.1',
                                    ssh_hops=[dict(host='192.0.2.254')])))
        self.assertTrue(denied(dict(kind='mysql', host='127.0.0.1',
                                    proxy=dict(kind='http', host='192.0.2.254'))))

    def test_rejects_a_different_saved_ssh_identity_or_untrusted_host_key(self):
        hop = dict(host='jump.test', port=22, user='Bob', auth='password', allow_unknown_host_key=False)
        row = dict(ssh_hops=[hop], proxy={'kind': 'none'})
        self.assertEqual(ssh_endpoint([row], [hop]), hop)
        self.assertIsNone(ssh_endpoint([row], [dict(hop, user='bob')]))
        self.assertIsNone(ssh_endpoint([row], [dict(hop, allow_unknown_host_key=True)]))
        self.assertIsNone(ssh_endpoint([dict(row, proxy={'kind': 'http'})], [hop]))

    def test_forwarded_or_unverified_listener_does_not_authorize_sqlserver(self):
        listener = {'porta': 1433, 'bind': '0.0.0.0', 'servico_sql_nativo': True}
        evidence = {'sistema_salto': 'Windows', 'listeners': [listener], 'portproxy': []}
        self.assertTrue(native_sqlserver_on_ssh(evidence))
        self.assertFalse(native_sqlserver_on_ssh(dict(evidence, portproxy=[{'porta': 1433}])))
        self.assertFalse(native_sqlserver_on_ssh(dict(evidence, listeners=[dict(listener, bind='::')])))
        self.assertFalse(native_sqlserver_on_ssh(dict(evidence, listeners=[dict(listener, servico_sql_nativo=False)])))

    def test_sqlserver_catalog_scope_is_applied_before_query_options(self):
        profile = Profile(kind='sqlserver', schema="QA'2026")
        for kind, owner in (('tabelas', 's.name'), ('views', 's.name'),
                            ('fks', 'so.name'), ('rotinas', 's.name')):
            statement = scope_catalog_sql(profile, kind, SQL['sqlserver'][kind])
            predicate = f"AND {owner} = N'QA''2026'"
            self.assertIn(predicate, statement)
            self.assertLess(statement.index(predicate), statement.index("OPTION ("))
