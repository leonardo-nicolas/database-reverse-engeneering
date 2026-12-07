"""Guia Backup das Configurações no Flet desktop."""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path
from threading import Event

import flet as ft

from .backup_format import EXTENSION, IMPORT_EXTENSIONS, MAX_BODY, MAX_PROMPTS, MAX_TITLE, VERSION, BackupData, BackupError, PublicPrompt, validate_prompt
from .portable_backup import PortableBackup

_PREFERENCES = {'engine': 'SGBD inicial', 'theme': 'Tema da interface', 'grid_page_size': 'Registros por página'}
_STATES = {'new': 'Novo', 'duplicate': 'Duplicado', 'conflict': 'Conflito', 'rejected': 'Rejeitado'}


def _preference_text(name, value) -> str:
    label = _PREFERENCES[name]
    if name == 'theme':
        value = {'light': 'Claro', 'dark': 'Escuro'}[value]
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
        self.progress = ft.ProgressRing(width=20, height=20, stroke_width=2, visible=False,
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

    async def _perform(self, title, work):
        if self.busy or not self.enabled:
            return None
        cancel = Event()
        self.cancel = cancel
        self.generate.disabled = self.analyze.disabled = True
        self.progress.visible = self.abort.visible = True
        self.review.disabled = True
        self._message(title)
        try:
            return await work(cancel)
        except BackupError as exc:
            self.status.value = str(exc)
        except asyncio.CancelledError:
            cancel.set()
            raise
        except Exception:
            self.status.value = 'Não foi possível concluir a operação de backup.'
        finally:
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
        preferences = [ft.Checkbox(label=_preference_text(*item), value=True) for item in review.preferences]
        drivers = [ft.Checkbox(label=name, value=True) for name in review.odbc_drivers]
        prompts = []
        review_authorizations = {}
        prompt_tiles = []
        selected = ft.Text(size=13)

        def summarize(_=None):
            numbers = (sum(bool(choice.value) for choice in preferences), sum(bool(choice.value) for choice in drivers),
                       sum(bool(approved.value) for _, _, _, approved in prompts))
            selected.value = f'Selecionados · {numbers[0]} preferências, {numbers[1]} sugestões ODBC, {numbers[2]} prompts'
            if _ is not None:
                self.page.update()

        for choice in (*preferences, *drivers):
            choice.on_change = summarize
        for stage in review.prompts:
            candidate = stage.candidate
            if stage.rejection == 'REVISAO':
                candidate = validate_prompt(stage.local_title, stage.local_body, allow_review=True)
            title = ft.TextField(label='Título público', value=candidate.title if candidate else '',
                                 max_length=MAX_TITLE)
            body = ft.TextField(label='Instruções públicas em Markdown', value=candidate.body if candidate else '',
                                multiline=True, min_lines=3, max_lines=8, max_length=MAX_BODY)
            approved = ft.Checkbox(label='Revisei esta cópia e confirmo que é pública', value=False)
            validation = ft.Text(size=12, color=ft.Colors.ON_SURFACE_VARIANT)
            authorize = ft.Button('Autorizar backup deste prompt', icon=ft.Icons.CHECK_CIRCLE)
            challenge = ft.Column(visible=False, spacing=8)

            def check_copy(title=title, body=body, approved=approved, validation=validation,
                           authorize=authorize, position=stage.position):
                try:
                    prompt = validate_prompt(title.value, body.value, allow_review=True)
                    try:
                        validate_prompt(prompt.title, prompt.body)
                    except BackupError as exc:
                        if exc.code != 'REVISAO':
                            raise
                        needs_review = True
                    else:
                        needs_review = False
                except BackupError as exc:
                    review_authorizations.pop(position, None)
                    approved.value = False
                    approved.disabled = True
                    approved.visible = True
                    authorize.disabled = True
                    validation.value = str(exc)
                else:
                    authorized = review_authorizations.get(position) == prompt
                    if not authorized:
                        review_authorizations.pop(position, None)
                    if needs_review:
                        approved.value = authorized
                        approved.visible = False
                        approved.disabled = True
                        validation.value = ('Autorizado para este backup.' if authorized else
                            'Alerta: há padrões potencialmente sensíveis (inclusive SQL legítimo). '
                            'Revise o conteúdo. O backup é texto legível, sem senha; não inclua segredos ou dados de clientes.')
                    else:
                        approved.visible = True
                        approved.disabled = False
                        validation.value = ('Autorizado para este backup.' if approved.value else
                                            'Cópia elegível para revisão e confirmação.')
                    authorize.disabled = False
                authorize.content = ('Revogar autorização' if approved.value else 'Autorizar backup deste prompt')

            def toggle_authorization(event, title=title, body=body, approved=approved,
                                     position=stage.position, check_copy=check_copy, challenge=challenge):
                if approved.value:
                    review_authorizations.pop(position, None)
                    approved.value = False
                    challenge.visible = False
                    challenge.controls = []
                    check_copy()
                    summarize(event)
                    self.page.update()
                    return
                try:
                    prompt = validate_prompt(title.value, body.value, allow_review=True)
                    try:
                        validate_prompt(prompt.title, prompt.body)
                    except BackupError as exc:
                        if exc.code != 'REVISAO':
                            raise
                        needs_challenge = True
                    else:
                        needs_challenge = False
                except BackupError as exc:
                    self._message(str(exc))
                    return

                def accept_review():
                    review_authorizations[position] = prompt
                    approved.value = True
                    challenge.visible = False
                    challenge.controls = []
                    check_copy()
                    summarize(event)
                    self.page.update()

                if not needs_challenge:
                    accept_review()
                    return

                # Local friction against accidental disclosure, not authentication.
                code = str(secrets.randbelow(900_000) + 100_000)
                answer = ft.TextField(label='Código de confirmação', max_length=6)
                feedback = ft.Text(size=12)

                def cancel_challenge(_):
                    challenge.visible = False
                    challenge.controls = []
                    self.page.update()

                def confirm_challenge(_):
                    if not challenge.visible:
                        return
                    if answer.value != code:
                        feedback.value = 'Código incorreto. Confira os seis dígitos.'
                        self.page.update()
                        return
                    if (title.value, body.value) != (prompt.title, prompt.body):
                        cancel_challenge(None)
                        self._message('O prompt mudou. Revise e autorize novamente.')
                        return
                    accept_review()

                challenge.controls = [
                    ft.Text('ATENÇÃO: esta cópia pode conter informações sensíveis. '
                            'Você decide se pode exportá-la. O código abaixo evita confirmação acidental, '
                            'não protege nem criptografa o arquivo.', size=13),
                    ft.Text(f'Digite o código {code} para autorizar somente este prompt.',
                            weight=ft.FontWeight.W_600, selectable=True),
                    answer, feedback,
                    ft.Row([ft.TextButton('Cancelar autorização', on_click=cancel_challenge),
                            ft.Button('Confirmar autorização', on_click=confirm_challenge)], wrap=True),
                ]
                challenge.visible = True
                self.page.update()

            def edit(event, approved=approved, position=stage.position, check_copy=check_copy,
                     challenge=challenge):
                review_authorizations.pop(position, None)
                approved.value = False
                challenge.visible = False
                challenge.controls = []
                check_copy()
                summarize(event)

            def checked(event, approved=approved, position=stage.position, check_copy=check_copy):
                if not approved.value:
                    review_authorizations.pop(position, None)
                check_copy()
                summarize(event)

            authorize.on_click = toggle_authorization
            approved.on_change = checked
            title.on_change = body.on_change = edit
            check_copy()
            extra = []
            if candidate:
                heading = f'Etapa {stage.position} · {candidate.title}'
                explanation = 'Revise o título e as instruções. As edições valem apenas para esta cópia.'
            else:
                heading = f'Etapa {stage.position} · revisão necessária'
                explanation = (str(BackupError(stage.rejection or 'TEXTO'))
                               + ' O original continua salvo no cofre. Mostre-o somente para revisão local.')
                if stage.local_title is not None or stage.local_body is not None:
                    original = ft.Column(visible=False)

                    def reveal(_, stage=stage, original=original, title=title, body=body,
                               approved=approved, check_copy=check_copy, position=stage.position, challenge=challenge):
                        if original.visible:
                            original.visible = False
                            original.controls = []
                        else:
                            def use_copy(event):
                                # Never truncate or implicitly approve the original.
                                if (len(stage.local_title or '') > MAX_TITLE
                                        or len(stage.local_body or '') > MAX_BODY):
                                    self._message('O original excede os limites do backup. Revise uma cópia menor manualmente.')
                                    return
                                title.value = stage.local_title or ''
                                body.value = stage.local_body or ''
                                review_authorizations.pop(position, None)
                                approved.value = False
                                challenge.visible = False
                                challenge.controls = []
                                check_copy()
                                summarize(event)
                            original.controls = [
                                ft.Text('Original local — não incluído automaticamente no arquivo.', size=12),
                                ft.Text(stage.local_title or '(sem título)', selectable=True, weight=ft.FontWeight.W_500),
                                ft.Text(stage.local_body or '(sem instruções)', selectable=True),
                                ft.TextButton('Usar original como cópia para revisar', on_click=use_copy),
                            ]
                            original.visible = True
                        self.page.update()

                    extra = [ft.TextButton('Exibir/ocultar original local', on_click=reveal), original]
            prompt_tiles.append(ft.ExpansionTile(
                title=ft.Text(heading),
                controls=[ft.Text(explanation, size=12), *extra, title, body, validation, approved, authorize, challenge],
                maintain_state=True,
            ))
            prompts.append((stage.position, title, body, approved))
        name = ft.TextField(label='Nome do arquivo', value='Assistente-Backup', max_length=100, width=330,
                            helper=f'Extensão .{EXTENSION}')
        summarize()

        async def save(_):
            # Consent is local, per prompt, and bound to the exact reviewed text.
            authorized = []
            try:
                for position, title, body, approved in prompts:
                    if approved.value:
                        prompt = validate_prompt(title.value, body.value, allow_review=True)
                        if review_authorizations.get(position) == prompt:
                            authorized.append(prompt)
                        else:
                            validate_prompt(prompt.title, prompt.body)
            except BackupError as exc:
                self._message(str(exc))
                return
            data = BackupData(
                tuple(item for item, choice in zip(review.preferences, preferences) if choice.value),
                tuple(item for item, choice in zip(review.odbc_drivers, drivers) if choice.value),
                tuple(PublicPrompt(title.value or '', body.value or '') for _, title, body, approved in prompts
                      if approved.value),
            )
            if not (data.preferences or data.odbc_drivers or data.prompts):
                self._message(str(BackupError('VAZIO')))
                return
            if len(data.prompts) > MAX_PROMPTS:
                self._message(f'Selecione até {MAX_PROMPTS} prompts por arquivo.')
                return

            async def write(cancel):
                destination = await ft.FilePicker().get_directory_path(dialog_title='Pasta do backup portátil')
                if not destination or cancel.is_set():
                    raise BackupError('CANCELADO')
                self._message('Validando e publicando o backup...')
                await asyncio.to_thread(self.service.export, Path(destination), name.value, data, cancel,
                                        approved_reviews=tuple(authorized))
                return True

            if await self._perform('Selecione a pasta de destino...', write):
                self._message('Backup portátil salvo.')

        self.review.controls = [
            ft.Divider(),
            ft.Text('Seleção para exportação', weight=ft.FontWeight.W_600),
            ft.Text('Atenção: o arquivo de backup é texto legível, sem criptografia.', size=13),
            ft.Text(f'{len(preferences)} preferências e {len(drivers)} sugestões ODBC elegíveis. '
                    f'{review.omitted} valores omitidos ou sinalizados na projeção local.', size=13),
            *preferences, *drivers,
            ft.Text('Prompts personalizados', weight=ft.FontWeight.W_600),
            ft.Text(f'{len(review.prompts)} etapas salvas · '
                    f'{sum(stage.candidate is None for stage in review.prompts)} requerem revisão da política de texto.',
                    size=13),
            *([ft.Text('Nenhuma etapa personalizada salva. A etapa fixa de engenharia reversa é gerada pelo DBRE e não integra o backup.',
                       size=13)] if not prompt_tiles else []),
            *prompt_tiles,
            selected,
            ft.Row([name, ft.Button('Escolher pasta e salvar', icon=ft.Icons.SAVE_ALT, on_click=save)], wrap=True),
        ]
        self._message('Confirme individualmente as cópias de prompts que podem ser compartilhadas.')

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
                choice = ft.Checkbox(label=action, value=prompt is None and item.status == 'new')
                choices[index] = choice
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
            selected = {index for index, choice in choices.items() if choice.value}
            if not selected:
                self._message('Selecione os itens públicos que deseja restaurar.')
                return
            if any(plan.items[index].section == 'prompts' for index in selected) and self.prompts_dirty():
                self._message('Salve o rascunho em Prompt IA ou retire os prompts da seleção.')
                return
            replacements = {index for index in selected if plan.items[index].status == 'conflict'}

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
                                f'Itens selecionados · {len(selected)}\nSubstituições · {len(replacements)}'),
                actions=[ft.TextButton('Cancelar', on_click=lambda _: self.page.pop_dialog()),
                         ft.Button('Confirmar restauração', on_click=apply)],
            ))

        self.review.controls = [
            ft.Divider(),
            ft.Text(f'Backup compatível · versão {VERSION}', weight=ft.FontWeight.W_600),
            ft.Text(f"Novos · {plan.count('new')} | Duplicados · {plan.count('duplicate')} | "
                    f"Conflitos · {plan.count('conflict')} | Rejeitados · {plan.count('rejected')}"),
            *capacity,
            *rows,
            ft.Button('Restaurar backup', icon=ft.Icons.RESTORE, disabled=not choices, on_click=confirm),
        ]
        self._message('Confira o conteúdo público e selecione quais mudanças deseja aplicar.')
