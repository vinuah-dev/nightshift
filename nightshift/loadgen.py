"""Synthetic shoppers: steady realistic traffic, with client-side stats (what users actually see)."""
import random
import threading
import time
from collections import deque

import httpx

REGIONS = ["MH", "KA", "DL", "TN", "GJ", "WB", "UP", "RJ", "NE", "LD", "JK", "GA"]
COUPONS = ["WELCOME10", "DIWALI20", "freeship"]


class Stats:
    def __init__(self, window=120):
        self.window = window
        self._lock = threading.Lock()
        self._ev = deque()  # (t, route, outcome, ms)   outcome: ok | err | timeout | conn

    def add(self, route, outcome, ms):
        now = time.time()
        with self._lock:
            self._ev.append((now, route, outcome, ms))
            while self._ev and self._ev[0][0] < now - self.window:
                self._ev.popleft()

    def summary(self, window=20, since=None):
        now = time.time()
        start = max(now - window, since or 0)
        with self._lock:
            ev = [e for e in self._ev if e[0] >= start]
        routes = {}
        for _, route, outcome, ms in ev:
            r = routes.setdefault(route, {"count": 0, "bad": 0, "timeouts": 0, "ms": []})
            r["count"] += 1
            r["bad"] += outcome != "ok"
            r["timeouts"] += outcome == "timeout"
            r["ms"].append(ms)

        def p95(v):
            v = sorted(v)
            return round(v[min(len(v) - 1, int(len(v) * 0.95))], 1) if v else 0.0

        per = {k: {"count": v["count"], "error_rate": round(v["bad"] / v["count"], 3),
                   "timeouts": v["timeouts"], "p95_ms": p95(v["ms"])} for k, v in routes.items()}
        bad = sum(1 for e in ev if e[2] != "ok")
        return {"count": len(ev), "rps": round(len(ev) / window, 1),
                "error_rate": round(bad / len(ev), 3) if ev else 0.0,
                "p95_ms": p95([e[3] for e in ev]), "routes": per}


class LoadGen:
    def __init__(self, base_url, workers=6, seed=None):
        self.base = base_url
        self.workers = workers
        self.stats = Stats()
        self._stop = threading.Event()
        self._threads = []
        self._rnd = random.Random(seed)

    def start(self):
        for i in range(self.workers):
            t = threading.Thread(target=self._worker, args=(random.Random(self._rnd.random()),), daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=8)

    def _call(self, client, method, url, route, **kw):
        t0 = time.perf_counter()
        try:
            r = client.request(method, self.base + url, **kw)
            ms = (time.perf_counter() - t0) * 1000
            self.stats.add(route, "err" if r.status_code >= 500 else "ok", ms)
            return r
        except httpx.TimeoutException:
            self.stats.add(route, "timeout", (time.perf_counter() - t0) * 1000)
        except httpx.TransportError:
            self.stats.add(route, "conn", (time.perf_counter() - t0) * 1000)
            time.sleep(0.5)
        return None

    def _worker(self, rnd):
        with httpx.Client(timeout=5.0) as c:
            while not self._stop.is_set():
                x = rnd.random()
                if x < 0.28:
                    self._call(c, "GET", f"/products?limit=20&offset={rnd.randint(0, 180)}", "GET /products")
                elif x < 0.53:
                    pid = rnd.randint(1, 200) if rnd.random() > 0.05 else rnd.randint(1000, 9999)
                    q = f"?utm_source=app&utm_campaign=c{rnd.randint(1, 10**6)}" if rnd.random() < 0.3 else ""
                    self._call(c, "GET", f"/products/{pid}{q}", "GET /products/{pid}")
                elif x < 0.68:
                    email = f"user{rnd.randint(1, 5000)}@example.com"
                    self._call(c, "GET", f"/customers/{email}/orders", "GET /customers/{email}/orders")
                elif x < 0.95:
                    self._shop(c, rnd)
                else:
                    self._call(c, "GET", "/health", "GET /health")
                time.sleep(rnd.uniform(0.05, 0.15))

    def _shop(self, c, rnd):
        body = {"customer_email": f"user{rnd.randint(1, 5000)}@example.com",
                "region": rnd.choice(REGIONS),
                "items": [{"product_id": rnd.randint(1, 200), "qty": rnd.randint(1, 3)}
                          for _ in range(rnd.randint(1, 3))]}
        if rnd.random() < 0.3:
            body["coupon"] = rnd.choice(COUPONS)
        r = self._call(c, "POST", "/orders", json=body, route="POST /orders")
        if r is None or r.status_code != 201:
            return
        oid = r.json()["id"]
        if rnd.random() < 0.7:
            card = "4000000000000002" if rnd.random() < 0.05 else "4242424242424242"
            self._call(c, "POST", f"/orders/{oid}/pay", json={"card": card}, route="POST /orders/{id}/pay")
        self._call(c, "GET", f"/orders/{oid}", "GET /orders/{id}")
