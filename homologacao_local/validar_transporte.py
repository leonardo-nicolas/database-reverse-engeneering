"""Exercita HTTP CONNECT e TCP exclusivamente em sockets loopback do runner."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from hashlib import sha256
import socket

from dbre.model import Profile
from dbre.tunnels import RouteSession

from .apoio import check


@contextmanager
def listener():
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as server:
        server.settimeout(6)
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        yield server


def read_exact_stream(endpoint, expected):
    result = bytearray()
    while chunk := endpoint.recv(65536):
        result.extend(chunk)
        check(len(result) <= len(expected), 'O fluxo TCP recebeu bytes além da amostra.')
    check(result == expected, 'O fluxo TCP encerrou antes de entregar toda a amostra.')
    return result


def http_loopback():
    request = b'DBRE loopback request\n' * 7000
    response = sha256(request).digest() * 8192
    with listener() as target, listener() as proxy:
        target_host, target_port = target.getsockname()
        proxy_host, proxy_port = proxy.getsockname()
        connect_line = f'CONNECT {target_host}:{target_port} HTTP/1.1'.encode('ascii')

        def server():
            connection, _ = target.accept()
            with closing(connection) as endpoint:
                endpoint.settimeout(6)
                read_exact_stream(endpoint, request)
                endpoint.sendall(response)
                endpoint.shutdown(socket.SHUT_WR)

        def http_proxy():
            connection, _ = proxy.accept()
            with closing(connection) as endpoint:
                endpoint.settimeout(6)
                head = bytearray()
                while not head.endswith(b'\r\n\r\n'):
                    chunk = endpoint.recv(1)
                    check(chunk and len(head) < 4096, 'O cabeçalho CONNECT não chegou completo.')
                    head.extend(chunk)
                check(head.split(b'\r\n', 1)[0] == connect_line,
                      'O cliente não enviou CONNECT para o único destino loopback da fixture.')
                with socket.create_connection((target_host, target_port), timeout=6) as upstream:
                    endpoint.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                    upstream.sendall(read_exact_stream(endpoint, request))
                    upstream.shutdown(socket.SHUT_WR)
                    endpoint.sendall(read_exact_stream(upstream, response))
                    endpoint.shutdown(socket.SHUT_WR)

        profile = Profile(kind='postgresql', host=target_host, port=target_port,
                          proxy={'kind': 'http', 'host': proxy_host, 'port': proxy_port})
        with ThreadPoolExecutor(max_workers=2) as executor, closing(RouteSession(profile)) as route:
            workers = (executor.submit(server), executor.submit(http_proxy))
            forwarded = route.open()
            check(forwarded.host == '127.0.0.1', 'O listener da aplicação saiu do loopback.')
            with socket.create_connection((forwarded.host, forwarded.port), timeout=6) as client:
                client.sendall(request)
                client.shutdown(socket.SHUT_WR)
                read_exact_stream(client, response)
            for worker in workers:
                worker.result(timeout=8)
    return (f'CONNECT real via PySocks, ida {len(request)} bytes, volta {len(response)} bytes. '
            'Bytes e EOF confirmados em ambos os sentidos via TCP loopback, sem reset.')
