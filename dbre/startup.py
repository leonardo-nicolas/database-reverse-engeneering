"""Primeiro quadro do Flet, progresso da inicialização e diagnóstico seguro."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
from time import perf_counter
from traceback import walk_tb

import flet as ft

from .app_info import APP_TITLE, ASSETS_DIR, SERVICE, WINDOW_ICON, app_version

BACKGROUND = '#101827'
LOG_NAME = 'inicializacao.log'
LOG_FOLDER = 'PosInstalacao'


def _write_boot_log(lines: list[str], path: Path | None) -> None:
    from logging import Formatter, LogRecord
    from logging.handlers import RotatingFileHandler

    try:
        if path is None:
            from platformdirs import user_config_dir

            path = Path(user_config_dir(SERVICE, appauthor=False)) / LOG_FOLDER / LOG_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=512 * 1024, backupCount=2, encoding='utf-8')
        try:
            handler.setFormatter(Formatter('%(message)s'))
            record = LogRecord('dbre.startup', 20, '', 0, '\n'.join(lines), (), None)
            handler.handle(record)
        finally:
            handler.close()
    except OSError:
        # Pasta sem acesso não impede a abertura da interface.
        import sys

        if sys.stderr is not None:
            print('\n'.join(lines), file=sys.stderr)


class StartupStatus:
    def __init__(self, page: ft.Page, started_at: float):
        self.page = page
        self.started_at = started_at
        self.lines = [f'=== Boot {datetime.now(timezone.utc).isoformat(timespec="seconds")} ===']
        self.phase = ''
        self.message = ft.Text(size=19, weight=ft.FontWeight.W_600, color='#F4F7FD',
                               text_align=ft.TextAlign.CENTER)
        self.detail = ft.Text(size=13, color='#BAC8DB', text_align=ft.TextAlign.CENTER,
                              selectable=True, visible=False)
        self.version = ft.Text(size=12, color='#A1B2C9', visible=False)
        self.spinner = ft.ProgressRing(width=30, height=30, stroke_width=3, color='#7DD3FC',
                                       semantics_label='Carregando aplicação')
        self.error_icon = ft.Icon(ft.Icons.ERROR_OUTLINE, size=32, color='#FFAA9D', visible=False)
        logo = ft.Image(
            src='database.png', width=62, height=62, semantics_label='Ícone do Assistente',
            error_content=ft.Icon(ft.Icons.STORAGE_ROUNDED, color='#7DD3FC', size=54),
        )
        card = ft.Container(
            width=504, bgcolor='#192637', border=ft.Border.all(1, '#2E4158'), border_radius=24,
            padding=ft.Padding.symmetric(vertical=36, horizontal=34),
            content=ft.Column(
                [
                    logo,
                    ft.Text(APP_TITLE, size=26, weight=ft.FontWeight.BOLD, color='#F4F7FD',
                            text_align=ft.TextAlign.CENTER),
                    ft.Container(height=4),
                    self.spinner,
                    self.error_icon,
                    self.message,
                    self.detail,
                    ft.Container(height=3),
                    self.version,
                ],
                tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=13,
            ),
        )
        self.view = ft.Container(expand=True, padding=20, alignment=ft.Alignment.CENTER, content=card)

    def _mount(self) -> None:
        self.page.title = APP_TITLE
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.bgcolor = BACKGROUND
        self.page.padding = 0
        self.page.scroll = None
        self.page.appbar = None
        self.page.controls[:] = [self.view]

    def show(self) -> None:
        self.page.window.width = 1450
        self.page.window.height = 920
        self.page.window.icon = WINDOW_ICON
        self._mount()
        self.page.window.visible = True
        self.update_startup_status('Iniciando aplicação...')

    def _record(self, message: str) -> None:
        self.lines.append(f'{perf_counter() - self.started_at:7.3f} s | {message}')

    def update_startup_status(self, title: str, detail: str | None = None) -> None:
        """Publica a etapa na UI. Recebe somente mensagens fixas do aplicativo."""
        self.phase = title
        self.message.value = title
        self.detail.value = detail or ''
        self.detail.visible = bool(detail)
        self.page.update()
        self._record(f'{title} {detail}' if detail else title)

    def set_version(self, version: str) -> None:
        self.version.value = f'Versão {version}' if version != 'Desconhecida' else 'Versão indisponível'
        self.version.visible = True
        self._record(self.version.value)

    def fail(self, exc: Exception) -> None:
        # Diagnóstico estrutural sem mensagem bruta, argumentos nem variáveis locais.
        kind = type(exc).__name__
        frames = [f'{Path(frame.f_code.co_filename).name}:{line} em {frame.f_code.co_name}'
                  for frame, line in walk_tb(exc.__traceback__)]
        self._record(f'ERRO | {self.phase} | {kind}')
        self.lines.extend(f'          {frame}' for frame in frames)
        source = f' · {frames[-1]}' if frames else ''
        self.spinner.visible = False
        self.error_icon.visible = True
        self.message.value = 'Não foi possível iniciar o Assistente.'
        self.detail.value = (f'{self.phase} ({kind}{source})\n'
                             f'Diagnóstico em {LOG_FOLDER}/{LOG_NAME}.')
        self.detail.visible = True
        self._mount()
        self.page.update()

    async def finish(self, succeeded: bool, log_path: Path | None) -> None:
        self._record('Inicialização concluída.' if succeeded else 'Inicialização interrompida.')
        elapsed = perf_counter() - self.started_at
        self.lines.append(f'Tempo total de boot = {elapsed:.3f} s')
        await asyncio.to_thread(_write_boot_log, self.lines, log_path)


async def boot(page: ft.Page, *, started_at: float | None = None,
               log_path: Path | None = None) -> None:
    status = StartupStatus(page, perf_counter() if started_at is None else started_at)
    status.show()
    prepared = None
    succeeded = False
    try:
        # O primeiro update já foi enfileirado para o cliente desktop.
        await asyncio.sleep(0)
        status.update_startup_status('Lendo metadados da aplicação...')
        status.set_version(await asyncio.to_thread(app_version))
        status.update_startup_status('Carregando componentes da aplicação...')
        ui = await asyncio.to_thread(import_module, 'app')
        loop = asyncio.get_running_loop()

        def report(title: str, detail: str | None = None) -> None:
            loop.call_soon_threadsafe(status.update_startup_status, title, detail)

        prepared = await asyncio.to_thread(ui.prepare_main, report)
        status.update_startup_status('Montando interface principal...')
        await asyncio.sleep(0)
        ui.main(page, prepared)
        succeeded = True
    except Exception as exc:
        status.fail(exc)
        if prepared is not None and prepared.vault is not None:
            try:
                await asyncio.to_thread(prepared.vault.close)
            except Exception as close_error:
                status._record(f'Falha ao fechar o cofre | {type(close_error).__name__}')
    finally:
        await status.finish(succeeded, log_path)


def run_desktop(*, started_at: float | None = None) -> None:
    started_at = perf_counter() if started_at is None else started_at
    async def desktop_main(page: ft.Page) -> None:
        await boot(page, started_at=started_at)

    ft.run(desktop_main, view=ft.AppView.FLET_APP_HIDDEN, assets_dir=str(ASSETS_DIR))
