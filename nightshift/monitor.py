"""Watches client-side stats and server /metrics, learns a baseline, raises alerts."""
import json
import statistics
import threading
import time

import httpx

TICK = 2.0
CONSECUTIVE = 3


class Monitor:
    def __init__(self, base_url, stats, metrics_path, alerts_path, warmup=20):
        self.base = base_url
        self.stats = stats
        self.metrics_path = metrics_path
        self.alerts_path = alerts_path
        self.warmup = warmup
        self.alerts = []
        self.baseline = None
        self._samples = []
        self._streak = {}
        self._fired = set()
        self._quiet_until = 0.0
        self._cutoff = None
        self._stop = threading.Event()
        self._t = None
        self._t0 = None

    # lab calls this around restarts so a deploy blip is not an incident
    def quiet(self, seconds):
        self._quiet_until = time.time() + seconds

    def reset_incident(self, since=None):
        """Start judging afresh: only traffic after `since` counts (e.g. once a new version is up)."""
        self._fired.clear()
        self._streak.clear()
        self._cutoff = since or time.time()

    def start(self):
        self._t0 = time.time()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def stop(self):
        self._stop.set()
        if self._t:
            self._t.join(timeout=5)

    def _server(self):
        try:
            return httpx.get(self.base + "/metrics", timeout=2.0).json()
        except Exception as e:
            return {"unreachable": type(e).__name__}

    def _loop(self):
        while not self._stop.wait(TICK):
            now = time.time()
            client = self.stats.summary(window=20, since=self._cutoff)
            server = self._server()
            with open(self.metrics_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": now, "client": client, "server": server}) + "\n")
            if now - self._t0 < self.warmup:
                if now - self._t0 > 8 and "unreachable" not in server:
                    self._samples.append((client, server))
                continue
            if self.baseline is None:
                self.baseline = self._learn()
            if now < self._quiet_until:
                continue
            for name, summary, details in self._check(client, server):
                self._streak[name] = self._streak.get(name, 0) + 1
                if self._streak[name] >= CONSECUTIVE and name not in self._fired:
                    self._fire(now, name, summary, details)
            active = {n for n, _, _ in self._check(client, server)}
            for n in list(self._streak):
                if n not in active:
                    self._streak[n] = 0

    def _learn(self):
        route_p95 = {}
        for client, _ in self._samples:
            for r, v in client["routes"].items():
                if v["count"] >= 5:
                    route_p95.setdefault(r, []).append(v["p95_ms"])
        rss = [s["rss_mb"] for _, s in self._samples if "rss_mb" in s]
        return {"route_p95_ms": {r: statistics.median(v) for r, v in route_p95.items()},
                "rss_mb": statistics.median(rss) if rss else 80.0}

    def _check(self, client, server):
        out = []
        b = self.baseline
        if "unreachable" in server:
            out.append(("ServiceDown", "metrics endpoint unreachable", {"error": server["unreachable"]}))
        if client["count"] >= 10 and client["error_rate"] > 0.05:
            out.append(("HighErrorRate", f"{client['error_rate']:.0%} of requests failing",
                        {"overall": client["error_rate"]}))
        for r, v in client["routes"].items():
            if v["count"] >= 8 and v["error_rate"] > 0.15:
                out.append(("HighErrorRate", f"{r} failing {v['error_rate']:.0%}", {"route": r, **v}))
            base = b["route_p95_ms"].get(r)
            if base is not None and v["count"] >= 8 and v["p95_ms"] > max(4 * base, base + 50):
                out.append(("HighLatency", f"{r} p95 {v['p95_ms']:.0f}ms (baseline {base:.0f}ms)",
                            {"route": r, "p95_ms": v["p95_ms"], "baseline_ms": base}))
        rss = server.get("rss_mb")
        if rss and rss > b["rss_mb"] + 120:
            out.append(("MemoryGrowth", f"rss {rss:.0f}MB (baseline {b['rss_mb']:.0f}MB)",
                        {"rss_mb": rss, "baseline_mb": b["rss_mb"]}))
        # one entry per alert name: keep the first (most specific ones come later, so merge details)
        merged = {}
        for name, summary, details in out:
            if name not in merged:
                merged[name] = (name, summary, [details])
            else:
                merged[name][2].append(details)
        return list(merged.values())

    def _fire(self, now, name, summary, details):
        self._fired.add(name)
        alert = {"ts": now, "name": name, "summary": summary, "details": details}
        self.alerts.append(alert)
        with open(self.alerts_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(alert) + "\n")
