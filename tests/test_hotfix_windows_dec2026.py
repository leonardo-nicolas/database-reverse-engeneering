"""Regressões: forward no Windows, identidade exata, diagnóstico ODBC seguro."""
import socket
import threading
import unittest
from unittest.mock import patch
from dbre.model import Profile
from dbre.tunnels import RouteSession
from dbre.credential_binding import database_identity, ssh_identity, proxy_identity, route_identity
from dbre.errors import public_error


class HotfixWindowsTests(unittest.TestCase):
    def test_http_proxy_full_duplex_response_not_reset(self):
        echo=socket.socket()
        echo.bind(('127.0.0.1',0))
        echo.listen()
        self.addCleanup(echo.close)
        def server():
            with echo.accept()[0] as sock:
                data=sock.recv(100)
                sock.sendall(b'OK:'+data)
        thread=threading.Thread(target=server,daemon=True)
        thread.start()
        profile=Profile(kind='postgresql',host='remote.example',port=5432,
                        proxy={'kind':'http','host':'proxy','port':8080})
        def fake_proxy(host,port,proxy):
            self.assertEqual(host,'remote.example')
            return socket.create_connection(echo.getsockname(),timeout=3)
        with patch('dbre.tunnels._tcp_socket',fake_proxy):
            route=RouteSession(profile)
            self.addCleanup(route.close)
            forwarded=route.open()
            with socket.create_connection((forwarded.host,forwarded.port),timeout=3) as conn:
                conn.sendall(b'query')
                self.assertEqual(conn.recv(100),b'OK:query')
            route.close()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())

    def test_route_identity_equivalent_without_proxy(self):
        self.assertEqual(route_identity([],{}),route_identity([],{'kind':'none','port':None}))
        left=route_identity([{'host':'JUMP','port':'22','user':'alice','auth':'password'}],{})
        right=route_identity([{'host':'jump','port':22,'user':'alice','auth':'password','key_file':''}],
                             {'kind':'none'})
        self.assertEqual(left,right)
        self.assertEqual(database_identity('postgresql','DB',5432,'alice',route=left),
                         database_identity('postgresql','db','5432','alice',route=right))

    def test_usernames_and_keys_remain_case_sensitive(self):
        self.assertNotEqual(ssh_identity('srv',22,'Bob','password',''),
                            ssh_identity('srv',22,'bob','password',''))
        self.assertNotEqual(proxy_identity('http','proxy',8080,'Bob'),
                            proxy_identity('http','proxy',8080,'bob'))
        self.assertNotEqual(route_identity([{'host':'srv','port':22,'user':'bob','auth':'key',
                            'key_file':'/fixture/bob/Key'}],{}),
                            route_identity([{'host':'srv','port':22,'user':'bob','auth':'key',
                            'key_file':'/fixture/bob/key'}],{}))
        self.assertNotEqual(database_identity('postgresql','db',5432,'Bob'),
                            database_identity('postgresql','db',5432,'bob'))

    def test_sqlstate_not_drivers_raw_message(self):
        from dbre.errors import diagnostic_code
        class OdbcError(Exception):
            pass
        err=OdbcError('IM014','TOKEN_SUPER_SECRET')
        self.assertEqual(diagnostic_code(err),'IM014')
        self.assertNotIn('TOKEN_SUPER_SECRET',public_error(err))

if __name__=='__main__':
    unittest.main()

class OdbcFallbackDiagnosticTests(unittest.TestCase):
    def test_im014_survives_as_safe_code_without_driver_text(self):
        from dbre import connectors
        from dbre.errors import public_error
        profile=Profile(kind='sqlserver',database='LAB',host='localhost',
                        allow_legacy_fallback=True,windows_auth=True)
        class FakeOdbcError(Exception):
            pass
        with (patch.object(connectors,'_sqlserver_primary',side_effect=RuntimeError('Unsupported TDS')),
              patch.object(connectors,'_sqlserver_legacy_fallback',
                           side_effect=FakeOdbcError('IM014','PASSWORD_MARKER'))):
            with self.assertRaises(RuntimeError) as raised:
                connectors._connect_direct(profile)
        self.assertIn('IM014',str(raised.exception))
        self.assertNotIn('PASSWORD_MARKER',str(raised.exception))
        self.assertIn('IM014',public_error(raised.exception))
        self.assertNotIn('PASSWORD_MARKER',public_error(raised.exception))
