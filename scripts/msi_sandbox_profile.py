"""Run only inside Windows Sandbox under one of the two lab accounts."""
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_hex
import shutil
import sys
import tempfile

from dbre import optional_drivers as od
from dbre.model import Profile
from dbre.settings import SERVICE, Vault


MATRIX = {'DBRELabStandard': ('postgres', 'ssh'), 'DBRELabOther': ('oracle', 'db2')}


def check_vault(manager, user, stage):
    folder = manager.root.parents[1]
    marker = folder / 'laboratorio-credencial.sha256'
    vault = Vault(folder)
    try:
        if stage == 'seed':
            value = token_hex(20)
            vault.remember(Profile(kind='postgresql', host='localhost', database='dbre_lab',
                                   user=user, password=value), auto_charset=False)
            marker.write_text(sha256(value.encode()).hexdigest(), encoding='ascii')
        else:
            profiles = vault.profiles()
            if (len(profiles) != 1 or profiles[0].get('user') != user or
                    sha256(profiles[0]['password'].encode()).hexdigest() != marker.read_text(encoding='ascii')):
                raise RuntimeError('O histórico ou a credencial da própria conta foi alterado.')
    finally:
        vault.close()


def main():
    user = os.environ.get('USERNAME')
    study = Path('C:/DBRE-Probe')
    results = Path('C:/DBRE-Results')
    if user not in MATRIX or not study.is_dir() or not results.is_dir():
        raise RuntimeError('Este runner é exclusivo das contas convidadas de laboratório.')
    kit = study / 'profiles'
    pip = kit / ('pip-' + od.PIP_VERSION + '-py3-none-any.whl')
    if od.digest(pip) != od.PIP_SHA256:
        raise RuntimeError('Hash do pip de laboratório divergente.')
    stage = sys.argv[1]
    scope = sys.argv[2]
    manager = od.DriverManager()
    own = MATRIX[user]
    other_user = next(name for name in MATRIX if name != user)
    other = MATRIX[other_user]
    local = results / (user + '-' + stage + ('-individual' if scope == 'individual' else '') + '.json')
    result = {}
    if stage == 'seed':
        check_vault(manager, user, stage)
        config = json.loads((kit / 'matrix.json').read_bytes())
        for key in own:
            driver = od.DRIVERS[key]
            try:
                manager.require(driver.module)
            except od.MissingDriver:
                pass
            else:
                raise RuntimeError('Driver já presente antes da instalação.')
            work = Path(tempfile.mkdtemp(prefix='.qa-', dir=manager._root()))
            release = config[key]['wheels']
            wheels = []
            for filename in release:
                target = work / filename
                shutil.copyfile(kit / key / filename, target)
                wheels.append(od.inspect_wheel(target, release=release))
            prep = od.Prepared(key, work, tuple(wheels), od._installed_versions(),
                               od._pip_command(Path(sys.executable), pip), config[key]['external'])
            manager.pending[key] = prep
            manager.install(prep, accepted=True)
            manager.require(driver.module)
        result['carregamento_na_mesma_sessao'] = True
    if stage == 'remove':
        if not manager.remove(own[0]):
            raise RuntimeError('O driver não foi removido após o processo encerrar.')
        result['remocao'] = True
    if stage in ('verify', 'after-remove'):
        check_vault(manager, user, stage)
        result['historico_e_credencial_preservados'] = True
        expected = own if stage == 'verify' or user == 'DBRELabOther' else own[1:]
        for key in expected:
            manager.require(od.DRIVERS[key].module)
        result['drivers'] = list(expected)
        for key in set(own + other) - set(expected):
            try:
                manager.require(od.DRIVERS[key].module)
            except od.MissingDriver:
                pass
            else:
                raise RuntimeError('Driver fora do perfil apareceu na importação.')
        result['importacao_cruzada_bloqueada'] = True
        sibling = manager.root
        account = Path(os.environ['USERPROFILE'])
        other_root = account.with_name(other_user) / sibling.relative_to(account)
        for path, mode in ((other_root / other[1] / 'manifest.json', 'rb'),
                           (other_root / other[1] / 'manifest.json', 'rb+'),
                           (other_root.parents[1] / 'config.db', 'rb')):
            try:
                with path.open(mode):
                    raise RuntimeError('Um arquivo de outra conta ficou acessível.')
            except PermissionError:
                pass
        result['acesso_cruzado_negado_pelo_windows'] = True
        from keyring.backends.Windows import WinVaultKeyring
        if WinVaultKeyring().get_password(SERVICE, str(other_root.parents[1] / 'config.db')) is not None:
            raise RuntimeError('A chave mestra de outra conta foi localizada no chaveiro do Windows.')
        result['chave_nativa_da_outra_conta_indisponivel'] = True
    result['ok'] = True
    local.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    for lease in manager.leases.values():
        lease.close()


if __name__ == '__main__':
    main()
