"""Encaminhamento de TCP via SOCKS/HTTP CONNECT e múltiplos saltos SSH.

Todo tráfego do SGBD sai por 127.0.0.1 em uma porta dinâmica efêmera. O
host final é resolvido a partir do último salto SSH (ou do proxy, se houver).
O túnel é fechado juntamente com a conexão DB-API, inclusive na descoberta.
"""
from __future__ import annotations

from dataclasses import replace
import socket
import socketserver
import threading
from typing import Any

DEFAULT_PORTS = {
    'sqlserver': 1433, 'postgresql': 5432, 'mysql': 3306, 'mariadb': 3306,
    'firebird25': 3050, 'firebird3': 3050, 'oracle': 1521, 'db2': 50000,
}


def has_route(profile: Any) -> bool:
    return bool(profile.ssh_hops or (profile.proxy or {}).get('kind', 'none') != 'none')


def validate_route(profile: Any) -> None:
    if not has_route(profile):
        return
    if profile.kind == 'sqlite' or profile.embedded:
        raise ValueError('SQLite e Firebird embarcado não usam túnel TCP.')
    if not profile.host:
        raise ValueError('Informe o host final do SGBD.')
    if len(profile.ssh_hops) > 8:
        raise ValueError('Limite de oito saltos SSH por conexão.')
    for i, hop in enumerate(profile.ssh_hops, 1):
        if not str(hop.get('host') or '').strip():
            raise ValueError(f'Salto SSH {i} sem host.')
        if not str(hop.get('user') or '').strip():
            raise ValueError(f'Salto SSH {i} sem usuário.')
        if hop.get('auth', 'password') not in ('password', 'key', 'agent'):
            raise ValueError(f'Método de autenticação inválido no salto {i}.')
        if hop.get('auth') == 'key' and not hop.get('key_file'):
            raise ValueError(f'Informe o caminho da chave privada do salto {i}.')
        _port(hop.get('port') or 22)
    proxy = profile.proxy or {}
    if proxy.get('kind', 'none') not in ('none', 'socks5', 'socks4', 'http'):
        raise ValueError('Proxy suportado: HTTP CONNECT, SOCKS4 ou SOCKS5.')
    if proxy.get('kind', 'none') != 'none':
        if not proxy.get('host'):
            raise ValueError('Informe o host do proxy.')
        _port(proxy.get('port') or 1080)
    _port(profile.port or DEFAULT_PORTS.get(profile.kind, 0))


def _port(value: Any) -> int:
    try:
        result = int(value)
    except (ValueError, TypeError) as exc:
        raise ValueError('Porta de conexão inválida.') from exc
    if not 1 <= result <= 65535:
        raise ValueError('Porta fora da faixa de 1 a 65535.')
    return result


def _tcp_socket(host: str, port: int, proxy: dict[str, Any]) -> socket.socket:
    if proxy.get('kind', 'none') == 'none':
        return socket.create_connection((host, port), timeout=20)
    from .optional_drivers import MANAGER
    socks = MANAGER.require('socks')
    types = {'socks5': socks.SOCKS5, 'socks4': socks.SOCKS4, 'http': socks.HTTP}
    conn = socks.socksocket()
    conn.settimeout(20)
    try:
        conn.set_proxy(types[proxy['kind']], proxy['host'], _port(proxy.get('port') or 1080),
                       rdns=True, username=proxy.get('user') or None,
                       password=proxy.get('password') or None)
        conn.connect((host, port))
        conn.settimeout(None)
        return conn
    except Exception:
        conn.close()
        raise


def _relay(left: Any, right: Any) -> None:
    """Encaminhamento full-duplex com half-close, inclusive no Winsock.

    Quando o servidor remoto envia a resposta e fecha a direção de escrita,
    fechar AMBOS os sockets imediatamente pode abortar uma resposta ainda não
    consumida pelo cliente (WinError 10054). O EOF deve propagar FIN somente
    na direção correspondente; o par é fechado após os dois encaminhamentos.
    """
    def half_close_writer(endpoint: Any) -> None:
        try:
            if hasattr(endpoint, 'shutdown_write'):
                endpoint.shutdown_write()  # paramiko.Channel
            else:
                endpoint.shutdown(socket.SHUT_WR)
        except (OSError, EOFError, ValueError):
            pass

    def forward(source: Any, destination: Any) -> None:
        try:
            while True:
                data = source.recv(65536)
                if not data:
                    break
                destination.sendall(data)
        except (OSError, EOFError, ValueError):
            pass
        finally:
            half_close_writer(destination)

    sender = threading.Thread(target=forward, args=(left, right), daemon=True)
    sender.start()
    try:
        forward(right, left)
    finally:
        # Após o FIN remoto, o cliente deve encerrar sua direção normalmente.
        # Se o peer não colaborar, desobstrua o outro lado e limpe os recursos.
        sender.join(timeout=2)
        for endpoint in (left, right):
            try:
                endpoint.close()
            except (OSError, EOFError, ValueError):
                pass
        sender.join(timeout=2)


class _LoopbackServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True


class RouteSession:
    """Posse explícita do túnel, com cleanup determinístico."""

    def __init__(self, profile: Any):
        validate_route(profile)
        self.profile = profile
        self.clients: list[Any] = []
        self.server: _LoopbackServer | None = None
        self.thread: threading.Thread | None = None
        self._remote_connect = None
        self._closed = False

    def open(self):
        try:
            hops = self.profile.ssh_hops
            proxy = self.profile.proxy or {}
            if proxy.get('kind', 'none') != 'none':
                # Diagnose a missing optional proxy module before starting a listener.
                from .optional_drivers import MANAGER
                MANAGER.require('socks')
            if hops:
                from .optional_drivers import MANAGER
                paramiko = MANAGER.require('paramiko')
                previous = None
                for hop in hops:
                    client = paramiko.SSHClient()
                    client.load_system_host_keys()
                    try:
                        client.load_host_keys(__import__('os').path.expanduser('~/.ssh/known_hosts'))
                    except (OSError, IOError):
                        pass
                    client.set_missing_host_key_policy(
                        paramiko.AutoAddPolicy() if hop.get('allow_unknown_host_key', False)
                        else paramiko.RejectPolicy())
                    address = (hop['host'], _port(hop.get('port') or 22))
                    if previous is None:
                        sock = _tcp_socket(*address, proxy)
                    else:
                        sock = previous.get_transport().open_channel('direct-tcpip', address, ('127.0.0.1', 0))
                    try:
                        auth = hop.get('auth', 'password')
                        client.connect(hostname=hop['host'], port=address[1],
                                       username=hop['user'], sock=sock, timeout=20,
                                       auth_timeout=20, banner_timeout=20,
                                       password=hop.get('password') if auth == 'password' else None,
                                       key_filename=hop.get('key_file') if auth == 'key' else None,
                                       passphrase=hop.get('key_passphrase') if auth == 'key' else None,
                                       allow_agent=(auth == 'agent'), look_for_keys=(auth == 'agent'))
                    except Exception:
                        sock.close()
                        client.close()
                        raise
                    self.clients.append(client)
                    previous = client
                transport = previous.get_transport()
                if transport is None or not transport.is_active():
                    raise ConnectionError('Túnel SSH inativo após autenticação.')
                self._remote_connect = lambda: transport.open_channel(
                    'direct-tcpip', (self.profile.host, _port(self.profile.port or DEFAULT_PORTS[self.profile.kind])),
                    ('127.0.0.1', 0), timeout=20)
            else:
                self._remote_connect = lambda: _tcp_socket(
                    self.profile.host, _port(self.profile.port or DEFAULT_PORTS[self.profile.kind]), proxy)

            route = self
            class _Handler(socketserver.BaseRequestHandler):
                def handle(self):
                    try:
                        remote = route._remote_connect()
                        if remote is not None:
                            _relay(self.request, remote)
                    except Exception:
                        try:
                            self.request.close()
                        except Exception:
                            pass

            self.server = _LoopbackServer(('127.0.0.1', 0), _Handler)
            self.thread = threading.Thread(target=self.server.serve_forever,
                                           daemon=True, name='reverso-tunnel')
            self.thread.start()
            return replace(self.profile, host='127.0.0.1', port=self.server.server_address[1],
                           ssh_hops=[], proxy={})
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        if self.thread:
            self.thread.join(timeout=3)
        for client in reversed(self.clients):
            try:
                client.close()
            except Exception:
                pass


class RoutedConnection:
    """Proxy DB-API que garante que fechar a sessão fecha o túnel."""
    def __init__(self, connection: Any, route: RouteSession):
        self._db_conn = connection
        self._route = route

    def close(self):
        try:
            self._db_conn.close()
        finally:
            self._route.close()

    def __getattr__(self, item):
        return getattr(self._db_conn, item)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def probe_proxy(proxy: dict[str, Any], target_host: str, target_port: int) -> str:
    """Testa autenticação/CONNECT com o destino TCP, sem fazer login no banco.

    O proxy HTTP/SOCKS pode responder sucesso mesmo que o banco rejeite login;
    aqui verificamos apenas que a negociação TCP terminou sem erro.
    """
    if (proxy or {}).get('kind','none') == 'none':
        raise ValueError('Escolha primeiro um proxy HTTP CONNECT, SOCKS4 ou SOCKS5.')
    if not target_host:
        raise ValueError('Informe o host de destino ou configure o primeiro salto SSH.')
    destination_port = _port(target_port)
    conn = _tcp_socket(target_host, destination_port, proxy)
    try:
        return (f'Proxy {proxy["kind"].upper()} conectado até '
                f'{target_host}:{destination_port} (TCP; autenticação do banco não testada).')
    finally:
        conn.close()


def probe_ssh_hop(profile: Any, hop_number: int) -> str:
    """Testa uma sequência até o salto N (incluindo autenticação SSH e host key).

    Não abre sessão SQL nem acessa o destino final. Sem persistir credenciais.
    Reaproveita a pilha real usada no estabelecimento do túnel.
    """
    if not 1 <= hop_number <= len(profile.ssh_hops):
        raise ValueError('Índice de salto SSH inválido.')
    scoped = replace(profile, ssh_hops=[dict(h) for h in profile.ssh_hops[:hop_number]])
    session = RouteSession(scoped)
    try:
        session.open()
        if len(session.clients) != hop_number:
            raise ConnectionError('Número de autenticações SSH diferente do solicitado.')
        hop = scoped.ssh_hops[-1]
        return (f'Salto {hop_number} autenticado: {hop["user"]}@{hop["host"]}:'
                f'{_port(hop.get("port") or 22)}. Host key validada conforme a configuração.')
    finally:
        session.close()
