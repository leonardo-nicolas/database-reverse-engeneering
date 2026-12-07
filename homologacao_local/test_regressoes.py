"""Contratos defensivos opt-in, fora de tests/ e sem credenciais nativas."""
import unittest

from .apoio import Report, make_root
from .validar_cofre_nativo import MemoryCredential, Suite
from .validar_localdb_odbc import simulated_odbc_arch, simulated_tds
from .validar_offline import Offline
from .validar_transporte import http_loopback


class CofreRegression(unittest.TestCase):
    def setUp(self):
        self.suite = Suite(Report('regressoes-cofre', make_root()), 'memory')
        self.suite.store = MemoryCredential()

    def preserve(self, fault):
        self.suite.case_with_modern(fault, lambda *args: self.suite.preserve(*args, fault))

    def test_indisponibilidade_preserva_arquivo_e_identidade(self):
        self.preserve('unavailable')

    def test_chave_ausente_preserva_arquivo_e_identidade(self):
        self.preserve('missing')

    def test_chave_incorreta_preserva_arquivo_e_identidade(self):
        self.preserve('wrong')

    def test_campos_livres_nao_preservam_segredo_em_texto_interno(self):
        self.suite.case_with_modern('opaque-fields', self.suite.opaque_fields)

    def test_token_adulterado_e_rejeitado_sem_mudar_arquivo(self):
        self.suite.case_with_modern('invalid-token', self.suite.token)

    def test_rekey_real_restauravel_apos_excecao(self):
        self.suite.migrate('restore-hkdf', 'exception-after')

    def test_corrupcao_fisica_preservada_ate_recuperacao_explicita(self):
        self.suite.case_with_modern('physical-corruption', self.suite.corruption)

    def test_json_invalido_preservado_ate_recuperacao_explicita(self):
        self.suite.case_with_modern('invalid-json',
                                    lambda *args: self.suite.corruption(*args, invalid_json=True))


class DriverRegression(unittest.TestCase):
    def test_tls_nao_invoca_fallback_tds(self):
        simulated_tds()

    def test_arquitetura_odbc_incompativel_chega_ao_diagnostico(self):
        simulated_odbc_arch()

    def test_http_connect_loopback_preserva_resposta_e_fin(self):
        http_loopback()


class FletRegression(unittest.TestCase):
    def setUp(self):
        self.qa = Offline(Report('regressoes-flet', make_root()))
        self.qa.prepare_ui()

    def test_troca_de_host_retira_senha_do_banco(self):
        self.qa.database_autocomplete()

    def test_autenticacao_integrada_nao_recebe_senha_sql(self):
        self.qa.integrated_auth_autocomplete()

    def test_troca_de_identidade_ssh_retira_senha_e_passphrase(self):
        self.qa.route_autocomplete('ssh')

    def test_troca_de_identidade_proxy_retira_senha(self):
        self.qa.route_autocomplete('proxy')

    def test_diagnostico_do_driver_redige_marcador(self):
        self.qa.error_redaction()

    def test_escape_formula_xlsx_preserva_valor_ou_rejeita(self):
        self.qa.formula_boundary('xlsx')

    def test_escape_formula_ods_preserva_valor_ou_rejeita(self):
        self.qa.formula_boundary('ods')


if __name__ == '__main__':
    unittest.main()
