"""Vinculação de credenciais à identidade da autenticação, sem Flet.

Não devolve um segredo quando host/porta/usuário/método de autenticação
mudaram. A GUI deve limpar visualmente também; o backend revalida aqui.
"""
from __future__ import annotations

from dataclasses import dataclass, field


def _text(value) -> str:
    return str(value or '').strip().casefold()


def _exact(value) -> str:
    """IDs de usuário e caminhos podem ser case-sensitive, especialmente no SSH."""
    return str(value or '').strip()


def _port(value) -> str:
    try:
        return str(int(value)) if value not in (None, '') else ''
    except (ValueError, TypeError):
        return _text(value)


# Porta omitida e porta padrão explícita chegam ao mesmo serviço TCP.
# Não usar correspondência parcial de host/usuário: apenas a porta efetiva
# pode ser normalizada, e somente quando o driver já usa esse padrão.
_DEFAULT_DB_PORTS = {
    'sqlserver': 1433, 'postgresql': 5432, 'mysql': 3306,
    'mariadb': 3306, 'firebird25': 3050, 'firebird3': 3050,
    'oracle': 1521, 'db2': 50000,
}


def database_identity(kind, host, port, user, windows_auth=False, route=None):
    """Identidade exata do servidor autenticado com porta efetiva.

    Um host diferente, outro usuário (inclusive diferença de caixa), método
    de autenticação ou rota NUNCA compartilha o segredo armazenado.
    """
    kind_normalized = _text(kind)
    effective_port = _port(port)
    if not effective_port and kind_normalized in _DEFAULT_DB_PORTS:
        # Instâncias nomeadas SQL Server podem resolver para porta dinâmica via
        # Browser. Nunca tratá-las como porta 1433 só por estar omitida.
        named_sql_instance = (kind_normalized == 'sqlserver' and
                              ('\\' in str(host or '') or ',' in str(host or '')))
        if not named_sql_instance:
            effective_port = str(_DEFAULT_DB_PORTS[kind_normalized])
    return (kind_normalized, _text(host), effective_port, _exact(user), bool(windows_auth),
            route_identity([], {}) if route is None else route)


def ssh_identity(host, port, user, auth='password', key_file=''):
    auth_mode = _text(auth or 'password')
    # O caminho da chave NÃO participa da identidade quando a autenticação
    # escolhida é por senha ou agente. Em 'key', continua estritamente ligado
    # ao caminho (sistema Linux/macOS distingue maiúsculas/minúsculas).
    used_key = _exact(key_file) if auth_mode == 'key' else ''
    return (_text(host), _port(port or 22), _exact(user), auth_mode, used_key)


def proxy_identity(kind, host, port, user):
    return (_text(kind), _text(host), _port(port or 1080), str(user or ''))


def route_identity(hops, proxy):
    """Identidade canônica da rota; sem proxy e proxy 'none' são equivalentes.

    Para manter o isolamento, cada host/usuário/porta e modo SSH faz parte da
    identidade, mas as senhas e passphrases nunca entram na comparação.
    """
    normalized_hops = tuple(
        ssh_identity(h.get('host'), h.get('port'), h.get('user'),
                     h.get('auth'), h.get('key_file'))
        for h in (hops or ())
    )
    proxy = proxy or {}
    kind = _text(proxy.get('kind') or 'none')
    normalized_proxy = (() if kind == 'none' else
                        proxy_identity(kind, proxy.get('host'), proxy.get('port'),
                                       proxy.get('user')))
    return normalized_hops, normalized_proxy


@dataclass
class SecretBinding:
    identity: tuple | None = None
    secret: str = field(default='', repr=False)

    def bind(self, identity: tuple, secret: str):
        self.identity = tuple(identity)
        self.secret = str(secret or '')

    def get(self, identity: tuple) -> str:
        if self.identity != tuple(identity):
            return ''
        return self.secret

    def invalidate_if_changed(self, identity: tuple) -> bool:
        if self.identity is not None and self.identity != tuple(identity):
            self.clear()
            return True
        return False

    def clear(self):
        self.identity = None
        self.secret = ''
