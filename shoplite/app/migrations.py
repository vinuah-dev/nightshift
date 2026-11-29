"""Schema migrations, applied in order on startup."""

MIGRATIONS = [
    ("0001_init", """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT,
            price REAL NOT NULL, stock INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY, customer_email TEXT NOT NULL, region TEXT,
            subtotal REAL, discount REAL, tax REAL, total REAL,
            status TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS order_items (
            order_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
            qty INTEGER NOT NULL, price REAL NOT NULL
        );
    """),
    ("0002_order_coupon", "ALTER TABLE orders ADD COLUMN coupon TEXT;"),
    ("0003_indexes", """
        CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_email, created_at);
        CREATE INDEX IF NOT EXISTS idx_items_order ON order_items(order_id);
    """),
]
