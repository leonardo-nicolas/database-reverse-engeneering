"""Flet front-end for consent, download, and installation of optional wheels."""
from __future__ import annotations

import asyncio
from pathlib import Path, PurePosixPath
from threading import Event
from urllib.parse import urlsplit

import flet as ft

from .optional_drivers import DRIVERS, SYSTEM_CLIENTS, MANAGER, DriverSetupError

def _size(page, width=1040, height=630):
    return (max(280, min(width, (page.width or 1450) - 110)),
            max(240, min(height, (page.height or 920) - 160)))

async def open_https(url):
    if not isinstance(url, str):
        return
    parts = urlsplit(url)
    if parts.scheme == 'https' and parts.hostname and parts.username is None and parts.password is None:
        await ft.UrlLauncher().launch_url(url, mode=ft.LaunchMode.EXTERNAL_APPLICATION)


def open_documents(page, title, docs, summary=''):
    """A separate modal, with complete original documents and a selectable viewer."""
    docs = list(docs) or [('Aviso', 'Nenhum texto local localizado. Consulte a fonte oficial; a licença não foi inferida.')]
    width, height = _size(page)
    choices = ft.Dropdown(label='Documento', value='0', options=[
        ft.DropdownOption(str(i), name) for i, (name, _) in enumerate(docs)], expand=True)
    body = ft.Text(selectable=True, size=12)
    save = ft.TextButton('Salvar documento original')
    feedback = ft.Text(size=12)

    def selected():
        return docs[int(choices.value or '0')]

    def changed(_):
        name, data = selected()
        if isinstance(data, bytes):
            if PurePosixPath(name).suffix.lower() == '.pdf':
                body.value = 'Salve o PDF original para consultá-lo em um leitor de documentos.'
            else:
                encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
                body.value = data.decode(encoding, errors='replace')
        else:
            body.value = data
        save.visible = isinstance(data, bytes)
        feedback.value = ''
        page.update()

    async def save_original(_):
        name, data = selected()
        if not isinstance(data, bytes):
            return
        path = await ft.FilePicker().save_file(file_name=PurePosixPath(name).name, dialog_title='Salvar aviso legal original')
        if path:
            try:
                with Path(path).open('xb') as stream:
                    stream.write(data)
                feedback.value = 'Original salvo.'
            except OSError:
                feedback.value = 'Escolha um novo arquivo em uma pasta gravável.'
            page.update()

    save.on_click = save_original
    choices.on_select = changed
    changed(None)
    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title),
        content=ft.Container(width=width, height=height, content=ft.Column([
            ft.Text(summary, size=12, visible=bool(summary)), ft.Row([choices]),
            ft.Row([save, feedback], wrap=True),
            ft.Column([body], scroll=ft.ScrollMode.AUTO, expand=True)
        ], expand=True)), actions=[ft.TextButton('Fechar', on_click=lambda _: page.pop_dialog())]))

def _error(exc):
    return str(exc) if isinstance(exc, DriverSetupError) else 'Não foi possível concluir a operação. Confira conexão HTTPS, armazenamento e compatibilidade do Python.'

class DriverPanel:
    def __init__(self, page, manager=MANAGER, *, requested=None):
        self.page = page
        self.manager = manager
        self.busy = False
        self.snapshot = {}
        self.message = ft.Text(
            'A conexão precisa de ' + DRIVERS[requested].name + '.' if requested in DRIVERS
            else 'Os módulos são instalados no perfil atual.', size=12)
        self.table = ft.DataTable(columns=[ft.DataColumn(ft.Text(x)) for x in
            ('Componente / SGBD', 'Versão', 'Licença declarada', 'Situação', 'Ações')],
            rows=[], column_spacing=14, data_row_min_height=58, data_row_max_height=130)
        system_links = []
        for title, url in SYSTEM_CLIENTS.items():
            async def visit(_, url=url):
                await open_https(url)
            system_links.append(ft.TextButton(title, icon=ft.Icons.OPEN_IN_NEW, on_click=visit))
        self.view = ft.Column([
            ft.Text('Drivers Python sob demanda', weight=ft.FontWeight.BOLD, size=18),
            ft.Text('Os wheels vêm do PyPI oficial e são instalados offline no perfil atual.'),
            self.message,
            ft.Row([self.table], scroll=ft.ScrollMode.AUTO),
            ft.Divider(),
            ft.Text('Clientes nativos e pré-requisitos', weight=ft.FontWeight.BOLD),
            ft.Text('ODBC 17/18 e o runtime Visual C++ são instaladores oficiais, não wheels Python. Oracle Thick e Firebird exigem cliente compatível; use também a guia Atualizações. Não aceitamos termos nem executamos instaladores de sistema em seu nome.', size=12),
            ft.Row(system_links, wrap=True),
        ], scroll=ft.ScrollMode.AUTO, expand=True)
        self.refresh()

    async def load(self):
        self.snapshot = await asyncio.to_thread(self.manager.snapshot)
        self.refresh()
        self.page.update()

    def refresh(self):
        rows = []
        for key, driver in DRIVERS.items():
            status, version, managed = self.snapshot.get(key, ('Verificando…', '', False))
            async def site(_, url=driver.vendor):
                await open_https(url)
            def request(_, key=key):
                self.request(key)
            def remove(_, key=key):
                self.confirm_removal(key)
            def diagnose(_, key=key):
                self.message.value = self.manager.activation_errors.get(
                    key, 'Confira a versão e a arquitetura do cliente nativo. Para reparar, remova e obtenha novamente o driver.')
                self.page.update()
            rows.append(ft.DataRow(cells=[
                ft.DataCell(ft.Column([ft.Text(driver.name, weight=ft.FontWeight.BOLD),
                                      ft.Text(driver.engines, size=11)], tight=True)),
                ft.DataCell(ft.Text(version or driver.requirement.split('==')[-1])),
                ft.DataCell(ft.Text(driver.license, width=190, size=12)),
                ft.DataCell(ft.Text(status, width=125, size=12)),
                ft.DataCell(ft.Row([
                    ft.IconButton(icon=ft.Icons.DOWNLOAD, tooltip='Obter driver oficial', disabled=self.busy or status != 'Não instalado', on_click=request),
                    ft.IconButton(icon=ft.Icons.INFO_OUTLINE, tooltip='Diagnóstico', visible=status in
                                  ('Diagnóstico necessário', 'Instalado; importação falhou'), on_click=diagnose),
                    ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, tooltip='Remover para liberar espaço ou reinstalar',
                                  visible=managed, disabled=self.busy or status == 'Reinício pendente', on_click=remove),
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

    def confirm_removal(self, key):
        page = self.page

        async def remove(_):
            page.pop_dialog()
            self.busy = True
            try:
                removed = await asyncio.to_thread(self.manager.remove, key)
                self.message.value = ('Componente removido. Use Obter driver oficial para reinstalar.'
                                      if removed else 'Remoção agendada. Feche todas as instâncias do DBRE e abra novamente.')
            except Exception as exc:
                self.message.value = _error(exc)
            finally:
                self.busy = False
                await self.load()

        page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Remover ' + DRIVERS[key].name + '?'),
            content=ft.Text('Se o módulo estiver em uso, a remoção será concluída depois que todas as instâncias forem fechadas.'),
            actions=[ft.TextButton('Cancelar', on_click=lambda _: page.pop_dialog()), ft.Button('Remover', on_click=remove)]))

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
            cancellation = Event()
            def cancel_download(_):
                cancellation.set()
                progress.actions[0].disabled = True
                page.update()
            progress = ft.AlertDialog(modal=True, title=ft.Text('Preparando ' + driver.name),
                content=ft.Column([ft.ProgressBar(), ft.Text('Validando os wheels e os avisos do fornecedor.')], tight=True),
                actions=[ft.TextButton('Cancelar download', on_click=cancel_download)])
            page.show_dialog(progress)
            try:
                prepared = await asyncio.to_thread(self.manager.prepare, key, cancel=cancellation)
            except Exception as exc:
                page.pop_dialog()
                self.busy = False
                self.message.value = _error(exc)
                await self.load()
                return
            page.pop_dialog()
            if cancellation.is_set():
                await asyncio.to_thread(self.manager.cancel, prepared)
                self.busy = False
                self.message.value = 'Preparação cancelada.'
                await self.load()
                return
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
        async def cancel(_):
            page.pop_dialog()
            await asyncio.to_thread(self.manager.cancel, prepared)
            self.busy = False
            self.message.value = 'Preparação cancelada; nenhum módulo foi instalado.'
            await self.load()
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
                await asyncio.to_thread(self.manager.cancel, prepared)
            finally:
                page.pop_dialog()
                self.busy = False
                await self.load()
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

def open_driver_dialog(page, key=None):
    panel = DriverPanel(page, requested=key)
    width, height = _size(page, 1120, 680)
    def close(_):
        if not panel.busy:
            page.pop_dialog()
    actions = [ft.TextButton('Fechar', on_click=close)]
    if key in DRIVERS:
        actions.append(ft.Button('Obter ' + DRIVERS[key].name, on_click=lambda _: panel.request(key)))
    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Drivers Python'),
        content=ft.Container(width=width, height=height, content=panel.view),
        actions=actions))
    if hasattr(page, 'run_task'):
        page.run_task(panel.load)
