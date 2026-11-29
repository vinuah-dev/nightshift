"""SQLite access through a small fixed-size connection pool."""
import queue
import sqlite3
from contextlib import contextmanager

from . import config, logs
from .migrations import MIGRATIONS

log = logs.get("db")


class PoolExhausted(RuntimeError):
    pass


class Pool:
    def __init__(self, path, size, timeout):
        self.size = size
        self.timeout = timeout
        self._q = queue.Queue()
        for _ in range(size):
            conn = sqlite3.connect(path, check_same_thread=False, timeout=5)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            self._q.put(conn)

    def acquire(self):
        try:
            return self._q.get(timeout=self.timeout)
        except queue.Empty:
            raise PoolExhausted(
                f"connection pool exhausted (size={self.size}, waited {self.timeout}s)"
            ) from None

    def release(self, conn):
        self._q.put(conn)

    def in_use(self):
        return self.size - self._q.qsize()


_pool = None


def init():
    global _pool
    _pool = Pool(config.DB_PATH, config.POOL_SIZE, config.POOL_TIMEOUT)
    migrate()


def pool():
    return _pool


@contextmanager
def connection():
    conn = _pool.acquire()
    try:
        yield conn
    finally:
        _pool.release(conn)


def migrate():
    with connection() as c:
        c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (id TEXT PRIMARY KEY)")
        done = {r[0] for r in c.execute("SELECT id FROM schema_migrations")}
        for mid, sql in MIGRATIONS:
            if mid in done:
                continue
            c.executescript(sql)
            c.execute("INSERT INTO schema_migrations (id) VALUES (?)", (mid,))
            c.commit()
            log.info("migration applied", extra={"migration": mid})
