"""Flet front-end for consent, download, and installation of optional wheels."""
from __future__ import annotations

import asyncio
import flet as ft

from .optional_drivers import DRIVERS, SYSTEM_CLIENTS, MANAGER, DriverSetupError

def _size(page, width=1040, height=630):
    return (max(280, min(width, (page.width or 1450) - 110)),
            max(240, min(height, (page.height or 920) - 160)))

def open_documents(page, title, docs, summary=''):
    """A separate modal, with complete original documents and a selectable viewer."""
    docs = list(docs) or [('Aviso', 'Nenhum texto local localizado. Consulte a fonte oficial; a licença não foi inferida.')]
    width, height = _size(page)
    choices = ft.Dropdown(label='Documento', value='0', options=[
        ft.DropdownOption(str(i), name) for i, (name, _) in enumerate(docs)], expand=True)
    body = ft.Text(docs[0][1], selectable=True, size=12)
    def changed(_):
        body.value = docs[int(choices.value or '0')][1]
        page.update()
    choices.on_select = changed
    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title),
        content=ft.Container(width=width, height=height, content=ft.Column([
            ft.Text(summary, size=12), ft.Row([choices]),
            ft.Column([body], scroll=ft.ScrollMode.AUTO, expand=True)
        ], expand=True)), actions=[ft.TextButton('Fechar', on_click=lambda _: page.pop_dialog())]))

def _error(exc):
    return str(exc) if isinstance(exc, DriverSetupError) else 'Não foi possível concluir a operação. Confira conexão HTTPS, armazenamento e compatibilidade do Python.'

class DriverPanel:
    def __init__(self, page, manager=MANAGER):
        self.page = page
        self.manager = manager
        self.busy = False
        self.message = ft.Text('Os módulos são instalados no perfil atual. SQLite / SQLCipher fazem parte do núcleo.', size=12)
        self.table = ft.DataTable(columns=[ft.DataColumn(ft.Text(x)) for x in
            ('Componente / SGBD', 'Versão de referência', 'Licença declarada', 'Situação', 'Ações')],
            rows=[], column_spacing=14, data_row_min_height=58, data_row_max_height=130)
        system_links = []
        for title, url in SYSTEM_CLIENTS.items():
            async def visit(_, url=url):
                await ft.UrlLauncher().launch_url(url)
            system_links.append(ft.TextButton(title, icon=ft.Icons.OPEN_IN_NEW, on_click=visit))
        self.view = ft.Column([
            ft.Text('Drivers Python sob demanda', weight=ft.FontWeight.BOLD, size=18),
            ft.Text('O instalador principal não contém estes drivers. O download é feito diretamente do PyPI oficial, por pip isolado. Nenhuma instalação altera o PATH global ou o cofre.'),
            self.message,
            ft.Row([self.table], scroll=ft.ScrollMode.AUTO),
            ft.Divider(),
            ft.Text('Clientes nativos e pré-requisitos', weight=ft.FontWeight.BOLD),
            ft.Text('ODBC 17/18 e o runtime Visual C++ são instaladores oficiais, não wheels Python. Oracle Thick e Firebird exigem cliente compatível; use também a guia Atualizações. Não aceitamos termos nem executamos instaladores de sistema em seu nome.', size=12),
            ft.Row(system_links, wrap=True),
        ], scroll=ft.ScrollMode.AUTO, expand=True)
        self.refresh()

    def refresh(self):
        rows = []
        for key, driver in DRIVERS.items():
            status = self.manager.status(key)
            async def site(_, url=driver.vendor):
                await ft.UrlLauncher().launch_url(url)
            def request(_, key=key):
                self.request(key)
            rows.append(ft.DataRow(cells=[
                ft.DataCell(ft.Column([ft.Text(driver.name, weight=ft.FontWeight.BOLD),
                                      ft.Text(driver.engines, size=11)], tight=True)),
                ft.DataCell(ft.Text(driver.requirement.split('==')[-1])),
                ft.DataCell(ft.Text(driver.license, width=190, size=12)),
                ft.DataCell(ft.Text(status, width=125, size=12)),
                ft.DataCell(ft.Row([
                    ft.IconButton(icon=ft.Icons.DOWNLOAD, tooltip='Obter driver oficial', disabled=self.busy or status != 'Não instalado', on_click=request),
                    ft.IconButton(icon=ft.Icons.OPEN_IN_NEW, tooltip='Fornecedor', on_click=site),
                ]))
            ]))
        import sqlite3
        rows.append(ft.DataRow(cells=[
            ft.DataCell(ft.Text('SQLite / SQLCipher', weight=ft.FontWeight.BOLD)),
            ft.DataCell(ft.Text(sqlite3.sqlite_version)),
            ft.DataCell(ft.Text('SQLite public domain / SQLCipher Community', width=190, size=12)),
            ft.DataCell(ft.Text('Núcleo embarcado')),
            ft.DataCell(ft.Text('Não requer download')),
        ]))
        self.table.rows = rows

    def request(self, key):
        if self.busy or key not in DRIVERS:
            return
        page = self.page
        driver = DRIVERS[key]
        async def prepare(_):
            page.pop_dialog()
            if self.busy:
                return
            self.busy = True
            self.message.value = 'Resolvendo dependências e baixando wheels oficiais...'
            self.refresh()
            page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Preparando ' + driver.name),
                content=ft.Column([ft.ProgressBar(), ft.Text('O auxiliar Python/pip também pode ser obtido no primeiro uso.')], tight=True)))
            try:
                prepared = await asyncio.to_thread(self.manager.prepare, key)
            except Exception as exc:
                page.pop_dialog()
                self.busy = False
                self.message.value = _error(exc)
                self.refresh()
                page.update()
                return
            page.pop_dialog()
            self.review(prepared)
        page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Baixar ' + driver.name + '?'),
            content=ft.Column([
                ft.Text(driver.requirement),
                ft.Text('O download é feito na sua máquina, de fontes oficiais, com validação SHA-256. O primeiro uso pode baixar um auxiliar CPython e pip. Nenhum driver será instalado antes da revisão dos termos.'),
                ft.Text(driver.license, size=12),
            ], tight=True), actions=[
                ft.TextButton('Cancelar', on_click=lambda _: page.pop_dialog()),
                ft.Button('Preparar download', on_click=prepare),
            ]))

    def review(self, prepared):
        page = self.page
        width, height = _size(page, 900, 620)
        docs = [(w.name + ' ' + w.version + ' / ' + name, text)
                for w in prepared.wheels for name, text in w.documents]
        consent = ft.Checkbox(label='Revisei os termos e autorizo a instalação destes pacotes no meu perfil.', value=False)
        start = ft.Button('Instalar', disabled=True)
        def changed(_):
            start.disabled = not consent.value
            page.update()
        consent.on_change = changed
        def cancel(_):
            self.manager.cancel(prepared)
            self.busy = False
            page.pop_dialog()
            self.message.value = 'Preparação cancelada; nenhum módulo foi instalado.'
            self.refresh()
            page.update()
        async def install(_):
            if not consent.value:
                return
            page.pop_dialog()
            self.message.value = 'Instalando wheels verificados...'
            page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Instalação local'),
                content=ft.Column([ft.ProgressBar(), ft.Text('Não feche o aplicativo durante a instalação.')], tight=True)))
            try:
                await asyncio.to_thread(self.manager.install, prepared, accepted=True)
                self.message.value = 'Driver carregado. Volte à conexão e tente novamente, sem reiniciar.'
            except Exception as exc:
                self.message.value = _error(exc)
                self.manager.cancel(prepared)
            finally:
                page.pop_dialog()
                self.busy = False
                self.refresh()
                page.update()
        start.on_click = install
        rows = []
        for wheel in prepared.wheels:
            def show(_, wheel=wheel):
                open_documents(page, wheel.name + ' ' + wheel.version, wheel.documents,
                    wheel.license + ' | SHA-256: ' + wheel.sha256)
            rows.append(ft.Row([ft.Text(wheel.name + ' ' + wheel.version, expand=True),
                                ft.Text(wheel.license, width=240, size=12),
                                ft.TextButton('Ver termos', on_click=show)]))
        page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Revise os termos antes de instalar'),
            content=ft.Container(width=width, height=height, content=ft.Column([
                ft.Text('Os termos pertencem a cada fornecedor. Esta confirmação registra sua decisão local, não substitui um aceite separado exigido pelo fabricante. Se algum termo exigir cadastro ou aceite externo, cancele e conclua esse fluxo oficial antes de prosseguir.'),
                ft.Column(rows, scroll=ft.ScrollMode.AUTO, expand=True),
                ft.TextButton('Todos os documentos', on_click=lambda _: open_documents(page, 'Documentos do download', docs)),
                consent
            ], expand=True)), actions=[ft.TextButton('Cancelar', on_click=cancel), start]))

def open_driver_dialog(page):
    panel = DriverPanel(page)
    width, height = _size(page, 1120, 680)
    def close(_):
        if not panel.busy:
            page.pop_dialog()
    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Drivers Python'),
        content=ft.Container(width=width, height=height, content=panel.view),
        actions=[ft.TextButton('Fechar', on_click=close)]))
