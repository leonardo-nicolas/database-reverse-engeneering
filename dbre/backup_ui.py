"""Guia Backup das Configurações no Flet desktop."""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path
from threading import Event

import flet as ft

from .backup_format import EXTENSION, IMPORT_EXTENSIONS, MAX_BODY, MAX_PROMPTS, MAX_TITLE, VERSION, BackupData, BackupError, PublicPrompt, encode_backup, validate_prompt
from .portable_backup import PortableBackup

_PREFERENCES = {
    'engine': 'SGBD inicial', 'theme': 'Tema da interface', 'grid_page_size': 'Registros por página',
    'host': 'Host/IP inicial', 'output': 'Diretório padrão de exportação',
    'cache': 'Guardar metadados no cofre',
    'restore_last_connection': 'Preencher última conexão ao abrir (sem conectar)',
}
_LOCAL_PREFERENCES = frozenset({'host', 'output'})
_STATES = {'new': 'Novo', 'duplicate': 'Duplicado', 'conflict': 'Conflito', 'rejected': 'Rejeitado'}


def _preference_text(name, value) -> str:
    label = _PREFERENCES[name]
    if name == 'theme':
        value = {'light': 'Claro', 'dark': 'Escuro'}[value]
    if type(value) is bool:
        value = 'Sim' if value else 'Não'
    return f'{label} · {value}'


class BackupPanel:
    def __init__(self, page: ft.Page, vault, on_restored, prompts_dirty):
        self.page = page
        self.service = PortableBackup(vault)
        self.on_restored = on_restored
        self.prompts_dirty = prompts_dirty
        self.enabled = bool(vault and getattr(vault, 'backup_writable', False))
        self.cancel: Event | None = None
        self.status = ft.Text('Selecione apenas informações que podem ser compartilhadas.'
                              if self.enabled else 'Abra um cofre autenticado e gravável para usar o backup.',
                              size=13, color=ft.Colors.ON_SURFACE_VARIANT)
        self.progress = ft.ProgressBar(width=150, visible=False,
                                       semantics_label='Operação de backup')
        self.abort = ft.TextButton('Cancelar operação', visible=False, on_click=self._abort)
        self.generate = ft.Button('Gerar backup', icon=ft.Icons.DOWNLOAD, disabled=not self.enabled,
                                  on_click=self._prepare_export)
        self.analyze = ft.Button('Analisar arquivo', icon=ft.Icons.FIND_IN_PAGE, disabled=not self.enabled,
                                 on_click=self._analyze)
        self.review = ft.Column(spacing=9)
        self.view = ft.Column(
            [ft.Text('Backup portátil', size=20, weight=ft.FontWeight.W_600),
             ft.Text('Leve preferências públicas e prompts revisados para outro dispositivo. '
                     'Configure as conexões, credenciais e bibliotecas locais novamente no destino.'),
             ft.Row([self.generate, self.analyze], wrap=True),
             ft.Row([self.progress, ft.Container(content=self.status, expand=True), self.abort]),
             self.review],
            scroll=ft.ScrollMode.AUTO, spacing=12,
        )

    @property
    def busy(self) -> bool:
        return self.cancel is not None

    def _message(self, text):
        self.status.value = text
        self.page.update()

    def _abort(self, _):
        if self.cancel is not None:
            self.cancel.set()
            self.abort.disabled = True
            self._message('Cancelando operação...')

    def _notice(self, title, message):
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text(title), content=ft.Text(message, selectable=True),
            actions=[ft.TextButton('OK', on_click=lambda _: self.page.pop_dialog())],
        ))

    def _export_success(self, result, omitted, review):
        def count_row(label, exported, excluded, *, header=False):
            weight = ft.FontWeight.W_600 if header else ft.FontWeight.NORMAL
            color = ft.Colors.ON_SURFACE_VARIANT if header else ft.Colors.ON_SURFACE
            return ft.Row([
                ft.Text(label, expand=True, weight=weight, color=color),
                ft.Text(str(exported), width=92, text_align=ft.TextAlign.RIGHT, weight=weight, color=color),
                ft.Text(str(excluded), width=100, text_align=ft.TextAlign.RIGHT, weight=weight, color=color),
            ], spacing=8)

        rows = [
            count_row('Categoria', 'Exportados', 'Não incluídos', header=True),
            ft.Divider(height=1),
            count_row('Preferências', result.preferences, omitted[0]),
            count_row('Sugestões ODBC', result.odbc_drivers, omitted[1]),
            count_row('Prompts', result.prompts, omitted[2]),
        ]
        if any(omitted):
            rows.append(ft.Text(
                'Os itens não incluídos correspondem à seleção revisada; prompts duplicados também podem ser omitidos.',
                size=12, color=ft.Colors.ON_SURFACE_VARIANT))
        else:
            rows.append(ft.Text('Todos os itens elegíveis da revisão foram incluídos.',
                                size=12, color=ft.Colors.ON_SURFACE_VARIANT))

        content = ft.Container(width=440, content=ft.Column([
            ft.Text('O arquivo foi gravado e sua integridade verificada.'),
            ft.Container(
                content=ft.Column(rows, spacing=9, tight=True),
                padding=12, border_radius=8, bgcolor=ft.Colors.SURFACE_CONTAINER,
            ),
            ft.Text('Diagnóstico das preferências', weight=ft.FontWeight.W_600),
            ft.Text(f'Sem registro no cofre: {len(review.missing_preferences)}'),
            ft.Text(f'Com valores incompatíveis: {len(review.invalid_preferences)}'),
        ], spacing=10, tight=True))
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text('Backup exportado com sucesso'), content=content,
            actions=[ft.TextButton('OK', on_click=lambda _: self.page.pop_dialog())],
        ))

    async def _perform(self, title, work, *, progress_dialog=False):
        if self.busy or not self.enabled:
            return None
        cancel = Event()
        self.cancel = cancel
        self.generate.disabled = self.analyze.disabled = True
        self.progress.visible = self.abort.visible = True
        self.review.disabled = True
        self._message(title)
        opened = False
        try:
            if progress_dialog:
                self.page.show_dialog(ft.AlertDialog(
                    modal=True, title=ft.Text(title),
                    content=ft.Column([ft.ProgressBar(width=280),
                                       ft.Text('Aguarde. O arquivo está sendo validado; não feche o DBRE.')],
                                      tight=True),
                    actions=[ft.TextButton('Cancelar', on_click=self._abort)],
                ))
                opened = True
            return await work(cancel)
        except BackupError as exc:
            self.status.value = f'{exc} [{exc.code}]'
        except asyncio.CancelledError:
            cancel.set()
            raise
        except Exception as exc:
            self.status.value = f'Não foi possível concluir a operação de backup. ({type(exc).__name__})'
        finally:
            if opened:
                self.page.pop_dialog()
            self.cancel = None
            self.generate.disabled = self.analyze.disabled = not self.enabled
            self.progress.visible = self.abort.visible = False
            self.abort.disabled = self.review.disabled = False
            self.page.update()

    async def _prepare_export(self, _):
        async def prepare(cancel):
            return await asyncio.to_thread(self.service.prepare_export, cancel)

        if self.prompts_dirty():
            self._message('Há alterações não salvas em Prompt IA. Salve as configurações e reabra Backup para incluir essas etapas.')
            return
        review = await self._perform('Preparando a seleção para o backup...', prepare)
        if review is not None:
            self._show_export(review)

    def _show_export(self, review):
        preferences = [ft.Checkbox(label=_preference_text(*item), value=item[0] not in _LOCAL_PREFERENCES)
                       for item in review.preferences]
        preference_notes = []
        if review.missing_preferences:
            missing = ', '.join(_PREFERENCES[name] for name in review.missing_preferences)
            preference_notes.append(ft.Text(
                f'Não gravadas no cofre ({len(review.missing_preferences)}): {missing}. '
                'Para incluí-las, confira a guia Geral, clique em Salvar e gere um novo backup.', size=13))
        if review.invalid_preferences:
            invalid = ', '.join(_PREFERENCES[name] for name in review.invalid_preferences)
            preference_notes.append(ft.Text(
                f'Valores incompatíveis com o formato portátil ({len(review.invalid_preferences)}): {invalid}. '
                'Revise e salve as configurações na guia Geral antes de gerar outro backup.', size=13))
        drivers = [ft.Checkbox(label=name, value=True) for name in review.odbc_drivers]
        prompts = {}
        selected_prompts = {}
        prompt_tiles = []
        selected = ft.Text(size=13, weight=ft.FontWeight.W_600)
        pending = {}

        def summarize(_=None):
            selected.value = (
                f'Selecionados: {sum(bool(c.value) for c in preferences)}/{len(preferences)} preferências · '
                f'{sum(bool(c.value) for c in drivers)}/{len(drivers)} sugestões ODBC · '
                f'{len(selected_prompts)}/{len(review.prompts)} prompts'
            )
            self.page.update()

        def clear_confirmation():
            pending.clear()

        def authorize_copies(copies):
            # The authorization belongs to the reviewed immutable data, never
            # to a hidden, disabled or collapsed Flet checkbox.
            selected_prompts.update(copies)
            for position in copies:
                prompts[position][2]()
            clear_confirmation()
            summarize()
            self._message(f'{len(selected_prompts)} de {len(review.prompts)} prompts autorizados.')

        def request_authorization(copies):
            if not copies:
                return
            clear_confirmation()
            flagged = 0
            for prompt in copies.values():
                try:
                    validate_prompt(prompt.title, prompt.body)
                except BackupError as exc:
                    if exc.code != 'REVISAO':
                        self._message(str(exc))
                        return
                    flagged += 1
            if not flagged and len(copies) == 1:
                authorize_copies(copies)
                return
            code = str(secrets.randbelow(900_000) + 100_000)
            answer = ft.TextField(label='Código de confirmação', max_length=6)
            feedback = ft.Text(size=12)
            token = object()
            pending['token'] = token

            def cancel_challenge(_):
                if pending.get('token') is token:
                    clear_confirmation()
                    self.page.pop_dialog()
                    self.page.update()

            def confirm_challenge(_):
                if pending.get('token') is not token:
                    return
                if answer.value != code:
                    feedback.value = 'Código incorreto. Confira os seis dígitos.'
                    self.page.update()
                    return
                # Reject stale authorizations, including after an edit.
                for position, prompt in copies.items():
                    title, body, _refresh = prompts[position]
                    if (title.value, body.value) != (prompt.title, prompt.body):
                        cancel_challenge(None)
                        self._message('O conteúdo mudou. Revise e autorize novamente.')
                        return
                self.page.pop_dialog()
                authorize_copies(copies)

            self.page.show_dialog(ft.AlertDialog(
                modal=True, title=ft.Text('Confirmar autorização de prompts'),
                content=ft.Column([
                ft.Text(f'Autorizar {len(copies)} prompt(s) · {flagged} com alertas de conteúdo.',
                        weight=ft.FontWeight.W_600),
                ft.Text('Confira os textos antes de confirmar. O backup não é criptografado. '
                        'Não inclua segredos ou dados de clientes. Este código evita confirmação acidental.'),
                ft.Text(f'Digite o código {code} para autorizar a seleção.', selectable=True),
                answer, feedback,
                ], tight=True, spacing=8),
                actions=[ft.TextButton('Cancelar autorização', on_click=cancel_challenge),
                         ft.Button('Confirmar autorização', on_click=confirm_challenge)],
            ))

        def select_all_preferences(_):
            for choice in preferences:
                choice.value = True
            summarize()

        for choice in (*preferences, *drivers):
            choice.on_change = summarize

        for stage in review.prompts:
            position = stage.position
            title = ft.TextField(label='Título público', value=stage.local_title or '', max_length=MAX_TITLE)
            body = ft.TextField(label='Instruções públicas em Markdown', value=stage.local_body or '',
                                multiline=True, min_lines=6, max_lines=14, max_length=MAX_BODY)
            validation = ft.Text(size=13)
            authorize = ft.Button('Autorizar backup deste prompt', icon=ft.Icons.CHECK_CIRCLE)
            heading = ft.Text(f'Etapa {position} · {stage.local_title or "(sem título)"}')

            def current_copy(title=title, body=body):
                return validate_prompt(title.value, body.value, allow_review=True)

            def refresh(position=position, current_copy=current_copy, validation=validation,
                        authorize=authorize, heading=heading, title=title):
                try:
                    prompt = current_copy()
                except BackupError as exc:
                    selected_prompts.pop(position, None)
                    validation.value = str(exc)
                    validation.color = ft.Colors.ERROR
                    authorize.disabled = True
                else:
                    if selected_prompts.get(position) == prompt:
                        validation.value = 'Autorizado para este backup.'
                        validation.color = ft.Colors.PRIMARY
                    else:
                        selected_prompts.pop(position, None)
                        try:
                            validate_prompt(prompt.title, prompt.body)
                        except BackupError:
                            validation.value = ('Alerta: conteúdo potencialmente sensível. Pode ser SQL legítimo. '
                                                'Revise e autorize com o código de confirmação.')
                        else:
                            validation.value = 'Revise e autorize para incluir neste backup.'
                        validation.color = ft.Colors.ON_SURFACE_VARIANT
                    authorize.disabled = False
                approved = position in selected_prompts
                authorize.content = 'Revogar autorização' if approved else 'Autorizar backup deste prompt'
                heading.value = f'Etapa {position} · {title.value or "(sem título)"}' + (
                    ' · Autorizado' if approved else '')

            def toggle(_event, position=position, current_copy=current_copy, refresh=refresh):
                clear_confirmation()
                if position in selected_prompts:
                    selected_prompts.pop(position, None)
                    refresh()
                    summarize()
                    return
                try:
                    prompt = current_copy()
                except BackupError as exc:
                    self._message(str(exc))
                    return
                request_authorization({position: prompt})

            def edit(_event, position=position, refresh=refresh):
                # A late focus/change event with the same text must not revoke
                # an authorization. The exact comparison in refresh handles edits.
                refresh()
                summarize()

            authorize.on_click = toggle
            title.on_change = body.on_change = edit
            prompts[position] = (title, body, refresh)
            refresh()
            prompt_tiles.append(ft.ExpansionTile(
                title=heading, maintain_state=True,
                controls=[ft.Container(
                    content=ft.Column([
                        ft.Text('Revise o título e o Markdown. As alterações afetam somente esta cópia.', size=12),
                        title, body, validation, authorize,
                    ], horizontal_alignment=ft.CrossAxisAlignment.STRETCH, spacing=8),
                    padding=8,
                )],
            ))

        def authorize_all(_):
            copies = {}
            for position, (title, body, refresh) in prompts.items():
                refresh()
                try:
                    copies[position] = validate_prompt(title.value, body.value, allow_review=True)
                except BackupError:
                    continue
            if not copies:
                self._message('Nenhum prompt estruturalmente válido para autorizar.')
                return
            request_authorization(copies)

        def revoke_all(_):
            selected_prompts.clear()
            clear_confirmation()
            for _title, _body, refresh in prompts.values():
                refresh()
            summarize()

        name = ft.TextField(label='Nome do arquivo', value='Assistente-Backup', max_length=100, width=330,
                            helper=f'Extensão .{EXTENSION}')

        async def save(_):
            if self.busy:
                return
            if self.prompts_dirty():
                self._message('Há alterações não salvas em Prompt IA. Salve e gere novamente a seleção.')
                return
            if pending:
                self._message('Conclua ou cancele a autorização pendente antes de salvar.')
                return
            # Take an immutable snapshot of every selected category. Never
            # silently drop a selected prompt when a control changes state.
            for position, prompt in selected_prompts.items():
                title, body, _refresh = prompts[position]
                if (title.value, body.value) != (prompt.title, prompt.body):
                    self._message('Um prompt autorizado mudou. Revise a seleção antes de salvar.')
                    return
            authorized = tuple(selected_prompts[position] for position in prompts if position in selected_prompts)
            data = BackupData(
                tuple(item for item, choice in zip(review.preferences, preferences) if choice.value),
                tuple(item for item, choice in zip(review.odbc_drivers, drivers) if choice.value),
                authorized,
            )
            if not (data.preferences or data.odbc_drivers or data.prompts):
                self._message(str(BackupError('VAZIO')))
                return
            if len(data.prompts) > MAX_PROMPTS:
                self._message(f'Selecione até {MAX_PROMPTS} prompts por arquivo.')
                return
            # Preflight includes the exact encoded format and deduplication.
            async def preflight(cancel):
                _raw, clean = await asyncio.to_thread(encode_backup, data, approved_reviews=authorized)
                if cancel.is_set():
                    raise BackupError('CANCELADO')
                return clean

            clean = await self._perform('Conferindo a seleção e o formato do backup...', preflight,
                                        progress_dialog=True)
            if clean is None:
                self._notice('Backup não exportado', self.status.value)
                return
            counts = (len(clean.preferences), len(clean.odbc_drivers), len(clean.prompts))
            omitted = (len(review.preferences) - counts[0],
                       len(review.odbc_drivers) - counts[1], len(review.prompts) - counts[2])
            filename = name.value

            async def publish(_=None):
                if self.busy:
                    return

                async def choose_directory(cancel):
                    destination = await ft.FilePicker().get_directory_path(dialog_title='Pasta do backup portátil')
                    if not destination or cancel.is_set():
                        raise BackupError('CANCELADO')
                    return destination

                destination = await self._perform('Selecione a pasta de destino...', choose_directory)
                if destination is None:
                    self._notice('Backup não exportado', self.status.value)
                    return

                async def write(cancel):
                    return await asyncio.to_thread(self.service.export, Path(destination), filename, clean, cancel,
                                                   approved_reviews=authorized)

                result = await self._perform('Gerando backup...', write, progress_dialog=True)
                if result is None:
                    self._notice('Backup não exportado', self.status.value)
                    return
                self._message(f'Backup salvo. Preferências: {result.preferences} · '
                              f'Sugestões ODBC: {result.odbc_drivers} · Prompts: {result.prompts}.')
                self._export_success(result, omitted, review)

            if any(omitted):
                async def confirm_partial(_):
                    self.page.pop_dialog()
                    await publish()

                self.page.show_dialog(ft.AlertDialog(
                    modal=True, title=ft.Text('Confirmar backup parcial'),
                    content=ft.Text(
                        f'O arquivo terá {counts[0]} de {len(review.preferences)} preferências, '
                        f'{counts[1]} de {len(review.odbc_drivers)} sugestões ODBC e '
                        f'{counts[2]} de {len(review.prompts)} prompts.\n\n'
                        f'{omitted[2]} prompt(s) não serão incluídos (não autorizados, inválidos ou duplicados). '
                        'Volte à revisão para incluir os itens desejados.'),
                    actions=[ft.TextButton('Voltar à revisão', on_click=lambda _: self.page.pop_dialog()),
                             ft.Button('Salvar seleção parcial', on_click=confirm_partial)],
                ))
                return
            await publish()

        self.review.controls = [
            ft.Divider(),
            ft.Text('Seleção para exportação', weight=ft.FontWeight.W_600),
            ft.Text('Atenção: o arquivo de backup é texto legível, sem criptografia.', size=13),
            ft.Text(f'{review.omitted} valores fora da projeção portátil (dados locais, desconhecidos ou inválidos).', size=12),
            ft.Text('Preferências gerais', weight=ft.FontWeight.W_600),
            ft.Text(f'{len(review.preferences)} de {len(_PREFERENCES)} preferências gravadas e elegíveis.', size=13),
            *preference_notes,
            ft.Text('Host/IP e diretório podem revelar informações locais. Selecione-os se desejar incluí-los.', size=12),
            ft.TextButton('Selecionar todas as preferências', on_click=select_all_preferences),
            *preferences,
            ft.Text('Sugestões públicas de drivers ODBC', weight=ft.FontWeight.W_600),
            *drivers,
            ft.Text('Prompts personalizados', weight=ft.FontWeight.W_600),
            ft.Text(f'{len(review.prompts)} etapas salvas. Revise e autorize individualmente ou em conjunto.', size=13),
            ft.Row([ft.Button('Autorizar todos os prompts válidos', on_click=authorize_all, disabled=not prompts),
                    ft.TextButton('Revogar todas as autorizações', on_click=revoke_all, disabled=not prompts)],
                   wrap=True),
            selected,
            *([ft.Text('Nenhuma etapa personalizada salva. A etapa fixa é gerada pelo DBRE e não integra o backup.',
                       size=13)] if not prompt_tiles else []),
            *prompt_tiles,
            ft.Row([name, ft.Button('Escolher pasta e salvar', icon=ft.Icons.SAVE_ALT, on_click=save)], wrap=True),
        ]
        summarize()
        self._message('Revise todas as categorias. Autorize os prompts desejados antes de salvar.')

    async def _analyze(self, _):
        async def load(cancel):
            files = await ft.FilePicker().pick_files(
                dialog_title='Selecione um backup portátil',
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=list(IMPORT_EXTENSIONS),
            )
            if not files or not files[0].path or cancel.is_set():
                raise BackupError('CANCELADO')
            self.review.controls = []
            self._message('Validando arquivo e comparando com o cofre local...')
            return await asyncio.to_thread(self.service.analyze, Path(files[0].path), cancel)

        plan = await self._perform('Selecione o arquivo para análise...', load)
        if plan is not None:
            self._show_restore(plan)

    def _show_restore(self, plan):
        rows = []
        choices = {}
        selected_indices = set()
        restore_summary = ft.Text(size=13, weight=ft.FontWeight.W_600)

        def summarize_restore():
            counts = {section: sum(plan.items[i].section == section for i in selected_indices)
                      for section in ('preferences', 'odbc_drivers', 'prompts')}
            restore_summary.value = (f"Selecionados para restaurar: {counts['preferences']} preferências · "
                                     f"{counts['odbc_drivers']} sugestões ODBC · {counts['prompts']} prompts")
            self.page.update()

        pending_drivers = sum(item.section == 'odbc_drivers' and item.status == 'new' for item in plan.items)
        capacity = ([ft.Text(f'Vagas no histórico de sugestões ODBC · {plan.driver_slots}')]
                    if pending_drivers > plan.driver_slots else [])
        for index, item in enumerate(plan.items):
            prompt = None
            if item.section == 'preferences':
                label = _preference_text(*plan.data.preferences[item.source])
            elif item.section == 'odbc_drivers':
                label = plan.data.odbc_drivers[item.source]
            else:
                prompt = plan.data.prompts[item.source]
                label = prompt.title
            heading = f'{_STATES[item.status]} · {label}'
            if item.status == 'new' or item.replacement is not None:
                if prompt:
                    action = ('Confirmo que o prompt é público e autorizo a substituição'
                              if item.status == 'conflict' else 'Confirmo que este prompt é público')
                else:
                    action = 'Substituir valor local' if item.status == 'conflict' else 'Restaurar'
                choice = ft.Checkbox(label=action, value=prompt is None and item.status == 'new' and not (
                    item.section == 'preferences' and plan.data.preferences[item.source][0] in _LOCAL_PREFERENCES))
                choices[index] = choice
                if choice.value:
                    selected_indices.add(index)

                def choose(_event, index=index, choice=choice):
                    if choice.value:
                        selected_indices.add(index)
                    else:
                        selected_indices.discard(index)
                    summarize_restore()

                choice.on_change = choose
            else:
                reason = {'duplicate': 'O destino já tem este item.',
                          'rejected': 'O histórico de sugestões ODBC está no limite.',
                          'conflict': 'A etapa local será preservada.'}[item.status]
                choice = ft.Text(reason, size=12)
            if prompt:
                warnings = []
                try:
                    validate_prompt(prompt.title, prompt.body)
                except BackupError as exc:
                    warnings.append(ft.Text(str(exc) + ' Confirme o conteúdo antes de restaurar.', size=12))
                rows.append(ft.ExpansionTile(title=ft.Text(heading), maintain_state=True,
                                             controls=[*warnings, ft.Row([ft.Text(prompt.body, expand=True)]), choice]))
            else:
                rows.append(ft.Column([ft.Text(heading, weight=ft.FontWeight.W_500), choice], spacing=2))

        def confirm(_):
            if self.busy:
                return
            selected = set(selected_indices)
            if not selected:
                self._message('Selecione os itens públicos que deseja restaurar.')
                return
            if any(plan.items[index].section == 'prompts' for index in selected) and self.prompts_dirty():
                self._message('Salve o rascunho em Prompt IA ou retire os prompts da seleção.')
                return
            replacements = {index for index in selected if plan.items[index].status == 'conflict'}
            counts = {section: sum(plan.items[i].section == section for i in selected)
                      for section in ('preferences', 'odbc_drivers', 'prompts')}

            async def apply(_):
                if self.busy:
                    return
                self.page.pop_dialog()
                if any(plan.items[index].section == 'prompts' for index in selected) and self.prompts_dirty():
                    self._message('Salve o rascunho em Prompt IA ou retire os prompts da seleção.')
                    return

                async def restore(cancel):
                    return await asyncio.to_thread(self.service.restore, plan, selected, replacements, cancel)

                result = await self._perform('Mesclando os itens selecionados no cofre...', restore)
                if result is not None:
                    self.on_restored(result)
                    self.review.controls = []
                    self._message(f'Restauração concluída. Aplicados · {result.applied} | '
                                  f'Duplicados · {result.duplicates} | Conflitos preservados · {result.ignored_conflicts}')

            self.page.show_dialog(ft.AlertDialog(
                modal=True, title=ft.Text('Confirmar restauração'),
                content=ft.Text('A seleção será mesclada com o cofre atual.\n'
                                f"Preferências · {counts['preferences']}\nSugestões ODBC · {counts['odbc_drivers']}\n"
                                f"Prompts · {counts['prompts']}\nSubstituições · {len(replacements)}"),
                actions=[ft.TextButton('Cancelar', on_click=lambda _: self.page.pop_dialog()),
                         ft.Button('Confirmar restauração', on_click=apply)],
            ))

        self.review.controls = [
            ft.Divider(),
            ft.Text(f'Backup compatível · versão {VERSION}', weight=ft.FontWeight.W_600),
            ft.Text(f"Novos · {plan.count('new')} | Duplicados · {plan.count('duplicate')} | "
                    f"Conflitos · {plan.count('conflict')} | Rejeitados · {plan.count('rejected')}"),
            *capacity,
            restore_summary,
            *rows,
            ft.Button('Restaurar backup', icon=ft.Icons.RESTORE, disabled=not choices, on_click=confirm),
        ]
        summarize_restore()
        self._message('Confira o conteúdo público e selecione quais mudanças deseja aplicar.')
