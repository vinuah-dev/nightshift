"""Deterministic first look at an incident: error signatures, warnings, metrics, deploys, history.

The same signature code powers the regression check: an error signature that shows up after a fix
but was never seen before the incident is a new error.
"""
import json
import re
from collections import Counter
from datetime import datetime

FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')


def ts(s):
    return datetime.fromisoformat(s).timestamp()


def read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    except FileNotFoundError:
        pass
    return out


def _rel(path):
    p = path.replace("\\", "/")
    i = p.rfind("/repo/")
    return p[i + 6:] if i >= 0 else None


def signature(rec):
    """'AttributeError @ app/pricing.py:31 in price_order' for a log record with a traceback."""
    tb = rec.get("traceback")
    if not tb:
        return None
    frames = [(f, int(n), fn) for f, n, fn in FRAME.findall(tb)]
    own = [(_rel(f), n, fn) for f, n, fn in frames if _rel(f)]
    where = f"{own[-1][0]}:{own[-1][1]} in {own[-1][2]}" if own else "outside app code"
    return f"{rec.get('exc_type', 'Exception')} @ {where}"


def _last_line(tb):
    lines = [x for x in tb.strip().splitlines() if x.strip()]
    return lines[-1][:240] if lines else ""


def error_signatures(records, since=None, until=None):
    """{signature: {count, example, routes}}"""
    out = {}
    for r in records:
        t = ts(r["ts"])
        if (since and t < since) or (until and t >= until):
            continue
        sig = signature(r)
        if not sig:
            continue
        d = out.setdefault(sig, {"count": 0, "example": _last_line(r["traceback"]),
                                 "path": r.get("path"), "traceback": r["traceback"]})
        d["count"] += 1
    return out


def warnings(records, since=None, until=None):
    c = Counter()
    for r in records:
        t = ts(r["ts"])
        if r.get("level") != "WARNING" or (since and t < since) or (until and t >= until):
            continue
        extra = {k: v for k, v in r.items() if k in ("status", "attempt")}
        key = r["msg"] + (f" {json.dumps(extra)}" if "status" in extra else "")
        c[key] += 1
    return c


def deploys(events):
    return [e for e in events if e["event"] == "deploy"]


def _trim_tb(tb, keep=8):
    lines = tb.strip().splitlines()
    return "\n".join(lines[-keep:])


def packet(run, alerts):
    """Text summary the agent starts from."""
    logs = run.logs
    records = read_jsonl(logs / "app.log")
    events = read_jsonl(logs / "events.jsonl")
    dep = deploys(events)
    incident_deploy = ts(dep[-1]["ts"]) if dep else None
    before = error_signatures(records, until=incident_deploy)
    after = error_signatures(records, since=incident_deploy)
    w_before, w_after = warnings(records, until=incident_deploy), warnings(records, since=incident_deploy)

    out = ["# Incident packet", "", "## Alerts"]
    for a in alerts:
        out.append(f"- {a['name']}: {a['summary']}")

    out += ["", "## Deploys and process events"]
    for e in events:
        rest = {k: v for k, v in e.items() if k not in ("ts", "event")}
        out.append(f"- {e['ts']} {e['event']} {json.dumps(rest)}")

    metrics = read_jsonl(logs / "metrics.jsonl")
    if metrics and run.monitor and run.monitor.baseline:
        last = metrics[-1]
        out += ["", "## Traffic now vs baseline (client side, last 20s)",
                f"overall: {last['client']['rps']} rps, error rate {last['client']['error_rate']:.1%}, "
                f"p95 {last['client']['p95_ms']}ms"]
        base = run.monitor.baseline["route_p95_ms"]
        for route, v in sorted(last["client"]["routes"].items()):
            b = base.get(route)
            out.append(f"- {route}: {v['count']} req, errors {v['error_rate']:.0%}, timeouts {v['timeouts']}, "
                       f"p95 {v['p95_ms']}ms (baseline {b:.0f}ms)" if b is not None else
                       f"- {route}: {v['count']} req, errors {v['error_rate']:.0%}, p95 {v['p95_ms']}ms")
        s = last["server"]
        if "unreachable" in s:
            out.append(f"server /metrics unreachable: {s['unreachable']}")
        else:
            out.append(f"server: rss {s['rss_mb']}MB (baseline {run.monitor.baseline['rss_mb']:.0f}MB), "
                       f"threads {s['threads']}, db pool in use {s['pool_in_use']}/8")

    out += ["", "## Errors since the last deploy (exception @ deepest app frame)"]
    if not after:
        out.append("(no exceptions logged)")
    for sig, d in sorted(after.items(), key=lambda x: -x[1]["count"]):
        tag = "NEW" if sig not in before else "seen before"
        out.append(f"- [{tag}] {sig} x{d['count']} (e.g. {d['path']}): {d['example']}")
    if after:
        top = max(after.values(), key=lambda d: d["count"])
        out += ["", "Most common traceback (trimmed):", "```", _trim_tb(top["traceback"]), "```"]

    out += ["", "## Warnings: before deploy -> after deploy"]
    keys = set(w_before) | set(w_after)
    if not keys:
        out.append("(none)")
    for k in sorted(keys, key=lambda k: -w_after.get(k, 0)):
        out.append(f"- {k}: {w_before.get(k, 0)} -> {w_after.get(k, 0)}")

    if any(e["event"] in ("crash", "oom_killed") for e in events):
        tail = (logs / "service.log").read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
        out += ["", "## service.log (tail)", "```", *tail, "```"]

    out += ["", "## Commits since the last good release (v1.4.0)", run.git_log_stat()]
    return "\n".join(out), {"before": before, "after": after}
