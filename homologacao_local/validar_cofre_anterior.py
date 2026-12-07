"""Valida uma cópia confiável das fontes anteriores com dois cofres descartáveis."""

import argparse
from contextlib import closing
from importlib import import_module
import json
from pathlib import Path
from secrets import compare_digest, token_hex
import shutil
import sys

from dbre.model import Profile
from dbre.portable_backup import PortableBackup
from dbre.settings import SERVICE, Vault, _native_backend

from .apoio import case_dir, make_root, sha256, verify_root
from .validar_cofre_nativo import LabCredential


def history_payloads(vault):
    names = ('history', 'ssh_history', 'proxy_history', 'last_connection_id', 'route_histories_bootstrapped')
    return tuple(vault.db.execute('SELECT payload FROM settings WHERE name = ?', (name,)).fetchone()
                 for name in names)


def verify(previous_package: Path) -> dict:
    package = previous_package.resolve(strict=True)
    if not package.name.isidentifier() or package.name == 'dbre' or not (package / 'settings.py').is_file():
        raise ValueError('Informe a pasta do pacote Python anterior dentro de uma cópia das fontes.')
    sys.path.insert(0, str(package.parent))
    try:
        previous_vault = import_module(f'{package.name}.settings').Vault
        previous_backup = import_module(f'{package.name}.portable_backup').PortableBackup
        previous_data = import_module(f'{package.name}.backup_format').BackupData
    finally:
        sys.path.remove(str(package.parent))

    root = make_root()
    source = case_dir(root, 'persistencia-anterior')
    target = case_dir(root, 'restauracao-dbre')
    files = case_dir(root, 'arquivos-dbre')
    credential = LabCredential(source, _native_backend())
    receiver = LabCredential(target, _native_backend())
    db_password, ssh_passphrase, proxy_password = (token_hex(20) for _ in range(3))
    try:
        with closing(previous_vault(source, backend=credential)) as older:
            older.put('preferences', {'theme': 'light', 'grid_page_size': 100})
            older.put('stages', [{'title': 'Exemplo', 'body': '## Análise de dados fictícios'}])
            older.put('metadata:lab:tabelas', {'Teste': 'Sintético'})
            older.remember(Profile('oracle', host='192.0.2.51', database='EXEMPLO', user='fixture',
                password=db_password,
                ssh_hops=[dict(host='ssh.example.test', port=22, user='QA', auth='key',
                               key_file='/fixture/key', key_passphrase=ssh_passphrase)],
                proxy=dict(kind='socks5', host='proxy.example.test', port=1080, user='qa',
                           password=proxy_password)), True)
            original_payloads = history_payloads(older)
            connection_id = older.saved_connections('database')[0]['id']
            previous_backup(older).export(files, 'portable', previous_data((('theme', 'light'),)))

        database = source / 'config.db'
        verifier = database.with_suffix('.db.keycheck')
        original_hashes = (sha256(database), sha256(verifier))
        account = str(database.resolve())
        original_key = credential.get_password(SERVICE, account)
        with closing(Vault(source, backend=credential)) as current:
            profile = current.saved_profile('database', connection_id)
            assert compare_digest(profile['password'], db_password)
            assert compare_digest(profile['ssh_hops'][0]['key_passphrase'], ssh_passphrase)
            assert compare_digest(profile['proxy']['password'], proxy_password)
            assert history_payloads(current) == original_payloads
            assert current.get('preferences') == {'theme': 'light', 'grid_page_size': 100}
            assert current.get('stages')[0]['body'] == '## Análise de dados fictícios'
            assert current.get('metadata:lab:tabelas') == {'Teste': 'Sintético'}
            assert current.db.execute('PRAGMA cipher_version').fetchone()[0]
            assert compare_digest(credential.get_password(SERVICE, account), original_key)
        assert (sha256(database), sha256(verifier)) == original_hashes

        with closing(Vault(target, backend=receiver)) as current:
            assert not compare_digest(receiver.get_password(SERVICE, str(current.path.resolve())), original_key)
            backup = PortableBackup(current)
            path, = files.glob('portable.*')
            applied = [backup.restore(backup.analyze(path), {0}).applied for _ in range(3)]
            assert applied == [1, 0, 0]
        return {'sqlcipher_real': True, 'cofre_nativo_real': True, 'credenciais_e_historico': True,
                'chave_mestra_e_hashes_preservados': True, 'preferencias_prompts_e_cache': True,
                'itens_restaurados_por_execucao': applied}
    finally:
        credential.remove_owned()
        receiver.remove_owned()
        shutil.rmtree(verify_root(root))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pacote_anterior', type=Path, help='Pasta do pacote Python na cópia anterior das fontes.')
    print(json.dumps(verify(parser.parse_args().pacote_anterior)))
