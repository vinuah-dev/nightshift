"""Create and fill a ShopLite database: python seed.py <path> [orders]"""
import os
import random
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DB_PATH"] = sys.argv[1] if len(sys.argv) > 1 else "data/shop.db"
os.environ.setdefault("LOG_PATH", os.devnull)

from app import config, db  # noqa: E402

CATEGORIES = ["kitchen", "electronics", "books", "toys", "fitness", "home", "garden", "stationery"]
REGIONS = ["MH", "KA", "DL", "TN", "GJ", "WB", "UP", "RJ", "NE", "LD", "JK", "GA"]


def main():
    n_orders = int(sys.argv[2]) if len(sys.argv) > 2 else 400_000
    os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
    rnd = random.Random(42)
    db.init()
    with db.connection() as c:
        c.executemany("INSERT INTO products (id, name, category, price, stock) VALUES (?, ?, ?, ?, ?)", [
            (i, f"Product {i}", rnd.choice(CATEGORIES), round(rnd.uniform(99, 4999), 2), rnd.randint(0, 500))
            for i in range(1, 201)])
        start = datetime(2025, 1, 1)
        orders, items = [], []
        for oid in range(1, n_orders + 1):
            email = f"user{rnd.randint(1, 5000)}@example.com"
            sub = round(rnd.uniform(99, 9999), 2)
            tax = round(sub * 0.18, 2)
            when = (start + timedelta(minutes=oid)).strftime("%Y-%m-%d %H:%M:%S")
            orders.append((oid, email, rnd.choice(REGIONS), sub, 0.0, tax, round(sub + tax, 2), "paid", when, None))
            items.append((oid, rnd.randint(1, 200), rnd.randint(1, 3), round(sub, 2)))
        c.executemany("INSERT INTO orders (id, customer_email, region, subtotal, discount, tax, total, status, "
                      "created_at, coupon) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", orders)
        c.executemany("INSERT INTO order_items (order_id, product_id, qty, price) VALUES (?, ?, ?, ?)", items)
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    print(f"seeded {config.DB_PATH}: 200 products, {n_orders} orders")


if __name__ == "__main__":
    main()
