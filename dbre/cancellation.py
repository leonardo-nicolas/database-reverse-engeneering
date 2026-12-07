"""Cancelamento cooperativo e de driver; nunca mata threads nem altera bancos."""
from __future__ import annotations
from contextlib import contextmanager
import threading
from typing import Any

_thread_context = threading.local()

class InventoryCancelled(RuntimeError):
    pass

class CancellationController:
    def __init__(self):
        self.event = threading.Event()
        self._lock = threading.RLock()
        self._cursor: Any = None
        self._conn: Any = None
        self._engine: str = ''

    def check(self):
        if self.event.is_set():
            raise InventoryCancelled('Consulta cancelada pelo usuário.')

    def register(self, conn: Any, cursor: Any, engine: str):
        with self._lock:
            self.check()
            self._conn, self._cursor, self._engine = conn, cursor, engine

    def clear_active(self, cursor: Any):
        with self._lock:
            if self._cursor is cursor:
                self._conn = self._cursor = None

    def request_cancel(self) -> bool:
        """True: cancelamento de servidor solicitado; False: apenas cooperativo."""
        self.event.set()
        with self._lock:
            cursor, conn, engine = self._cursor, self._conn, self._engine
        try:
            if engine == 'postgresql' and callable(getattr(conn, 'cancel', None)):
                conn.cancel()  # psycopg2, seguro a partir de outra thread
                return True
            if engine == 'sqlite' and callable(getattr(conn, 'interrupt', None)):
                conn.interrupt()
                return True
            if engine == 'sqlserver' and callable(getattr(cursor, 'cancel', None)):
                cursor.cancel()  # mssql-python >=1.19 ou pyodbc
                return True
            if engine == 'firebird3' and callable(getattr(conn, 'cancel_operation', None)):
                # Disponível somente se o wrapper realmente expuser a API.
                from firebird.driver import CancelType
                conn.cancel_operation(CancelType.RAISE)
                return True
        except Exception:
            return False
        return False

@contextmanager
def active_controller(controller: CancellationController | None, engine: str = ''):
    previous = getattr(_thread_context, 'controller', None)
    previous_engine = getattr(_thread_context, 'engine', '')
    _thread_context.controller = controller
    _thread_context.engine = engine
    try:
        yield
    finally:
        _thread_context.controller = previous
        _thread_context.engine = previous_engine

def current_controller():
    return (getattr(_thread_context, 'controller', None),
            getattr(_thread_context, 'engine', ''))
