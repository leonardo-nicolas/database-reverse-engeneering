"""Exercita o gerenciador de conexões com Flet e um cofre Windows descartável."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from importlib.metadata import version
import json
import os
from pathlib import Path
from unittest.mock import patch

import flet as ft

import app
from dbre.model import Profile
from dbre.settings import Vault, _native_backend

from .apoio import Blocked, Report, case_dir, check, child, make_root, parse_child
from .validar_cofre_nativo import LabCredential, secret_values
from .validar_offline import (
    Offline, _replay_context, activate, event, find, forbidden, input_below, last_dialog, sqlite_fixture,
    verify_suggestions, walk,
)

LABELS = {'database': 'Análise · São João', 'ssh': 'Salto · São João', 'proxy': 'Proxy · São João'}
HISTORY = 'Conexões bem-sucedidas (selecione para preencher)'


class Histories(Offline):
    def __init__(self, report):
        super().__init__(report, key_mode='native')

    def settings(self, page):
        _replay_context.get().dispatch(page.appbar.actions[0], 'click')
        editor = last_dialog(page)
        tabs = next(node for node in walk(editor) if isinstance(node, ft.Tabs))
        bar, pages = tabs.content.controls
        check([tab.label for tab in bar.tabs] == ['Geral', 'Prompt IA', 'Conexões salvas', 'Atualizações', 'Drivers Python', 'Backup'],
              'Guias de Configurações ausentes ou fora da ordem.')
        _replay_context.get().session.apply_patch(tabs._i, {'selected_index': 2})
        check(tabs.selected_index == 2, 'Seleção de guia Flet não refletida.')
        return editor, pages.controls[2]

    def rename(self, page, manager, domain):
        event(find(manager, label='Categoria'), domain, select=True)
        activate(manager, 'Renomear')
        dialog = last_dialog(page)
        event(find(dialog, label='Nome amigável'), LABELS[domain])
        activate(dialog, 'Salvar nome')
        check(any(isinstance(node, ft.Text) and node.value == LABELS[domain] for node in walk(manager)),
              'Novo nome não apareceu após salvar.')

    def labels_in_autocomplete(self):
        with self.page(dispatch=True) as page:
            editor, manager = self.settings(page)
            buttons = [node for node in walk(manager) if isinstance(node, (ft.Button, ft.TextButton))]
            check(all(node.content.value in {'Renomear', 'Excluir'} if isinstance(node.content, ft.Text)
                      else node.content in {'Renomear', 'Excluir'} for node in buttons),
                  'O gerenciador expôs uma ação de cadastro ou clonagem.')
            for domain in LABELS:
                self.rename(page, manager, domain)
            for control in walk(manager):
                if isinstance(control, ft.Text):
                    check(not any(value in (control.value or '') for value in secret_values(self.data)),
                          'Gerenciador exibiu marcador de segredo.')
            activate(editor, 'Cancelar')
            history = find(page.controls, label=HISTORY)
            host = input_below(page.controls, 'Servidor / IP')
            option = next(opt for opt in history.options if LABELS['database'] in opt.text)
            check(any(item.value == option.text and LABELS['database'].casefold() in item.key.casefold()
                      for item in host.suggestions), 'O filtro do cliente Flet não encontra o alias do banco.')
            remember = self.remember_control(page)
            event(remember, False)
            event(host, option.text, select=True)
            check(host.value == self.data['profile']['host'] and not find(page.controls, label='Senha').value,
                  'Alias do banco não aplicou metadados ou preencheu senha com Lembrar desmarcado.')
            event(remember, True)
            event(host, option.text, select=True)
            check(find(page.controls, label='Senha').value == self.data['profile']['password'],
                  'Alias do banco não recuperou a senha da identidade selecionada.')
            activate(page.controls, 'SSH / Proxy (múltiplos saltos)')
            route = last_dialog(page)
            hop = self.ssh_fields(route)
            proxy_host = input_below(route, 'Host/IP do proxy')
            verify_suggestions((host, hop.host, proxy_host), secret_values(self.data))
            for control, domain in ((hop.host, 'ssh'), (proxy_host, 'proxy')):
                suggestion = next(item.value for item in control.suggestions if LABELS[domain] in item.value
                                  and LABELS[domain].casefold() in item.key.casefold())
                event(control, suggestion, select=True)
            check(hop.passphrase.value == self.data['profile']['ssh_hops'][0]['key_passphrase']
                  and not hop.password.value
                  and find(route, label='Senha do proxy').value == self.data['profile']['proxy']['password'],
                  'A seleção recuperou um segredo fora do domínio ou método escolhido.')
        return 'Três nomes Unicode atualizados por callback Flet, autocomplete imediato e recuperação por identidade.'

    def restart(self):
        result = child(__name__ if __name__ != '__main__' else 'homologacao_local.validar_historicos_salvos',
                       '--worker', self.root, self.ui_directory.name)
        response = parse_child(result)
        check(result.returncode == 0 and response.get('pid') != os.getpid()
              and response.get('names') == LABELS, 'Nomes divergiram ao abrir em outro Python pelo WinVault.')
        with self.page(dispatch=True) as page:
            options = find(page.controls, label=HISTORY).options
            check(any(LABELS['database'] in option.text for option in options),
                  'Nome não reapareceu ao reconstruir a sessão Flet.')
        return 'Novo processo Python abriu o mesmo SQLCipher em modo somente leitura com a credencial nativa de teste.'

    def delete_with_confirmation(self):
        with self.page(dispatch=True) as page:
            editor, manager = self.settings(page)
            history = find(page.controls, label=HISTORY)
            for domain in ('ssh', 'proxy', 'database'):
                event(find(manager, label='Categoria'), domain, select=True)
                activate(manager, 'Excluir')
                confirmation = last_dialog(page)
                check(LABELS[domain] in confirmation.content.value, 'Confirmação não identifica o registro.')
                activate(confirmation, 'Não')
                with closing(self.ui_vault()) as vault:
                    check(len(vault.saved_connections(domain)) == 1, 'Cancelar excluiu o registro.')
                activate(manager, 'Excluir')
                activate(last_dialog(page), 'Sim')
                with closing(self.ui_vault()) as vault:
                    check(not vault.saved_connections(domain), 'O registro confirmado continuou no histórico.')
                    if domain != 'database':
                        row, = vault.profiles()
                        route = row['ssh_hops'][0] if domain == 'ssh' else row['proxy']
                        original = self.data['profile']['ssh_hops'][0] if domain == 'ssh' else self.data['profile']['proxy']
                        check(route['host'] == original['host'] and route['user'] == original['user']
                              and not route.get('password') and not route.get('key_passphrase')
                              and row['password'] == self.data['profile']['password'],
                              'A cópia de credencial persistida manteve segredo ou perdeu a rota técnica.')
                    else:
                        check(vault.get('last_connection_id') is None, 'Último perfil ainda aponta para item excluído.')
            activate(editor, 'Cancelar')
            check(not history.options, 'O seletor ainda mostrou o registro apagado.')
        return 'Não/Sim em três domínios, limpeza de segredos embutidos e ajuste da última conexão.'

    def successfully_authenticated_only(self):
        sqlite_fixture(self.path)
        with self.page(dispatch=True) as page:
            event(find(page.controls, label='SGBD'), 'sqlite', select=True)
            sqlite_path = input_below(page.controls, 'Arquivo SQLite')
            event(sqlite_path, str(self.path))
            event(find(page.controls, label='SQLite criptografado via SQLCipher'), True)
            activate(page.controls, 'Conectar ao banco')
            with closing(self.ui_vault()) as vault:
                check(not vault.saved_connections('database'), 'Falha de abertura criou histórico.')
            event(find(page.controls, label='SQLite criptografado via SQLCipher'), False)
            self.remember_control(page).value = True
            activate(page.controls, 'Conectar ao banco')
            with closing(self.ui_vault()) as vault:
                rows = vault.saved_connections('database')
                check(len(rows) == 1 and rows[0]['database'] == str(self.path), 'Abertura válida não foi registrada.')
            editor, manager = self.settings(page)
            activate(manager, 'Excluir')
            activate(last_dialog(page), 'Sim')
            activate(editor, 'Cancelar')
            activate(page.controls, 'Consultar')
            check(any(isinstance(node, ft.Text) and (node.value or '').startswith('Concluído: ')
                      for node in walk(page.controls)), 'O inventário deixou de funcionar após excluir o histórico.')
            with closing(self.ui_vault()) as vault:
                check(not vault.saved_connections('database'), 'Sessão aberta recriou o perfil sem novo login.')
        return 'Falha real de abertura não cadastrou histórico. SQLite válido cadastrou e o inventário seguiu ativo após exclusão.'


async def desktop(suite):
    suite.prepare_ui()
    with closing(suite.ui_vault()) as vault:
        for domain, label in LABELS.items():
            row, = vault.saved_connections(domain)
            vault.rename_saved_connection(domain, row['id'], label)
    cache = next((Path.home() / '.flet' / 'client' / f'flet-desktop-{flavor}-{version("flet")}' / 'flet'
                  for flavor in ('full', 'light')
                  if (Path.home() / '.flet' / 'client' / f'flet-desktop-{flavor}-{version("flet")}'
                      / 'flet' / 'flet.exe').is_file()), None)
    if cache is None:
        raise Blocked('Cliente Flet desktop indisponível no cache da máquina.')
    page_opened = asyncio.Event()
    opened = []

    def open_vault():
        vault = suite.ui_vault()
        opened.append(vault)
        return vault

    async def target(page):
        app.main(page)
        page.title = 'Conexões salvas QA ' + suite.root.name[-8:]
        page.appbar.actions[0].on_click(None)
        tabs = next(node for node in walk(last_dialog(page)) if isinstance(node, ft.Tabs))
        tabs.selected_index = 2
        page.update()
        page_opened.set()

    config = {'FLET_VIEW_PATH': str(cache), 'FLET_SERVER_IP': '127.0.0.1', 'FLET_SERVER_PORT': '0',
              'FLET_FORCE_WEB_SERVER': 'false'}
    try:
        with patch.dict(os.environ, config), patch.multiple(
                app, Vault=open_vault, connect=forbidden, discover_databases=forbidden,
                probe_ssh_hop=forbidden, probe_proxy=forbidden):
            try:
                await asyncio.wait_for(ft.run_async(target, host='127.0.0.1', view=ft.AppView.FLET_APP), timeout=120)
            except TimeoutError:
                pass
    finally:
        for vault in opened:
            vault.close()
    check(page_opened.is_set(), 'O cliente gráfico não abriu uma sessão.')
    return 'Cliente desktop Flet abriu uma sessão local com registros sintéticos e credencial nativa temporária.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--visual', action='store_true')
    parser.add_argument('--worker', nargs=2, metavar=('ROOT', 'CASE'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        directory = case_dir(Path(args.worker[0]), args.worker[1], create=False)
        backend = LabCredential(directory, _native_backend(), read_only=True)
        with closing(Vault(directory, backend=backend, read_only=True)) as vault:
            names = {domain: vault.saved_connections(domain)[0]['label'] for domain in LABELS}
        print(json.dumps({'pid': os.getpid(), 'names': names}, ensure_ascii=True))
        return 0
    report = Report('historicos-visual' if args.visual else 'historicos-salvos', make_root())
    suite = Histories(report)
    try:
        if args.visual:
            print('Título da janela: Conexões salvas QA ' + report.root.name[-8:], flush=True)
            report.run('H05 Janela desktop', 'REAL', lambda: asyncio.run(desktop(suite)))
        else:
            for name, scenario in (
                    ('H01 Renomear e autocomplete', suite.labels_in_autocomplete),
                    ('H02 Persistência em outro processo', suite.restart),
                    ('H03 Confirmação, referências e exclusão', suite.delete_with_confirmation),
                    ('H04 Cadastro condicionado e sessão', suite.successfully_authenticated_only)):
                report.run(name, 'REAL (Flet Session, SQLCipher, WinVaultKeyring de laboratório)', scenario)
    finally:
        suite.cleanup_ui()
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
