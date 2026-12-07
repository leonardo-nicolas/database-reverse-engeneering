"""Identidade e metadados locais dos registros de histórico."""
from __future__ import annotations

import hashlib
import json

from .credential_binding import proxy_identity, route_identity, ssh_identity


HISTORIES = {'database': 'history', 'ssh': 'ssh_history', 'proxy': 'proxy_history'}
ENTRY_ID = '_saved_id'
ENTRY_LABEL = '_saved_label'
_ENDPOINT = ('host', 'port', 'user')
_SSH = (*_ENDPOINT, 'auth', 'key_file', 'allow_unknown_host_key')
_PROXY = (*_ENDPOINT, 'kind')
_DATABASE = (*_ENDPOINT, 'kind', 'database', 'charset', 'windows_auth', 'embedded',
             'oracle_identifier', 'oracle_thick', 'client_library', 'sqlite_encrypted',
             'encryption', 'trust_server_certificate', 'allow_legacy_fallback')
_PUBLIC = {'database': _DATABASE, 'ssh': _SSH, 'proxy': _PROXY}


def identity(category: str, item: dict) -> tuple:
    if category == 'ssh':
        return ssh_identity(item.get('host'), item.get('port'), item.get('user'),
                            item.get('auth'), item.get('key_file'))
    if category == 'proxy':
        return proxy_identity(item.get('kind'), item.get('host'), item.get('port'), item.get('user'))
    material = tuple(item.get(field) for field in ('kind', 'host', 'port', 'database', 'user',
                                                 'oracle_identifier'))
    material += tuple(bool(item.get(field)) for field in ('windows_auth', 'embedded', 'sqlite_encrypted'))
    return material + (route_identity(item.get('ssh_hops'), item.get('proxy')),)


def entry_id(category: str, index: int, item: dict) -> str:
    if item.get(ENTRY_ID):
        return item[ENTRY_ID]
    # Cofres antigos podem conter mais de uma linha da mesma identidade.
    # O índice diferencia as linhas até gravarmos seus identificadores.
    material = json.dumps((category, index, identity(category, item)), ensure_ascii=False, default=str)
    return hashlib.sha256(material.encode('utf-8')).hexdigest()[:32]


def _fields(item: dict, names: tuple[str, ...]) -> dict:
    return {name: item[name] for name in names if type(item.get(name)) in (str, int, bool)}


def metadata(category: str, index: int, item: dict) -> dict:
    entry = _fields(item, _PUBLIC[category])
    entry.update(id=entry_id(category, index, item), label=item.get(ENTRY_LABEL) or '')
    if category == 'database':
        entry['ssh_hops'] = [_fields(hop, _SSH) for hop in item.get('ssh_hops') or []]
        entry['proxy'] = _fields(item.get('proxy') or {}, _PROXY)
    return entry


def metadata_sql(category: str) -> str:
    """Projeta campos para gerenciamento local, sem devolver a linha inteira."""
    def fields(expression, names, path=''):
        return ', '.join(f"'{name}', json_extract({expression}, '$.{path}{name}')" for name in names)

    columns = fields('entry.value', (*_PUBLIC[category], ENTRY_ID, ENTRY_LABEL))
    if category == 'database':
        hops = fields('hop.value', _SSH)
        proxy = fields('entry.value', _PROXY, 'proxy.')
        columns += (
            f", 'ssh_hops', json((SELECT json_group_array(json_object({hops})) "
            "FROM json_each(entry.value, '$.ssh_hops') AS hop)), "
            f"'proxy', json(CASE WHEN json_type(entry.value, '$.proxy') = 'object' "
            f"THEN json_object({proxy}) ELSE '{{}}' END)"
        )
    return (f'SELECT entry.key, json_object({columns}) FROM settings '
            'JOIN json_each(settings.payload) AS entry WHERE settings.name = ? ORDER BY entry.key')


def description(category: str, item: dict) -> str:
    endpoint = f"{item.get('host', '')}:{item.get('port') or 'padrão'}"
    user = item.get('user') or ''
    if category == 'ssh':
        return f"{endpoint} · {user} · {item.get('auth') or 'password'}"
    if category == 'proxy':
        return ' · '.join(part for part in (str(item.get('kind', '')).upper(), endpoint, user) if part)
    parts = [item.get('kind', ''), endpoint, item.get('database', ''), user]
    hops = item.get('ssh_hops') or []
    if hops:
        parts.append(f'SSH ({len(hops)})')
    if (item.get('proxy') or {}).get('kind', 'none') != 'none':
        parts.append('Proxy')
    return ' · '.join(str(part) for part in parts if part)


def caption(category: str, item: dict) -> str:
    detail = description(category, item)
    return f"{item['label']} · {detail}" if item.get('label') else detail
