"""Exercise authenticated SSH forwarding only between temporary loopback listeners."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from os.path import expanduser
import secrets
import socket
from unittest.mock import patch

import paramiko

from dbre.model import Profile
from dbre.tunnels import RouteSession
from .apoio import Report, case_dir, check, make_root
from .validar_transporte import listener


class ServerPolicy(paramiko.ServerInterface):
    def __init__(self, destination, password, key):
        self.destination = destination
        self.password = password
        self.key = key

    def get_allowed_auths(self, username):
        return 'password,publickey'

    def check_auth_password(self, username, password):
        return (paramiko.AUTH_SUCCESSFUL if username == 'qa' and secrets.compare_digest(password, self.password)
                else paramiko.AUTH_FAILED)

    def check_auth_publickey(self, username, key):
        return paramiko.AUTH_SUCCESSFUL if username == 'qa' and key == self.key else paramiko.AUTH_FAILED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        if destination == self.destination:
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED


def relay(source, destination):
    try:
        while data := source.recv(65536):
            destination.sendall(data)
    finally:
        if isinstance(destination, socket.socket):
            destination.shutdown(socket.SHUT_WR)
        else:
            destination.shutdown_write()


def serve(acceptor, key, policy):
    with closing(acceptor.accept()[0]) as remote, closing(paramiko.Transport(remote)) as transport:
        transport.add_server_key(key)
        transport.start_server(server=policy)
        channel = transport.accept(12)
        if channel is None:
            return
        with closing(channel), closing(socket.create_connection(policy.destination, timeout=8)) as target:
            channel.settimeout(8)
            with ThreadPoolExecutor(2) as copies:
                left = copies.submit(relay, channel, target)
                right = copies.submit(relay, target, channel)
                left.result(timeout=12)
                right.result(timeout=12)


def destination(acceptor, payload):
    with closing(acceptor.accept()[0]) as peer:
        peer.settimeout(8)
        with peer.makefile('rb') as stream:
            check(stream.read() == payload, 'A amostra não atravessou o túnel.')
        peer.sendall(payload[::-1])
        peer.shutdown(socket.SHUT_WR)


def check_route(work, hops, authentication):
    password = secrets.token_hex(16)
    passphrase = secrets.token_hex(16)
    client_key = paramiko.RSAKey.generate(2048)
    key_file = work / 'key'
    client_key.write_private_key_file(str(key_file), password=passphrase)
    store = work / '.ssh'
    store.mkdir()
    known_hosts = paramiko.HostKeys()
    payload = b'DBRE ssh synthetic loopback sample\n' * 23
    with ExitStack() as stack:
        target = stack.enter_context(listener())
        upstream = target.getsockname()
        ssh = []
        workers = stack.enter_context(ThreadPoolExecutor(4))
        tasks = [workers.submit(destination, target, payload)]
        for index in range(hops):
            server = stack.enter_context(listener())
            host_key = paramiko.RSAKey.generate(2048)
            here = server.getsockname()
            known_hosts.add(f'[{here[0]}]:{here[1]}', host_key.get_name(), host_key)
            tasks.append(workers.submit(serve, server, host_key, ServerPolicy(upstream, password, client_key)))
            hop = dict(host=here[0], port=here[1], user='qa', auth=authentication)
            if authentication == 'password':
                hop['password'] = password
            else:
                hop.update(key_file=str(key_file), key_passphrase=passphrase)
            ssh.insert(0, hop)
            upstream = here
        known_hosts.save(str(store / 'known_hosts'))
        profile = Profile(kind='postgresql', host=target.getsockname()[0], port=target.getsockname()[1],
                          ssh_hops=ssh)
        def known_hosts_path(path):
            return str(store / 'known_hosts') if path == '~/.ssh/known_hosts' else expanduser(path)

        with patch('os.path.expanduser', side_effect=known_hosts_path), closing(RouteSession(profile)) as session:
            routed = session.open()
            with closing(socket.create_connection((routed.host, routed.port), timeout=8)) as client:
                client.sendall(payload)
                client.shutdown(socket.SHUT_WR)
                with client.makefile('rb') as response:
                    check(response.read() == payload[::-1], 'Amostra de retorno do SSH divergente.')
        for task in tasks:
            task.result(timeout=15)
    return f'{hops} salto(s), autenticação {authentication}, host keys verificadas e TCP em ambos os sentidos.'


def main():
    root = make_root()
    report = Report('ssh-real', root)
    for hops, authentication in ((1, 'password'), (2, 'key')):
        key = f'ssh-{hops}-{authentication}'
        work = case_dir(root, key)
        report.run(key, 'REAL (SSH Paramiko, portas loopback)', lambda: check_route(work, hops, authentication))
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
