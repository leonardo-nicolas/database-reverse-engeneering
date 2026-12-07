"""Engenharia Reversa — GUI assistente Flet 1.0.

Executar: python app.py  (após pip install -r requirements.txt).
As consultas são SOMENTE leitura. Faça contagem exata fora do horário de pico.
"""
from __future__ import annotations
from dataclasses import dataclass

if __name__ == '__main__':
    from time import perf_counter

    _desktop_started_at = perf_counter()
else:
    # O launcher exibe a splash antes de importar a interface como módulo.
    import asyncio
    from collections import Counter
    from contextlib import suppress
    from datetime import datetime
    from pathlib import Path
    import threading
    from typing import Any, Callable
    from urllib.parse import urlsplit
    import flet as ft

    from dbre.app_info import APP_TITLE, WINDOW_ICON
    from dbre.connectors import connect, query, sqlserver_driver_name
    from dbre.discovery import DISCOVERABLE, SCHEMA_CAPABLE, DatabaseOption, discover_databases, discover_schemas, read_firebird_default_charset, effective_charset
    from dbre.model import Profile, Dataset, KINDS
    from dbre.service import load
    from dbre.cancellation import CancellationController, InventoryCancelled
    from dbre.exports import export_dataset, export_routines_folder, EXTS, safe_filename
    from dbre.export_selection import choose_inventories, missing_inventories, ROUTINE_FILTERS
    from dbre.self_contained import export_self_contained, SELF_CONTAINED_EXTS, SELF_CONTAINED_DESCRIPTIONS
    from dbre.prompts import first_stage, custom_stage
    from dbre.settings import Vault, VaultCorrupt, VaultUnavailable
    from dbre.native_updates import (current_target, official_url, app_version, available_packages,
        download_package, managed_clients, managed_versions, external_versions,
        validate_client_path, client_path_key, NativeLibraryError, ManagedClient, Target)
    from dbre.saved_connections import caption, description
    from dbre.errors import public_error
    from dbre.credential_binding import SecretBinding, database_identity, ssh_identity, proxy_identity, route_identity
    from dbre.tunnels import validate_route, has_route, probe_ssh_hop, probe_proxy
    from dbre.optional_drivers import MissingDriver
    from dbre.driver_ui import DriverPanel, open_driver_dialog
    from dbre.help_ui import open_help

OPTIONS={
    'sqlserver':'SQL Server (2008 R2+)',
    'firebird25':'Firebird 1.0–2.5 (flags 1/0)',
    'firebird3':'Firebird 3.0+ (flags booleanas)',
    'mysql':'MySQL',
    'mariadb':'MariaDB',
    'postgresql':'PostgreSQL',
    'oracle':'Oracle legado (11g R2+)',
    'db2':'IBM Db2 LUW',
    'sqlite':'SQLite / SQLCipher',
}

ENGINE_DRIVERS = {
    'sqlserver': 'mssql', 'firebird25': 'fdb', 'firebird3': 'firebird',
    'mysql': 'mysql', 'mariadb': 'mysql', 'postgresql': 'postgres',
    'oracle': 'oracle', 'db2': 'db2',
}

PREVIEW_COLUMNS={
    'banco':['Banco','CharsetBanco','CollationBanco','VersaoSGBD','ComentarioBanco'],
    'tabelas':['Schema','ComentarioSchema','Tabela','ComentarioTabela','CharsetBanco','CollationBanco','CharsetTabela','CollationTabela','OrdemColuna','Coluna','TipoColuna','TamanhoMaximo','PermiteNulo','ChavePrimaria','ValorPadrao','ColunaComputada','CharsetColuna','CollationColuna','ComentarioColuna'],
    'views':['Schema','ComentarioSchema','Tabela','ComentarioTabela','CharsetBanco','CollationBanco','OrdemColuna','Coluna','TipoColuna','CharsetColuna','CollationColuna','ComentarioColuna','DefinicaoView'],
    'indices':['Schema','Tabela','Indice','OrdemColunaIndice','Coluna','TipoIndice','Unico','ChavePrimaria','IndiceParcial','Ordenacao','ComentarioIndice'],
    'fks':['SchemaOrigem','TabelaOrigem','ForeignKey','ComentarioForeignKey','PosicaoPar','ColunaOrigem','SchemaDestino','TabelaDestino','ColunaDestino','OnUpdate','OnDelete'],
    'contagens':['Schema','Tabela','TotalRegistros','Erro'],
    'rotinas':['Schema','TipoObjeto','NomeObjeto','TabelaVinculada','Assinatura','CodigoFonte','ComentarioObjeto'],
}


@dataclass(repr=False)
class MainStartupData:
    vault: Vault | None
    vault_error: str
    preferences: dict
    stages: list
    saved_profiles: list[dict]
    last_connection_id: str | None
    last_connection: dict | None
    native_target: Target
    libraries: dict[str, tuple[list[str], list[ManagedClient]]]

def load_library_suggestions(vault, target, category, *, scan_managed=True):
    paths = vault.library_paths(category) if vault else []
    items = []
    if vault and scan_managed and category in ('firebird', 'oracle'):
        try:
            items = managed_clients(vault.path.parent, target, category)
        except (OSError, ImportError):
            pass  # Histórico manual continua disponível.
    return paths, items


def prepare_main(report: Callable[..., None] | None = None) -> MainStartupData:
    """Carrega os dados iniciais sem criar controles nem abrir conexões de banco."""
    if report is None:
        report = lambda *_: None
    report('Abrindo cofre criptografado...', 'Cofre nativo, SQLCipher e verificação de integridade.')
    vault = None
    vault_error = ''
    try:
        vault = Vault()
    except (VaultUnavailable, VaultCorrupt, OSError) as exc:
        vault_error = public_error(exc)
        report('Cofre indisponível', 'A sessão poderá ser usada sem persistência.')
    try:
        report('Carregando preferências...')
        preferences = vault.get('preferences', {}) if vault else {}
        report('Carregando conexões salvas...')
        saved_profiles = vault.saved_connections('database') if vault else []
        last_id = None
        last_connection = None
        if vault and preferences.get('restore_last_connection', False) and saved_profiles:
            last_id = vault.get('last_connection_id', saved_profiles[0]['id'])
            if last_id:
                last_connection = vault.saved_profile('database', last_id, include_secrets=True)

        report('Localizando bibliotecas nativas...', 'Caminhos salvos e clientes do SGBD inicial.')
        native_target = current_target()
        engine = last_connection['kind'] if last_connection else preferences.get('engine')
        active_client = 'firebird' if (engine or '').startswith('firebird') else engine
        libraries = {category: load_library_suggestions(
            vault, native_target, category, scan_managed=category == active_client,
        ) for category in ('firebird', 'oracle', 'sqlserver_odbc')}

        report('Carregando prompts de IA...')
        stages = vault.get('stages', []) if vault else []
        return MainStartupData(vault, vault_error, preferences, stages, saved_profiles,
                               last_id, last_connection, native_target, libraries)
    except Exception:
        if vault is not None:
            with suppress(Exception):
                vault.close()
        raise


def main(page: ft.Page, startup: MainStartupData | None = None):
    startup = startup if startup is not None else prepare_main()
    vault = startup.vault
    vault_error = startup.vault_error
    native_target = startup.native_target
    native_root=vault.path.parent if vault else None
    prefs = startup.preferences
    stages = startup.stages
    results: dict[str,Dataset]={}
    current={'step':1,'kind':'tabelas','page':0,'connected':False,'busy':False,'profile':None,
             'prompt_created':False,'stage2_unlocked':False,'cancel_controller':None,'batch_running':False}
    cancel_event=threading.Event()

    def notice(message: str):
        page.show_dialog(ft.SnackBar(content=ft.Text(str(message))))

    def error(message: str):
        notice('⚠️ '+str(message))

    engine=ft.Dropdown(label='SGBD',width=310,value=prefs.get('engine','sqlite'),
                       options=[ft.DropdownOption(key=k,text=v) for k,v in OPTIONS.items()])
    # AutoComplete aceita um IP/host/porta/caminho novo, além das sugestões do histórico.
    host=ft.AutoComplete(value=prefs.get('host','localhost'),width=250)
    port=ft.AutoComplete(value='',width=110)
    database=ft.AutoComplete(value='',width=420)
    database_label=ft.Text('Arquivo SQLite',size=12,color=ft.Colors.OUTLINE)
    database_selection=ft.Dropdown(label='Banco encontrado (selecione)',width=440,
                                  options=[],disabled=True,visible=False)
    discovery_info=ft.Text('Conecte primeiro ao servidor para listar os bancos.',size=12,
                           color=ft.Colors.OUTLINE,visible=False)
    username=ft.AutoComplete(value='',width=220)
    password=ft.TextField(label='Senha',password=True,can_reveal_password=True,width=250)
    charset=ft.AutoComplete(value='',width=260)
    use_default_charset=ft.Checkbox(label='Usar charset padrão do banco selecionado',value=True)
    odbc=ft.AutoComplete(value='ODBC Driver 17 for SQL Server',width=330)
    legacy_fallback=ft.Checkbox(label='Permitir fallback ODBC somente para SQL Server 2008 R2 ou anterior',value=False)
    windows_auth=ft.Checkbox(label='Autenticação Windows integrada (sem usuário/senha)',value=False)
    tls=ft.Dropdown(label='Criptografia TLS (mssql-python)',value='yes',width=180,
                    options=[ft.DropdownOption('yes','Sim'),ft.DropdownOption('no','Não (legado)')])
    trust_cert=ft.Checkbox(label='Confiar no certificado do servidor (risco)',value=False)
    embedded=ft.Checkbox(label='Conexão Firebird embarcada',value=False)
    dialect=ft.Dropdown(label='SQL Dialect Firebird legado',value='3',width=205,
                        options=[ft.DropdownOption('3','Dialect 3'),ft.DropdownOption('1','Dialect 1')])
    fbclient=ft.AutoComplete(value='',width=620)
    oracle_client=ft.AutoComplete(value='',width=620)
    native_choices={kind:ft.Dropdown(label='Clientes baixados em Configurações',width=620,options=[])
                    for kind in ('firebird','oracle')}
    native_status={kind:ft.Text('',size=12,color=ft.Colors.OUTLINE) for kind in native_choices}
    native_items={kind:[] for kind in native_choices}
    native_fields={'firebird':fbclient,'oracle':oracle_client}
    library_fields={**native_fields,'sqlserver_odbc':odbc}
    native_default={kind:ft.TextButton('Usar padrão do driver / limpar caminho') for kind in native_choices}
    native_refresh={kind:ft.TextButton('Detectar novamente',icon=ft.Icons.REFRESH) for kind in native_choices}
    async def open_native_site(kind):
        await ft.UrlLauncher().launch_url(official_url(kind,native_target))

    async def firebird_download_link(_):
        await open_native_site('firebird')

    async def oracle_download_link(_):
        await open_native_site('oracle')

    def open_custom_native_link(_):
        url=ft.TextField(label='URL do fornecedor ou download',hint_text='https://...',width=510)
        async def launch(_):
            value=(url.value or '').strip()
            try:
                parsed=urlsplit(value)
                if (parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username
                        or parsed.password or any(ch.isspace() for ch in value)):
                    raise ValueError()
                await ft.UrlLauncher().launch_url(value)
            except Exception:
                url.error_text='Informe um link HTTP/HTTPS válido, sem credenciais na URL.'
                page.update()
                return
            page.pop_dialog()
        page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Abrir link de download próprio'),
            content=ft.Column([url,ft.Text('O navegador abrirá o link. Baixe apenas de uma fonte confiável, extraia o pacote e selecione a biblioteca local. A aplicação não instala nem executa arquivos desse link.',size=12)],tight=True),
            actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),ft.Button('Abrir no navegador',on_click=launch)]))

    native_hint=f'{native_target.label} · arquitetura do processo da aplicação'
    fbclient_group=ft.Column([ft.Text('Biblioteca Firebird (DLL / SO / dylib)',size=12),native_choices['firebird'],
        native_status['firebird'],ft.Row([native_refresh['firebird'],native_default['firebird']],wrap=True),
        ft.Text('Caminho da biblioteca (editável manualmente)',size=12),fbclient,
        ft.Row([ft.TextButton('Baixar fbclient (site oficial)',icon=ft.Icons.DOWNLOAD,on_click=firebird_download_link),
            ft.TextButton('Abrir link próprio',icon=ft.Icons.OPEN_IN_NEW,on_click=open_custom_native_link)],wrap=True),
        ft.Text(native_hint+' · escolha cliente compatível com a versão do servidor.',size=12),
        ft.Text('Download gerenciado: Configurações → Atualizações. Trocar cliente em uso pode exigir reiniciar a aplicação.',size=12)],spacing=3)
    oracle_client_group=ft.Column([ft.Text('Diretório Oracle Instant Client (Thick)',size=12),native_choices['oracle'],
        native_status['oracle'],ft.Row([native_refresh['oracle'],native_default['oracle']],wrap=True),
        ft.Text('Diretório ou caminho do oci.dll (editável manualmente)',size=12),oracle_client,
        ft.Row([ft.TextButton('Baixar Oracle Instant Client Basic',icon=ft.Icons.DOWNLOAD,on_click=oracle_download_link),
            ft.TextButton('Abrir link próprio',icon=ft.Icons.OPEN_IN_NEW,on_click=open_custom_native_link)],wrap=True),
        ft.Text(native_hint+' · pacote Basic completo, compatível com o servidor.',size=12),
        ft.Text('Download gerenciado: Configurações → Atualizações. Modo Thin não exige OCI. Trocar cliente em uso exige reiniciar.',size=12)],spacing=3)
    odbc_group=ft.Column([ft.Text('Driver ODBC (somente fallback legado)',size=12),odbc],spacing=3)
    oracle_identifier=ft.Dropdown(label='Identificador Oracle',value='service',width=220,
         options=[ft.DropdownOption('service','SERVICE_NAME'),ft.DropdownOption('sid','SID')])
    thick=ft.Checkbox(label='Oracle Thick mode (necessário para Oracle 11g)',value=True)
    encrypted=ft.Checkbox(label='SQLite criptografado via SQLCipher',value=False)
    sqlite_key=ft.TextField(label='Senha/chave SQLCipher',password=True,can_reveal_password=True,width=340)
    tips=ft.Text('Credenciais não entram nos relatórios.',size=12,color=ft.Colors.OUTLINE)
    conn_status=ft.Text('Ainda não conectado',color=ft.Colors.OUTLINE)
    current.update(discovered=[],discovered_signature=None,db_info=None)

    remember=ft.Checkbox(label='Lembrar conexão e credenciais no cofre criptografado',value=bool(vault),disabled=not vault)
    history=ft.Dropdown(label='Conexões bem-sucedidas (selecione para preencher)',width=650,options=[])
    saved_profiles=[]
    db_binding=SecretBinding()
    route_hops: list[dict[str, Any]]=[]
    route_proxy: dict[str, Any]={'kind':'none'}
    route_status=ft.Text('Conexão direta, sem SSH ou proxy.',size=12,color=ft.Colors.OUTLINE)
    def refresh_route_status():
        detail=[]
        if route_proxy.get('kind','none')!='none':
            detail.append(f"Proxy {route_proxy['kind'].upper()} {route_proxy.get('host')}:{route_proxy.get('port')}")
        if route_hops:
            detail.append('SSH: '+' → '.join(f"{h.get('user','?')}@{h.get('host','?')}:{h.get('port',22)}" for h in route_hops))
        route_status.value=' | '.join(detail) if detail else 'Conexão direta, sem SSH ou proxy.'
    preferred_database={'name':''}
    def current_db_identity():
        route=route_identity(route_hops, route_proxy)
        return database_identity(engine.value,host.value,port.value,username.value,
                                 bool(windows_auth.value) and engine.value=='sqlserver',route)

    def clear_database_secret():
        db_binding.clear()
        password.value=''

    def sync_native_choice(category):
        control=native_fields[category]
        choice=native_choices[category]
        value=(control.value or '').strip()
        match=next((item for item in native_items[category]
                    if client_path_key(item.path)==client_path_key(value)),None) if value else None
        choice.value=match.path if match else None
        count=len(native_items[category])
        status=f'{count} cliente(s) compatível(is) com a arquitetura encontrado(s).'
        if match:
            status+=f' Selecionado: versão {match.version} (download gerenciado).'
        elif value:
            status+=' Caminho personalizado mantido; será validado ao conectar.'
        elif count:
            if count==1:
                status+=f' Versão {native_items[category][0].version} disponível.'
            status+=' Escolha uma versão acima ou informe seu próprio caminho.'
        else:
            status+=' Informe seu caminho, use o padrão do driver ou baixe em Atualizações.'
        native_status[category].value=status

    def apply_library_suggestions(category, paths, items):
        control=library_fields[category]
        if category in native_choices:
            native_items[category]=items
            native_choices[category].options=[ft.DropdownOption(key=item.path,
                text=f'{item.version} · {native_target.label} · {Path(item.path).parent.name if category=="firebird" else Path(item.path).name}')
                for item in items]
            native_choices[category].disabled=not bool(items)
            paths=list(dict.fromkeys([item.path for item in items]+paths))
            sync_native_choice(category)
        control.suggestions=[ft.AutoCompleteSuggestion(key=v,value=v) for v in paths]

    def library_suggestions(category: str):
        apply_library_suggestions(category,*load_library_suggestions(vault,native_target,category))

    def saved_captions(category, rows):
        labels=[caption(category,row) for row in rows]
        counts=Counter(label.casefold() for label in labels)
        return {row['id']: (f"{label} · {row['id'][:8]}" if counts[label.casefold()]>1 else label)
                for row,label in zip(rows,labels)}

    def saved_aliases(category, rows):
        labels=saved_captions(category,rows)
        # O cliente Flet filtra pela chave e exibe o valor.
        return [ft.AutoCompleteSuggestion(key=f"{labels[row['id']]} | id={row['id']}",value=labels[row['id']])
                for row in rows if row['label']]

    def selected_alias(event, rows):
        selection=getattr(event,'selection',None)
        key=getattr(selection,'key',None)
        label=getattr(selection,'value',None)
        if isinstance(key,str) and isinstance(label,str):
            prefix=f'{label} | id='
            if key.startswith(prefix):
                saved_id=key[len(prefix):]
                return next((entry['id'] for entry in rows if entry['id']==saved_id and entry['label']),None)
        return None

    def apply_history(rows):
        saved_profiles[:]=rows
        filter_history()
        categories={'host':host,'port':port,'database':database,'user':username,'charset':charset}
        for key,control in categories.items():
            values=sorted({str(item.get(key) or '') for item in saved_profiles if item.get(key)})
            control.suggestions=[ft.AutoCompleteSuggestion(key=value,value=value) for value in values]
            if key in ('host','database'):
                control.suggestions+=saved_aliases('database',saved_profiles)

    def refresh_history():
        apply_history(vault.saved_connections('database') if vault else [])
        for category in library_fields:
            library_suggestions(category)

    def apply_saved_profile(p, *, initializing=False):
        if p is None:
            return
        preferred_database['name']=p['database']
        invalidate_connection(invalidate_discovery=True)
        engine.value=p['kind']
        for control,key in [(host,'host'),(port,'port'),(database,'database'),(username,'user'),(password,'password'),(charset,'charset'),(odbc,'odbc_driver'),(legacy_fallback,'allow_legacy_fallback'),(windows_auth,'windows_auth'),(tls,'encryption'),(trust_cert,'trust_server_certificate'),(embedded,'embedded'),(thick,'oracle_thick'),(oracle_identifier,'oracle_identifier'),(encrypted,'sqlite_encrypted'),(sqlite_key,'sqlite_key'),(use_default_charset,'auto_charset')]:
            control.value=p.get(key,'') if control is not port else str(p.get(key) or '')
        dialect.value=str(p['sql_dialect'])
        fbclient.value=p['client_library'] if p['kind'].startswith('firebird') else ''
        oracle_client.value=p['client_library'] if p['kind']=='oracle' else ''
        sync_native_choice('firebird')
        sync_native_choice('oracle')
        route_hops[:]=[dict(h) for h in p.get('ssh_hops',[])]
        route_proxy.clear(); route_proxy.update(p.get('proxy') or {'kind':'none'})
        refresh_route_status()
        db_binding.clear()
        if not windows_auth.value and password.value:
            db_binding.bind(current_db_identity(), password.value)
        else:
            password.value=''
        # Embedded mode always requires fresh confirmation.
        embedded.value=False
        refresh_connection_fields(initializing=initializing)

    def restore_history(_):
        if history.value and vault:
            apply_saved_profile(vault.saved_profile(
                'database',history.value,include_secrets=bool(remember.value)))

    history_search=ft.TextField(label='Pesquisar histórico por nome, host, usuário ou banco',width=650)
    def filter_history(event=None):
        term=(history_search.value or '').strip().casefold()
        labels=saved_captions('database',saved_profiles)
        options=[ft.DropdownOption(saved_id,label) for saved_id,label in labels.items() if term in label.casefold()]
        history.options=options
        if history.value not in {option.key for option in options}:
            history.value=None
        if event is not None:
            page.update()
    history_search.on_change=filter_history
    history.on_select=restore_history
    apply_history(startup.saved_profiles)
    for category, (paths, items) in startup.libraries.items():
        apply_library_suggestions(category,paths,items)

    def snapshot_profile() -> Profile:
        try:
            parsed_port=int(port.value.strip()) if port.value.strip() else None
            if parsed_port is not None and not 1<=parsed_port<=65535:
                raise ValueError('Porta fora da faixa 1–65535.')
        except Exception as exc:
            raise ValueError('Porta inválida: '+str(exc)) from exc
        kind=engine.value or 'sqlite'
        if windows_auth.value and kind=='sqlserver':
            clear_database_secret()
        return Profile(kind=kind,host=(host.value or '').strip(),port=parsed_port,
                       database=((database_selection.value or '') if kind in DISCOVERABLE
                                 else (database.value or '')).strip(),
                       user=(username.value or '').strip(),password=(db_binding.get(current_db_identity())
                       if not (windows_auth.value and kind=='sqlserver') else ''),
                       charset=(charset.value or '').strip(),odbc_driver=(odbc.value or '').strip(),
                       allow_legacy_fallback=bool(legacy_fallback.value),
                       windows_auth=bool(windows_auth.value and kind=='sqlserver'),encryption=tls.value or 'yes',
                       trust_server_certificate=bool(trust_cert.value),embedded=bool(embedded.value),
                       client_library=((fbclient.value or '').strip() if kind.startswith('firebird')
                                       else (oracle_client.value or '').strip() if kind=='oracle' else ''),
                       sql_dialect=int(dialect.value or '3'),oracle_thick=bool(thick.value),
                       oracle_identifier=oracle_identifier.value or 'service',
                       sqlite_encrypted=bool(encrypted.value),sqlite_key=sqlite_key.value or '',
                       ssh_hops=[dict(h) for h in route_hops],proxy=dict(route_proxy))

    def connection_signature(p:Profile) -> tuple:
        # Apenas comparação em memória, nunca gravar senha em arquivo/log.
        return (p.kind,p.host,p.port,p.user,p.password,p.odbc_driver,p.allow_legacy_fallback,p.windows_auth,
                p.encryption,p.trust_server_certificate,
                repr(p.ssh_hops),repr(p.proxy))

    def invalidate_connection(*, invalidate_discovery:bool=False):
        current['connected']=False
        current['profile']=None
        results.clear()
        current['prompt_created']=False
        current['stage2_unlocked']=False
        if invalidate_discovery:
            current['discovered']=[]
            current['discovered_signature']=None
            current['db_info']=None
            database_selection.options=[]
            database_selection.value=None
            database_selection.disabled=True
            if (engine.value or 'sqlite') in DISCOVERABLE:
                discovery_info.value='Credenciais ou servidor alterados. Busque os bancos novamente.'
        conn_status.value='Conexão pendente: valide a seleção atual.'

    async def browse_db(_):
        files=await ft.FilePicker().pick_files(allow_multiple=False)
        if files and files[0].path:
            database.value=files[0].path
            invalidate_connection()
            page.update()

    async def browse_fbclient(_):
        files=await ft.FilePicker().pick_files(allow_multiple=False)
        if files and files[0].path:
            fbclient.value=files[0].path
            sync_native_choice('firebird')
            invalidate_connection()
            page.update()

    async def browse_oracle_client(_):
        path=await ft.FilePicker().get_directory_path()
        if path:
            oracle_client.value=path
            sync_native_choice('oracle')
            invalidate_connection()
            page.update()

    async def browse_oracle_dll(_):
        files=await ft.FilePicker().pick_files(allow_multiple=False)
        if files and files[0].path:
            oracle_client.value=files[0].path
            sync_native_choice('oracle')
            invalidate_connection()
            page.update()

    def refresh_charset_fields(_=None, *, publish=True):
        kind=engine.value or 'sqlite'
        has_setting=kind in ('mysql','mariadb','postgresql','firebird25','firebird3')
        use_default_charset.visible=has_setting or kind=='sqlserver'
        use_default_charset.disabled=(kind=='sqlserver')
        if kind=='sqlserver':
            use_default_charset.value=True  # Encoding gerenciado por mssql-python (e seu protocolo nativo).
        charset.visible=has_setting
        charset.disabled=bool(use_default_charset.value)
        if publish:
            page.update()

    def refresh_connection_fields(_=None, *, initializing=False):
        kind=engine.value or 'sqlite'
        is_sqlite=kind=='sqlite'
        is_fb=kind.startswith('firebird')
        is_oracle=kind=='oracle'
        is_sqlserver=kind=='sqlserver'
        is_discoverable=kind in DISCOVERABLE
        engine_driver.visible = kind in ENGINE_DRIVERS
        if not initializing:
            if is_fb:
                library_suggestions('firebird')
            elif is_oracle:
                library_suggestions('oracle')
        for control in (host,port,username,password):
            control.visible=not is_sqlite
        password.disabled=bool(is_sqlserver and windows_auth.value)
        username.disabled=bool(is_sqlserver and windows_auth.value)
        database.visible=database_label.visible=not is_discoverable
        database_selection.visible=discovery_info.visible=is_discoverable
        discover_button.visible=is_discoverable
        connect_button.content=ft.Text('2. Conectar ao banco escolhido' if is_discoverable else 'Conectar ao banco')
        database_label.value=('Arquivo SQLite' if is_sqlite else 'Alias ou caminho do arquivo .FDB' if is_fb
                        else 'Nome do banco Db2 (DATABASE)' if kind=='db2'
                        else 'Nome do banco Oracle / serviço / SID' if is_oracle else 'Banco')
        file_btn.visible=is_sqlite or is_fb and bool(embedded.value)
        windows_auth.visible=tls.visible=trust_cert.visible=legacy_fallback.visible=is_sqlserver
        odbc.visible=odbc_group.visible=is_sqlserver and bool(legacy_fallback.value)
        embedded.visible=fbclient.visible=fbclient_group.visible=fbclient_btn.visible=is_fb
        dialect.visible=kind=='firebird25'
        oracle_client.visible=oracle_client_group.visible=oracle_client_btn.visible=oracle_dll_btn.visible=thick.visible=oracle_identifier.visible=is_oracle
        encrypted.visible=sqlite_key.visible=is_sqlite
        if is_sqlserver:
            username.visible=password.visible=not bool(windows_auth.value)
        refresh_charset_fields(publish=False)
        if is_sqlite:
            tips.value='SQLite: informe o arquivo. O engine interpreta automaticamente o PRAGMA encoding; conexão em modo leitura.'
        elif is_fb:
            tips.value='Firebird: informe o alias ou caminho do .FDB e, opcionalmente, o fbclient. '
            tips.value+='Embarcado exige confirmação. Charset padrão será identificado em conexão preliminar NONE.'
        elif is_discoverable:
            tips.value=('Etapa A: conecte ao banco administrativo (master, postgres/template1, ou sem schema no MySQL). '
                        'Etapa B: escolha o banco e conecte com charset padrão ou manual.')
            if is_sqlserver:
                tips.value+=' SQL Server: mssql-python é o driver principal. ODBC só em falha de protocolo e após verificar versão <=2008 R2. CP da collation é informativa.'
        elif is_oracle:
            tips.value='Oracle: informe SERVICE_NAME ou SID. Charset é negociado pelo driver, não por um parâmetro de conexão SQL.'
        else:
            tips.value='Db2 LUW: informe DATABASE/alias. O cliente Db2 gerencia a conversão do codepage.'
        if not initializing:
            page.update()

    def reset_server_event(_=None):
        invalidate_connection(invalidate_discovery=True)
        page.update()

    def reset_final_event(_=None):
        invalidate_connection()
        refresh_charset_fields()

    def select_database(_=None):
        kind=engine.value or 'sqlite'
        name=database_selection.value
        choice=next((x for x in current['discovered'] if x.name==name),None)
        current['db_info']=choice
        invalidate_connection()
        if choice is not None:
            discovery_info.value=(f'Banco: {choice.name} | Charset declarado: {choice.charset or "indisponível"} | '
                                  f'Collation: {choice.collation or "indisponível"}.')
        else:
            discovery_info.value='Selecione um banco retornado pela listagem.'
        page.update()

    def engine_changed(_=None):
        clear_database_secret()
        invalidate_connection(invalidate_discovery=True)
        database.value=''
        charset.value=''
        use_default_charset.value=True
        refresh_connection_fields()
        # Alternar SGBD pode completar a identidade de uma conexão já salva.
        # A busca continua exata e não reaproveita segredos de outros motores.
        autocomplete_connection_changed(None)

    def warn_embedded(e):
        invalidate_connection()
        if e.control.value:
            def decline(_):
                embedded.value=False
                page.pop_dialog()
                refresh_connection_fields()
            def accept(_):
                page.pop_dialog()
                refresh_connection_fields()
            page.show_dialog(ft.AlertDialog(modal=True,
                title=ft.Text('Atenção: conexão Firebird embarcada'),
                content=ft.Text('O engine embarcado abre diretamente o arquivo local. '
                                'Verifique compatibilidade de versão, exclusividade, permissões e se o banco está em uso por servidor. '
                                'Não utilize diretamente um banco de produção ativo.'),
                actions=[ft.TextButton('Cancelar',on_click=decline),ft.Button('Compreendo o risco',on_click=accept)]))
        else:
            refresh_connection_fields()

    async def list_databases(_):
        if current['busy']:
            return
        current['busy']=True
        invalidate_connection(invalidate_discovery=True)
        try:
            p=snapshot_profile()
            conn_status.value='Conectando ao banco administrativo e listando bancos acessíveis...'
            page.update()
            choices=await asyncio.to_thread(discover_databases,p)
            current['discovered']=choices
            current['discovered_signature']=connection_signature(p)
            database_selection.options=[ft.DropdownOption(key=c.name, text=c.name) for c in choices]
            database_selection.disabled=not bool(choices)
            if preferred_database['name'] in {c.name for c in choices}:
                database_selection.value=preferred_database['name']
                select_database()
            discovery_info.value=(f'{len(choices)} banco(s) acessível(is). Escolha um abaixo para abrir a conexão final.'
                                  if choices else 'Nenhum banco acessível encontrado. Confira as permissões.')
            conn_status.value='✅ Listagem concluída. Agora selecione um banco e clique em Conectar ao banco escolhido.'
        except Exception as exc:
            conn_status.value='Falha ao listar bancos.'
            error(public_error(exc))
            if isinstance(exc, MissingDriver):
                open_driver_dialog(page, exc.key)
        finally:
            current['busy']=False
            page.update()

    def final_profile() -> Profile:
        p=snapshot_profile()
        kind=p.kind
        if kind.startswith('firebird') or (kind=='oracle' and p.oracle_thick):
            p.client_library=validate_client_path('oracle' if kind=='oracle' else 'firebird',p.client_library,native_target)
        if kind in DISCOVERABLE:
            if not current['discovered_signature'] or current['discovered_signature']!=connection_signature(p):
                raise ValueError('Servidor/credenciais mudaram. Refaça a listagem antes de conectar.')
            choice=next((c for c in current['discovered'] if c.name==p.database),None)
            if choice is None:
                raise ValueError('Selecione um banco da lista obtida na primeira etapa.')
            p.database_charset=choice.charset or ''
            p.database_collation=choice.collation or ''
            p.charset=effective_charset(kind,use_default=bool(use_default_charset.value),
                                        declared=choice.charset,manual=charset.value or '')
        elif kind in ('firebird25','firebird3'):
            # Preenchido no worker, pois exige conexão de leitura preliminar com NONE.
            p.charset=charset.value.strip() if not use_default_charset.value else ''
        else:
            p.charset=''  # Oracle, Db2, SQL Server e SQLite: driver/engine gerenciam encoding.
        return p

    async def test_connect(_):
        if current['busy']:
            return
        try:
            p=final_profile()
            auto_charset=bool(use_default_charset.value)
            current['busy']=True
            conn_status.value='Abrindo conexão final...'
            page.update()
            def worker():
                from dbre.discovery import read_firebird_default_charset
                if p.kind in ('firebird25','firebird3'):
                    if auto_charset:
                        cs=read_firebird_default_charset(p)
                        p.database_charset=cs or ''
                        p.charset=effective_charset(p.kind,use_default=True,declared=cs,manual='')
                    else:
                        p.charset=effective_charset(p.kind,use_default=False,declared=None,manual=p.charset)
                c=connect(p)
                try:
                    if p.kind=='sqlserver':
                        actual=query(c,'SELECT DB_NAME() AS Banco')[0].get('Banco')
                        if str(actual).casefold()!=p.database.casefold():
                            raise RuntimeError('Conectado ao banco inesperado: '+str(actual))
                        return 'Driver: '+sqlserver_driver_name(c)+'. Charset gerenciado pelo driver; collation: '+(p.database_collation or 'indisponível')
                    elif p.kind in ('mysql','mariadb'):
                        actual=query(c,'SELECT DATABASE() AS Banco')[0].get('Banco')
                        if actual!=p.database:
                            raise RuntimeError('Conectado ao banco inesperado: '+str(actual))
                        cs=query(c,'SELECT @@character_set_client AS CharsetAtivo')[0]['CharsetAtivo']
                        return 'Charset ativo na sessão: '+str(cs)
                    elif p.kind=='postgresql':
                        actual=query(c,'SELECT current_database() AS "Banco"')[0].get('Banco')
                        if actual!=p.database:
                            raise RuntimeError('Conectado ao banco inesperado: '+str(actual))
                        cs=query(c,'SHOW client_encoding')[0]
                        return 'Charset ativo na sessão: '+str(next(iter(cs.values()),'indisponível'))
                    elif p.kind=='sqlite':
                        c.execute('SELECT 1').fetchone()
                    return ('Charset declarado: '+p.database_charset if p.database_charset
                            else 'Encoding/charset gerenciado pelo SGBD e driver')
                finally:
                    c.close()
            detail=await asyncio.to_thread(worker)
            current['profile']=p
            current['connected']=True
            results.clear()
            current['prompt_created']=False
            current['stage2_unlocked']=False
            if p.kind in SCHEMA_CAPABLE:
                schema_choice.value='__user__'
                try:
                    owners=await asyncio.to_thread(discover_schemas,p)
                    set_schema_options(owners)
                except Exception as schema_exc:
                    set_schema_options([])
                    schema_status.value=('Conexão válida, mas listagem de schemas indisponível: '
                                         +public_error(schema_exc)+' Selecione Todos ou atualize a listagem.')
            else:
                schema_choice.visible=schema_reload.visible=schema_status.visible=False
                available_schemas.clear()
            conn_status.value=f'✅ Conectado a {p.database}. {detail}. Escolha o inventário na etapa 2.'
            if vault and remember.value:
                try:
                    vault.remember(p,bool(use_default_charset.value))
                    refresh_history()
                except Exception:
                    notice('Conectado, mas não foi possível salvar no cofre.')
            next_step(2)
        except Exception as exc:
            current['connected']=False
            current['profile']=None
            message=str(exc) if isinstance(exc,NativeLibraryError) else public_error(exc)
            error(message)
            conn_status.value='Falha na conexão final: '+message
            if isinstance(exc, MissingDriver):
                open_driver_dialog(page, exc.key)
        finally:
            current['busy']=False
            page.update()

    file_btn=ft.Button('Procurar arquivo...',icon=ft.Icons.FOLDER_OPEN,on_click=browse_db)
    engine_driver = ft.TextButton('Driver Python', icon=ft.Icons.EXTENSION_OUTLINED,
                                 on_click=lambda _: open_driver_dialog(page, ENGINE_DRIVERS.get(engine.value)))
    fbclient_btn=ft.Button('Selecionar fbclient...',icon=ft.Icons.FOLDER_OPEN,on_click=browse_fbclient)
    oracle_client_btn=ft.Button('Selecionar diretório...',icon=ft.Icons.FOLDER_OPEN,on_click=browse_oracle_client)
    oracle_dll_btn=ft.Button('Selecionar arquivo OCI...',icon=ft.Icons.FOLDER_OPEN,on_click=browse_oracle_dll)
    discover_button=ft.Button('1. Buscar bancos disponíveis',icon=ft.Icons.SEARCH,on_click=list_databases)
    connect_button=ft.Button('2. Conectar ao banco escolhido',icon=ft.Icons.LINK,on_click=test_connect)

    engine.on_select=engine_changed
    def windows_auth_changed(_):
        clear_database_secret()
        reset_server_event()
        refresh_connection_fields()
        # Quando retornar de autenticação integrada para SQL, recuperar apenas
        # a credencial salva correspondente à identidade SQL exata.
        autocomplete_connection_changed(None)
    windows_auth.on_change=windows_auth_changed
    embedded.on_change=warn_embedded
    database_selection.on_select=select_database
    use_default_charset.on_change=reset_final_event
    def accept_selected_autocomplete_value(event):
        """Garante seleção efetiva antes da busca de credencial.

        Flet AutoComplete informa e.selection.value no on_select; em alguns
        cenários os callbacks recebem a seleção antes da atualização visual.
        Não modifica campos nos eventos on_change (digitação manual).
        """
        selection=getattr(event,'selection',None)
        control=getattr(event,'control',None)
        if selection is not None and control is not None:
            selected=getattr(selection,'value',None)
            if selected is not None:
                control.value=selected

    def autocomplete_connection_changed(event):
        alias=selected_alias(event,saved_profiles)
        if alias:
            history_search.value=''
            filter_history()
            history.value=alias
            restore_history(event)
            return
        accept_selected_autocomplete_value(event)
        reset_server_event()
        identity=current_db_identity()
        if bool(windows_auth.value) and (engine.value or 'sqlite')=='sqlserver':
            clear_database_secret()
            return
        if db_binding.invalidate_if_changed(identity):
            password.value=''  # E11: não reter senha do host/usuário anterior.
        # Reutilização automática apenas para identidade do servidor autenticado
        # e credencial única (nenhuma sugestão jamais contém o segredo).
        if vault and remember.value and not password.value:
            candidates=[p for p in saved_profiles if
                database_identity(p.get('kind'),p.get('host'),p.get('port'),p.get('user'),
                    p.get('windows_auth'),route_identity(p.get('ssh_hops'),p.get('proxy'))) == identity]
            valid_secrets={(vault.saved_profile('database',row['id']) or {}).get('password') or ''
                           for row in candidates}
            if len(valid_secrets)==1:
                secret=valid_secrets.pop()
                if secret:
                    password.value=secret
                    db_binding.bind(identity,secret)
        # A alteração programática do campo de senha precisa ser publicada
        # explicitamente na página (não apenas armazenada no objeto Flet).
        page.update()

    def database_password_changed(_):
        db_binding.bind(current_db_identity(),password.value or '')
        reset_server_event()

    for control in (host,port,username):
        control.on_change=autocomplete_connection_changed
        control.on_select=autocomplete_connection_changed
    password.on_change=database_password_changed
    odbc.on_change=reset_server_event
    tls.on_select=reset_server_event
    trust_cert.on_change=reset_server_event
    legacy_fallback.on_change=lambda _: (reset_server_event(), refresh_connection_fields())
    def direct_database_changed(event):
        if selected_alias(event,saved_profiles):
            autocomplete_connection_changed(event)
            return
        accept_selected_autocomplete_value(event)
        reset_final_event()
        if engine.value not in DISCOVERABLE:
            autocomplete_connection_changed(None)
    database.on_change=direct_database_changed
    database.on_select=direct_database_changed
    for control in (charset,):
        control.on_change=reset_final_event
        control.on_select=reset_final_event
    sqlite_key.on_change=reset_final_event
    odbc.on_select=reset_final_event
    def native_path_changed(event,category):
        accept_selected_autocomplete_value(event)
        sync_native_choice(category)
        reset_final_event()
    def select_native_client(_,category):
        selected=native_choices[category].value
        if selected and any(item.path==selected for item in native_items[category]):
            native_fields[category].value=selected
            sync_native_choice(category)
            reset_final_event()
    def clear_native_path(_,category):
        native_fields[category].value=''
        sync_native_choice(category)
        reset_final_event()
    def refresh_native_list(_,category):
        library_suggestions(category)
        page.update()
    for category,control in native_fields.items():
        control.on_change=lambda e,k=category:native_path_changed(e,k)
        control.on_select=lambda e,k=category:native_path_changed(e,k)
        native_choices[category].on_select=lambda e,k=category:select_native_client(e,k)
        native_default[category].on_click=lambda e,k=category:clear_native_path(e,k)
        native_refresh[category].on_click=lambda e,k=category:refresh_native_list(e,k)
    for control in (dialect,oracle_identifier):
        control.on_select=reset_final_event
    thick.on_change=encrypted.on_change=reset_final_event

    def open_route_editor(_):
        if (engine.value or 'sqlite')=='sqlite' or bool(embedded.value):
            error('Túneis SSH/proxy exigem SGBD de rede; SQLite/Firebird embarcado são locais.')
            return
        draft_hops=[dict(h) for h in route_hops]
        draft_proxy=dict(route_proxy)
        hop_controls=ft.Column(spacing=8)
        ssh_saved=vault.saved_connections('ssh') if vault else []
        proxy_saved=vault.saved_connections('proxy') if vault else []
        saved_keys=vault.library_paths('ssh_key') if vault else []

        def suggestions(values):
            cleaned=sorted({str(value) for value in values if str(value or '').strip()})
            return [ft.AutoCompleteSuggestion(key=v,value=v) for v in cleaned]

        proxy_kind=ft.Dropdown(label='Proxy antes do primeiro salto SSH / banco',width=220,
            value=draft_proxy.get('kind','none'),
            options=[ft.DropdownOption(v,t) for v,t in [('none','Sem proxy'),('socks5','SOCKS5'),
                                                         ('socks4','SOCKS4'),('http','HTTP CONNECT')]])
        proxy_host=ft.AutoComplete(value=draft_proxy.get('host',''),width=270,
                                  suggestions=suggestions(p.get('host') for p in proxy_saved)+saved_aliases('proxy',proxy_saved))
        proxy_port=ft.AutoComplete(value=str(draft_proxy.get('port') or ''),width=110,
                                  suggestions=suggestions(p.get('port') for p in proxy_saved))
        proxy_user=ft.AutoComplete(value=draft_proxy.get('user',''),width=210,
                                  suggestions=suggestions(p.get('user') for p in proxy_saved))
        proxy_password=ft.TextField(label='Senha do proxy',value=draft_proxy.get('password',''),
                                    password=True,can_reveal_password=True,width=220)
        proxy_binding=SecretBinding()
        proxy_binding.bind(proxy_identity(proxy_kind.value,proxy_host.value,proxy_port.value,proxy_user.value),
                           proxy_password.value or '')
        proxy_test_status=ft.Text('Teste de proxy ainda não executado.',size=12,color=ft.Colors.OUTLINE)
        proxy_history=ft.Dropdown(label='Credenciais anteriores de proxy (cofre separado)',width=540,
            options=[ft.DropdownOption(saved_id,label) for saved_id,label in saved_captions('proxy',proxy_saved).items()])

        def sync_proxy_fields():
            identity=proxy_identity(proxy_kind.value,proxy_host.value,proxy_port.value,proxy_user.value)
            if proxy_binding.invalidate_if_changed(identity):
                proxy_password.value=''
            if (proxy_kind.value or 'none')=='none':
                proxy_binding.clear()
                proxy_password.value=''
            draft_proxy.update({'kind':proxy_kind.value or 'none','host':(proxy_host.value or '').strip(),
                                'port':(proxy_port.value or '').strip() or None,
                                'user':proxy_user.value or '',
                                'password':proxy_binding.get(identity)})

        def match_proxy(event=None):
            alias=selected_alias(event,proxy_saved)
            if alias:
                proxy_history.value=alias
                restore_proxy(event)
                return
            accept_selected_autocomplete_value(event)
            sync_proxy_fields()
            if not (vault and remember.value) or proxy_password.value:
                page.update()
                return
            identity=proxy_identity(proxy_kind.value,proxy_host.value,proxy_port.value,proxy_user.value)
            matched=[p for p in proxy_saved if proxy_identity(p.get('kind'),p.get('host'),
                      p.get('port'),p.get('user'))==identity]
            if len(matched)==1 and (proxy_kind.value or 'none')!='none':
                profile=vault.saved_profile('proxy',matched[0]['id']) or {}
                proxy_password.value=profile.get('password') or ''
                proxy_binding.bind(identity,proxy_password.value)
                sync_proxy_fields()
            page.update()

        def restore_proxy(_):
            if not (vault and proxy_history.value):
                return
            p=vault.saved_profile('proxy',proxy_history.value,include_secrets=bool(remember.value))
            if p is None:
                return
            proxy_kind.value=p.get('kind') or 'none'
            proxy_host.value=p.get('host') or ''
            proxy_port.value=str(p.get('port') or '')
            proxy_user.value=p.get('user') or ''
            proxy_password.value=(p.get('password') or '') if remember.value else ''
            proxy_binding.bind(proxy_identity(proxy_kind.value,proxy_host.value,proxy_port.value,proxy_user.value),
                               proxy_password.value)
            sync_proxy_fields()
            page.update()

        def proxy_password_changed(_):
            proxy_binding.bind(proxy_identity(proxy_kind.value,proxy_host.value,proxy_port.value,proxy_user.value),
                               proxy_password.value)
            sync_proxy_fields()

        for field in (proxy_host,proxy_port,proxy_user):
            field.on_change=match_proxy
            field.on_select=match_proxy
        proxy_kind.on_select=match_proxy
        proxy_history.on_select=restore_proxy
        proxy_password.on_change=proxy_password_changed

        async def test_proxy(_):
            sync_proxy_fields()
            proxy_test_status.value='Testando conexão TCP através do proxy...'
            page.update()
            try:
                hop=draft_hops[0] if draft_hops else None
                target_host=(hop or {}).get('host') or (host.value or '').strip()
                target_port=int((hop or {}).get('port') or (port.value or 0) or
                                {'sqlserver':1433,'postgresql':5432,'mysql':3306,'mariadb':3306,
                                 'firebird25':3050,'firebird3':3050,'oracle':1521,'db2':50000}.get(engine.value or '',0))
                result=await asyncio.to_thread(probe_proxy,dict(draft_proxy),target_host,target_port)
                proxy_test_status.value='✅ '+result
                if vault and remember.value:
                    vault.remember_proxy(draft_proxy)
                    proxy_saved[:]=vault.saved_connections('proxy')
                    proxy_history.options=[ft.DropdownOption(saved_id,label) for saved_id,label
                                           in saved_captions('proxy',proxy_saved).items()]
                    proxy_host.suggestions=suggestions(p.get('host') for p in proxy_saved)+saved_aliases('proxy',proxy_saved)
            except Exception as exc:
                proxy_test_status.value='❌ Proxy: '+public_error(exc)
                if isinstance(exc, MissingDriver):
                    open_driver_dialog(page, exc.key)
            page.update()

        hop_syncers=[]
        def make_hop_editor():
            hop_controls.controls=[]
            hop_syncers.clear()
            def render_hop(index,hop):
                hop_host=ft.AutoComplete(value=hop.get('host',''),width=230,
                    suggestions=suggestions(p.get('host') for p in ssh_saved)+saved_aliases('ssh',ssh_saved))
                hop_port=ft.AutoComplete(value=str(hop.get('port') or 22),width=110,
                    suggestions=suggestions(p.get('port') for p in ssh_saved))
                hop_user=ft.AutoComplete(value=hop.get('user',''),width=200,
                    suggestions=suggestions(p.get('user') for p in ssh_saved))
                hop_pass=ft.TextField(label='Senha SSH',value=hop.get('password',''),password=True,
                                       can_reveal_password=True,width=220)
                hop_auth=ft.Dropdown(label='Autenticação',value=hop.get('auth','password'),width=180,
                    options=[ft.DropdownOption('password','Senha'),ft.DropdownOption('key','Chave privada'),
                             ft.DropdownOption('agent','Agente SSH')])
                hop_key=ft.AutoComplete(value=hop.get('key_file',''),width=400,
                    suggestions=suggestions([*saved_keys,*(p.get('key_file') for p in ssh_saved)]))
                hop_key_pass=ft.TextField(label='Passphrase da chave privada',value=hop.get('key_passphrase',''),
                    password=True,can_reveal_password=True,width=250)
                async def browse_ssh_key(_):
                    files=await ft.FilePicker().pick_files(allow_multiple=False)
                    if files and files[0].path:
                        hop_key.value=files[0].path
                        hop['key_file']=files[0].path
                        match_hop()
                        if vault and remember.value:
                            vault.remember_library('ssh_key',files[0].path)
                        page.update()
                hop_trust=ft.Checkbox(label='Aceitar chave de host SSH desconhecida (inseguro)',
                    value=bool(hop.get('allow_unknown_host_key',False)),
                    on_change=lambda e,h=hop:h.update({'allow_unknown_host_key':bool(e.control.value)}))
                hop_history=ft.Dropdown(label=f'Credenciais salvas · salto {index+1} (cofre SSH)',width=600,
                     options=[ft.DropdownOption(saved_id,label) for saved_id,label in saved_captions('ssh',ssh_saved).items()])
                hop_test_status=ft.Text('Ainda não testado.',size=12,color=ft.Colors.OUTLINE)

                hop_password_binding=SecretBinding()
                hop_key_binding=SecretBinding()
                def current_hop_identity():
                    return ssh_identity(hop_host.value,hop_port.value,hop_user.value,
                                        hop_auth.value,hop_key.value)
                hop_password_binding.bind(current_hop_identity(),hop_pass.value or '')
                hop_key_binding.bind(current_hop_identity(),hop_key_pass.value or '')

                def sync_hop():
                    identity=current_hop_identity()
                    if hop_password_binding.invalidate_if_changed(identity):
                        hop_pass.value=''
                    if hop_key_binding.invalidate_if_changed(identity):
                        hop_key_pass.value=''
                    if hop_auth.value!='password':
                        hop_password_binding.clear()
                        hop_pass.value=''
                    if hop_auth.value!='key' or not identity[-1]:
                        hop_key_binding.clear()
                        hop_key_pass.value=''
                    hop.update({'host':(hop_host.value or '').strip(),
                                'port':(hop_port.value or '').strip() or 22,
                                'user':(hop_user.value or '').strip(),
                                'password':hop_password_binding.get(identity) if hop_auth.value=='password' else '',
                                'auth':hop_auth.value or 'password',
                                'key_file':(hop_key.value or '').strip(),
                                'key_passphrase':hop_key_binding.get(identity) if hop_auth.value=='key' else ''})

                sync_hop()

                def match_hop(event=None):
                    alias=selected_alias(event,ssh_saved)
                    if alias:
                        hop_history.value=alias
                        restore_hop(event)
                        return
                    accept_selected_autocomplete_value(event)
                    sync_hop()
                    if not (vault and remember.value):
                        page.update()
                        return
                    identity=current_hop_identity()
                    matches=[p for p in ssh_saved if
                             ssh_identity(p.get('host'),p.get('port'),p.get('user'),
                                          p.get('auth'),p.get('key_file'))==identity]
                    if len(matches)==1:
                        needs_password=hop_auth.value=='password' and not hop_pass.value
                        needs_phrase=hop_auth.value=='key' and identity[-1] and not hop_key_pass.value
                        profile=(vault.saved_profile('ssh',matches[0]['id']) or {}) if needs_password or needs_phrase else {}
                        if needs_password:
                            hop_pass.value=profile.get('password') or ''
                            hop_password_binding.bind(identity,hop_pass.value)
                        if needs_phrase:
                            hop_key_pass.value=profile.get('key_passphrase') or ''
                            hop_key_binding.bind(identity,hop_key_pass.value)
                        sync_hop()
                    page.update()

                def restore_hop(_):
                    if not (vault and hop_history.value):
                        return
                    selected=vault.saved_profile('ssh',hop_history.value,include_secrets=bool(remember.value))
                    if selected is None:
                        return
                    hop_host.value=selected.get('host') or ''
                    hop_port.value=str(selected.get('port') or 22)
                    hop_user.value=selected.get('user') or ''
                    hop_auth.value=selected.get('auth') or 'password'
                    hop_key.value=selected.get('key_file') or ''
                    hop_pass.value=(selected.get('password') or '') if remember.value else ''
                    hop_key_pass.value=(selected.get('key_passphrase') or '') if remember.value else ''
                    hop_trust.value=bool(selected.get('allow_unknown_host_key',False))
                    hop['allow_unknown_host_key']=hop_trust.value
                    hop_password_binding.bind(current_hop_identity(),hop_pass.value)
                    hop_key_binding.bind(current_hop_identity(),hop_key_pass.value)
                    sync_hop()
                    page.update()

                def hop_password_changed(_):
                    hop_password_binding.bind(current_hop_identity(),hop_pass.value)
                    sync_hop()

                def hop_key_password_changed(_):
                    hop_key_binding.bind(current_hop_identity(),hop_key_pass.value)
                    sync_hop()

                for field in (hop_host,hop_port,hop_user,hop_key):
                    field.on_change=match_hop
                    field.on_select=match_hop
                hop_auth.on_select=match_hop
                hop_pass.on_change=hop_password_changed
                hop_key_pass.on_change=hop_key_password_changed
                hop_syncers.append(sync_hop)
                hop_history.on_select=restore_hop

                async def test_hop(_,upto=index+1,status=hop_test_status):
                    sync_proxy_fields()
                    for sync in hop_syncers:
                        sync()
                    status.value=f'Testando autenticação até o salto {upto}...'
                    page.update()
                    from dataclasses import replace as dc_replace
                    try:
                        profile=dc_replace(snapshot_profile(),ssh_hops=[dict(h) for h in draft_hops[:upto]],
                                           proxy=dict(draft_proxy))
                        detail=await asyncio.to_thread(probe_ssh_hop,profile,upto)
                        status.value='✅ '+detail
                        if vault and remember.value:
                            for validated in draft_hops[:upto]:
                                vault.remember_ssh(validated)
                            if draft_proxy.get('kind','none')!='none':
                                vault.remember_proxy(draft_proxy)
                            ssh_saved[:]=vault.saved_connections('ssh')
                            hop_history.options=[ft.DropdownOption(saved_id,label) for saved_id,label
                                                 in saved_captions('ssh',ssh_saved).items()]
                            hop_host.suggestions=suggestions(p.get('host') for p in ssh_saved)+saved_aliases('ssh',ssh_saved)
                    except Exception as exc:
                        status.value=f'❌ Salto {upto}: {public_error(exc)}'
                        if isinstance(exc, MissingDriver):
                            open_driver_dialog(page, exc.key)
                    page.update()

                def remove_hop(_,i=index):
                    draft_hops.pop(i);make_hop_editor();page.update()
                hop_controls.controls.extend([
                    ft.Divider(),hop_history,
                    ft.Row([ft.Column([ft.Text(f'Salto {index+1} · Host/IP',size=12),hop_host],spacing=3),
                            ft.Column([ft.Text('Porta SSH',size=12),hop_port],spacing=3),
                            ft.Column([ft.Text('Usuário SSH',size=12),hop_user],spacing=3),hop_auth],wrap=True),
                    ft.Row([hop_pass,ft.Column([ft.Text('Chave privada (caminho)',size=12),hop_key],spacing=3),
                            ft.IconButton(icon=ft.Icons.FOLDER_OPEN,tooltip='Selecionar chave privada',on_click=browse_ssh_key),
                            hop_key_pass],wrap=True),
                    ft.Row([hop_trust,ft.Button(f'Testar salto {index+1}',icon=ft.Icons.LAN,on_click=test_hop),
                            ft.TextButton(f'Remover salto {index+1}',on_click=remove_hop)],wrap=True),
                    hop_test_status])

            for index,hop in enumerate(draft_hops):
                render_hop(index,hop)

        def add_hop(_):
            if len(draft_hops)>=8:
                error('Limite de oito saltos SSH.');return
            draft_hops.append({'host':'','port':22,'user':'','password':'','auth':'password',
                               'key_file':'','key_passphrase':'','allow_unknown_host_key':False})
            make_hop_editor();page.update()

        def save_route(_):
            sync_proxy_fields()
            for sync in hop_syncers:
                sync()
            from dataclasses import replace
            try:
                validate_route(replace(snapshot_profile(),ssh_hops=draft_hops,proxy=draft_proxy))
            except Exception as exc:
                error(public_error(exc));return
            route_hops[:]=[dict(h) for h in draft_hops]
            route_proxy.clear();route_proxy.update(draft_proxy)
            refresh_route_status();clear_database_secret();invalidate_connection(invalidate_discovery=True)
            # Uma rota recém selecionada pode completar uma identidade salva.
            # Nunca reutilizar a senha vinculada à rota antiga.
            autocomplete_connection_changed(None)
            page.pop_dialog();page.update()

        make_hop_editor()
        page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Roteamento SSH / proxy'),
            content=ft.Container(width=990,height=690,content=ft.Column([
                ft.Text('Cofres separados: banco, SSH e proxy. Sugestões não revelam senhas. '
                        'As credenciais de um salto/proxy são lembradas após teste bem-sucedido '
                        'ou conexão final validada (quando Lembrar estiver marcado).',size=12),
                proxy_history,
                ft.Row([proxy_kind,ft.Column([ft.Text('Host/IP do proxy',size=12),proxy_host],spacing=3),
                        ft.Column([ft.Text('Porta',size=12),proxy_port],spacing=3)],wrap=True),
                ft.Row([ft.Column([ft.Text('Usuário proxy',size=12),proxy_user],spacing=3),proxy_password,
                        ft.Button('Testar proxy',icon=ft.Icons.LAN,on_click=test_proxy)],wrap=True),
                proxy_test_status,ft.Divider(),ft.Text('Saltos SSH na ordem de acesso',weight=ft.FontWeight.BOLD),
                hop_controls,ft.Button('Adicionar salto SSH',icon=ft.Icons.ADD,on_click=add_hop),
            ],scroll=ft.ScrollMode.AUTO)),
            actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),
                     ft.Button('Salvar rota',on_click=save_route)]))

    route_button=ft.Button('SSH / Proxy (múltiplos saltos)',icon=ft.Icons.ROUTE,on_click=open_route_editor)
    vault_status=ft.Text('Cofre protegido disponível' if vault else
                         'Cofre indisponível: sessão sem persistência ('+vault_error+')')

    def offer_explicit_recovery(_):
        if vault:
            return
        def decline(_):
            page.pop_dialog()
        def confirm(_):
            nonlocal vault, vault_error
            page.pop_dialog()
            try:
                # Recuperação só é autorizada com verificador da chave legítima.
                # Chave errada, chave ausente e bancos sem marcador são preservados.
                opened=Vault(recover_corrupt=True)
            except Exception as exc:
                error(public_error(exc))
                return
            vault=opened
            vault_error=''
            remember.disabled=False
            remember.value=True
            vault_status.value='Cofre acessível. Reinicie para restaurar todas as preferências.'
            recover_vault_button.visible=False
            refresh_history()
            notice(opened.recovery_notice or 'Cofre disponível. Reinicie a aplicação.')
            page.update()
        page.show_dialog(ft.AlertDialog(modal=True,
            title=ft.Text('Recuperação controlada do cofre'),
            content=ft.Text('Somente se a chave-mestra for comprovadamente a original e '
                            'o banco estiver ilegível. A cópia anterior será preservada '
                            'em quarentena. Se a identidade não puder ser confirmada, '
                            'NADA será alterado. Não use esta ação para chave esquecida.'),
            actions=[ft.TextButton('Não, preservar',on_click=decline),
                     ft.Button('Sim, tentar recuperação',on_click=confirm)]))

    recover_vault_button=ft.TextButton('Recuperar cofre (confirmação necessária)',
        icon=ft.Icons.SHIELD,on_click=offer_explicit_recovery,visible=not bool(vault))
    connect_panel=ft.Column(spacing=13,controls=[
        ft.Text('1 · Configurar conexão',size=23,weight=ft.FontWeight.BOLD),
        ft.Text('Para SQL Server, MySQL/MariaDB e PostgreSQL: identifique o servidor, busque os bancos e selecione o destino.'),
        ft.Row([engine,ft.Column([ft.Text('Servidor / IP',size=12),host],spacing=3),
                ft.Column([ft.Text('Porta',size=12),port],spacing=3),engine_driver],wrap=True),
        history_search,history,remember,vault_status,recover_vault_button,
        ft.Row([ft.Column([ft.Text('Usuário',size=12),username],spacing=3),password,windows_auth],wrap=True),
        ft.Row([tls,trust_cert],wrap=True),
        ft.Row([legacy_fallback,odbc_group],wrap=True),
        ft.Row([ft.Column([database_label,database],spacing=3),file_btn,oracle_identifier],wrap=True),
        ft.Row([embedded,dialect,fbclient_group,fbclient_btn],wrap=True),
        ft.Row([oracle_client_group,oracle_client_btn,oracle_dll_btn,thick],wrap=True),
        ft.Row([encrypted,sqlite_key],wrap=True),
        ft.Row([route_button,route_status],wrap=True),
        ft.Row([discover_button,database_selection],wrap=True),
        discovery_info,
        ft.Row([use_default_charset,ft.Column([ft.Text('Charset manual',size=12),charset],spacing=3)],wrap=True),
        tips,ft.Row([connect_button,conn_status],wrap=True)
    ])

    section_dropdown=ft.Dropdown(label='Inventário',width=340,value='tabelas',
          options=[ft.DropdownOption(k,v) for k,v in KINDS.items()])
    schema_choice=ft.Dropdown(label='Schema / proprietário dos objetos',width=490,
        value='__user__',visible=False,options=[])
    schema_status=ft.Text('',color=ft.Colors.OUTLINE,size=12,visible=False)
    schema_reload=ft.Button('Atualizar schemas',icon=ft.Icons.REFRESH,visible=False)
    available_schemas: list[str]=[]

    def set_schema_options(owners: list[str]):
        available_schemas[:]=owners
        options=[
            ft.DropdownOption('__user__','Schemas de aplicação acessíveis (filtro padrão)'),
            ft.DropdownOption('__all__','TODOS os schemas visíveis (incluindo internos quando disponíveis)'),
        ]
        options.extend(ft.DropdownOption(key=name,text=name) for name in owners)
        old=schema_choice.value
        schema_choice.options=options
        schema_choice.value=old if old in ('__user__','__all__',*owners) else '__user__'
        schema_choice.visible=schema_reload.visible=schema_status.visible=True
        schema_status.value=(f'{len(owners)} schema(s) com objetos visíveis para a sessão. '
            'Em Oracle, schema = proprietário; em MySQL, schema = database. '
            'A listagem não garante permissão de SELECT em todas as tabelas.')

    async def refresh_schemas(_):
        if current['busy'] or not current.get('connected') or not current.get('profile'):
            return
        if current['profile'].kind not in SCHEMA_CAPABLE:
            return
        schema_reload.disabled=True
        schema_status.value='Consultando schemas visíveis com a conexão atual...'
        page.update()
        try:
            values=await asyncio.to_thread(discover_schemas,current['profile'])
            set_schema_options(values)
        except Exception as exc:
            schema_status.value='Não foi possível listar schemas: '+public_error(exc)
        finally:
            schema_reload.disabled=False
            page.update()

    def schema_selected(_):
        if current['busy'] or export_busy['running'] or current['batch_running']:
            # Mudanças durante leitura/exportação causariam mistura de escopos.
            schema_choice.value=(current['profile'].schema if current.get('profile') and current['profile'].schema not in (None,'*')
                                 else '__all__' if current.get('profile') and current['profile'].schema=='*'
                                 else '__user__')
            error('Finalize ou cancele a consulta antes de trocar o schema.')
            page.update()
            return
        profile=current.get('profile')
        if not profile:
            return
        selected=schema_choice.value or '__user__'
        profile.schema=None if selected=='__user__' else ('*' if selected=='__all__' else selected)
        results.clear()
        current['page']=0
        current['prompt_created']=False
        current['stage2_unlocked']=False
        if selected=='__all__':
            schema_status.value=('Todos os schemas, incluindo objetos internos acessíveis. '
                                 'CUIDADO: inventários e contagens podem ser muito custosos.')
        else:
            schema_status.value=('Escopo alterado; cache antigo descartado. '
                                 'Consulte novamente antes de exportar.')
        progress_text.value='Novo escopo aplicado. Nenhum inventário antigo será reutilizado.'
        render_preview()

    schema_choice.on_select=schema_selected
    schema_reload.on_click=refresh_schemas
    search_box=ft.TextField(label='Buscar no grid',width=310,value='')
    records=ft.Text('Nenhum inventário carregado')
    progress_text=ft.Text('',color=ft.Colors.OUTLINE)
    preview=ft.Column(spacing=2)
    pagination=ft.Row(spacing=8)
    page_size_options=(10,25,30,50,100,200,500)
    try:
        default_page_size=int(prefs.get('grid_page_size',30) or 30)
    except (TypeError, ValueError):
        default_page_size=30
    if default_page_size not in page_size_options:
        default_page_size=30
    page_size_choice=ft.Dropdown(label='Registros por página',width=195,value=str(default_page_size),
        options=[ft.DropdownOption(str(n),str(n)) for n in page_size_options])

    def filtered_rows(ds:Dataset):
        term=(search_box.value or '').casefold().strip()
        if not term:
            return ds.rows
        return [r for r in ds.rows if any(term in str(v).casefold() for k,v in r.items()
                    if k not in ('CodigoFonte','DefinicaoView') and v is not None)]

    def code_view(row:dict[str,Any],key:str):
        value=row.get(key)
        if value is None:
            return
        label=row.get('NomeObjeto') or row.get('Tabela') or '(sem nome)'
        label_kind=row.get('TipoObjeto') or 'SQL'
        source=ft.TextField(value=str(value),multiline=True,min_lines=20,max_lines=30,
                            read_only=True,expand=True)
        async def copy_code(_):
            await ft.Clipboard().set(str(value))
            notice('Código copiado.')
        page.show_dialog(ft.AlertDialog(title=ft.Text(f'{label_kind} · {label}'),
            content=ft.Container(width=1100,height=600,content=source),
            actions=[ft.TextButton('Copiar código',on_click=copy_code),
                     ft.Button('Fechar',on_click=lambda _:page.pop_dialog())]))

    def cell_control(ds:Dataset,row:dict[str,Any],col:str):
        value=row.get(col)
        if col in ('CodigoFonte','DefinicaoView','ExpressaoComputada') and value:
            nome=row.get('NomeObjeto') or row.get('Tabela') or ''
            typ=(row.get('TipoObjeto') or col).replace('SQL_', '')
            return ft.IconButton(icon=ft.Icons.CODE,tooltip=f'Visualizar {typ} {nome}',
                                 on_click=lambda _,r=row,c=col:code_view(r,c))
        if isinstance(value,bool):
            return ft.Checkbox(value=value,disabled=True) if ds.metadata.get('native_bools') else ft.Text('1' if value else '0')
        if value is None:
            return ft.Text('NULL',color=ft.Colors.OUTLINE,size=12)
        txt=str(value).replace('\r',' ').replace('\n',' ¶ ')
        if len(txt)>92:
            txt=txt[:90]+'…'
        return ft.Text(txt,size=12,selectable=True)

    def render_preview():
        key=section_dropdown.value or 'tabelas'
        current['kind']=key
        ds=results.get(key)
        preview.controls.clear()
        pagination.controls.clear()
        if ds is None:
            records.value='Selecione o inventário e clique em Consultar.'
            page.update()
            return
        visible=filtered_rows(ds)
        total=len(visible)
        page_size=int(page_size_choice.value or default_page_size)
        max_page=max(0,(total-1)//page_size)
        current['page']=min(current['page'],max_page)
        start=current['page']*page_size
        row_page=visible[start:start+page_size]
        cols=[name for name in PREVIEW_COLUMNS[key] if name in ds.columns]
        if not cols:
            cols=ds.columns[:14]
        if row_page:
            table=ft.DataTable(columns=[ft.DataColumn(label=ft.Text(c,size=11,weight=ft.FontWeight.BOLD)) for c in cols],
              rows=[ft.DataRow(cells=[ft.DataCell(cell_control(ds,row,col)) for col in cols]) for row in row_page],
              heading_row_height=48,data_row_min_height=40,data_row_max_height=56,column_spacing=18)
            preview.controls.append(ft.Row(controls=[table],scroll=ft.ScrollMode.AUTO))
        else:
            preview.controls.append(ft.Text('Nenhum registro atende ao filtro.'))
        records.value=(f'{total} registro(s) | página {current["page"]+1}/{max_page+1} | '
                       f'{len(ds.columns)} campos disponíveis (grid mostra seleção; exporta TODOS)')
        for warning in ds.warnings[:4]:
            preview.controls.append(ft.Text('⚠ '+warning,color=ft.Colors.AMBER_300,size=11))
        def change(delta):
            current['page']=max(0,min(max_page,current['page']+delta))
            render_preview()
        pagination.controls=[ft.Button('Anterior',on_click=lambda _:change(-1),disabled=current['page']==0),
                             ft.Button('Próxima',on_click=lambda _:change(1),disabled=current['page']>=max_page)]
        page.update()

    def grid_page_size_changed(_):
        current['page']=0
        render_preview()
    page_size_choice.on_select=grid_page_size_changed

    async def fetch_kind(kind: str):
        if current['busy'] or export_busy['running']:
            return
        if not current['connected']:
            error('Conecte ao banco antes de consultar.')
            return
        if kind == 'contagens':
            # Contagem exata deve exigir confirmação consciente.
            def accept(_):
                page.pop_dialog()
                asyncio.create_task(execute_fetch('contagens'))
            page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Contagem EXATA por tabela'),
               content=ft.Text('Serão executados COUNT(*) em todas as tabelas de usuário. '
                               'Isso pode provocar leitura pesada e demorar em produção. Executar mesmo assim?'),
               actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),
                        ft.Button('Executar contagem',on_click=accept)]))
            return
        await execute_fetch(kind)

    async def execute_fetch(kind: str, *, is_batch: bool = False) -> bool:
        if current['busy'] or export_busy['running']:
            return False
        current['busy']=True
        if not is_batch:
            cancel_event.clear()
        controller=CancellationController()
        current['cancel_controller']=controller
        if cancel_event.is_set():
            controller.request_cancel()
        progress_text.value=f'Consultando {KINDS[kind]}...'
        page.update()
        try:
            loop=asyncio.get_running_loop()
            def report(index,total,message):
                if cancel_event.is_set():
                    raise RuntimeError('Consulta cancelada pelo usuário.')
                loop.call_soon_threadsafe(update_progress,index,total,message)
            ds=await asyncio.to_thread(load,current['profile'],kind,report,controller)
            if cancel_event.is_set():
                raise InventoryCancelled('Consulta cancelada pelo usuário.')
            ds.metadata['native_bools']=current['profile'].kind in ('firebird3','postgresql')
            results[kind]=ds
            if vault and prefs.get('cache',False):
                try:
                    from dataclasses import asdict
                    import hashlib
                    p=current['profile']
                    scope=hashlib.sha256(repr((p.kind,p.host,p.port,p.database,p.user,p.schema)).encode()).hexdigest()
                    vault.put('metadata:'+scope+':'+kind,asdict(ds))
                except Exception:
                    notice('Inventário obtido, mas não salvo no cofre.')
            section_dropdown.value=kind
            current['page']=0
            render_preview()
            progress_text.value=f'Concluído: {len(ds.rows)} registro(s) · {kind}'
            return True
        except InventoryCancelled:
            progress_text.value='Consulta cancelada. Resultados parciais não foram exportados.'
            return False
        except Exception as exc:
            if cancel_event.is_set():
                progress_text.value='Consulta cancelada. O driver confirmou a interrupção.'
            else:
                error(f'{kind}: {public_error(exc)}')
                progress_text.value='Falha: '+public_error(exc)
            return False
        finally:
            current['busy']=False
            current['cancel_controller']=None
            page.update()

    def update_progress(index,total,message):
        progress_text.value=f'{message} [{index}/{total}]'
        page.update()

    async def fetch_selected(_):
        await fetch_kind(section_dropdown.value or 'tabelas')

    async def fetch_all(_, *, include_counts: bool = False):
        if not current['connected']:
            error('Conecte ao banco antes de consultar.')
            return
        if current['busy'] or current['batch_running']:
            return
        current['batch_running']=True
        cancel_event.clear()
        completed=[]
        try:
            for key in KINDS:
                if key=='contagens' and not include_counts:
                    continue
                if cancel_event.is_set():
                    break
                succeeded=await execute_fetch(key,is_batch=True)
                if not succeeded:
                    break
                completed.append(key)
            if not cancel_event.is_set() and len(completed)==len(KINDS)-(0 if include_counts else 1):
                progress_text.value=(f'Inventário concluído: {len(completed)} categorias. '
                                     + ('Contagens exatas incluídas.' if include_counts else 'Contagens não executadas.'))
        finally:
            current['batch_running']=False
            page.update()

    def confirm_fetch_all(_):
        if not current['connected']:
            error('Conecte ao banco antes de consultar.')
            return
        if current['busy'] or current['batch_running']:
            return
        async def start(include_counts: bool):
            page.pop_dialog()
            await fetch_all(None,include_counts=include_counts)
        async def choose_no(_):
            await start(False)
        async def choose_yes(_):
            await start(True)
        page.show_dialog(ft.AlertDialog(
            modal=True,title=ft.Text('Inventariar todos: incluir contagens?'),
            content=ft.Text('Deseja incluir a contagem EXATA de registros de todas as tabelas? '
                            'COUNT(*) pode provocar leituras pesadas e demorar em bancos de produção. '
                            'Sem contagens, os demais seis inventários serão consultados normalmente.'),
            actions=[ft.TextButton('Não, sem contagens',on_click=choose_no),
                     ft.Button('Sim, incluir contagens',on_click=choose_yes)]))

    def stop_query(_):
        cancel_event.set()
        controller=current.get('cancel_controller')
        interrupt=controller.request_cancel() if controller is not None else False
        progress_text.value=('Cancelamento enviado ao servidor...' if interrupt else
                             'Cancelamento solicitado; aguardando o retorno da operação atual...')
        page.update()

    def selection_change(_):
        current['page']=0
        render_preview()

    section_dropdown.on_select=selection_change
    search_box.on_change=selection_change

    export_trigger=ft.Button('Exportar inventários',icon=ft.Icons.DOWNLOAD)
    prompt_trigger=ft.Button('Prompt para IA',icon=ft.Icons.SMART_TOY)
    inventory_panel=ft.Column(spacing=12,controls=[
        ft.Text('2 · Explorar banco de dados',size=23,weight=ft.FontWeight.BOLD),
        ft.Text('Inventários separados, grids paginados e exportação completa em TXT, Markdown, SQL, CSV, XLSX ou ODS.'),
        ft.Row([schema_choice,schema_reload],wrap=True),schema_status,
        ft.Row([section_dropdown,ft.Button('Consultar',icon=ft.Icons.SEARCH,on_click=fetch_selected),
                ft.Button('Inventariar todos',icon=ft.Icons.INVENTORY_2,on_click=confirm_fetch_all),
                ft.TextButton('Cancelar consulta',on_click=stop_query)],wrap=True),
        ft.Row([export_trigger,prompt_trigger],wrap=True),
        ft.Row([search_box,page_size_choice,records],wrap=True),progress_text,
        ft.Container(content=preview),pagination,
    ])

    # Exportação tem seleção própria, independente do inventário mostrado no grid.
    output_dir=ft.TextField(label='Pasta de saída (local)',value=prefs.get('output',str(Path.cwd()/'exportacoes')),width=600)
    export_inventory=ft.Dropdown(label='Inventário a exportar',value='tabelas',width=370,
        options=[ft.DropdownOption(key=k,text=v) for k,v in KINDS.items()] +
                [ft.DropdownOption(key='todos',text='TODOS: 7 inventários + fontes completas (sem dados de tabelas)')])
    inventory_export_status=ft.Text('Escolha um inventário na tela Explorar.',size=12,color=ft.Colors.OUTLINE)
    selfcontained=ft.Checkbox(label='Self-contained: um único arquivo, sem ZIP ou anexos externos',value=False)
    standalone_format=ft.Dropdown(label='Formato self-contained',value='md',width=250,
        options=[ft.DropdownOption('md','Markdown (.md)'),ft.DropdownOption('txt','Texto (.txt)'),
                 ft.DropdownOption('sql','SQL documental (.sql)')],visible=False)
    standalone_description=ft.Text(SELF_CONTAINED_DESCRIPTIONS['md'],size=12,
                                  color=ft.Colors.OUTLINE,visible=False)
    export_format=ft.Dropdown(label='Formato tabular',value='csv',width=190,
         options=[ft.DropdownOption(key=k,text={'csv':'CSV (IA)','xlsx':'Excel XLSX','ods':'LibreOffice ODS',
                        'json':'JSON','xml':'XML'}[k]) for k in ('csv','xlsx','ods','json','xml')])
    routine_filter=ft.Dropdown(label='Filtrar rotinas',value='todas',width=210,
        options=[ft.DropdownOption(key=k,text=v) for k,v in ROUTINE_FILTERS.items()],visible=False)
    routine_delivery=ft.Dropdown(label='Como entregar o código-fonte',value='embutido',width=490,
        options=[ft.DropdownOption('embutido','Código na tabela: CSV / XLSX / ODS / JSON / XML'),
                 ft.DropdownOption('pasta','Um arquivo .sql por rotina em pasta (SEM ZIP)'),
                 ft.DropdownOption('zip','Um arquivo .sql por rotina dentro de ZIP')],visible=False)
    routine_source=ft.Dropdown(label='Código em CSV/planilha',value='texto',width=310,
        options=[ft.DropdownOption('texto','Texto SQL legível (recomendado para IA)'),
                 ft.DropdownOption('base64','Base64 UTF-8 + SHA256')],visible=False)
    separator=ft.Dropdown(label='Separador CSV',value=',',width=190,
                          options=[ft.DropdownOption(',', 'Vírgula (IA)'),ft.DropdownOption(';','Ponto e vírgula'),
                                   ft.DropdownOption('\t','Tabulação')])
    bom=ft.Checkbox(label='BOM UTF-8 (Excel Windows)',value=False)
    protect=ft.Checkbox(label='Proteger contra fórmulas no CSV',value=True)
    file_out=ft.TextField(label='Nome do arquivo / pasta (opcional)',value='',width=390)
    export_status=ft.Text('CSV: UTF-8, vírgula, QUOTE_ALL, CRLF. Arquivos self-contained incluem primeiro o prompt ETAPA 1.')
    export_busy={'running': False}

    async def browse_output(_):
        path=await ft.FilePicker().get_directory_path()
        if path:
            output_dir.value=path
            output_dir.update()

    def refresh_export_settings(_=None):
        chosen=export_inventory.value or 'tabelas'
        single=bool(selfcontained.value)
        only_routines=chosen=='rotinas'
        export_format.visible=(not single and chosen!='todos')
        standalone_format.visible=standalone_description.visible=single
        if single:
            standalone_description.value=SELF_CONTAINED_DESCRIPTIONS[standalone_format.value or 'md']
        routine_filter.visible=only_routines
        routine_delivery.visible=only_routines and not single
        routine_source.visible=(only_routines and not single and routine_delivery.value=='embutido'
                                and export_format.value in ('csv','xlsx','ods'))
        separator.visible=bom.visible=protect.visible=(not single and export_format.value=='csv'
                                                        and (not only_routines or routine_delivery.value=='embutido'))
        available=results.get(chosen)
        if chosen=='todos':
            pending=missing_inventories(results)
            inventory_export_status.value=(f'{len(results)}/7 categorias carregadas; '
                                          + (f'faltam: {", ".join(pending)}. Escolha atualizar ao exportar.' if pending else 'completo.'))
        else:
            inventory_export_status.value=(f'{len(available.rows)} registros, {len(available.columns)} campos carregados.'
                                           if available else 'Ainda não consultado. Faça a consulta na etapa Explorar.')
        if single:
            export_status.value=('Self-contained inclui TODAS as definições disponíveis de views, procedures, functions e triggers '
                                 'em texto SQL legível, sem Base64/ZIP; apenas metadados, nunca registros de tabelas. '
                                 'Sem etapas personalizadas.')
        elif chosen=='todos':
            export_status.value=('TODOS em ZIP: os sete inventários, código das views e rotinas em .sql e manifesto. '
                                 'Não inclui dados de linhas das tabelas. Para IA sem ZIP, marque Self-contained.')
        elif only_routines and routine_delivery.value=='pasta':
            export_status.value=('Um .sql por rotina, sem ZIP, mais manifesto SHA256 e prompt da ETAPA 1. '
                                 'Os arquivos podem ser anexados individualmente à IA.')
        elif only_routines and routine_delivery.value=='zip':
            export_status.value='ZIP: .sql por rotina e manifesto SHA256. Para IA sem ZIP, escolha pasta ou self-contained.'
        elif only_routines:
            export_status.value=('As rotinas serão incluídas no arquivo de metadados: texto legível ou Base64. '
                                 'Excel tem limite de 32.767 caracteres por célula.')
        else:
            export_status.value='Exportação tabular completa, independente do filtro e da paginação do grid.'
        page.update()

    def selected_output_name(selection: str) -> str:
        provided=(file_out.value or '').strip()
        if not provided:
            provided=f'Inventario_{current["profile"].kind}_{selection}_IA'
        known_suffixes=set(EXTS.values()) | set(SELF_CONTAINED_EXTS.values())
        if Path(provided).suffix.lower() in known_suffixes:
            provided=provided[:-len(Path(provided).suffix)]
        return safe_filename(provided)

    async def confirm_export_origin(_):
        if export_busy['running'] or current['batch_running'] or current['busy']:
            return
        if not current.get('profile'):
            error('Conecte ao banco antes de exportar.')
            return
        selection=export_inventory.value or 'tabelas'
        missing=missing_inventories(results) if selection=='todos' else ([selection] if selection not in results else [])
        text=(f'Inventários sem cache carregado: {", ".join(missing)}. ' if missing else '')
        if current['profile'] and current['profile'].kind in SCHEMA_CAPABLE:
            scope=current['profile'].schema
            text+=('Schema consultado: '+(scope if scope and scope!='*' else 'TODOS, inclusive sistema' if scope=='*' else 'Todos os schemas de usuário')+'. ')
        text+='Escolha a origem dos dados. O cache NÃO abrirá conexão e só incluirá os dados já carregados. '
        text+='Atualizar abrirá novas conexões e executará novamente as consultas selecionadas; contagens podem ser custosas.'
        async def cached(_):
            page.pop_dialog()
            await do_export(None,refresh=False)
        async def live(_):
            page.pop_dialog()
            await do_export(None,refresh=True)
        page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('De onde exportar os inventários?'),
            content=ft.Text(text),actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),
            ft.Button('Exportar dados já carregados',on_click=cached),
            ft.Button('Reconectar e consultar dados atualizados',icon=ft.Icons.REFRESH,on_click=live)]))

    async def do_export(_, *, refresh: bool = False, confirmed_count: bool = False):
        if export_busy['running'] or current['batch_running'] or current['busy']:
            return
        if not current.get('profile'):
            error('Conecte ao banco antes de exportar.')
            return
        selection=export_inventory.value or 'tabelas'
        single=bool(selfcontained.value)
        if refresh and (selection=='todos' or selection=='contagens') and not confirmed_count:
            async def accept(_):
                page.pop_dialog()
                await do_export(None,refresh=True,confirmed_count=True)
            page.show_dialog(ft.AlertDialog(
                modal=True,title=ft.Text('Reconexão: executar contagens exatas?'),
                content=ft.Text('A consulta atualizada incluirá COUNT(*) exato, com possíveis leituras pesadas em produção. Confirmar?'),
                actions=[ft.TextButton('Não, cancelar',on_click=lambda _:page.pop_dialog()),
                         ft.Button('Sim, executar contagens e exportar',on_click=accept)]))
            return
        export_busy['running']=True
        try:
            if refresh:
                # Cada load() cria uma conexão nova; mantém os resultados antigos
                # intactos em caso de erro ou cancelamento durante o refresh.
                requested=list(KINDS) if selection=='todos' else [selection]
                fresh: dict[str, Dataset]={}
                cancel_event.clear()
                for kind in requested:
                    if cancel_event.is_set():
                        raise InventoryCancelled('Atualização cancelada: cache anterior preservado.')
                    export_status.value=f'Reconectando para atualizar {KINDS[kind]}...'
                    page.update()
                    ctrl=CancellationController()
                    current['cancel_controller']=ctrl
                    try:
                        ds=await asyncio.to_thread(load,current['profile'],kind,None,ctrl)
                    finally:
                        current['cancel_controller']=None
                    if cancel_event.is_set():
                        raise InventoryCancelled('Atualização cancelada: cache anterior preservado.')
                    ds.metadata['native_bools']=current['profile'].kind in ('firebird3','postgresql')
                    fresh[kind]=ds
                # Atualização atômica dos inventários, sem misturar edições e dados antigos.
                results.update(fresh)
                render_preview()
            else:
                # Modo cache jamais abre nova conexão, nem completa automaticamente
                # o inventário TODOS. Faltas são sinalizadas ao usuário.
                missing=missing_inventories(results) if selection=='todos' else ([selection] if selection not in results else [])
                if missing:
                    raise ValueError('Dados ainda não carregados: '+', '.join(missing)+
                                     '. Use Reconectar e consultar dados atualizados.')
            chosen=choose_inventories(results,selection,routine_filter.value or 'todas')
            target_dir=Path(output_dir.value).expanduser()
            basename=selected_output_name(selection)
            export_status.value='Exportando dados e definições de código-fonte...'
            page.update()
            if single:
                fmt=standalone_format.value or 'md'
                target=target_dir/(basename+SELF_CONTAINED_EXTS[fmt])
                prompt=first_stage(chosen,current['profile'].kind)
                result=await asyncio.to_thread(export_self_contained,chosen,target,fmt,prompt,current['profile'].kind)
            elif selection=='todos':
                from dbre.exports import export_bundle
                target=target_dir/(basename+'.zip')
                result=await asyncio.to_thread(export_bundle,chosen,target,
                                               first_stage(chosen,current['profile'].kind))
            else:
                dataset=next(iter(chosen.values()))
                mode=(routine_delivery.value or 'embutido') if selection=='rotinas' else 'embutido'
                if mode=='pasta':
                    target=target_dir/(basename+'_CodigoFonte')
                    prompt=first_stage(chosen,current['profile'].kind)
                    result=await asyncio.to_thread(export_routines_folder,dataset,target,prompt)
                elif mode=='zip':
                    target=target_dir/(basename+'.zip')
                    result=await asyncio.to_thread(export_dataset,dataset,target,'sqlzip')
                else:
                    fmt=export_format.value or 'csv'
                    target=target_dir/(basename+EXTS[fmt])
                    kwargs={'source_mode':routine_source.value or 'texto'} if selection=='rotinas' else {}
                    if fmt=='csv':
                        kwargs.update(sep=separator.value or ',',bom=bool(bom.value),
                                      protect_formula=bool(protect.value))
                    result=await asyncio.to_thread(export_dataset,dataset,target,fmt,**kwargs)
            export_status.value=f'✅ Arquivo/pasta salvo(a): {result}'
        except InventoryCancelled as exc:
            export_status.value=str(exc)
        except Exception as exc:
            export_status.value='Falha na exportação: '+public_error(exc)
            error(public_error(exc))
        finally:
            export_busy['running']=False
            page.update()

    export_inventory.on_select=refresh_export_settings
    selfcontained.on_change=refresh_export_settings
    standalone_format.on_select=refresh_export_settings
    export_format.on_select=refresh_export_settings
    routine_delivery.on_select=refresh_export_settings
    export_panel=ft.Column(spacing=13,controls=[
        ft.Text('Exportar inventários',size=21,weight=ft.FontWeight.BOLD),
        ft.Text('O resultado ignora filtros e paginação do grid. Ao exportar, escolha cache carregado ou nova conexão para dados atualizados. TODOS exige sete categorias.'),
        ft.Row([export_inventory,inventory_export_status],wrap=True),
        selfcontained,
        ft.Row([standalone_format,standalone_description],wrap=True),
        ft.Row([routine_filter,routine_delivery],wrap=True),
        ft.Row([export_format,routine_source,file_out],wrap=True),
        ft.Row([separator,bom,protect],wrap=True),
        ft.Row([output_dir,ft.Button('Selecionar pasta...',on_click=browse_output)],wrap=True),
        ft.Text('Sem ZIP para Gemini ou outra IA: marque Self-contained e escolha Markdown/TXT/SQL. '
                'Procedures/functions/triggers têm também saída em pasta com um .sql por objeto.',size=12),
        ft.Text('Fontes grandes não cabem em célula do Excel (limite de 32.767 caracteres); '
                'use self-contained ou arquivos .sql individuais para preservar integralmente o conteúdo.',size=12),
        ft.Row([ft.Button('Exportar seleção',icon=ft.Icons.DOWNLOAD,on_click=confirm_export_origin),
                ft.TextButton('Cancelar consulta em andamento',on_click=stop_query)],wrap=True),
        export_status
    ])

    prompt_box=ft.TextField(label='Prompt pronto para a IA',multiline=True,min_lines=18,max_lines=26,read_only=True,expand=True)
    prompt_status=ft.Text('A primeira etapa é EXCLUSIVAMENTE a engenharia reversa do banco.')

    def build_first(_):
        prompt_box.value=first_stage(results,current['profile'].kind if current['profile'] else 'indefinido')
        current['prompt_created']=True
        prompt_status.value='Etapa 1 gerada. Copie, envie com os inventários e conclua a análise antes das próximas etapas.'
        page.update()

    async def copy_prompt(_):
        if not prompt_box.value:
            build_first(None)
        await ft.Clipboard().set(prompt_box.value or '')
        notice('Prompt copiado. Confira a etapa antes de enviar à IA.')

    stage_choice=ft.Dropdown(label='Etapa do prompt',value='0',width=400,options=[])
    stage_buttons=ft.Column(spacing=5,scroll=ft.ScrollMode.AUTO)
    def refresh_stages():
        stage_choice.options=[ft.DropdownOption('0','1 — Engenharia reversa')]+[ft.DropdownOption(str(i+1),f"{i+2} — {st['title']}") for i,st in enumerate(stages)]
        stage_choice.value='0'
        stage_buttons.controls=[ft.Button('1 · Engenharia reversa (obrigatória)',
                              on_click=lambda _:display_stage(0),icon=ft.Icons.STORAGE)]
        for i, st in enumerate(stages, 1):
            stage_buttons.controls.append(ft.Button(f'{i+1} · {st["title"]}',
                               on_click=lambda _,i=i:display_stage(i),icon=ft.Icons.DESCRIPTION))
    def display_stage(index):
        stage_choice.value=str(index)
        choose_stage(None)
    def choose_stage(_):
        n=int(stage_choice.value or '0')
        if not n: build_first(None); return
        st=stages[n-1]
        prompt_box.value=custom_stage(n+1,st['title'],st['body'])
        prompt_status.value='Use somente após concluir as etapas anteriores.'
        page.update()
    stage_choice.on_select=choose_stage
    refresh_stages()
    prompt_panel=ft.Column(spacing=13,controls=[
        ft.Text('Prompts para IA',size=21,weight=ft.FontWeight.BOLD),
        ft.Row([stage_choice,ft.Button('Copiar prompt',icon=ft.Icons.CONTENT_COPY,on_click=copy_prompt)],wrap=True),
        ft.Text('Etapas disponíveis: escolha pela lista ou pelo seletor. A Etapa 1 não é editável.',size=12),
        ft.Container(content=stage_buttons,height=150),
        prompt_status,prompt_box])

    def open_settings(_):
        from dbre.backup_ui import BackupPanel

        default_engine=ft.Dropdown(label='SGBD inicial',value=prefs.get('engine','sqlite'),options=[ft.DropdownOption(k,v) for k,v in OPTIONS.items()])
        default_host=ft.TextField(label='Host/IP inicial',value=prefs.get('host','localhost'))
        default_output=ft.TextField(label='Diretório padrão de exportação',value=output_dir.value)
        cache=ft.Checkbox(label='Guardar metadados dos inventários no cofre',value=prefs.get('cache',False))
        grid_default=ft.Dropdown(label='Registros padrão por página do grid',width=290,
            value=str(default_page_size),options=[ft.DropdownOption(str(n),str(n)) for n in page_size_options])
        theme_choice=ft.Dropdown(label='Tema da interface',value=prefs.get('theme','dark'),width=240,
             options=[ft.DropdownOption('light','Claro'),ft.DropdownOption('dark','Escuro')])
        restore_last=ft.Checkbox(label='Ao abrir, preencher a última conexão bem-sucedida (sem conectar automaticamente)',
                                 value=prefs.get('restore_last_connection',False))
        editor=ft.Column(spacing=12,horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        draft=[dict(st) for st in stages]
        def markdown_field(st,key,label,lines):
            field=ft.TextField(label=label,value=st.get(key,''),multiline=True,min_lines=lines,
                max_lines=max(lines,8),expand=True,on_change=lambda e:st.update({key:e.control.value or ''}))

            def expand_editor(_):
                # O modal trabalha com uma cópia: cancelar não altera o rascunho da configuração.
                source=ft.TextField(label='Markdown (texto-fonte)',value=field.value or '',
                    multiline=True,min_lines=12,expand=True)
                preview=ft.Markdown(value=source.value or '',selectable=True,
                    extension_set=ft.MarkdownExtensionSet.GITHUB_FLAVORED,auto_follow_links=False)
                preview_panel=ft.Column([preview],scroll=ft.ScrollMode.AUTO,expand=True)
                def update_preview(e):
                    preview.value=e.control.value or ''
                    page.update()
                source.on_change=update_preview
                def apply(_):
                    st[key]=source.value or ''
                    field.value=st[key]
                    page.pop_dialog()
                    page.update()
                editor_tabs=ft.Tabs(length=2,content=ft.Column([
                    ft.TabBar([ft.Tab(label='Editar Markdown'),ft.Tab(label='Pré-visualização')]),
                    ft.TabBarView([ft.Column([source],expand=True),preview_panel],expand=True)],expand=True))
                page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text(label),
                    content=ft.Container(width=max(280,min(1180,(getattr(page,'width',None) or 1450)-110)),
                        height=max(220,min(750,(getattr(page,'height',None) or 920)-180)),content=editor_tabs),
                    actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),
                             ft.Button('Aplicar ao rascunho',on_click=apply)]))
            return ft.Row([field,ft.IconButton(icon=ft.Icons.OPEN_IN_FULL,
                tooltip='Ampliar editor Markdown e pré-visualizar',on_click=expand_editor)],
                vertical_alignment=ft.CrossAxisAlignment.START)

        def render_editor():
            editor.controls=[]
            for i,st in enumerate(draft):
                title=markdown_field(st,'title',f'Etapa {i+2}: título',1)
                content=markdown_field(st,'body','Instruções (Markdown)',4)
                def remove(_,i=i): draft.pop(i); render_editor(); page.update()
                def move_up(_,i=i):
                    if i>0: draft[i-1],draft[i]=draft[i],draft[i-1];render_editor();page.update()
                def move_down(_,i=i):
                    if i<len(draft)-1: draft[i+1],draft[i]=draft[i],draft[i+1];render_editor();page.update()
                editor.controls.append(ft.Container(padding=12,bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=8,content=ft.Column([title,content,ft.Row([
                    ft.TextButton('Subir',icon=ft.Icons.ARROW_UPWARD,on_click=move_up,disabled=i==0),
                    ft.TextButton('Descer',icon=ft.Icons.ARROW_DOWNWARD,on_click=move_down,disabled=i==len(draft)-1),
                    ft.TextButton('Remover etapa',on_click=remove)],wrap=True)],
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH)))
            if not draft:
                editor.controls.append(ft.Text('Nenhum prompt personalizado. Adicione uma etapa para começar.'))
        def add(_): draft.append({'title':'Nova etapa','body':''}); render_editor(); page.update()
        def save(_):
            if backup_panel.busy or driver_panel.busy:
                return
            new={'engine':default_engine.value,'host':default_host.value,'output':default_output.value,
                 'cache':bool(cache.value),'theme':theme_choice.value or 'dark',
                 'restore_last_connection':bool(restore_last.value),
                 'grid_page_size':int(grid_default.value or 30)}
            if vault:
                try: vault.put('preferences',new); vault.put('stages',draft)
                except Exception: error('Falha ao salvar no cofre.'); return
            prefs.update(new); stages[:]=draft; output_dir.value=new['output']
            # Salva o padrão para a próxima inicialização; não altera a seleção atual do grid.
            page.theme_mode=ft.ThemeMode.LIGHT if new['theme']=='light' else ft.ThemeMode.DARK
            refresh_stages(); page.pop_dialog(); page.update()
        categories={'database':'Bancos de dados','ssh':'Saltos e perfis SSH','proxy':'Proxies'}
        category=ft.Dropdown(label='Categoria',value='database',width=300,disabled=not vault,
            options=[ft.DropdownOption(key,label) for key,label in categories.items()])
        saved_list=ft.ListView(expand=True,spacing=12)
        feedback=ft.Text(size=13,color=ft.Colors.OUTLINE)

        def render_saved(_=None):
            domain=category.value
            rows=vault.saved_connections(domain) if vault else []
            labels=saved_captions(domain,rows)
            saved_list.controls=[]
            for row in rows:
                full_label=labels[row['id']]
                detail=description(domain,row)
                heading=row['label'] or full_label
                if row['label'] and not full_label.endswith(detail):
                    heading=f"{heading} · {row['id'][:8]}"
                text=[ft.Text(heading,weight=ft.FontWeight.W_600,selectable=True)]
                if row['label']:
                    text.append(ft.Text(detail,size=13,color=ft.Colors.OUTLINE,selectable=True))
                saved_list.controls.append(ft.Container(padding=12,bgcolor=ft.Colors.SURFACE_CONTAINER,
                    border_radius=8,content=ft.Row([
                        ft.Column(text,expand=True,spacing=3),
                        ft.TextButton('Renomear',icon=ft.Icons.EDIT,
                                      on_click=lambda _,d=domain,r=row,t=full_label:rename(d,r,t)),
                        ft.TextButton('Excluir',icon=ft.Icons.DELETE_OUTLINE,
                                      on_click=lambda _,d=domain,r=row,t=full_label:remove(d,r,t)),
                    ])))
            if not rows:
                message='Nenhuma conexão salva nesta categoria.' if vault else 'Cofre indisponível nesta sessão.'
                saved_list.controls.append(ft.Text(message,color=ft.Colors.OUTLINE))
            if _ is not None:
                feedback.value=''
                page.update()

        def changed(message):
            feedback.value=message
            refresh_history()
            render_saved()
            page.update()

        def rename(domain,row,label):
            name=ft.TextField(label='Nome amigável',value=row['label'],max_length=100,
                              hint_text='Em branco, usa a identificação técnica.')
            validation=ft.Text(size=13,color=ft.Colors.ERROR)
            def confirm(_):
                try:
                    updated=vault.rename_saved_connection(domain,row['id'],name.value or '')
                except ValueError:
                    validation.value='Use até 100 caracteres visíveis.'
                    page.update()
                    return
                except Exception:
                    validation.value='Falha ao salvar o nome no cofre.'
                    page.update()
                    return
                page.pop_dialog()
                changed('Nome atualizado.' if updated else 'Registro indisponível.')

            page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Renomear conexão salva'),
                content=ft.Container(width=490,content=ft.Column([ft.Text(label),name,validation],tight=True)),
                actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),
                         ft.Button('Salvar nome',on_click=confirm)]))

        def remove(domain,row,label):
            def confirm(_):
                try:
                    removed=vault.delete_saved_connection(domain,row['id'])
                except Exception:
                    page.pop_dialog()
                    changed('Falha ao excluir do cofre.')
                    return
                if removed and domain=='database':
                    deleted_identity=database_identity(row.get('kind'),row.get('host'),row.get('port'),
                        row.get('user'),row.get('windows_auth'),route_identity(row.get('ssh_hops'),row.get('proxy')))
                    if deleted_identity==current_db_identity():
                        clear_database_secret()
                    if history.value==row['id'] or (row.get('kind')=='sqlite' and database.value==row.get('database')):
                        sqlite_key.value=''
                elif removed:
                    form_route=vault.route_without_saved_secret(domain,{'ssh_hops':route_hops,'proxy':route_proxy},row)
                    route_hops[:]=form_route['ssh_hops']
                    updated_proxy=dict(form_route['proxy'])
                    route_proxy.clear()
                    route_proxy.update(updated_proxy)
                page.pop_dialog()
                changed('Registro removido do histórico local.' if removed else 'Registro indisponível.')

            page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Excluir conexão salva?'),
                content=ft.Text(f'{label}\n\nEsta ação remove o registro do histórico local.'),
                actions=[ft.TextButton('Não',on_click=lambda _:page.pop_dialog()),
                         ft.Button('Sim',on_click=confirm)]))

        def clear(_):
            def confirm(_):
                page.pop_dialog()
                try:
                    vault.clear_history()
                except Exception:
                    error('Falha ao apagar o histórico do cofre.')
                    return
                clear_database_secret()
                sqlite_key.value=''
                changed('Históricos removidos do cofre.')
            page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Apagar todos os históricos locais?'),
                content=ft.Text('Remove conexões salvas e caminhos dos históricos de bancos, SSH, proxies e bibliotecas.'),
                actions=[ft.TextButton('Não',on_click=lambda _:page.pop_dialog()),ft.Button('Sim',on_click=confirm)]))

        category.on_select=render_saved
        render_editor()
        render_saved()
        general=ft.Column([default_engine,default_host,default_output,theme_choice,grid_default,restore_last,cache,
            ft.Text(str(vault.path) if vault else 'Sem persistência nesta sessão'),
            ft.TextButton('Apagar histórico salvo',on_click=clear,disabled=not vault)],scroll=ft.ScrollMode.AUTO)
        saved=ft.Column([category,saved_list,feedback],spacing=12)
        prompts=ft.Column([ft.Text('Etapa 1 fixa: engenharia reversa (não editável)'),
            ft.Text('Os títulos e instruções aceitam Markdown. Amplie qualquer campo para editar e visualizar. '
                    'Aplicar altera apenas o rascunho; Salvar confirma as alterações no cofre.',size=12),
            editor,ft.Button('Adicionar etapa',on_click=add)],scroll=ft.ScrollMode.AUTO,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

        update_grid=ft.DataTable(columns=[ft.DataColumn(label=ft.Text(label)) for label in
            ('Componente','Versões locais','Versão disponível','Situação','Ações')],rows=[],
            column_spacing=14, data_row_min_height=56, data_row_max_height=120)
        update_status=ft.Text('Clique em Verificar atualizações para consultar os fornecedores oficiais.',size=12)
        update_options={kind:[] for kind in ('oracle','firebird')}
        update_errors={}
        update_checked=set()
        update_busy=False
        update_button=ft.Button('Verificar atualizações',icon=ft.Icons.REFRESH)

        def render_updates():
            rows=[]
            for kind,label in [('oracle','Oracle Instant Client Basic'),('firebird','Firebird fbclient')]:
                versions=managed_versions(native_root,native_target,kind) if native_root else []
                paths=vault.library_paths(kind) if vault else []
                selected_path=(oracle_client.value if kind=='oracle' else fbclient.value) or ''
                try:
                    detected=external_versions(kind,paths+[selected_path],native_target)
                except (OSError,ImportError):
                    detected=[]
                local=', '.join(versions) or 'Nenhum pacote gerenciado'
                if detected:
                    local+='\nDLLs encontradas: '+', '.join(detected)
                elif any(paths) or selected_path:
                    local+='\nCliente externo: versão não identificada'
                packages=update_options[kind]
                choice=ft.Dropdown(width=170,value=packages[0].name if packages else None,
                    options=[ft.DropdownOption(p.name,p.version) for p in packages],disabled=not packages or update_busy)
                status=ft.Text(size=12,width=155)
                download=ft.IconButton(icon=ft.Icons.DOWNLOAD,tooltip='Baixar pacote verificado',disabled=True)
                async def site(_,kind=kind):
                    await open_native_site(kind)
                def selected(choice=choice,packages=packages):
                    return next((p for p in packages if p.name==choice.value),None)
                def change(_=None,*,kind=kind,status=status,download=download,selected=selected,versions=versions,detected=detected):
                    package=selected()
                    if kind in update_errors:
                        message=update_errors[kind]
                    elif package is None:
                        message='Sem pacote direto verificável' if kind in update_checked else 'Não verificado'
                    elif package.version in versions:
                        message='Pacote já armazenado'
                    else:
                        from packaging.version import Version
                        known=[Version(v) for v in versions+detected if Version(v).major==Version(package.version).major]
                        if known and max(known)>=Version(package.version):
                            message='Mesma série atualizada ou superior'
                        elif known:
                            message='Atualização disponível'
                        else:
                            message='Versão disponível; confira compatibilidade'
                    status.value=message
                    download.disabled=not (native_root and package and package.version not in versions and not update_busy)
                    if _ is not None:
                        page.update()
                choice.on_select=change
                change()
                def request_download(_,selected=selected):
                    package=selected()
                    if package is None or update_busy or not native_root:
                        return
                    async def confirm(_):
                        nonlocal update_busy
                        page.pop_dialog()
                        if update_busy:
                            return
                        update_busy=True
                        update_button.disabled=True
                        update_status.value=f'Baixando e verificando {package.name}...'
                        render_updates(); page.update()
                        try:
                            path=await asyncio.to_thread(download_package,native_root,native_target,package)
                            library_suggestions(package.kind)
                            update_status.value=f'Pacote salvo: {path}. '+('A biblioteca já está disponível na lista de clientes baixados da conexão; reinicie se necessário.' if native_target.system=='Windows' else 'Siga a instalação manual oficial e selecione a biblioteca na conexão.')
                        except Exception:
                            update_status.value='Download não concluído (rede, integridade, arquitetura ou armazenamento). Nenhuma versão existente foi substituída.'
                        finally:
                            update_busy=False
                            update_button.disabled=False
                            render_updates(); page.update()
                    page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Baixar cliente nativo?'),
                        content=ft.Text(f'{package.name}\n{native_target.label}\n\nConfira a compatibilidade com seu servidor e os termos do fornecedor. O download não muda conexões, PATH nem bibliotecas em uso.'),
                        actions=[ft.TextButton('Cancelar',on_click=lambda _:page.pop_dialog()),ft.Button('Baixar',on_click=confirm)]))
                download.on_click=request_download
                rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text(label,width=150)),
                    ft.DataCell(ft.Text(local,width=195,size=12)),ft.DataCell(choice),ft.DataCell(status),
                    ft.DataCell(ft.Row([download,ft.IconButton(icon=ft.Icons.OPEN_IN_NEW,tooltip='Site oficial',on_click=site)]))]))
            rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text('Assistente de Engenharia Reversa',width=150)),
                ft.DataCell(ft.Text(app_version())),ft.DataCell(ft.Text('Não definido')),
                ft.DataCell(ft.Text('Canal de distribuição pendente',width=155,size=12)),ft.DataCell(ft.Text('—'))]))
            update_grid.rows=rows

        async def check_updates(_):
            nonlocal update_busy
            if update_busy:
                return
            update_busy=True
            update_button.disabled=True
            update_status.value='Consultando versões oficiais...'
            update_errors.clear()
            render_updates(); page.update()
            try:
                kinds=('oracle','firebird')
                responses=await asyncio.gather(*(asyncio.to_thread(available_packages,kind,native_target) for kind in kinds),return_exceptions=True)
                for kind,response in zip(kinds,responses):
                    update_checked.add(kind)
                    if isinstance(response,Exception):
                        update_options[kind]=[]
                        update_errors[kind]='Consulta indisponível; use o site oficial'
                    else:
                        update_options[kind]=response
                update_status.value='Consulta concluída. Escolha a versão compatível; nenhum download é automático.'
            finally:
                update_busy=False
                update_button.disabled=False
                render_updates(); page.update()
        update_button.on_click=check_updates
        render_updates()
        updates=ft.Column([ft.Text(native_hint,weight=ft.FontWeight.BOLD),
            ft.Text('Pacotes Basic (Oracle) e clientes Firebird por plataforma. Versões de séries diferentes não são substituições automáticas. Em Linux/macOS, siga os requisitos de instalação do fornecedor.',size=12),
            ft.Text(f'Destino: {native_root / "native_clients"}' if native_root else 'Cofre indisponível: download desativado.'),
            update_button,ft.Row([update_grid],scroll=ft.ScrollMode.AUTO),update_status],scroll=ft.ScrollMode.AUTO)

        def apply_restored_backup(restored):
            nonlocal default_page_size
            changes=dict(restored.preferences)
            # Mantém edições locais que ainda estão no rascunho da guia Geral.
            if 'engine' in changes and default_engine.value==prefs.get('engine','sqlite'):
                default_engine.value=changes['engine']
            if 'theme' in changes:
                if theme_choice.value==prefs.get('theme','dark'):
                    theme_choice.value=changes['theme']
                page.theme_mode=ft.ThemeMode.LIGHT if changes['theme']=='light' else ft.ThemeMode.DARK
            if 'grid_page_size' in changes:
                if grid_default.value==str(default_page_size):
                    grid_default.value=str(changes['grid_page_size'])
                default_page_size=changes['grid_page_size']
            if 'host' in changes and default_host.value == prefs.get('host', 'localhost'):
                default_host.value = changes['host']
            if 'output' in changes:
                previous_output = prefs.get('output', str(Path.cwd()/'exportacoes'))
                if default_output.value == previous_output:
                    default_output.value = changes['output']
                if output_dir.value == previous_output:
                    output_dir.value = changes['output']
            if 'cache' in changes and cache.value == prefs.get('cache', False):
                cache.value = changes['cache']
            if ('restore_last_connection' in changes
                    and restore_last.value == prefs.get('restore_last_connection', False)):
                restore_last.value = changes['restore_last_connection']
            prefs.update(changes)
            if restored.stages is not None:
                stages[:]=restored.stages
                draft[:]=[dict(stage) for stage in stages]
                render_editor()
                refresh_stages()
            if restored.driver_hints is not None:
                apply_library_suggestions('sqlserver_odbc',restored.driver_hints,[])

        backup_panel=BackupPanel(page,vault,apply_restored_backup,lambda: draft!=stages)
        driver_panel=DriverPanel(page)

        def close_settings(_):
            if not backup_panel.busy and not driver_panel.busy:
                page.pop_dialog()

        sections=[ft.Container(padding=ft.Padding.only(top=8),content=control)
                  for control in (general,prompts,saved,updates,driver_panel.view,backup_panel.view)]
        tabs=ft.Tabs(length=len(sections),content=ft.Column([ft.TabBar([ft.Tab(label=label) for label in
            ('Geral','Prompt IA','Conexões salvas','Atualizações','Drivers Python','Backup')]),ft.TabBarView(sections,expand=True)],spacing=12))
        page.show_dialog(ft.AlertDialog(modal=True,title=ft.Text('Configurações'),
            content=ft.Container(width=max(300,min(1180,(getattr(page,'width',None) or 1450)-110)),
                height=max(240,min(740,(getattr(page,'height',None) or 920)-160)),content=tabs),
            actions=[ft.TextButton('Cancelar',on_click=close_settings),ft.Button('Salvar',on_click=save)]))
        if hasattr(page, 'run_task'):
            page.run_task(driver_panel.load)

    # Somente duas etapas de navegação. Exportação e Prompt são MODAIS da tela Explorar.
    export_dialog=ft.AlertDialog(
        modal=True,title=ft.Text('Exportar inventários para IA'),
        content=ft.Container(width=1100,height=610,content=ft.Column(
            controls=[export_panel],scroll=ft.ScrollMode.AUTO,spacing=10)),
        actions=[ft.TextButton('Fechar',on_click=lambda _:page.pop_dialog())])
    prompt_dialog=ft.AlertDialog(
        modal=True,title=ft.Text('Prompt para IA: engenharia reversa'),
        content=ft.Container(width=1100,height=610,content=prompt_panel),
        actions=[ft.TextButton('Fechar',on_click=lambda _:page.pop_dialog())])

    def open_export_dialog(_):
        if not current['connected']:
            error('Primeiro valide a conexão.')
            return
        # Escolha padrão: o módulo ativo, sem perder a seleção anterior feita no modal.
        if not export_inventory.value:
            export_inventory.value=section_dropdown.value or 'tabelas'
        refresh_export_settings()
        page.show_dialog(export_dialog)

    def open_prompt_dialog(_):
        if not current['connected']:
            error('Primeiro valide a conexão.')
            return
        # Primeiro apresenta SEMPRE a etapa de engenharia reversa.
        refresh_stages()
        build_first(None)
        page.show_dialog(prompt_dialog)

    export_trigger.on_click=open_export_dialog
    prompt_trigger.on_click=open_prompt_dialog
    body=ft.Container(content=connect_panel,padding=18,expand=True)
    nav=ft.Row(spacing=8,wrap=True)
    panels={1:connect_panel,2:inventory_panel}

    def next_step(step: int, *, publish=True):
        if step>1 and not current['connected']:
            error('Primeiro valide a conexão.')
            return
        if step not in panels:
            return
        current['step']=step
        body.content=panels[step]
        nav.controls=[]
        for n,label in [(1,'1  Conexão'),(2,'2  Explorar')]:
            nav.controls.append(ft.Button(label,on_click=lambda _,n=n:next_step(n),
                                          disabled=(n==current['step'])))
        if publish:
            page.update()

    # Só preenche a seleção inicial. Nenhuma rede é aberta pelo boot.
    if startup.last_connection_id:
        history.value=startup.last_connection_id
    if startup.last_connection is not None:
        apply_saved_profile(startup.last_connection,initializing=True)
    else:
        refresh_connection_fields(initializing=True)
    next_step(1,publish=False)
    page.title=APP_TITLE
    page.window.width=1450
    page.window.height=920
    page.window.icon=WINDOW_ICON
    page.padding=18
    page.scroll=ft.ScrollMode.AUTO
    page.bgcolor=None
    page.theme_mode=ft.ThemeMode.LIGHT if prefs.get('theme','dark')=='light' else ft.ThemeMode.DARK
    async def show_help(_):
        await open_help(page, native_root)
    page.appbar=ft.AppBar(title=ft.Text('Engenharia Reversa de Bancos'),bgcolor=ft.Colors.SURFACE_CONTAINER,
        actions=[ft.IconButton(icon=ft.Icons.SETTINGS,tooltip='Configurações',on_click=open_settings),
                 ft.IconButton(icon=ft.Icons.HELP_OUTLINE,tooltip='Ajuda e informações',on_click=show_help)])
    page.controls[:]=[ft.Column(controls=[nav,ft.Divider(),body],spacing=12,expand=True)]
    page.update()
    if vault and vault.recovery_notice:
        notice(vault.recovery_notice)


if __name__ == '__main__':
    from dbre.startup import run_desktop

    run_desktop(started_at=_desktop_started_at)
