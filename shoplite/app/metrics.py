"""In-process request metrics over a rolling window."""
import threading
import time
from collections import deque

import psutil

_lock = threading.Lock()
_events = deque()  # (t, route, status, ms)
_counters = {"orders_created": 0, "order_value_sum": 0.0}
_proc = psutil.Process()
WINDOW = 60


def record(route, status, ms):
    now = time.time()
    with _lock:
        _events.append((now, route, status, ms))
        while _events and _events[0][0] < now - WINDOW:
            _events.popleft()


def order_created(total):
    with _lock:
        _counters["orders_created"] += 1
        _counters["order_value_sum"] += total


def _pct(vals, p):
    if not vals:
        return 0.0
    vals = sorted(vals)
    return round(vals[min(len(vals) - 1, int(len(vals) * p))], 1)


def snapshot(window=30, pool=None):
    now = time.time()
    with _lock:
        ev = [e for e in _events if e[0] >= now - window]
        counters = dict(_counters)
    routes = {}
    for _, route, status, ms in ev:
        r = routes.setdefault(route, {"count": 0, "errors": 0, "ms": []})
        r["count"] += 1
        r["errors"] += status >= 500
        r["ms"].append(ms)
    per_route = {
        k: {"count": v["count"], "error_rate": round(v["errors"] / v["count"], 3),
            "p95_ms": _pct(v["ms"], 0.95)}
        for k, v in routes.items()
    }
    all_ms = [e[3] for e in ev]
    errors = sum(1 for e in ev if e[2] >= 500)
    return {
        "window_s": window,
        "rps": round(len(ev) / window, 2),
        "error_rate": round(errors / len(ev), 3) if ev else 0.0,
        "p50_ms": _pct(all_ms, 0.50),
        "p95_ms": _pct(all_ms, 0.95),
        "rss_mb": round(_proc.memory_info().rss / 1e6, 1),
        "threads": _proc.num_threads(),
        "pool_in_use": pool.in_use() if pool else None,
        "orders_created": counters["orders_created"],
        "avg_order_value": round(counters["order_value_sum"] / counters["orders_created"], 2)
        if counters["orders_created"] else 0.0,
        "routes": per_route,
    }
