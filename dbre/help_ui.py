"""Ajuda, licenças de terceiros e Sobre, em diálogo independente."""
from __future__ import annotations

import asyncio
import flet as ft

from .app_info import APP_TITLE, APP_TITLE_EN, ASSETS_DIR, app_version
from .driver_ui import _size, open_documents, open_https
from .legal_info import REPOSITORY, APACHE_URL, inventory, project_license, project_notices

async def open_help(page, native_root=None):
    width, height = _size(page, 1150, 720)
    async def open_repo(_):
        await open_https(REPOSITORY)
    async def open_license(_):
        await open_https(APACHE_URL)

    async def open_help_link(event):
        await open_https(event.data)

    try:
        help_text = (ASSETS_DIR / 'AJUDA.md').read_text(encoding='utf-8')
    except OSError:
        help_text = 'O manual local está indisponível nesta instalação. Consulte o repositório na guia Sobre.'
    help_page = ft.Column([ft.Markdown(value=help_text, selectable=True,
        extension_set=ft.MarkdownExtensionSet.GITHUB_FLAVORED, auto_follow_links=False,
        on_tap_link=open_help_link)],
        scroll=ft.ScrollMode.AUTO, expand=True)
    status = ft.Text('Lendo avisos legais locais...', size=12)
    search = ft.TextField(label='Filtrar componentes, versão, origem ou licença', expand=True)
    rows = ft.DataTable(columns=[ft.DataColumn(ft.Text(x)) for x in
        ('Componente', 'Versão', 'Origem', 'Licença', 'Situação', 'Ações')],
        rows=[], column_spacing=12, data_row_min_height=56, data_row_max_height=125)
    # Paginate so even hundreds of Flutter notices do not flood the UI tree.
    current = []
    index = 0
    per_page = 15
    counter = ft.Text('0 / 0', size=12)
    prev = ft.IconButton(icon=ft.Icons.CHEVRON_LEFT, tooltip='Página anterior')
    nxt = ft.IconButton(icon=ft.Icons.CHEVRON_RIGHT, tooltip='Próxima página')
    def render(reset=False):
        nonlocal index
        if reset:
            index = 0
        term = (search.value or '').casefold()
        filtered = [c for c in current if term in ' '.join((c.name, c.version, c.origin, c.license, c.status)).casefold()]
        pages = max(1, (len(filtered) + per_page - 1) // per_page)
        index = min(index, pages - 1)
        result = []
        for comp in filtered[index * per_page:(index + 1) * per_page]:
            def show(_, comp=comp):
                open_documents(page, comp.name, comp.documents, comp.version + ' | ' + comp.origin + ' | ' + comp.license)
            async def site(_, url=comp.url):
                if url:
                    await open_https(url)
            result.append(ft.DataRow(cells=[
                ft.DataCell(ft.Text(comp.name, width=185, weight=ft.FontWeight.BOLD)),
                ft.DataCell(ft.Text(comp.version, width=105, size=12)),
                ft.DataCell(ft.Text(comp.origin, width=135, size=12)),
                ft.DataCell(ft.Text(comp.license, width=145, size=12)),
                ft.DataCell(ft.Text(comp.status, width=105, size=12)),
                ft.DataCell(ft.Row([
                    ft.TextButton('Textos (' + str(len(comp.documents)) + ')', on_click=show),
                    ft.IconButton(icon=ft.Icons.OPEN_IN_NEW, tooltip='Fonte oficial', disabled=not comp.url, on_click=site),
                ]))
            ]))
        rows.rows = result
        counter.value = str(index + 1) + ' / ' + str(pages) + ' · ' + str(len(filtered)) + ' componentes'
        prev.disabled = index == 0
        nxt.disabled = index >= pages - 1
        page.update()
    def move(delta):
        nonlocal index
        index = max(0, index + delta)
        render()
    prev.on_click = lambda _: move(-1)
    nxt.on_click = lambda _: move(1)
    search.on_change = lambda _: render(True)
    async def refresh(_):
        status.value = 'Lendo componentes instalados...'
        page.update()
        try:
            components, warning = await asyncio.to_thread(inventory, native_root)
            current[:] = components
            status.value = warning or 'Inventário local. Avisos ausentes são indicados; referências históricas não certificam a versão atual.'
            render(True)
        except Exception:
            status.value = 'Não foi possível completar o inventário local. Consulte o acervo de licenças.'
            page.update()
    legal_page = ft.Column([
        ft.Text('Licenças, copyrights, disclaimers e avisos de terceiros', weight=ft.FontWeight.BOLD),
        ft.Text('O inventário separa bibliotecas presentes, drivers obtidos por usuário, clientes externos e referências da auditoria. A presença de texto não constitui autorização de redistribuição.', size=12),
        ft.Row([search, ft.IconButton(icon=ft.Icons.REFRESH, tooltip='Atualizar inventário', on_click=refresh)]),
        status, ft.Row([prev, counter, nxt]),
        ft.Row([rows], scroll=ft.ScrollMode.AUTO),
    ], scroll=ft.ScrollMode.AUTO, expand=True)
    license_label, license_text = project_license()
    about = ft.Column([
        ft.Image(src='icon.png', width=100, height=100),
        ft.Text(APP_TITLE, size=24, weight=ft.FontWeight.BOLD),
        ft.Text(APP_TITLE_EN, size=16),
        ft.Text('DBRE · Versão ' + app_version()),
        ft.Text('Desenvolvimento: Leonardo Nicolas'),
        ft.Divider(),
        ft.Text('Código-fonte e licenciamento', size=18, weight=ft.FontWeight.BOLD),
        ft.Text(license_label),
        ft.Text('O código original do DBRE é licenciado sob Apache-2.0. Os componentes de terceiros mantêm seus próprios termos. A redistribuição do instalador exige autorização específica.'),
        ft.Row([
            ft.Button('Repositório GitHub', icon=ft.Icons.OPEN_IN_NEW, on_click=open_repo),
            ft.TextButton('Apache-2.0 — texto oficial', on_click=open_license),
            ft.TextButton('Informações da licença principal', on_click=lambda _: open_documents(page, 'Licença do DBRE', [(license_label, license_text), *project_notices()])),
        ], wrap=True),
        ft.Divider(),
        ft.Text('SQLCipher Community utiliza tecnologia da Zetetic LLC. Consulte os avisos originais na guia Licenças de terceiros.', size=12),
    ], scroll=ft.ScrollMode.AUTO, expand=True)
    tabs = ft.Tabs(length=3, content=ft.Column([
        ft.TabBar([ft.Tab(label=x) for x in ('Ajuda', 'Licenças de terceiros', 'Sobre')]),
        ft.TabBarView([help_page, legal_page, about], expand=True),
    ], spacing=12))
    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('Ajuda e informações'),
        content=ft.Container(width=width, height=height, content=tabs),
        actions=[ft.TextButton('Fechar', on_click=lambda _: page.pop_dialog())]))
    await refresh(None)
