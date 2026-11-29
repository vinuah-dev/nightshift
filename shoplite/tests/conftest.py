import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="shoplite-test-")
os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["LOG_PATH"] = os.path.join(_tmp, "test.log")
os.environ["FLAGS_PATH"] = str(ROOT / "config" / "flags.json")
os.environ["SHOPLITE_RAISE_ERRORS"] = "1"

from app.migrations import MIGRATIONS  # noqa: E402


def _make_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE schema_migrations (id TEXT PRIMARY KEY)")
    for mid, sql in MIGRATIONS:
        c.executescript(sql)
        c.execute("INSERT INTO schema_migrations (id) VALUES (?)", (mid,))
    c.executemany("INSERT INTO products (id, name, category, price, stock) VALUES (?, ?, ?, ?, ?)",
                  [(i, f"Product {i}", "home", 100.0 * i, 10) for i in range(1, 6)])
    c.execute("INSERT INTO orders (id, customer_email, region, subtotal, discount, tax, total, status, created_at) "
              "VALUES (1, 'old@example.com', 'MH', 100, 0, 18, 118, 'paid', '2025-03-01 10:00:00')")
    c.commit()
    c.close()


@pytest.fixture(scope="session")
def client():
    _make_db(os.environ["DB_PATH"])
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c
