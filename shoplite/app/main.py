"""ShopLite HTTP API."""
import random
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import config, db, logs, metrics, payments, pricing

VERSION = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()

logs.setup()
log = logs.get("api")


@asynccontextmanager
async def lifespan(app):
    db.init()
    log.info("startup", extra={"version": VERSION})
    yield
    log.info("shutdown", extra={"version": VERSION})


app = FastAPI(title="ShopLite", version=VERSION, lifespan=lifespan)


@app.middleware("http")
async def observe(request: Request, call_next):
    rid = uuid.uuid4().hex[:12]
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception:
        if config.RAISE_ERRORS:
            raise
        status = 500
        log.exception("unhandled error", extra={
            "request_id": rid, "method": request.method, "path": request.url.path})
        response = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    route = getattr(request.scope.get("route"), "path", request.url.path)
    if route != "/metrics":
        metrics.record(f"{request.method} {route}", status, ms)
        log.info("request", extra={"request_id": rid, "method": request.method, "route": route,
                                   "status": status, "latency_ms": ms})
    response.headers["x-request-id"] = rid
    return response


# ---------- models ----------

class Line(BaseModel):
    product_id: int
    qty: int = Field(gt=0, le=20)


class OrderIn(BaseModel):
    customer_email: str
    region: str
    items: List[Line]
    coupon: Optional[str] = None


class PayIn(BaseModel):
    card: str


# ---------- helpers ----------

def thumbnail_urls(pid):
    return {s: f"https://cdn.shoplite.example/p/{pid}/{s}.webp" for s in ("sm", "md", "lg")}


def _fmt_date(raw):
    return datetime.fromisoformat(raw).strftime("%d %b %Y, %H:%M")


def _order_doc(c, order_id):
    row = c.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "order not found")
    doc = dict(row)
    doc["created_display"] = _fmt_date(doc["created_at"])
    doc["items"] = [dict(r) for r in c.execute(
        "SELECT product_id, qty, price FROM order_items WHERE order_id = ?", (order_id,))]
    return doc


# ---------- routes ----------

@app.get("/health")
def health():
    with db.connection() as c:
        c.execute("SELECT 1").fetchone()
    return {"status": "ok", "version": VERSION}


@app.get("/metrics")
async def get_metrics():
    return metrics.snapshot(pool=db.pool())


@app.get("/products")
def list_products(limit: int = 20, offset: int = 0):
    limit = max(1, min(limit, 100))
    with db.connection() as c:
        rows = c.execute("SELECT * FROM products ORDER BY id LIMIT ? OFFSET ?", (limit, offset)).fetchall()
    return [dict(r) for r in rows]


@app.get("/products/{pid}")
def get_product(pid: int):
    with db.connection() as c:
        row = c.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise HTTPException(404, "product not found")
        product = dict(row)
    if random.random() < 0.02:
        log.warning("thumbnail cdn slow", extra={"product_id": pid, "cdn_ms": random.randint(800, 1500)})
    product["thumbnails"] = thumbnail_urls(pid)
    return product


@app.get("/customers/{email}/orders")
def customer_orders(email: str):
    with db.connection() as c:
        rows = c.execute(
            "SELECT id, total, status, created_at FROM orders WHERE customer_email = ? "
            "ORDER BY created_at DESC LIMIT 20", (email,)).fetchall()
    return [dict(r) for r in rows]


@app.post("/orders", status_code=201)
def create_order(body: OrderIn):
    with db.connection() as c:
        lines = []
        for item in body.items:
            row = c.execute("SELECT price, stock FROM products WHERE id = ?", (item.product_id,)).fetchone()
            if row is None:
                raise HTTPException(422, f"unknown product {item.product_id}")
            lines.append((item.product_id, row["price"], item.qty))
        subtotal, discount, tax, total = pricing.price_order(
            [(p, q) for _, p, q in lines], body.coupon, body.region, body.customer_email)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cur = c.execute(
            "INSERT INTO orders (customer_email, region, subtotal, discount, tax, total, status, created_at, coupon) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (body.customer_email, body.region, subtotal, discount, tax, total, now, body.coupon))
        order_id = cur.lastrowid
        c.executemany("INSERT INTO order_items (order_id, product_id, qty, price) VALUES (?, ?, ?, ?)",
                      [(order_id, pid, q, p) for pid, p, q in lines])
        c.commit()
        doc = _order_doc(c, order_id)
    metrics.order_created(total)
    return doc


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    with db.connection() as c:
        return _order_doc(c, order_id)


@app.post("/orders/{order_id}/pay")
def pay_order(order_id: int, body: PayIn):
    with db.connection() as c:
        order = c.execute("SELECT total, status FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            raise HTTPException(404, "order not found")
        if order["status"] != "pending":
            raise HTTPException(409, f"order is {order['status']}")
        status, charge_id = payments.charge(order_id, order["total"], body.card)
        c.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
        c.commit()
    return {"order_id": order_id, "status": status, "charge_id": charge_id}
