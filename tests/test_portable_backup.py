import errno
import hashlib
import json
import os
import secrets
import shutil
import threading
from types import SimpleNamespace
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import flet as ft

from homologacao_local.apoio import case_dir, make_root, verify_root
from homologacao_local.validar_cofre_nativo import LabCredential, MemoryCredential
from homologacao_local.validar_offline import RecordingPage, find, walk
from dbre import backup_format as fmt
from dbre import portable_backup as backup
from dbre.credential_binding import SecretBinding, database_identity, route_identity
from dbre.model import Profile
from dbre.saved_connections import HISTORIES
from dbre.settings import SERVICE, Vault, _native_backend

PUBLIC = fmt.PublicPrompt('Análise pública ☕', '# Síntese em português 👩‍💻\r\n\r\n'
                          '\x60\x60\x60sql\r\n    SELECT 1;  \r\n\x60\x60\x60\r\n')
FIXTURE = fmt.BackupData((('engine', 'oracle'), ('grid_page_size', 100), ('theme', 'light')),
                         fmt.ODBC_DRIVERS, (PUBLIC,))


def document(payload=None, *, version=fmt.VERSION, **extra):
    """Recalcula o checksum para provar que um arquivo de terceiro não ganha confiança."""
    value = {'format': fmt.PRODUCT, 'version': version, 'data': FIXTURE.payload() if payload is None else payload}
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return json.dumps({**value, 'sha256': hashlib.sha256(canonical).hexdigest(), **extra},
                      ensure_ascii=False).encode()


def selection(plan):
    return {i for i, item in enumerate(plan.items) if item.status == 'new'}


class FormatTests(unittest.TestCase):
    def test_roundtrip_literal_and_conservative_deduplication(self):
        raw, clean = fmt.encode_backup(FIXTURE)
        self.assertEqual(clean, FIXTURE)
        self.assertEqual(fmt.decode_backup(raw), FIXTURE)
        self.assertIn('👩‍💻'.encode(), raw)
        unicode_alias = fmt.PublicPrompt('  ANA\u0301LISE PÚBLICA ☕  ', PUBLIC.body.replace('\r\n', '\n'))
        canonical = fmt.encode_backup(fmt.BackupData(prompts=(PUBLIC, unicode_alias)))[1]
        self.assertEqual(canonical.prompts, (PUBLIC,))
        with self.assertRaisesRegex(fmt.BackupError, 'mesmo título'):
            data = fmt.BackupData(prompts=(PUBLIC, fmt.PublicPrompt(unicode_alias.title, 'Corpo diferente')))
            fmt.encode_backup(data)

    def test_malformed_and_malicious_documents_are_rejected(self):
        valid, _ = fmt.encode_backup(FIXTURE)
        malicious = (
            (b'{"format":"a","format":"b"}', 'FORMATO'),
            (valid.replace(b'"theme":"light"', b'"theme":"dark"'), 'INTEGRIDADE'),
            (valid[:len(valid) // 2], 'FORMATO'),
            (b'\xff\xfe' + valid, 'FORMATO'),
            (b'[' * (fmt.MAX_DEPTH + 1) + b']' * (fmt.MAX_DEPTH + 1), 'LIMITE'),
            (b' ' * (fmt.MAX_BYTES + 1), 'LIMITE'),
            (document(version=2), 'VERSAO'),
            (document(version=True), 'VERSAO'),
            (document(host='synthetic.invalid'), 'FORMATO'),
            (document({**FIXTURE.payload(), 'history': [{'password': ''}]}), 'FORMATO'),
            (document({**FIXTURE.payload(), 'library_paths': {'ssh_key': ['relative.key']}}), 'FORMATO'),
            (document({**FIXTURE.payload(), 'preferences': {'grid_page_size': True}}), 'FORMATO'),
            (document({**FIXTURE.payload(), 'preferences': {'host': {'password': ''}, 'theme': 'light'}}), 'FORMATO'),
            (document({**FIXTURE.payload(), 'prompts': [{'title': 'Teste', 'body': 'Texto', 'password': ''}]}), 'FORMATO'),
            (document({**FIXTURE.payload(), 'prompts': [{'title': 'Teste', 'body': 'x' * (fmt.MAX_BODY + 1)}]}), 'TEXTO'),
            (document({**FIXTURE.payload(), 'prompts': [{'title': 'x', 'body': ''}] * (fmt.MAX_PROMPTS + 1)}), 'LIMITE'),
            (valid.replace(b'100', b'NaN', 1), 'FORMATO'),
            (valid.replace(b'SELECT', b'\x5cud800', 1), 'TEXTO'),
        )
        for number, (raw, code) in enumerate(malicious):
            with self.subTest(fixture=number), self.assertRaises(fmt.BackupError) as failure:
                fmt.decode_backup(raw)
            self.assertEqual(failure.exception.code, code)

    def test_sql_model_requires_explicit_exact_review_and_roundtrips(self):
        model = fmt.PublicPrompt('Galeria de layouts', '# Modelo SQL\nSELECT p.codigo, p.nome FROM produtos p;\nschema: exemplo')
        data = fmt.BackupData(prompts=(model,))
        with self.assertRaises(fmt.BackupError) as failure:
            fmt.encode_backup(data)
        self.assertEqual(failure.exception.code, 'REVISAO')
        edited = fmt.PublicPrompt(model.title, model.body + '\nSELECT 2;')
        with self.assertRaises(fmt.BackupError):
            fmt.encode_backup(fmt.BackupData(prompts=(edited,)), approved_reviews=(model,))
        raw, _ = fmt.encode_backup(data, approved_reviews=(model,))
        self.assertEqual(fmt.decode_backup(raw), data)
        flagged = fmt.PublicPrompt('Exemplo de autenticação', 'password: segredo fictício')
        flagged_data = fmt.BackupData(prompts=(flagged,))
        with self.assertRaises(fmt.BackupError) as failure:
            fmt.encode_backup(flagged_data)
        self.assertEqual(failure.exception.code, 'REVISAO')
        raw, _ = fmt.encode_backup(flagged_data, approved_reviews=(flagged,))
        self.assertEqual(fmt.decode_backup(raw), flagged_data)

    def test_sql_gallery_slash_in_comments_is_reviewable(self):
        body = (
            '```sql\n'
            '/* Consumidor: Importador.Modelo.cs.\n'
            '   [O] Uma linha por produto: use DISTINCT/GROUP BY. */\n'
            "SELECT DISTINCT '' CodigoFornecedor, '' CPF, '' CNPJ,\n"
            "    '' IDProduto, /* [O] (ou DescricaoProduto) */\n"
            '    1 QuantidadeNaEmbalagem /* fator da embalagem */\n'
            'FROM MODELO\n'
            'WHERE IDFilial = {{IDFILIAL}};\n'
            '```\n'
        )
        prompt = fmt.PublicPrompt('Consulta modelo de fornecedor', body)
        data = fmt.BackupData(prompts=(prompt,))
        for example in (prompt, fmt.PublicPrompt('Referência relativa', 'arquivo/relativo')):
            with self.assertRaises(fmt.BackupError) as failure:
                fmt.validate_prompt(example.title, example.body)
            self.assertEqual(failure.exception.code, 'REVISAO')
            self.assertEqual(fmt.validate_prompt(example.title, example.body, allow_review=True), example)
        raw, _ = fmt.encode_backup(data, approved_reviews=(prompt,))
        self.assertEqual(fmt.decode_backup(raw), data)

    def test_sensitive_markers_require_review_but_do_not_veto_literal_text(self):
        dangerous = (
            '-----BEGIN PUBLIC KEY-----\nCHAVE FICTÍCIA\n-----END PUBLIC KEY-----',
            '-----BEGIN OPENSSH PRIVATE KEY-----',
            'ssh-ed25519 ' + 'AAAAC3NzaC1lZDI1NTE5AAAAIHl6enp6enp6enp6enp6enp6enp6enp6enp6enp6enp6',
            'enc:token-fixture', 'encjson:objeto-fixture', 'password: ', 'senha=***',
            'https://user:synthetic@private.invalid/data', '192.0.2.75',
            'fd12' + ':02bc::1', 'usuario@host-interno', r'C:\Users\Exemplo\key.pem',
            '/fixture/exemplo/.ssh/key', '.ssh/id_rsa',
            'SHA256:fakefingerprintabcdefghi', '![foto](relativa.png)', '<img src=x>',
            '[destino]: arquivo', 'Usuário fictício privado: host=interno',
            'access_token: fixture', 'api_key=token', 'cookie: fixture',
        )
        for number, text in enumerate(dangerous):
            for field in ('title', 'body'):
                prompt = {'title': 'Texto genérico', 'body': 'Use dados fictícios.'}
                prompt[field] = text
                raw = document({**FIXTURE.payload(), 'prompts': [prompt]})
                with self.subTest(fixture=number, field=field):
                    item = fmt.PublicPrompt(prompt['title'], prompt['body'])
                    with self.assertRaises(fmt.BackupError) as failure:
                        fmt.validate_prompt(item.title, item.body)
                    self.assertEqual(failure.exception.code, 'REVISAO')
                    self.assertEqual(fmt.decode_backup(raw).prompts, (item,))
                    data = fmt.BackupData(prompts=(item,))
                    with self.assertRaises(fmt.BackupError):
                        fmt.encode_backup(data)
                    encoded, _ = fmt.encode_backup(data, approved_reviews=(item,))
                    self.assertEqual(fmt.decode_backup(encoded), data)

    def test_long_comment_and_sql_template_keep_literal_contents(self):
        body = ('/*\n' + 'Modelo: PIS/COFINS; grupo/subgrupo; 1/0; Firebird < 4; Oracle < 12.2;\n' * 400
                + '*/\nSELECT p.codigo FROM produtos p WHERE p.filial = {{IDFILIAL}};')
        self.assertGreater(len(body), 16_000)
        item = fmt.PublicPrompt('Galeria extensa', body)
        data = fmt.BackupData(prompts=(item,))
        with self.assertRaises(fmt.BackupError) as failure:
            fmt.encode_backup(data)
        self.assertEqual(failure.exception.code, 'REVISAO')
        encoded, _ = fmt.encode_backup(data, approved_reviews=(item,))
        self.assertEqual(fmt.decode_backup(encoded), data)


class BackupVaultFixture:
    def setUp(self):
        self.root = make_root()
        self.addCleanup(lambda: shutil.rmtree(verify_root(self.root)))
        self.source_dir = case_dir(self.root, 'backup-origem')
        self.target_dir = case_dir(self.root, 'backup-destino')
        self.output = case_dir(self.root, 'backup-arquivos')
        native = (os.environ.get('DBRE_BACKUP_TESTAR_COFRE_NATIVO',
                                 os.environ.get('SDRE_BACKUP_TESTAR_COFRE_NATIVO')) == '1')
        backend = _native_backend() if native else MemoryCredential()
        self.origin_key = LabCredential(self.source_dir, backend) if native else backend
        self.target_key = LabCredential(self.target_dir, backend) if native else backend
        if native:
            for credential in (self.origin_key, self.target_key):
                self.addCleanup(credential.remove_owned)
        self.source = self.open(self.source_dir, self.origin_key)
        self.target = self.open(self.target_dir, self.target_key)
        self.origin = backup.PortableBackup(self.source)
        self.dest = backup.PortableBackup(self.target)

    def open(self, directory, credential, *, read_only=False):
        vault = Vault(directory, backend=credential, read_only=read_only)
        self.addCleanup(lambda: None if vault._closed else vault.close())
        return vault

    def file(self, data=FIXTURE):
        self.origin.export(self.output, 'publico', data)
        return self.output / 'publico.dbrebackup'

    def assert_code(self, code, call, *args):
        with self.assertRaises(fmt.BackupError) as failure:
            call(*args)
        self.assertEqual(failure.exception.code, code)


class RealSqlcipherBackupTests(BackupVaultFixture, unittest.TestCase):
    def test_two_independent_vaults_redaction_idempotence_and_binding(self):
        self.assertTrue(self.source.db.execute('PRAGMA cipher_version').fetchone()[0])
        self.assertTrue(self.target.db.execute('PRAGMA cipher_version').fetchone()[0])
        key_a = self.origin_key.get_password(SERVICE, str(self.source.path.resolve()))
        key_b = self.target_key.get_password(SERVICE, str(self.target.path.resolve()))
        self.assertFalse(secrets.compare_digest(key_a, key_b), 'As chaves descartáveis precisam ser independentes.')
        markers = (
            'Canario Banco Origem', 'Canario Passphrase SSH', 'Canario Proxy Origem',
            'Canario Token Dentro Opcoes', 'Canario Caminho Biblioteca', 'Canario Chave Publica',
            'Canario Chave Privada', 'Canario HMAC Ficticio', 'Canario Label Privado',
            'Canario Cache DDL', 'Canario Preferencia Nova', 'Canario Banco Destino',
            'IP-LAB-INTRANET.invalid', 'Usuario Real Sintetico', 'Exemplo de Texto de Uso Reservado',
            'Canario SSH Destino', 'Canario Proxy Destino',
        )
        hop = dict(host='ssh-lab.invalid', user='Bob', auth='key', port=22,
                   key_file=r'C:\lab\private.key', password=markers[1], key_passphrase=markers[1],
                   options={'nested': {'token': markers[3], 'public_key': markers[5]}})
        proxy = dict(host='proxy-lab.invalid', port=1080, kind='socks5', user='qa',
                     password=markers[2], options={'cert': markers[6]})
        self.source.remember(Profile('sqlserver', host='test-lab.invalid', database='catalogo-privado',
                                     user='qa', password=markers[0], ssh_hops=[hop], proxy=proxy,
                                     odbc_driver=fmt.ODBC_DRIVERS[0]), True)
        self.source.remember(Profile('postgresql', host=markers[12], port=5432,
                                     database='somente-laboratorio', user=markers[13]), True)
        self.source.remember(Profile('oracle', host='203.0.113.88', database='exemplo-sintetico', user='qa'), True)
        self.source.remember(Profile('oracle', host='dest-lab.invalid', database='lab', user='QA',
                                     password=markers[0], ssh_hops=[hop], proxy=proxy), True)
        self.source.rename_saved_connection('database', self.source.saved_connections('database')[0]['id'], markers[8])
        self.source.remember_library('oracle', 'C:\\personalizado\\' + markers[4])
        self.source.remember_library('sqlserver_odbc', ' DSN=interno ' + markers[4])
        self.source.remember_library('sqlserver_odbc', fmt.ODBC_DRIVERS[1])
        self.source.put('metadata:scope:schema', {'ddl': markers[9]})
        self.source.put('preferences', dict(FIXTURE.preferences) | {
            'host': markers[12], 'future_field': markers[10], 'cache': True,
            'restore_last_connection': True, 'output': r'C:\personalizado\exports',
        })
        self.source.put('stages', [
            {'title': PUBLIC.title, 'body': PUBLIC.body, 'unrecognized': markers[7]},
            {'title': 'Etapa com chave', 'body': f'-----BEGIN PUBLIC KEY-----\n{markers[5]}'},
            {'title': 'Etapa com chave privada', 'body': f'-----BEGIN PRIVATE KEY-----\n{markers[6]}'},
            {'title': 'Etapa privada', 'body': f'Authorization: {markers[0]}'},
            {'title': 'Cópia sem classificação', 'body': markers[14]},
        ])
        target_hop = dict(hop, password=markers[15], key_passphrase=markers[15])
        target_proxy = dict(proxy, password=markers[16])
        target_profile = Profile('oracle', host='dest-lab.invalid', database='lab', user='QA',
                                 password=markers[11], ssh_hops=[target_hop], proxy=target_proxy)
        self.target.remember(target_profile, True)
        target_id = self.target.saved_connections('database')[0]['id']
        self.target.put('preferences', {'theme': 'dark', 'host': 'dest-lab.invalid', 'cache': False})
        self.target.put('stages', [{'title': 'Etapa local', 'body': 'Texto de destino.'}])
        self.target.remember_library('oracle', r'C:\destino\oci.dll')
        self.target.put('metadata:destino:views', {'ddl': 'SQL operacional sintético'})
        protected = self._protected_state(self.target)
        with self.source.path.open('rb') as stream:
            source_hash = hashlib.file_digest(stream, 'sha256').digest()

        with ExitStack() as stack:
            forbidden_calls = []
            for vault in (self.source, self.target):
                for method in ('profiles', 'saved_profile', 'saved_connections', '_unprotect'):
                    forbidden_calls.append(stack.enter_context(
                        patch.object(vault, method, side_effect=AssertionError('Histórico foi lido.'))))
            for target in ('socket.create_connection', 'socket.getaddrinfo', 'dbre.connectors.connect',
                           'dbre.tunnels.probe_ssh_hop', 'dbre.tunnels.probe_proxy', 'dbre.native_updates.available_packages'):
                forbidden_calls.append(stack.enter_context(patch(target, side_effect=AssertionError('Rede acessada.'))))
            for credential in {self.origin_key, self.target_key}:
                for method in ('get_password', 'set_password', 'delete_password'):
                    forbidden_calls.append(stack.enter_context(patch.object(
                        credential, method, create=True, side_effect=AssertionError('Cofre nativo consultado.'))))
            read_review = self.origin.prepare_export()
            self.assertEqual(dict(read_review.preferences), dict(FIXTURE.preferences) | {
                'host': markers[12], 'cache': True, 'restore_last_connection': True,
                'output': r'C:\personalizado\exports',
            })
            self.assertCountEqual(read_review.odbc_drivers, FIXTURE.odbc_drivers)
            self.assertTrue(all(item.candidate is None for item in read_review.prompts[1:4]))
            # This fixture intentionally declines local settings; test the separate full backup below.
            public_selection = fmt.BackupData(tuple(item for item in read_review.preferences
                                                    if item[0] in dict(FIXTURE.preferences)), read_review.odbc_drivers,
                                              (read_review.prompts[0].candidate,))
            path = self.file(public_selection)
            plan = self.dest.analyze(path)
            self.assertEqual(plan.count('conflict'), 1)
            result = self.dest.restore(plan, selection(plan))
            self.assertEqual((result.applied, result.ignored_conflicts), (5, 1))
            for _ in range(3):
                repeated = self.dest.analyze(path)
                repeated_result = self.dest.restore(repeated, selection(repeated))
                self.assertEqual((repeated_result.applied, repeated_result.duplicates), (0, 5))
            for artifact in (path, self.origin.log_path, self.dest.log_path):
                raw = artifact.read_bytes()
                self.assertFalse(any(needle.encode() in raw for needle in (*markers, key_a, key_b, '203.0.113.88')))
                self.assertNotIn(b'enc:', raw)
                self.assertNotIn(b'encjson:', raw)
            self.assertTrue(all(call.call_count == 0 for call in forbidden_calls))
        self.assertEqual(self.target.get('preferences'), {
            'theme': 'dark', 'host': 'dest-lab.invalid', 'cache': False, 'engine': 'oracle', 'grid_page_size': 100,
        })
        self.assertEqual(self.target.get('stages')[1], {'title': PUBLIC.title, 'body': PUBLIC.body})
        self.assertEqual(self.target.library_paths('oracle'), [r'C:\destino\oci.dll'])
        self.assertTrue(self._protected_state(self.target) == protected, 'As linhas protegidas foram alteradas.')
        with self.source.path.open('rb') as stream:
            self.assertEqual(hashlib.file_digest(stream, 'sha256').digest(), source_hash)

        self.target.close()
        reopened = self.open(self.target_dir, self.target_key)
        self.assertTrue(self._protected_state(reopened) == protected, 'A reabertura alterou as linhas protegidas.')
        self.assertTrue(secrets.compare_digest(self.target_key.get_password(SERVICE, str(reopened.path.resolve())), key_b))
        self.assertEqual(reopened.saved_connections('database')[0]['id'], target_id)
        identity = database_identity('oracle', target_profile.host, None, target_profile.user, False,
                                     route_identity([hop], proxy))
        binding = SecretBinding()
        recovered = reopened.saved_profile('database', target_id)
        binding.bind(identity, recovered['password'])
        self.assertTrue(secrets.compare_digest(recovered['ssh_hops'][0]['key_passphrase'], markers[15]))
        self.assertTrue(secrets.compare_digest(recovered['proxy']['password'], markers[16]))
        self.assertTrue(secrets.compare_digest(binding.get(identity), markers[11]))
        default_port = database_identity('oracle', target_profile.host, 1521, target_profile.user, False,
                                         route_identity([hop], proxy))
        other_case = database_identity('oracle', target_profile.host, 1521, 'qa', False, route_identity([hop], proxy))
        self.assertTrue(secrets.compare_digest(binding.get(default_port), markers[11]))
        self.assertEqual(binding.get(other_case), '')

    @staticmethod
    def _protected_state(vault):
        keys = (*HISTORIES.values(), 'last_connection_id', 'route_histories_bootstrapped', 'metadata:destino:views')
        rows = tuple(vault.db.execute('SELECT payload FROM settings WHERE name=?', (k,)).fetchone() for k in keys)
        return rows, vault.path.with_suffix('.db.keycheck').read_bytes()

    def test_conflicts_require_selection_and_preserve_legacy_order(self):
        target_title = '  ANA\u0301LISE PÚBLICA ☕  '
        self.target.put('preferences', {'theme': 'dark', 'future': True})
        self.target.put('stages', [
            {'title': target_title, 'body': 'Texto local.', 'destino': 'preservar'},
            {'title': 'Instruções reservadas', 'body': 'Authorization: exemplo'},
            {'title': 'Múltiplas', 'body': 'Primeira'},
            {'title': 'Múltiplas', 'body': 'Segunda'},
        ])
        path = self.file(fmt.BackupData(
            (('theme', 'light'),), (),
            (PUBLIC, fmt.PublicPrompt('Instruções reservadas', 'Use amostras públicas.'),
             fmt.PublicPrompt('Múltiplas', 'Versão externa'), fmt.PublicPrompt('Etapa nova', 'Terceira')),
        ))
        plan = self.dest.analyze(path)
        self.assertEqual((plan.count('conflict'), plan.count('new')), (4, 1))
        choices = {i for i, item in enumerate(plan.items) if item.replacement is not None}
        self.assertEqual(len(choices), 3)
        result = self.dest.restore(plan, selection(plan) | choices, choices)
        current = self.target.get('stages')
        self.assertEqual((result.applied, result.ignored_conflicts), (4, 1))
        self.assertEqual(current[0], {'title': PUBLIC.title, 'body': PUBLIC.body, 'destino': 'preservar'})
        self.assertEqual([item['title'] for item in current[1:]], ['Instruções reservadas', 'Múltiplas', 'Múltiplas', 'Etapa nova'])
        self.assertEqual(current[1]['body'], 'Use amostras públicas.')
        self.assertEqual(self.target.get('preferences'), {'theme': 'light', 'future': True})
        self.assert_code('PLANO_DESATUALIZADO', self.dest.restore, plan, choices, choices)
        fresh = self.dest.analyze(path)
        self.assertEqual(self.dest.restore(fresh, selection(fresh)).applied, 0)

    def test_rollback_after_first_write_cancel_and_exception(self):
        path = self.file()
        plan = self.dest.analyze(path)
        prior = self.target.backup_settings_snapshot()
        original_write = self.target._write_setting
        attempted = []

        def failure_after_one(name, value):
            attempted.append(name)
            if len(attempted) > 1:
                raise OSError(errno.ENOSPC, 'MARCADOR TRANSAÇÃO', 'CAMINHO PRIVADO')
            original_write(name, value)

        with patch.object(self.target, '_write_setting', side_effect=failure_after_one):
            self.assert_code('ESPACO', self.dest.restore, plan, selection(plan))
        self.assertGreater(len(attempted), 1)
        self.assertEqual(self.target.backup_settings_snapshot(), prior)

        cancel = threading.Event()

        def cancel_after_write(name, value):
            original_write(name, value)
            cancel.set()

        with patch.object(self.target, '_write_setting', side_effect=cancel_after_write):
            self.assert_code('CANCELADO', self.dest.restore, plan, selection(plan), (), cancel)
        self.assertEqual(self.target.backup_settings_snapshot(), prior)
        self.assertFalse(self.target.path.with_suffix('.db-journal').exists())
        log = self.dest.log_path.read_text(encoding='utf-8')
        self.assertNotIn('MARCADOR TRANSAÇÃO', log)
        self.assertNotIn('CAMINHO PRIVADO', log)
        self.assertIn('resultado=CANCELADO', log)
        self.assertEqual(self.dest.restore(plan, selection(plan)).applied, 6)

    def test_concurrent_restores_using_two_connections(self):
        path = self.file()
        peer = self.open(self.target_dir, self.target_key)
        extra = backup.PortableBackup(peer)
        plans = (self.dest.analyze(path), extra.analyze(path))
        barrier = threading.Barrier(2)

        def run(service, plan):
            barrier.wait(timeout=10)
            try:
                return service.restore(plan, selection(plan)).applied
            except fmt.BackupError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(run, service, plan) for service, plan in zip((self.dest, extra), plans)]
            self.assertCountEqual([item.result(timeout=25) for item in futures], [6, 'PLANO_DESATUALIZADO'])
        self.assertEqual(len(self.target.get('stages')), 1)
        self.assertEqual(len(peer.library_paths('sqlserver_odbc')), 2)

    def test_file_failure_does_not_replace_or_leave_unsanitized_temporary(self):
        path = self.file()
        original = path.read_bytes()
        self.assert_code('ARQUIVO_EXISTENTE', self.origin.export, self.output, 'publico', FIXTURE)
        self.assert_code('NOME_ARQUIVO', self.origin.export, self.output, '..\\profile', FIXTURE)
        rejected = fmt.BackupData(prompts=(fmt.PublicPrompt('Privado', 'password: CANARIO FORA DO TEMP'),))
        self.assert_code('REVISAO', self.origin.export, self.output, 'rejeitado', rejected)
        self.assertFalse(any(self.output.glob('rejeitado*')))
        observed = []

        def deny(fd):
            staged, = self.output.glob('.dbre-backup-*.tmp')
            observed.append(fmt.decode_backup(staged.read_bytes()))
            raise PermissionError(errno.EACCES, 'CANARIO DE CAMINHO IMPRESSO', 'caminho-privado')

        with patch.object(backup.os, 'fsync', side_effect=deny):
            self.assert_code('PERMISSAO', self.origin.export, self.output, 'falha', FIXTURE)
        self.assertEqual(observed, [FIXTURE])
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(any(self.output.glob('.dbre-backup-*.tmp')))
        self.assertNotIn('CANARIO', self.origin.log_path.read_text(encoding='utf-8'))

    def test_invalid_read_only_and_local_limit_do_not_modify_destination(self):
        path = self.file()
        self.target.put('library_paths', {'sqlserver_odbc': [f'DSN local {i}' for i in range(100)]})
        before = self.target.backup_settings_snapshot()
        self.assertEqual(self.dest.analyze(path).count('rejected'), 2)
        invalid = self.output / 'invalido.dbrebackup'
        invalid.write_bytes(document({**FIXTURE.payload(), 'prompts': [{'title': 'Teste', 'body': 'enc:TOKEN-FICTICIO', 'extra': True}]}))
        self.assert_code('FORMATO', self.dest.analyze, invalid)
        self.assertEqual(self.target.backup_settings_snapshot(), before)
        self.target.close()
        readonly = backup.PortableBackup(self.open(self.target_dir, self.target_key, read_only=True))
        self.assert_code('COFRE_INDISPONIVEL', readonly.prepare_export)
        self.assert_code('COFRE_INDISPONIVEL', readonly.analyze, path)
        self.assert_code('COFRE_INDISPONIVEL', readonly.export, self.output, 'impedido', FIXTURE)
        self.assertNotIn('TOKEN-FICTICIO', self.dest.log_path.read_text(encoding='utf-8'))


class BackupTabTests(BackupVaultFixture, unittest.IsolatedAsyncioTestCase):
    def open_panel(self, vault):
        import app

        page = RecordingPage()
        with patch.object(app, 'Vault', return_value=vault):
            app.main(page)
        page.appbar.actions[0].on_click(None)
        dialog = page.dialogs[-1]
        bar, views = dialog.content.content.content.controls
        self.assertEqual([tab.label for tab in bar.tabs],
                         ['Geral', 'Prompt IA', 'Conexões salvas', 'Atualizações', 'Drivers Python', 'Backup'])
        return page, views.controls[-1].content

    async def test_empty_and_unsaved_prompt_review_are_explicit(self):
        from dbre.backup_ui import BackupPanel

        page = RecordingPage()
        panel = BackupPanel(page, self.source, lambda result: None, lambda: False)
        await panel._prepare_export(None)
        self.assertTrue(any('Nenhuma etapa personalizada salva' in str(getattr(item, 'value', ''))
                            for item in walk(panel.view)))
        panel.prompts_dirty = lambda: True
        with patch.object(panel.service, 'prepare_export') as prepare:
            await panel._prepare_export(None)
            prepare.assert_not_called()
        self.assertIn('alterações não salvas', panel.status.value)

    async def test_authorize_sql_prompt_and_restore_without_modifying_original(self):
        model = fmt.PublicPrompt('Galeria SQL', '/* use DISTINCT/GROUP BY */\nSELECT p.codigo FROM produtos p;')
        self.source.put('stages', [{'title': model.title, 'body': model.body}])
        page, panel = self.open_panel(self.source)
        await find(panel, text='Gerar backup').on_click(None)
        tile, = [item for item in walk(panel) if isinstance(item, ft.ExpansionTile)]
        body = find(tile, label='Instruções públicas em Markdown')
        self.assertEqual(body.value, model.body)
        authorize = find(tile, text='Autorizar backup deste prompt')
        self.assertFalse(authorize.disabled)
        def authorize_current():
            with patch('dbre.backup_ui.secrets.randbelow', return_value=234567):
                authorize.on_click(SimpleNamespace())
            dialog = page.dialogs[-1]
            answer = find(dialog, label='Código de confirmação')
            confirm = find(dialog, text='Confirmar autorização')
            answer.value = '000000'
            confirm.on_click(None)
            self.assertIs(find(tile, text='Autorizar backup deste prompt'), authorize)
            answer.value = '334567'
            confirm.on_click(None)
            self.assertIs(find(tile, text='Revogar autorização'), authorize)

        authorize_current()
        # A focus/change event without changed text must not reset consent.
        body.on_change(SimpleNamespace())
        self.assertIs(find(tile, text='Revogar autorização'), authorize)
        body.value = model.body + '\nSELECT 1;'
        body.on_change(SimpleNamespace())
        self.assertIs(find(tile, text='Autorizar backup deste prompt'), authorize)
        body.value = model.body
        body.on_change(SimpleNamespace())
        authorize_current()
        authorize.on_click(SimpleNamespace())
        self.assertIs(find(tile, text='Autorizar backup deste prompt'), authorize)
        authorize_current()
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                get_directory_path=AsyncMock(return_value=str(self.output)))):
            await find(panel, text='Escolher pasta e salvar').on_click(None)
        path = self.output / 'Assistente-Backup.dbrebackup'
        self.assertEqual(fmt.decode_backup(path.read_bytes()).prompts, (model,))
        plan = self.dest.analyze(path)
        self.assertEqual(self.dest.restore(plan, selection(plan)).applied, 1)
        self.assertEqual(self.target.get('stages'), [{'title': model.title, 'body': model.body}])
        self.assertEqual(self.source.get('stages'), self.target.get('stages'))

    async def test_all_categories_export_and_restore_with_bulk_authorization(self):
        models = (
            PUBLIC,
            fmt.PublicPrompt('Produtos modelo', 'SELECT p.codigo FROM produtos p WHERE p.filial = {{IDFILIAL}};'),
            fmt.PublicPrompt('Comentários extensos', '/* PIS/COFINS; grupo/subgrupo; 1/0; Firebird < 4 */\n' * 500),
        )
        preferences = dict(FIXTURE.preferences) | {
            'host': 'modelo.invalid', 'output': 'Caminho local',
            'cache': True, 'restore_last_connection': False,
        }
        self.source.put('preferences', preferences)
        self.source.put('library_paths', {'sqlserver_odbc': list(fmt.ODBC_DRIVERS),
                                          'oracle': ['Caminho local']})
        self.source.put('stages', [{'title': item.title, 'body': item.body} for item in models])
        original = self.source.backup_settings_snapshot()
        page, panel = self.open_panel(self.source)
        await find(panel, text='Gerar backup').on_click(None)

        # The default selection of preferences and drivers must not silently
        # create an empty prompt backup.
        with patch.object(ft, 'FilePicker') as picker:
            await find(panel, text='Escolher pasta e salvar').on_click(None)
            self.assertEqual(page.dialogs[-1].title.value, 'Confirmar backup parcial')
            find(page.dialogs[-1], text='Voltar à revisão').on_click(None)
            picker.assert_not_called()
        self.assertFalse((self.output / 'Assistente-Backup.dbrebackup').exists())

        find(panel, text='Selecionar todas as preferências').on_click(None)
        with patch('dbre.backup_ui.secrets.randbelow', return_value=234567):
            find(panel, text='Autorizar todos os prompts válidos').on_click(None)
        dialog = page.dialogs[-1]
        answer = find(dialog, label='Código de confirmação')
        answer.value = '000000'
        find(dialog, text='Confirmar autorização').on_click(None)
        self.assertIs(page.dialogs[-1], dialog)
        answer.value = '334567'
        find(dialog, text='Confirmar autorização').on_click(None)
        tiles = [item for item in walk(panel) if isinstance(item, ft.ExpansionTile)]
        self.assertEqual(len(tiles), len(models))
        for tile in tiles:
            find(tile, label='Instruções públicas em Markdown').on_change(SimpleNamespace())
            self.assertIsNotNone(find(tile, text='Revogar autorização'))

        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                get_directory_path=AsyncMock(return_value=str(self.output)))):
            await find(panel, text='Escolher pasta e salvar').on_click(None)
        path = self.output / 'Assistente-Backup.dbrebackup'
        expected = fmt.BackupData(tuple(sorted(preferences.items())), fmt.ODBC_DRIVERS, models)
        self.assertEqual(fmt.decode_backup(path.read_bytes()), expected)
        self.assertEqual(self.source.backup_settings_snapshot(), original)
        self.assertEqual(page.dialogs[-1].title.value, 'Backup exportado com sucesso')
        summary = page.dialogs[-1].content
        rows = [tuple(cell.value for cell in row.controls)
                for row in walk(summary) if isinstance(row, ft.Row)
                and len(row.controls) == 3 and all(isinstance(cell, ft.Text) for cell in row.controls)]
        self.assertEqual(rows, [
            ('Categoria', 'Exportados', 'Não incluídos'),
            ('Preferências', '7', '0'),
            ('Sugestões ODBC', '2', '0'),
            ('Prompts', '3', '0'),
        ])
        labels = [node.value for node in walk(summary) if isinstance(node, ft.Text)]
        self.assertIn('Todos os itens elegíveis da revisão foram incluídos.', labels)
        self.assertIn('Sem registro no cofre: 0', labels)
        self.assertIn('Com valores incompatíveis: 0', labels)
        page.dialogs[-1].actions[0].on_click(None)

        target_page, target_panel = self.open_panel(self.target)
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                pick_files=AsyncMock(return_value=[SimpleNamespace(path=str(path))]))):
            await find(target_panel, text='Analisar arquivo').on_click(None)
        for tile in walk(target_panel):
            if isinstance(tile, ft.Checkbox) and tile.label == 'Restaurar':
                tile.value = True
                tile.on_change(SimpleNamespace())
            if isinstance(tile, ft.ExpansionTile):
                consent = find(tile, label='Confirmo que este prompt é público')
                consent.value = True
                consent.on_change(SimpleNamespace())
        find(target_panel, text='Restaurar backup').on_click(None)
        dialog = target_page.dialogs[-1]
        self.assertIn('Prompts · 3', dialog.content.value)
        self.assertIn('Preferências · 7', dialog.content.value)
        await find(dialog, text='Confirmar restauração').on_click(None)
        restored = self.target.backup_settings_snapshot()
        self.assertEqual(restored['preferences'], preferences)
        self.assertEqual(restored['library_paths']['sqlserver_odbc'], list(fmt.ODBC_DRIVERS))
        self.assertEqual(restored['stages'], original['stages'])
        repeated = self.dest.analyze(path)
        self.assertEqual(self.dest.restore(repeated, selection(repeated)).applied, 0)

    async def test_export_review_import_confirmation_and_live_refresh(self):
        marker = 'CANARIO DE PRÉVIA EXCLUÍDO'
        self.source.put('preferences', {'theme': 'light', 'engine': 'oracle'})
        self.source.put('stages', [
            {'title': PUBLIC.title, 'body': PUBLIC.body},
            {'title': marker, 'body': f'password: {marker}'},
        ])
        self.target.put('preferences', {'theme': 'dark', 'host': 'destino-lab.invalid'})
        origin_page, panel = self.open_panel(self.source)
        await find(panel, text='Gerar backup').on_click(None)
        first, second = [item for item in walk(panel) if isinstance(item, ft.ExpansionTile)]
        find(first, text='Autorizar backup deste prompt').on_click(None)
        self.assertEqual(find(second, label='Título público').value, marker)
        self.assertEqual(find(second, label='Instruções públicas em Markdown').value, f'password: {marker}')
        self.assertFalse(find(second, text='Autorizar backup deste prompt').disabled)
        self.assertIsNotNone(find(first, text='Revogar autorização'))
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                get_directory_path=AsyncMock(return_value=str(self.output)))):
            await find(panel, text='Escolher pasta e salvar').on_click(None)
            # An unapproved prompt cannot disappear silently into a successful backup.
            dialog = origin_page.dialogs[-1]
            self.assertEqual(dialog.title.value, 'Confirmar backup parcial')
            await find(dialog, text='Salvar seleção parcial').on_click(None)
        path = self.output / 'Assistente-Backup.dbrebackup'
        self.assertEqual(fmt.decode_backup(path.read_bytes()).prompts, (PUBLIC,))
        self.assertNotIn(marker.encode(), path.read_bytes())
        summary = origin_page.dialogs[-1]
        self.assertEqual(summary.title.value, 'Backup exportado com sucesso')
        rows = [tuple(cell.value for cell in row.controls)
                for row in walk(summary.content) if isinstance(row, ft.Row)
                and len(row.controls) == 3 and all(isinstance(cell, ft.Text) for cell in row.controls)]
        self.assertIn(('Prompts', '1', '1'), rows)
        labels = [node.value for node in walk(summary.content) if isinstance(node, ft.Text)]
        self.assertIn('Sem registro no cofre: 5', labels)
        self.assertNotIn('Todos os itens elegíveis da revisão foram incluídos.', labels)
        find(summary, text='OK').on_click(None)

        target_page, panel = self.open_panel(self.target)
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                pick_files=AsyncMock(return_value=[SimpleNamespace(path=str(path))]))):
            await find(panel, text='Analisar arquivo').on_click(None)
        choice = find(panel, label='Substituir valor local')
        consent = find(panel, label='Confirmo que este prompt é público')
        self.assertFalse(choice.value)
        self.assertFalse(consent.value)
        choice.value = consent.value = True
        choice.on_change(SimpleNamespace())
        consent.on_change(SimpleNamespace())
        restore = find(panel, text='Restaurar backup')
        restore.on_click(None)
        self.assertEqual(self.target.get('stages', []), [])
        target_page.dialogs[-1].actions[0].on_click(None)
        self.assertEqual(self.target.get('preferences')['theme'], 'dark')
        restore.on_click(None)
        await target_page.dialogs[-1].actions[1].on_click(None)
        self.assertEqual(target_page.theme_mode, ft.ThemeMode.LIGHT)
        self.assertEqual(self.target.get('preferences')['host'], 'destino-lab.invalid')
        target_dialog = target_page.dialogs[-1]
        self.assertEqual(find(target_dialog, label='Instruções (Markdown)').value, PUBLIC.body)
        self.assertEqual(origin_page.theme_mode, ft.ThemeMode.LIGHT)

    async def test_sparse_preferences_are_explained_and_normal_save_exports_all_seven(self):
        self.source.put('preferences', {'engine': 'firebird3', 'grid_page_size': 30, 'theme': 'dark'})
        self.source.put('stages', [])
        original = self.source.backup_settings_snapshot()
        page, panel = self.open_panel(self.source)
        await find(panel, text='Gerar backup').on_click(None)
        labels = [node.value for node in walk(panel) if isinstance(node, ft.Text)]
        self.assertIn('3 de 7 preferências gravadas e elegíveis.', labels)
        self.assertTrue(any('Não gravadas no cofre (4)' in label for label in labels))
        self.assertEqual(self.source.backup_settings_snapshot(), original)

        # Use the actual General settings save handler, not an artificial seven-key fixture.
        find(page.dialogs[-1], text='Salvar').on_click(None)
        saved = self.source.backup_settings_snapshot()['preferences']
        self.assertEqual(set(saved), set(fmt.PREFERENCES))
        self.assertIs(saved['cache'], False)
        self.assertIs(saved['restore_last_connection'], False)

        page.appbar.actions[0].on_click(None)
        _, views = page.dialogs[-1].content.content.content.controls
        panel = views.controls[-1].content
        await find(panel, text='Gerar backup').on_click(None)
        labels = [node.value for node in walk(panel) if isinstance(node, ft.Text)]
        self.assertIn('7 de 7 preferências gravadas e elegíveis.', labels)
        self.assertFalse(any('Não gravadas no cofre' in label for label in labels))
        local = [node for node in walk(panel) if isinstance(node, ft.Checkbox)
                 and node.label.startswith(('Host/IP inicial', 'Diretório padrão de exportação'))]
        self.assertEqual(len(local), 2)
        self.assertTrue(all(not node.value for node in local))
        find(panel, text='Selecionar todas as preferências').on_click(None)
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                get_directory_path=AsyncMock(return_value=str(self.output)))):
            await find(panel, text='Escolher pasta e salvar').on_click(None)
        path = self.output / 'Assistente-Backup.dbrebackup'
        self.assertEqual(dict(fmt.decode_backup(path.read_bytes()).preferences), saved)
        self.assertEqual(self.source.backup_settings_snapshot()['preferences'], saved)

    async def test_export_progress_and_failure_notice(self):
        self.source.put('preferences', {'theme': 'dark'})
        page, panel = self.open_panel(self.source)
        await find(panel, text='Gerar backup').on_click(None)
        observed = []

        def fail_export(*args, **kwargs):
            dialog = page.dialogs[-1]
            observed.append(dialog.title.value)
            self.assertTrue(any(isinstance(node, ft.ProgressBar) for node in walk(dialog)))
            raise fmt.BackupError('PERMISSAO')

        with patch.object(backup.PortableBackup, 'export', side_effect=fail_export) as export, patch.object(
                ft, 'FilePicker', return_value=SimpleNamespace(
                    get_directory_path=AsyncMock(return_value=str(self.output)))):
            await find(panel, text='Escolher pasta e salvar').on_click(None)
        export.assert_called_once()
        self.assertEqual(observed, ['Gerando backup...'])
        self.assertEqual(page.dialogs[-1].title.value, 'Backup não exportado')
        self.assertIn('PERMISSAO', page.dialogs[-1].content.value)
        path = self.output / 'Assistente-Backup.dbrebackup'
        self.assertFalse(path.exists())
        self.assertFalse(find(panel, text='Gerar backup').disabled)
        self.assertFalse(find(panel, text='Analisar arquivo').disabled)
        self.assertFalse(any(node.visible for node in walk(panel) if isinstance(node, ft.ProgressBar)))
        find(page.dialogs[-1], text='OK').on_click(None)
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                get_directory_path=AsyncMock(return_value=str(self.output)))):
            await find(panel, text='Escolher pasta e salvar').on_click(None)
        self.assertEqual(page.dialogs[-1].title.value, 'Backup exportado com sucesso')
        self.assertEqual(dict(fmt.decode_backup(path.read_bytes()).preferences), {'theme': 'dark'})

    async def test_invalid_structure_and_cancelled_picker_leave_cofre_intact(self):
        marker = 'CANARIO DA IMPORTAÇÃO'
        path = self.output / 'invalido.dbrebackup'
        path.write_bytes(document({**FIXTURE.payload(), 'prompts': [{'title': marker, 'body': f'cookie: {marker}', 'extra': True}]}))
        _, panel = self.open_panel(self.target)
        baseline = self.target.backup_settings_snapshot()
        with patch.object(ft, 'FilePicker', return_value=SimpleNamespace(
                pick_files=AsyncMock(side_effect=[[], [SimpleNamespace(path=str(path))]]))):
            analyze = find(panel, text='Analisar arquivo')
            await analyze.on_click(None)
            await analyze.on_click(None)
        labels = [node.value for node in walk(panel) if isinstance(node, ft.Text)]
        self.assertTrue(any('campos não permitidos' in label for label in labels))
        self.assertTrue(all(marker not in label for label in labels))
        self.assertFalse(any(isinstance(node, ft.Button) and getattr(node.content, 'value', node.content)
                             == 'Restaurar backup' for node in walk(panel)))
        self.assertEqual(self.target.backup_settings_snapshot(), baseline)
