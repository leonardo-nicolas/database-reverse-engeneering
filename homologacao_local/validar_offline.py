"""Exportadores de SQLite real e callbacks Flet, sem conexões de rede."""
from __future__ import annotations

import argparse
import asyncio
import base64
from contextlib import contextmanager, closing
from contextvars import ContextVar
import csv
from dataclasses import replace
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import flet as ft
import msgpack
from cryptography.fernet import InvalidToken
from flet.messaging.connection import Connection
from flet.messaging.protocol import Message, MessageAction, RegisterClientResponseBody, configure_encode_object_for_msgpack
from flet.messaging.session import Session
from flet.pubsub.pubsub_hub import PubSubHub

import app
from dbre import connectors, service
from dbre.credential_binding import database_identity, route_identity, ssh_identity
from dbre.export_selection import choose_inventories
from dbre.exports import export_bundle, export_dataset
from dbre.model import Dataset, KINDS, Profile
from dbre.prompts import first_stage
from dbre.self_contained import export_self_contained
from dbre.settings import SERVICE, Vault, VaultUnavailable, _native_backend

from .apoio import APPROVED, FAILED, UNTESTED, Blocked, Report, case_dir, check, database_file, make_root, safe_error, sha256
from .validar_cofre_nativo import (
    LabCredential, ReadOnlyKey, driver, fixture, key_encodings, marker, no_needles, secret_encodings,
    secret_values, store_fixture,
)
from .validar_localdb_odbc import simulated_odbc_arch
from .validar_transporte import http_loopback

SPREADSHEET_LIMIT = 32767
LAB_TEXT = 'Ação 漢字 🙂'
CASE_MODE = 'MISTO (callbacks Flet e SQLCipher reais, página e chave de laboratório)'
HISTORY_EXPIRATION = 'E17 Expiração de históricos'
_replay_context = ContextVar('dbre_homolog_flet_replay', default=None)


class RecordingPage:
    """Página sem transporte, com a árvore e os handlers reais da aplicação."""
    def __init__(self):
        self.controls = []
        self.dialogs = []
        self.window = SimpleNamespace()

    def add(self, *controls):
        self.controls.extend(controls)

    def update(self):
        pass

    def show_dialog(self, dialog):
        self.dialogs.append(dialog)

    def pop_dialog(self):
        self.dialogs.pop()


class FletReplay(Connection):
    """Transporte local que exercita Page, Session e eventos do Flet instalado."""
    def __init__(self, runtime):
        super().__init__()
        self.runtime = runtime
        self.loop = runtime.get_loop()
        self.pubsubhub = PubSubHub(self.loop)
        self.session = Session(self)
        self.updates = 0
        self.errors = 0
        self.events = set()
        self.expected_value = None
        self.sent_expected = False

    def send_message(self, message):
        # O encoder do Flet estabelece os snapshots usados pelo próximo patch.
        frame = msgpack.packb([message.action.value, message.body],
                              default=configure_encode_object_for_msgpack(ft.BaseControl))
        if message.action == MessageAction.PATCH_CONTROL:
            self.updates += 1
            if self.expected_value and self.expected_value in frame:
                self.sent_expected = True
        elif message.action == MessageAction.SESSION_CRASHED:
            self.errors += 1

    def dispatch(self, control, name, data=None):
        before = self.errors
        with patch('flet.messaging.session.logger.error') as log:
            self.runtime.run(self.session.dispatch_event(control._i, name, data))
        check(self.errors == before and not log.called,
              f'Flet rejeitou o evento {type(control).__name__}.{name}.')
        self.events.add((type(control).__name__, name))


def last_dialog(page):
    if isinstance(page, ft.Page):
        return next((dialog for dialog in reversed(page._dialogs.controls) if dialog.open), None)
    return page.dialogs[-1] if page.dialogs else None


def identity_result(names, actual, expected):
    return ', '.join(f'{name}={"igual" if left == right else "diferente"}'
                     for name, left, right in zip(names, actual, expected, strict=True))


def verify_suggestions(controls, secrets_to_find):
    values = [str(part) for control in controls for suggestion in control.suggestions
              for part in (suggestion.key, suggestion.value)]
    check(all(not any(secret and secret in value for secret in secrets_to_find) for value in values),
          'Autocomplete publicou material sensível nas sugestões.')


def walk(control):
    if isinstance(control, ft.BaseControl):
        yield control
        for property_name in ('controls', 'content', 'actions', 'title', 'leading', 'trailing'):
            value = getattr(control, property_name, None)
            if isinstance(value, (tuple, list)):
                for item in value:
                    yield from walk(item)
            else:
                yield from walk(value)
    elif isinstance(control, (tuple, list)):
        for item in control:
            yield from walk(item)


def text_value(value):
    if isinstance(value, ft.Text):
        return value.value
    return value


def find(control, *, label=None, text=None, prefix=None, index=0):
    items = []
    for item in walk(control):
        content = text_value(getattr(item, 'content', None))
        if label is not None and getattr(item, 'label', None) == label:
            items.append(item)
        if text is not None and content == text:
            items.append(item)
        if prefix is not None and isinstance(content, str) and content.startswith(prefix):
            items.append(item)
    check(len(items) > index, f'Controle Flet esperado ausente: {label or text or prefix}.')
    return items[index]


def input_below(control, caption, *, index=0):
    found = []
    for item in walk(control):
        if isinstance(item, ft.Column):
            for label, field in zip(item.controls, item.controls[1:]):
                if isinstance(label, ft.Text) and label.value == caption:
                    found.append(field)
    check(len(found) > index, f'Campo esperado ausente: {caption}.')
    return found[index]


def event(control, value=None, *, select=False):
    transport = _replay_context.get()
    if isinstance(transport, FletReplay):
        name = 'select' if select else 'change'
        if select and isinstance(control, ft.AutoComplete):
            index = next((i for i, item in enumerate(control.suggestions) if item.value == value), None)
            check(index is not None, 'O valor do evento selecionado não existe nas sugestões Flet.')
            item = control.suggestions[index]
            transport.dispatch(control, name, {
                'index': index, 'selection': {'key': item.key, 'value': item.value},
            })
        else:
            if value is not None:
                transport.session.apply_patch(control._i, {'value': value})
                check(control.value == value, 'O patch de entrada do Flet não atualizou o valor do controle.')
            transport.dispatch(control, name, value)
        return
    if value is not None:
        control.value = value
    callback = control.on_select if select else control.on_change
    callback(SimpleNamespace(control=control))


def activate(control, text=None, *, prefix=None, index=0):
    button = find(control, text=text, prefix=prefix, index=index)
    transport = _replay_context.get()
    if isinstance(transport, FletReplay):
        transport.dispatch(button, 'click')
    else:
        button.on_click(None)


def test_view_sql(name, size):
    start = f'CREATE VIEW "{name}" AS\n/* café 漢 */\n/* '
    end = ' */\nSELECT id, "coluna_ç" FROM item'
    length = len((start + end).replace('\n', ' ¶ '))
    return start + ('é' * (size - length)) + end


def sqlite_fixture(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE pai (id INTEGER PRIMARY KEY);
            CREATE TABLE item (
                id INTEGER PRIMARY KEY, pai_id INTEGER REFERENCES pai,
                "coluna_ç" TEXT, "=1+1" TEXT DEFAULT 'fórmula como rótulo'
            );
            CREATE UNIQUE INDEX ix_item ON item ("coluna_ç");
            CREATE VIEW "viz_漢" AS
                SELECT id, 'Ação 漢字 🙂' AS "coluna_ç"
                FROM item;
        """)
        db.execute(test_view_sql('view_limite', SPREADSHEET_LIMIT))
        db.execute(test_view_sql('view_excesso', SPREADSHEET_LIMIT + 1))
        db.execute('CREATE TRIGGER trg_ação AFTER INSERT ON item\n'
                   'BEGIN\n/* ' + (LAB_TEXT + '\n') * 4500 + ' */\n'
                   'UPDATE item SET "coluna_ç" = NEW."coluna_ç" WHERE id = NEW.id;\nEND')
        db.execute('INSERT INTO pai VALUES (1)')
        db.execute('INSERT INTO item (id,pai_id,"coluna_ç") VALUES (1,1,?)', (LAB_TEXT,))
        db.commit()
        definitions = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type IN ('view','trigger')"))
    return definitions


def select_rows(dataset, key, expected):
    selected = Dataset(dataset.kind, columns=dataset.columns.copy(), metadata=dataset.metadata.copy())
    selected.extend(row for row in dataset.rows if row[key] == expected)
    return selected


def spreadsheet_strings(path):
    output = []
    with ZipFile(path) as archive:
        check(archive.testzip() is None, 'Arquivo de planilha tem membro corrompido.')
        if path.suffix == '.xlsx':
            namespace = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            sheet = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            check(not sheet.findall('.//x:f', namespace), 'A planilha contém fórmula executável.')
            output.extend(item.text for item in sheet.findall('.//x:t', namespace))
            if 'xl/sharedStrings.xml' in archive.namelist():
                shared = ET.fromstring(archive.read('xl/sharedStrings.xml'))
                output.extend(item.text for item in shared.findall('.//x:t', namespace))
        else:
            namespace = {'text': 'urn:oasis:names:tc:opendocument:xmlns:text:1.0'}
            sheet = ET.fromstring(archive.read('content.xml'))
            check(not any(key.endswith('}formula') for node in sheet.iter() for key in node.attrib),
                  'A planilha contém fórmula executável.')
            output.extend(''.join(item.itertext()) for item in sheet.findall('.//text:p', namespace))
    return output


class Offline:
    def __init__(self, report, *, key_mode='memory'):
        self.report = report
        self.root = report.root
        self.path = self.root / 'laboratorio.sqlite'
        self.inventories = {}
        self.output = case_dir(self.root, 'exports')
        self.data = None
        self.ui_directory = None
        self.key_mode = key_mode
        self.ui_master = None
        self.ui_backend = None
        self.ui_ready = False
        self.case_mode = (CASE_MODE + ' com Credential Manager real'
                          if key_mode == 'native' else CASE_MODE + ' em memória')
        self.report.environment['flet'] = metadata.version('flet')

    def prepare(self):
        self.definitions = sqlite_fixture(self.path)
        p = Profile(kind='sqlite', database=str(self.path))
        self.inventories = choose_inventories({kind: service.load(p, kind) for kind in KINDS}, 'todos')
        self.routines = self.inventories['rotinas']
        self.views = self.inventories['views']
        self.short_views = select_rows(self.views, 'Tabela', 'viz_漢')
        check(self.routines.rows[0]['CodigoFonte'] == self.definitions['trg_ação'],
              'A rotina divergiu do sqlite_master antes de exportar.')
        check(len(self.definitions['trg_ação']) > SPREADSHEET_LIMIT, 'Amostra de SQL longo insuficiente.')
        check(self.short_views.rows[0]['DefinicaoView'].replace(' ¶ ', '\n') == self.definitions['viz_漢'],
              'A view divergiu do sqlite_master após restaurar as quebras.')
        self.prompt = first_stage(self.inventories, 'sqlite')
        return (f'SQLite {sqlite3.sqlite_version}; {len(self.inventories)} inventários; '
                f'trigger de {len(self.definitions["trg_ação"])} caracteres e {self.definitions["trg_ação"].count(chr(10))} quebras.')

    def self_contained(self, fmt):
        path = self.output / f'completo.{fmt}'
        export_self_contained(self.inventories, path, fmt, self.prompt, 'sqlite')
        doc = path.read_text(encoding='utf-8')
        view = self.definitions['viz_漢'].replace('\n', ' ¶ ')
        sources = (self.definitions['trg_ação'], view)
        if fmt == 'sql':
            check(all(line.startswith('--') for line in doc.splitlines()), 'O SQL documental contém linha executável.')
            for source in sources:
                expected = '\n'.join('--| ' + line for line in source.splitlines())
                check(expected in doc, 'O SQL documental perdeu conteúdo ou quebras de linha.')
            check('\n'.join('-- ' + line for line in self.prompt.rstrip().splitlines()) in doc,
                  'Etapa 1 ausente do SQL documental.')
        else:
            check(all(source in doc for source in sources), 'DDL ou quebras de linha ausentes do documento.')
            check(self.prompt.strip() in doc, 'O prompt da Etapa 1 está ausente.')
        check('Ação 漢字 🙂' in doc, 'Unicode não preservado.')
        return f'{path.name}; trigger multilinha, view com marcador ¶ e prompt completos; SHA-256 {sha256(path)}.'

    def tabular(self, fmt):
        dataset = self.short_views if fmt in ('xlsx', 'ods') else self.routines
        path = self.output / f'inventario.{fmt}'
        export_dataset(dataset, path, fmt)
        source = self.definitions['trg_ação']
        if fmt == 'csv':
            with path.open(encoding='utf-8', newline='') as stream:
                row = next(csv.DictReader(stream))
            expected = source.encode('utf-8')
            check(base64.b64decode(row['CodigoFonteBase64'], validate=True) == expected and
                  row['CodigoSHA256'] == hashlib.sha256(expected).hexdigest(), 'CSV não preservou Base64 ou SHA-256.')
            path2 = self.output / 'texto.csv'
            export_dataset(dataset, path2, fmt, source_mode='texto')
            with path2.open(encoding='utf-8', newline='') as stream:
                check(next(csv.DictReader(stream))['CodigoFonte'] == source, 'CSV textual perdeu quebras de linha.')
            path3 = self.output / 'colunas.csv'
            export_dataset(self.inventories['tabelas'], path3, fmt)
            with path3.open(encoding='utf-8', newline='') as stream:
                check("'=1+1" in {row['Coluna'] for row in csv.DictReader(stream)}, 'CSV não neutralizou fórmula.')
        elif fmt == 'json':
            decoded = json.loads(path.read_text(encoding='utf-8'))
            check(decoded['registros'][0]['CodigoFonte'] == source and decoded['total'] == 1, 'JSON perdeu a fonte.')
        elif fmt == 'xml':
            root = ET.parse(path).getroot()
            check(root.find("./Registro/Campo[@nome='CodigoFonte']").text == source, 'XML perdeu a fonte.')
        else:
            expected = self.short_views.rows[0]['DefinicaoView']
            check(expected in spreadsheet_strings(path), 'O XML interno da planilha perdeu a view.')
            formulas = self.output / f'colunas.{fmt}'
            export_dataset(self.inventories['tabelas'], formulas, fmt)
            check("'=1+1" in spreadsheet_strings(formulas), 'A planilha não armazenou a fórmula como texto.')
        return f'{path.name} reaberto, conteúdo comparado, SHA-256 {sha256(path)}.'

    def limits(self, fmt):
        at = select_rows(self.views, 'Tabela', 'view_limite')
        over = select_rows(self.views, 'Tabela', 'view_excesso')
        ddl = [next(row['DefinicaoView'] for row in data.rows if row.get('DefinicaoView')) for data in (at, over)]
        check([len(value) for value in ddl] == [32767, 32768], 'Preparação da amostra nos limites inexata.')
        exact, excess = (self.output / f'{name}.{fmt}' for name in ('limite', 'excesso'))
        export_dataset(at, exact, fmt)
        check(ddl[0] in spreadsheet_strings(exact), 'Conteúdo de 32767 caracteres foi truncado.')
        for data, target in ((over, excess), (self.routines, self.output / f'base64-excesso.{fmt}')):
            try:
                export_dataset(data, target, fmt)
            except ValueError as exc:
                check('32.767' in str(exc) and not target.exists(),
                      'A rejeição de tamanho deixou artefato parcial ou usou diagnóstico diferente.')
            else:
                check(False, 'Planilha aceitou célula acima do limite.')
        return f'32.767 preservados; 32.768 e Base64 longo rejeitados sem arquivo parcial. SHA-256 {sha256(exact)}.'

    def formula_boundary(self, fmt):
        name = '=' + ('x' * (SPREADSHEET_LIMIT - 2)) + '終'
        path = self.root / f'borda-formula-{fmt}.sqlite'
        with closing(sqlite3.connect(path)) as db:
            db.execute(f'CREATE TABLE origem ("{name}" TEXT)')
            db.commit()
        source = service.load(Profile(kind='sqlite', database=str(path)), 'tabelas')
        sample = Dataset('tabelas', columns=['Coluna'])
        sample.append({'Coluna': source.rows[0]['Coluna']})
        target = self.output / f'borda-formula.{fmt}'
        try:
            export_dataset(sample, target, fmt)
        except ValueError as exc:
            check('32.767' in str(exc) and not target.exists(), 'Limite pós-escape rejeitado após deixar artefato parcial.')
            return 'O valor de 32.767 caracteres foi rejeitado após a expansão do escape de fórmula.'
        strings = spreadsheet_strings(target)
        actual = next((text for text in strings if text and text.startswith(("'=", '='))), '')
        if len(actual) > SPREADSHEET_LIMIT:
            check(False, f'O valor escapado excedeu o limite depois da neutralização ({len(actual)} caracteres).')
        check(actual == name or actual == "'" + name,
              f'A planilha foi gravada sem diagnóstico, porém o valor de {len(name)} caracteres perdeu o caractere final.')
        return 'A proteção contra fórmulas conservou o conteúdo do valor no limite.'

    def bundles(self):
        target = self.output / 'completo.zip'
        export_bundle(self.inventories, target, self.prompt)
        routines = self.output / 'rotinas.zip'
        export_dataset(self.routines, routines, 'sqlzip')
        with ZipFile(target) as archive:
            check(archive.testzip() is None, 'ZIP de inventários inválido.')
            manifest = json.loads(archive.read('MANIFESTO.json'))
            check(all(hashlib.sha256(archive.read(item['caminho'])).hexdigest() == item['sha256']
                      for item in manifest['arquivos']), 'Divergência de hash no manifesto do ZIP.')
            sources = {archive.read(name).decode('utf-8') for name in archive.namelist() if name.endswith('.sql')}
            check(self.definitions['trg_ação'] in sources and
                  self.definitions['viz_漢'] in {source.replace(' ¶ ', '\n') for source in sources},
                  'ZIP não preservou fonte da view ou do trigger.')
            check(archive.read('PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md').decode() == self.prompt,
                  'Prompt empacotado diverge da Etapa 1.')
        with ZipFile(routines) as archive:
            check(archive.testzip() is None and self.definitions['trg_ação'] in
                  [archive.read(name).decode() for name in archive.namelist() if name.endswith('.sql')],
                  'ZIP de rotinas não preservou a fonte do trigger.')
        return f'ZIP completo {sha256(target)}; ZIP de rotinas {sha256(routines)}; manifesto e fontes conferidos.'

    def prepare_ui(self):
        if self.ui_ready:
            return
        if self.ui_directory is not None:
            raise Blocked('Inicialização do cofre descartável falhou nesta execução.')
        self.ui_directory = case_dir(self.root, 'flet-callbacks')
        if self.key_mode == 'native':
            native = _native_backend()
            check(type(native).__name__ == 'WinVaultKeyring', 'Fixture não recebeu o Credential Manager Windows.')
            self.ui_backend = LabCredential(self.ui_directory, native)
            self.report.environment['credencial_temporaria'] = {
                'backend': type(native).__name__, 'servico': self.ui_backend.service,
                'conta': self.ui_backend.account,
            }
        else:
            self.ui_backend = ReadOnlyKey(secrets.token_hex(32))
        self.data = fixture(self.ui_directory)
        p = self.data['profile']
        p['ssh_hops'][0]['password'] = marker()
        p['proxy']['password'] = marker()
        try:
            with closing(self.ui_vault()) as vault:
                store_fixture(vault, self.data)
                self.report.environment['sqlcipher'] = vault.db.execute('PRAGMA cipher_version').fetchone()[0]
        except VaultUnavailable as exc:
            if self.key_mode == 'native' and exc.__cause__ and getattr(exc.__cause__, 'winerror', None):
                raise Blocked(f'Credential Manager indisponível ({safe_error(exc.__cause__)}).') from None
            raise
        self.ui_master = bytes.fromhex(self.ui_backend.get_password(SERVICE, str(database_file(self.ui_directory))))
        self.ui_ready = True

    def ui_vault(self):
        database_file(self.ui_directory)
        return Vault(directory=self.ui_directory, backend=self.ui_backend,
                     sqlcipher_module=driver())

    def cleanup_ui(self):
        if not isinstance(self.ui_backend, LabCredential):
            return
        backend = self.ui_backend
        try:
            backend.remove_owned()
        except Exception as exc:
            self.report.add('Z03 Limpeza da credencial Flet', 'REAL', FAILED,
                            f'Falha ao remover apenas a entrada de laboratório {backend.service} '
                            f'e conta {backend.account} ({safe_error(exc)}).')
        else:
            if self.ui_ready:
                self.report.add('Z03 Limpeza da credencial Flet', 'REAL', APPROVED,
                                'Entrada criada pelo runner removida e ausência verificada no WinVaultKeyring.')

    def local_connect(self, profile):
        check(profile.kind == 'sqlite' and Path(profile.database).resolve() == self.path
              and not profile.ssh_hops and profile.proxy.get('kind', 'none') == 'none',
              'Conexão fora da base SQLite de laboratório.')
        return connectors.connect(profile)

    @contextmanager
    def page(self, *, unavailable=False, dispatch=False):
        self.prepare_ui()
        live = []

        def open_vault():
            if unavailable:
                raise VaultUnavailable('Cofre de laboratório indisponível.')
            vault = self.ui_vault()
            live.append(vault)
            return vault

        with patch.object(app, 'Vault', side_effect=open_vault), \
             patch.object(app, 'connect', side_effect=self.local_connect), \
             patch.object(app, 'discover_databases', side_effect=forbidden), \
             patch.object(app, 'probe_ssh_hop', side_effect=forbidden), \
             patch.object(app, 'probe_proxy', side_effect=forbidden), \
             patch('dbre.discovery.read_firebird_default_charset', side_effect=forbidden):
            try:
                if dispatch:
                    with asyncio.Runner() as runtime:
                        transport = FletReplay(runtime)
                        session = transport.session

                        async def start():
                            session.attach_connection(transport)
                            transport.send_message(Message(
                                MessageAction.REGISTER_CLIENT,
                                RegisterClientResponseBody(session_id=session.id,
                                                           page_patch=session.get_page_patch(), error=''),
                            ))
                            session.start_updates_scheduler()
                            app.main(session.page)

                        async def close():
                            session.close()
                            await asyncio.sleep(0)

                        token = _replay_context.set(transport)
                        try:
                            runtime.run(start())
                            yield session.page
                        finally:
                            try:
                                runtime.run(close())
                            finally:
                                _replay_context.reset(token)
                else:
                    page = RecordingPage()
                    app.main(page)
                    yield page
            finally:
                for vault in live:
                    vault.close()

    def open_settings(self, page):
        page.appbar.actions[0].on_click(None)
        return page.dialogs[-1]

    def prefer(self):
        with self.page() as page:
            check(page.theme_mode == ft.ThemeMode.LIGHT, 'Tema salvo não restaurado na inicialização.')
            editor = self.open_settings(page)
            find(editor, label='Tema da interface').value = 'dark'
            find(editor, label='Registros padrão por página do grid').value = '100'
            find(editor, label='Host/IP inicial').value = 'host-padrao.invalid'
            find(editor, label='SGBD inicial').value = 'sqlite'
            find(editor, label='Diretório padrão de exportação').value = str(self.output)
            find(editor, label='Guardar metadados dos inventários no cofre').value = True
            activate(editor, 'Salvar')
            check(page.theme_mode == ft.ThemeMode.DARK, 'Mudança de tema não refletida no callback.')
        with self.page() as page:
            check(page.theme_mode == ft.ThemeMode.DARK and
                  input_below(page.controls, 'Servidor / IP').value == 'host-padrao.invalid',
                  'Tema escuro ou host inicial não reapareceu.')
            editor = self.open_settings(page)
            check(find(editor, label='Registros padrão por página do grid').value == '100'
                  and find(editor, label='SGBD inicial').value == 'sqlite'
                  and find(editor, label='Diretório padrão de exportação').value == str(self.output),
                  'Grid/SGBD inicial/pasta padrão divergiram na reabertura da interface.')
            page.pop_dialog()
            input_below(page.controls, 'Arquivo SQLite').value = str(self.path)
            connect = find(page.controls, text='Conectar ao banco')
            asyncio.run(connect.on_click(None))
            check(find(page.controls, label='Registros por página').value == '100',
                  'Grid da etapa Explorar não iniciou com a preferência.')
        return 'Troca claro→escuro, preferências reabertas, SQLite local conectado e grid aberto com 100 registros por página.'

    def stages(self):
        with self.page() as page:
            editor = self.open_settings(page)
            for name, body, number in (('Análise', 'Analisar.\nSegunda linha.', 3), ('Revisão', 'Revisar.', 4)):
                activate(editor, 'Adicionar etapa')
                event(find(editor, label=f'Etapa {number}: título'), name)
                event(find(editor, label='Instruções (Markdown)', index=number - 2), body)
            activate(editor, 'Subir', index=2)
            activate(editor, 'Remover etapa', index=0)
            check(any(isinstance(node, ft.Text)
                      and node.value == 'Etapa 1 fixa: engenharia reversa (não editável)'
                      for node in walk(editor)), 'Etapa 1 fixa não aparece no diálogo.')
            check(not any(getattr(node, 'label', '') == 'Etapa 1: título' for node in walk(editor)),
                  'A etapa 1 ficou editável.')
            activate(editor, 'Salvar')
        with closing(self.ui_vault()) as vault:
            saved = vault.get('stages')
        check(saved == [{'title': 'Revisão', 'body': 'Revisar.'},
                        {'title': 'Análise', 'body': 'Analisar.\nSegunda linha.'}], 'Ordem/edições dos prompts divergiram.')
        return 'Criação, edição, movimentação, exclusão e ordem conferidas no SQLCipher; Etapa 1 fixa.'

    def database_autocomplete(self):
        self.prepare_ui()
        saved = self.data['profile']
        direct = Profile(kind=saved['kind'], host=saved['host'], port=None, database=saved['database'],
                         user=saved['user'], password=marker(), client_library=saved['client_library'])
        routed = replace(direct, password=marker(), ssh_hops=saved['ssh_hops'], proxy={})
        with closing(self.ui_vault()) as vault:
            vault.remember(direct, True)
            vault.remember(routed, True)
        with self.page(dispatch=True) as page:
            controls = page.controls
            engine = find(controls, label='SGBD')
            host = input_below(controls, 'Servidor / IP')
            port = input_below(controls, 'Porta')
            user = input_below(controls, 'Usuário')
            password = find(controls, label='Senha')
            remember = self.remember_control(page)
            event(engine, direct.kind, select=True)
            database = input_below(controls, 'Alias ou caminho do arquivo .FDB')
            verify_suggestions((host, port, user, database), [direct.password, routed.password, saved['password']])
            event(remember, False)
            event(host, 'diferente.invalid')
            event(host, direct.host, select=True)
            event(port, '')
            event(user, 'outro')
            event(user, direct.user, select=True)
            check(host.value == direct.host and user.value == direct.user and not password.value,
                  'Selecionar identidade com Lembrar desativado preencheu credencial ou não aplicou a seleção.')
            event(remember, True)

            def expect_secret(expected, route):
                actual_identity = database_identity(engine.value, host.value, port.value, user.value, False, route)
                expected_identity = database_identity(expected.kind, expected.host, expected.port, expected.user,
                                                      expected.windows_auth,
                                                      route_identity(expected.ssh_hops, expected.proxy))
                comparison = identity_result(
                    ('SGBD', 'host', 'porta efetiva', 'usuário', 'autenticação', 'rota'),
                    actual_identity, expected_identity,
                )
                check(actual_identity == expected_identity and password.value == expected.password,
                      f'Identidade exata do banco não recuperou a credencial. {comparison}.')
                return comparison

            event(user, 'outro')
            transport = _replay_context.get()
            transport.expected_value = direct.password.encode('utf-8')
            event(user, direct.user, select=True)
            exact = expect_secret(direct, route_identity([], {}))
            check(transport.sent_expected, 'O Flet não publicou atualização da senha após selecionar a identidade.')
            transport.expected_value = None
            event(port, '3050')
            expect_secret(direct, route_identity([], {}))
            for field, wrong, original, selected, label in (
                (host, 'diferente.invalid', direct.host, False, 'host'),
                (port, '3051', '3050', False, 'porta efetiva'),
                (user, 'outro', direct.user, False, 'usuário'),
                (engine, 'firebird3', direct.kind, True, 'SGBD'),
            ):
                event(field, wrong, select=selected)
                check(not password.value, f'Segredo de banco foi retido com {label}=diferente.')
                event(field, original, select=selected)
                expect_secret(direct, route_identity([], {}))

            dialog = self.route_controls(page)
            hop = self.ssh_fields(dialog)
            route = routed.ssh_hops[0]
            event(hop.auth, route['auth'], select=True)
            event(hop.key, route['key_file'], select=True)
            event(hop.host, route['host'], select=True)
            event(hop.user, route['user'], select=True)
            disable = find(dialog, label='Proxy antes do primeiro salto SSH / banco')
            event(disable, 'none', select=True)
            activate(dialog, 'Salvar rota')
            check(last_dialog(page) is None, 'A rota válida de laboratório não foi salva.')
            routed_exact = expect_secret(routed, route_identity(routed.ssh_hops, {'kind': 'none'}))
            activate(page.controls, 'SSH / Proxy (múltiplos saltos)')
            dialog = last_dialog(page)
            check(dialog is not None, 'Diálogo SSH não reabriu.')
            event(self.ssh_fields(dialog).user, 'outro')
            activate(dialog, 'Salvar rota')
            check(last_dialog(page) is None and not password.value,
                  'Segredo de banco foi retido com rota=diferente.')
            check({('AutoComplete', 'select'), ('AutoComplete', 'change')} <= transport.events,
                  'O teste não despachou os dois eventos do AutoComplete Flet.')
        return (f'Identidade direta {exact}. Identidade roteada {routed_exact}. '
                'Porta padrão omitida/3050, on_select/on_change, Lembrar e invalidação de destino conferidos.')

    def integrated_auth_autocomplete(self):
        self.prepare_ui()
        saved = Profile(kind='sqlserver', host='sql-lab.invalid', port=1444, database='lab',
                        user='login-lab', password=marker(), windows_auth=False,
                        odbc_driver=self.data['libraries']['sqlserver_odbc'])
        with closing(self.ui_vault()) as vault:
            vault.remember(saved, True)
        with self.page(dispatch=True) as page:
            controls = page.controls
            event(find(controls, label='SGBD'), 'sqlserver', select=True)
            host = input_below(controls, 'Servidor / IP')
            port = input_below(controls, 'Porta')
            user = input_below(controls, 'Usuário')
            auth = find(controls, label='Autenticação Windows integrada (sem usuário/senha)')
            password = find(controls, label='Senha')
            event(host, saved.host, select=True)
            event(port, str(saved.port))
            event(user, saved.user, select=True)
            check(password.value == saved.password, 'Identidade SQL exata não recuperou seu segredo.')
            event(auth, True)
            event(user, saved.user, select=True)
            check(not password.value and password.disabled,
                  'Autocomplete preencheu senha de login SQL com autenticação integrada ativada.')
            with patch.object(app, 'discover_databases', return_value=[]) as discovery:
                activate(controls, '1. Buscar bancos disponíveis')
                check(discovery.call_count == 1 and discovery.call_args.args[0].windows_auth
                      and not discovery.call_args.args[0].password,
                      'O perfil de descoberta integrado recebeu uma senha de login SQL.')
            event(auth, False)
            check(password.value == saved.password and not password.disabled,
                  'Retorno à identidade SQL exata não restaurou a credencial correta.')
        return ('O login integrado limpou o campo e o perfil de descoberta. A identidade SQL exata '
                'restaurou a credencial ao retornar.')

    def remember_control(self, page):
        return find(page.controls, label='Lembrar conexão e credenciais no cofre criptografado')

    def route_controls(self, page):
        engine = find(page.controls, label='SGBD')
        if engine.value != 'firebird25':
            event(engine, 'firebird25', select=True)
        activate(page.controls, 'SSH / Proxy (múltiplos saltos)')
        dialog = last_dialog(page)
        check(dialog is not None, 'Diálogo de rota não abriu.')
        activate(dialog, prefix='Adicionar salto')
        return dialog

    @staticmethod
    def ssh_fields(dialog, index=0):
        return SimpleNamespace(
            host=input_below(dialog, f'Salto {index + 1} · Host/IP'),
            port=input_below(dialog, 'Porta SSH', index=index),
            user=input_below(dialog, 'Usuário SSH', index=index),
            auth=find(dialog, label='Autenticação', index=index),
            key=input_below(dialog, 'Chave privada (caminho)', index=index),
            password=find(dialog, label='Senha SSH', index=index),
            passphrase=find(dialog, label='Passphrase da chave privada', index=index),
        )

    def ssh_autocomplete(self):
        self.prepare_ui()
        key_file = self.data['libraries']['ssh_key']
        bob = {'host': 'ssh-lab.invalid', 'port': None, 'user': 'Bob', 'auth': 'password',
               'key_file': key_file, 'password': marker(), 'key_passphrase': marker()}
        lower = dict(bob, user='bob', password=marker(), key_passphrase=marker())
        key = dict(bob, port=22, auth='key', password=marker(), key_passphrase=marker())
        agent = dict(bob, auth='agent', password=marker(), key_passphrase=marker())
        incomplete = dict(key, key_file='', key_passphrase=marker())
        with closing(self.ui_vault()) as vault:
            for item in (bob, lower, key, agent, incomplete):
                vault.remember_ssh(item)
            profiles = vault.ssh_profiles()
            incomplete_id = next(row['id'] for row in vault.saved_connections('ssh')
                                 if row['host'] == bob['host'] and row['auth'] == 'key' and not row['key_file'])
            users = {row['user']: row['password'] for row in profiles
                     if row['host'] == bob['host'] and row['auth'] == 'password'}
            check(users == {'Bob': bob['password'], 'bob': lower['password']},
                  'Usuários SSH com caixa distinta foram fundidos no SQLCipher.')

        def matches(fields, saved):
            actual = ssh_identity(fields.host.value, fields.port.value, fields.user.value, fields.auth.value, fields.key.value)
            expected = ssh_identity(saved['host'], saved['port'], saved['user'], saved['auth'], saved['key_file'])
            credible = (fields.password.value or '', fields.passphrase.value or '')
            required = (saved['password'] if saved['auth'] == 'password' else '',
                        saved['key_passphrase'] if saved['auth'] == 'key' else '')
            comparison = identity_result(('host', 'porta efetiva', 'usuário', 'método', 'caminho ativo'), actual, expected)
            check(actual == expected and credible == required,
                  f'Identidade SSH exata não restaurou somente o segredo do método ativo. {comparison}.')
            return comparison

        with self.page(dispatch=True) as page:
            dialog = self.route_controls(page)
            activate(dialog, prefix='Adicionar salto')
            one = self.ssh_fields(dialog, 0)
            two = self.ssh_fields(dialog, 1)
            remember = self.remember_control(page)
            transport = _replay_context.get()
            verify_suggestions((one.host, one.port, one.user, one.key),
                               [item[field] for item in (bob, lower, key, agent, incomplete)
                                for field in ('password', 'key_passphrase')])
            event(remember, False)
            event(one.host, bob['host'], select=True)
            event(one.user, bob['user'], select=True)
            check(not one.password.value and not one.passphrase.value,
                  'SSH preencheu segredo com Lembrar desativado.')
            event(remember, True)
            event(one.user, 'outro')
            event(one.user, bob['user'], select=True)
            password_match = matches(one, bob)
            event(one.key, str(self.root / 'chave-inativa'))
            matches(one, bob)
            event(one.port, '')
            matches(one, bob)
            event(one.port, '22')
            matches(one, bob)
            event(two.host, lower['host'], select=True)
            event(two.user, lower['user'], select=True)
            matches(two, lower)
            event(one.user, lower['user'], select=True)
            matches(one, lower)
            event(one.user, bob['user'], select=True)
            matches(one, bob)
            for field, changed, original, label in (
                (one.host, 'distinto.invalid', bob['host'], 'host'),
                (one.port, '2222', '22', 'porta efetiva'),
                (one.user, 'outro', bob['user'], 'usuário'),
            ):
                event(field, changed)
                check(not one.password.value and not one.passphrase.value,
                      f'SSH reteve uma credencial com {label}=diferente.')
                event(field, original)
                matches(one, bob)
                matches(two, lower)
            event(one.auth, 'agent', select=True)
            agent_match = matches(one, agent)
            event(one.auth, 'key', select=True)
            check(not one.password.value and not one.passphrase.value,
                  'SSH reteve um segredo com método=diferente e caminho ativo=diferente.')
            event(one.key, key_file, select=True)
            key_match = matches(one, key)
            for field, changed, original, label in (
                (one.host, 'distinto.invalid', key['host'], 'host'),
                (one.port, '2222', '22', 'porta efetiva'),
                (one.user, lower['user'], key['user'], 'usuário'),
                (one.key, key_file + '-outra', key_file, 'caminho ativo'),
            ):
                event(field, changed)
                check(not one.password.value and not one.passphrase.value,
                      f'SSH reteve uma credencial com {label}=diferente.')
                event(field, original)
                matches(one, key)
                matches(two, lower)
            event(one.key, '')
            check(not one.password.value and not one.passphrase.value,
                  'Caminho ativo=diferente. Histórico sem caminho preencheu a passphrase.')
            history = find(dialog, label='Credenciais salvas · salto 1 (cofre SSH)')
            event(history, incomplete_id, select=True)
            check(not one.password.value and not one.passphrase.value,
                  'A seleção explícita de um histórico sem caminho ativo preencheu a passphrase.')
            activate(dialog, 'Salvar rota')
            check(dialog.open, 'Uma rota SSH por chave sem caminho foi aceita.')
            matches(two, lower)
            check({('AutoComplete', 'select'), ('AutoComplete', 'change')} <= transport.events,
                  'O teste não despachou os dois eventos do AutoComplete Flet.')
        return (f'Identidade senha {password_match}. Identidade chave {key_match}. Identidade agente {agent_match}. '
                'Dois saltos independentes, Bob/bob, porta padrão, Lembrar e invalidação conferidos.')

    def route_autocomplete(self, kind):
        if kind == 'ssh':
            return self.ssh_autocomplete()
        check(kind == 'proxy', 'Categoria de rota desconhecida no runner.')
        self.prepare_ui()
        bob = dict(self.data['profile']['proxy'], user='Bob', password=marker())
        lower = dict(bob, user='bob', password=marker())
        with closing(self.ui_vault()) as vault:
            for item in (bob, lower):
                vault.remember_proxy(item)
            users = {row['user']: row['password'] for row in vault.proxy_profiles()
                     if row['host'] == bob['host'] and row['user'] in {'Bob', 'bob'}}
            check(users == {'Bob': bob['password'], 'bob': lower['password']},
                  'Histórico proxy fundiu identidades de usuários com caixa distinta.')
        check(route_identity([], bob) != route_identity([], dict(bob, user='Bob ')),
              'Rotas com usuário proxy literal diferente se tornaram equivalentes.')
        with self.page(dispatch=True) as page:
            dialog = self.route_controls(page)
            host = input_below(dialog, 'Host/IP do proxy')
            port = input_below(dialog, 'Porta')
            user = input_below(dialog, 'Usuário proxy')
            password = find(dialog, label='Senha do proxy')
            protocol = find(dialog, label='Proxy antes do primeiro salto SSH / banco')
            check({item.value for item in host.suggestions} == {bob['host']},
                  'As sugestões de host do proxy misturaram domínios.')
            verify_suggestions((host, port, user), tuple(users.values()))
            event(protocol, bob['kind'], select=True)
            event(host, bob['host'], select=True)
            event(port, str(bob['port']))
            event(user, bob['user'], select=True)
            check(password.value == bob['password'], 'Identidade proxy exata não recebeu senha correta.')
            event(user, lower['user'], select=True)
            check(password.value == lower['password'], 'Mudança de caixa reutilizou a senha de outra conta proxy.')
            event(user, bob['user'], select=True)
            for field, value, select, label in (
                (host, 'diferente.invalid', False, 'host'), (port, '2222', False, 'porta'),
                (user, 'outro', False, 'usuário'), (user, 'Bob ', False, 'usuário com espaço final'),
                (protocol, 'http', True, 'tipo de proxy'),
            ):
                original = field.value
                event(field, value, select=select)
                check(not password.value, f'Proxy reteve segredo com {label}=diferente.')
                event(field, original, select=select)
                check(password.value == bob['password'], 'Proxy não restaurou o segredo na identidade original.')
        return 'Proxy separou Bob/bob e descartou o segredo ao mudar host, porta, usuário ou tipo.'

    def library_suggestions(self):
        keys = self.data['libraries']
        captions = {'firebird': 'Caminho da biblioteca (editável manualmente)',
                    'oracle': 'Diretório ou caminho do oci.dll (editável manualmente)',
                    'sqlserver_odbc': 'Driver ODBC (somente fallback legado)'}
        with self.page() as page:
            for kind, caption in captions.items():
                field = input_below(page.controls, caption)
                check(isinstance(field, ft.AutoComplete), 'O campo de caminho perdeu o autocomplete.')
                values = {suggestion.value for suggestion in field.suggestions}
                check(values == {keys[kind]}, 'Sugestões de biblioteca foram misturadas ou omitidas.')
            dialog = self.route_controls(page)
            ssh = input_below(dialog, 'Chave privada (caminho)')
            check({suggestion.value for suggestion in ssh.suggestions} == {keys['ssh_key']},
                  'O caminho de chave SSH não apareceu na categoria esperada.')
        return 'Firebird, Oracle, ODBC e chave SSH reapareceram somente na categoria correta.'

    def no_vault(self):
        self.prepare_ui()
        original = sha256(database_file(self.ui_directory))
        with self.page(unavailable=True) as page:
            remember = find(page.controls, label='Lembrar conexão e credenciais no cofre criptografado')
            check(remember.disabled and not remember.value and any(
                str(getattr(control, 'value', '')).startswith('Cofre indisponível: sessão sem persistência')
                for control in walk(page.controls)), 'Aplicativo não apresentou sessão sem persistência.')
        check(sha256(database_file(self.ui_directory)) == original, 'A sessão sem cofre alterou o arquivo existente.')
        return 'Lembrar desabilitado, aviso visível e volume de laboratório preservado.'

    def error_redaction(self):
        sentinel = marker()
        with self.page() as page:
            event(find(page.controls, label='SGBD'), 'sqlite', select=True)
            input_below(page.controls, 'Arquivo SQLite').value = str(self.path)
            action = find(page.controls, text='Conectar ao banco')
            with patch.object(app, 'connect', side_effect=RuntimeError('Diagnóstico sintético ' + sentinel)):
                asyncio.run(action.on_click(None))
            texts = [str(node.value) for node in walk(page.controls + page.dialogs) if isinstance(node, ft.Text)]
        check(texts and all(sentinel not in display for display in texts),
              'O erro de driver injetado chegou à interface com o marcador sensível.')
        return 'Mensagem de falha apresentada com marcador sensível redigido.'

    def historical_token_age(self):
        self.prepare_ui()
        marker_value = marker()
        now = int(time.time())
        with closing(self.ui_vault()) as vault:
            history = vault.get('history')
            token = vault.fernet.encrypt_at_time(marker_value.encode(), now - 365 * 24 * 60 * 60)
            try:
                vault.fernet.decrypt_at_time(token, ttl=60, current_time=now)
            except InvalidToken:
                pass
            else:
                check(False, 'O controle Fernet com TTL deveria recusar o token antigo.')
            old_history = vault.get('history')
            history[0]['password'] = 'enc:' + token.decode('ascii')
            vault.put('history', history)
        try:
            with closing(self.ui_vault()) as reopened:
                check(reopened.profiles()[0]['password'] == marker_value,
                      'O comportamento sem TTL do histórico divergiu na reabertura.')
        finally:
            with closing(self.ui_vault()) as vault:
                vault.put('history', old_history)
        return ('Token de laboratório retrodatado em 365 dias permaneceu legível após reabertura; '
                'o controle de Fernet com TTL de 60 s rejeitou a mesma amostra.')

    def export_redaction(self):
        self.prepare_ui()
        with closing(self.ui_vault()) as vault:
            saved_token = vault.get('history')[0]['password'][4:].encode('ascii')
        separate = [self.data['profile']['ssh_hops'][0]['password'], self.data['profile']['proxy']['password']]
        needles = secret_encodings(secret_values(self.data) + separate) + key_encodings(self.ui_master) + [saved_token]
        artifacts = sorted(path for path in self.output.iterdir() if path.is_file())
        check(len(artifacts) >= 10, 'Número insuficiente de exportações para a inspeção.')
        for path in artifacts:
            check(no_needles(path.read_bytes(), needles), f'Segredo apareceu no arquivo {path.name}.')
            if path.suffix in ('.zip', '.xlsx', '.ods'):
                with ZipFile(path) as archive:
                    check(all(no_needles(archive.read(item), needles) for item in archive.namelist()),
                          f'Segredo apareceu em um membro de {path.name}.')
        return f'{len(artifacts)} arquivos e respectivos membros ZIP/XLSX/ODS, sem marcadores, chaves ou token de laboratório.'

    def main(self):
        r = self.report
        r.run('E03 SQLite e catálogo real', 'REAL', self.prepare)
        if self.inventories:
            for fmt in ('txt', 'md', 'sql'):
                r.run(f'E04 Self-contained {fmt.upper()}', 'REAL', lambda: self.self_contained(fmt))
            for fmt in ('csv', 'json', 'xml', 'xlsx', 'ods'):
                r.run(f'E05 Exportação {fmt.upper()}', 'REAL', lambda: self.tabular(fmt))
            for fmt in ('xlsx', 'ods'):
                r.run(f'E06 Limites {fmt.upper()}', 'REAL', lambda: self.limits(fmt))
                r.run(f'E06b Limite pós-escape {fmt.upper()}', 'REAL', lambda: self.formula_boundary(fmt))
            r.run('E07 ZIP completo e ZIP de rotinas', 'REAL', self.bundles)
            r.run('E08 Busca de segredos nas exportações', self.case_mode, self.export_redaction)
        for name, function in (
            ('E09 Preferências, tema e grid', self.prefer), ('E10 Edição de prompts', self.stages),
            ('E11 Autocomplete do banco', self.database_autocomplete),
            ('E11b Autocomplete com autenticação integrada', self.integrated_auth_autocomplete),
            ('E12 Autocomplete SSH', lambda: self.route_autocomplete('ssh')),
            ('E13 Autocomplete proxy', lambda: self.route_autocomplete('proxy')),
            ('E14 Sugestões de caminhos por categoria', self.library_suggestions),
            ('E15 Flet sem cofre', self.no_vault),
            ('E16 Redação de erro de driver na interface', self.error_redaction),
        ):
            r.run(name, self.case_mode, function)
        r.run('E17a Token antigo em histórico sem TTL', self.case_mode, self.historical_token_age)
        r.add(HISTORY_EXPIRATION, 'REVISÃO', UNTESTED,
              'A aplicação não implementa TTL de tokens nem expiração temporal de histórico.')
        r.run('E19 Encaminhamento HTTP/TCP no Windows', 'REAL (loopback)', http_loopback)
        r.run('E20 Diagnóstico ODBC IM014 redigido', 'SIMULADO (pyodbc real, erro injetado)', simulated_odbc_arch)


def forbidden(*args, **kwargs):
    raise AssertionError('Rede indisponível no runner offline.')


async def show_desktop(root):
    version = metadata.version('flet')
    caches = [Path.home() / '.flet' / 'client' / f'flet-desktop-{flavor}-{version}' / 'flet'
              for flavor in ('full', 'light')]
    cache = next((entry for entry in caches if (entry / 'flet.exe').is_file()), None)
    if cache is None:
        raise Blocked('Cliente desktop correspondente indisponível em cache.')
    directory = case_dir(root, 'flet-visual')
    backend = ReadOnlyKey(secrets.token_hex(32))
    opened = []
    session = asyncio.Event()

    def open_vault():
        database_file(directory)
        vault = Vault(directory=directory, backend=backend, sqlcipher_module=driver())
        opened.append(vault)
        return vault

    async def target(page):
        app.main(page)
        page.title = 'Homologação DBRE ' + root.name[-8:]
        page.update()
        session.set()

    # Impede seleção de um servidor remoto via variáveis Flet preexistentes no processo.
    config = {'FLET_VIEW_PATH': str(cache), 'FLET_SERVER_IP': '127.0.0.1', 'FLET_SERVER_PORT': '0',
              'FLET_FORCE_WEB_SERVER': 'false'}
    try:
        with patch.dict(os.environ, config), patch.multiple(
            app, Vault=open_vault, connect=forbidden, discover_databases=forbidden,
            probe_ssh_hop=forbidden, probe_proxy=forbidden,
        ), patch('dbre.discovery.read_firebird_default_charset', side_effect=forbidden):
            try:
                await asyncio.wait_for(ft.run_async(target, host='127.0.0.1', view=ft.AppView.FLET_APP), timeout=120)
            except TimeoutError:
                if not session.is_set():
                    raise Blocked('Cliente Flet não abriu uma sessão na janela antes do tempo limite.') from None
    finally:
        for vault in opened:
            vault.close()
    check(session.is_set(), 'O cliente encerrou sem construir uma página.')
    return 'A janela Flet iniciou com perfil SQLite descartável e sessão local.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--visual', action='store_true', help='Abre uma janela de laboratório por até 120 segundos.')
    parser.add_argument('--key-mode', choices=('native', 'memory'), default='native',
                        help='Credential Manager descartável por padrão ou chave local em memória.')
    args = parser.parse_args()
    report = Report('flet-visual' if args.visual else 'offline', make_root())
    if args.visual:
        print('Título da janela: Homologação DBRE ' + report.root.name[-8:], flush=True)
        report.run('E18 Janela desktop Flet', 'MISTO (GUI real, chave em memória)',
                   lambda: asyncio.run(show_desktop(report.root)))
    else:
        suite = Offline(report, key_mode=args.key_mode)
        try:
            suite.main()
        finally:
            suite.cleanup_ui()
    return report.finish(optional_untested=(HISTORY_EXPIRATION,))


if __name__ == '__main__':
    raise SystemExit(main())
