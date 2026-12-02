"""Live incident dashboard: watch NightShift take a page, or replay any past run.

    python -m nightshift.dashboard            # http://127.0.0.1:8200
    python -m nightshift.dashboard --port 9000

It only reads the files every run already writes (runs/<id>/logs/*.jsonl, agent_log.jsonl, result.json),
so it works for live incidents, finished ones and eval runs alike. It can also start a new incident.
"""
import argparse
import json
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import scenarios
from .lab import RUNS

ROOT = Path(__file__).resolve().parent.parent
PAGE = Path(__file__).resolve().parent / "static" / "dashboard.html"

app = FastAPI(title="NightShift dashboard")
_proc = {"p": None, "sid": None, "started": 0.0, "run": None}
_lock = threading.Lock()


def _jsonl(path):
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # a line still being written
    return out


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _iso(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return ts


def _run_dir(rid):
    d = RUNS / rid
    if "/" in rid or "\\" in rid or rid.startswith(".") or not d.is_dir() or not (d / "run.json").exists():
        raise HTTPException(404, "no such run")
    return d


def _metrics(path):
    """Compact the 2 s monitor samples to what the charts need."""
    pts = []
    for m in _jsonl(path):
        c, s = m.get("client", {}), m.get("server", {})
        slow = None
        for r, v in (c.get("routes") or {}).items():
            if v.get("count", 0) >= 8 and (slow is None or v["p95_ms"] > slow[1]):
                slow = (r, v["p95_ms"])
        pts.append({"ts": m["ts"], "p95": c.get("p95_ms"), "err": c.get("error_rate"), "rps": c.get("rps"),
                    "slow_route": slow[0] if slow else None, "slow_p95": slow[1] if slow else None,
                    "rss": s.get("rss_mb"), "pool": s.get("pool_in_use"), "down": "unreachable" in s})
    return pts


def _live(d):
    p = _proc["p"]
    return bool(p and p.poll() is None and _proc["run"] == d.name)


@app.get("/")
def page():
    return FileResponse(PAGE)


@app.get("/api/scenarios")
def list_scenarios():
    out = []
    for sid in scenarios.all_ids("all"):
        s = scenarios.load(sid)
        out.append({"id": s["id"], "title": s["title"], "difficulty": s.get("difficulty"),
                    "heldout": bool(s.get("heldout"))})
    return out


@app.get("/api/runs")
def list_runs():
    out = []
    for d in sorted(RUNS.glob("*-*"), reverse=True):
        if not (d / "run.json").exists():
            continue
        res = _json(d / "result.json") or {}
        started = _jsonl(d / "logs" / "oncall.jsonl")[:1]
        title = res.get("title") or (started[0].get("title") if started else None)
        out.append({"id": d.name, "scenario": (_json(d / "run.json") or {}).get("scenario"), "title": title,
                    "status": ("escalated" if res.get("escalated") and res.get("status") == "failed" else res.get("status"))
                    or ("running" if _live(d) else "no result"),
                    "mttr_s": res.get("mttr_s"), "culprit_correct": res.get("culprit_correct"),
                    "llm": res.get("llm")})
    return out


@app.get("/api/runs/{rid}")
def run_detail(rid: str):
    d = _run_dir(rid)
    logs = d / "logs"
    result = _json(d / "result.json")
    live = _live(d)
    events = [{**e, "ts": _iso(e.get("ts"))} for e in _jsonl(logs / "events.jsonl")]
    data = {
        "id": d.name, "run": _json(d / "run.json"), "live": live, "finished": result is not None,
        "progress": _jsonl(logs / "oncall.jsonl"), "events": events, "alerts": _jsonl(logs / "alerts.jsonl"),
        "metrics": _metrics(logs / "metrics.jsonl"), "agent": _jsonl(d / "agent_log.jsonl"),
        "result": None, "truth": None,
    }
    test = d / "repo" / "tests" / "test_incident.py"
    data["repro_test"] = test.read_text(encoding="utf-8") if test.exists() else None
    if result is not None:
        # ground truth is only revealed once the incident is over: it grades the agent, never helps it
        data["truth"] = result.pop("truth", None) or _json(d / "truth.json")
        data["result"] = result
    return data


@app.get("/api/runs/{rid}/report", response_class=PlainTextResponse)
def run_report(rid: str):
    p = _run_dir(rid) / "incident_report.md"
    if not p.exists():
        raise HTTPException(404, "no report yet")
    return p.read_text(encoding="utf-8")


@app.get("/api/runs/{rid}/packet", response_class=PlainTextResponse)
def run_packet(rid: str):
    p = _run_dir(rid) / "packet.md"
    if not p.exists():
        raise HTTPException(404, "no triage packet yet")
    return p.read_text(encoding="utf-8")


class StartBody(BaseModel):
    scenario: str
    llm: str = "env"


@app.get("/api/active")
def active():
    p = _proc["p"]
    running = bool(p and p.poll() is None)
    if running and not _proc["run"]:
        _proc["run"] = _find_run(_proc["sid"], _proc["started"])
    return {"running": running, "scenario": _proc["sid"], "run": _proc["run"],
            "exit_code": None if running or not p else p.returncode}


def _find_run(sid, since):
    for d in sorted(RUNS.glob(f"*-{sid}"), reverse=True):
        if d.stat().st_mtime >= since - 2 and (d / "run.json").exists():
            return d.name
    return None


@app.post("/api/incidents")
def start_incident(body: StartBody):
    if body.scenario not in scenarios.all_ids("all"):
        raise HTTPException(400, "unknown scenario")
    if body.llm not in ("env", "scripted"):
        raise HTTPException(400, "llm must be env or scripted")
    with _lock:
        p = _proc["p"]
        if p and p.poll() is None:
            raise HTTPException(409, f"an incident is already running ({_proc['sid']})")
        log = open(RUNS / "_dashboard_oncall.log", "w", encoding="utf-8")
        _proc.update(p=subprocess.Popen([sys.executable, "-u", "-m", "nightshift.oncall", body.scenario,
                                         "--llm", body.llm], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT),
                     sid=body.scenario, started=time.time(), run=None)
    for _ in range(40):  # the run folder appears within a few seconds (repo copy + git history)
        time.sleep(0.25)
        rid = _find_run(body.scenario, _proc["started"])
        if rid:
            _proc["run"] = rid
            break
        if _proc["p"].poll() is not None:
            tail = (RUNS / "_dashboard_oncall.log").read_text(encoding="utf-8", errors="replace")[-600:]
            raise HTTPException(500, f"the incident run exited early:\n{tail}")
    return {"scenario": body.scenario, "run": _proc["run"]}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nightshift.dashboard")
    ap.add_argument("--port", type=int, default=8200)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    RUNS.mkdir(exist_ok=True)
    print(f"NightShift dashboard on http://{a.host}:{a.port}")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    sys.exit(main())
