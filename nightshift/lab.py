"""The incident lab: spins up a fresh ShopLite with real git history and traffic, deploys a fault, watches.

    python -m nightshift.lab run F01            # warm up, deploy fault F01, wait for alert
    python -m nightshift.lab run baseline       # harmless deploy, should stay quiet
    python -m nightshift.lab list
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import psutil

from . import scenarios
from .loadgen import LoadGen
from .monitor import Monitor

ROOT = Path(__file__).resolve().parent.parent
SHOPLITE = ROOT / "shoplite"
RUNS = ROOT / "runs"
SEED_DB = RUNS / "_cache" / "seed.db"
OOM_LIMIT_MB = 1500
IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", "data", "logs", "*.pyc")


def _now():
    return datetime.now(timezone.utc)


def ensure_seed():
    if SEED_DB.exists():
        return
    SEED_DB.parent.mkdir(parents=True, exist_ok=True)
    print("seeding template database (one time)...")
    subprocess.run([sys.executable, str(SHOPLITE / "seed.py"), str(SEED_DB)], check=True)


class Run:
    def __init__(self, sid, port=8100):
        self.sid = sid
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        stamp = _now().strftime("%Y%m%d-%H%M%S")
        self.dir = RUNS / f"{stamp}-{sid}"
        self.repo = self.dir / "repo"
        self.state = self.dir / "state"
        self.logs = self.dir / "logs"
        self.proc = None
        self._service_log = None
        self._supervise = threading.Event()
        self._sup_thread = None
        self.loadgen = None
        self.monitor = None
        self.truth = {}

    # ---------- files and git ----------

    def _git(self, *args, env=None):
        e = dict(os.environ, **(env or {}))
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True,
                              text=True, env=e).stdout.strip()

    def git_out(self, *args, check=False):
        p = subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if check and p.returncode:
            raise subprocess.CalledProcessError(p.returncode, args, p.stdout, p.stderr)
        return (p.stdout + (p.stderr if p.returncode else "")).strip()

    def git_log_stat(self, rng="v1.4.0..HEAD"):
        return self.git_out("log", "--format=%h %ad %an: %s", "--date=format:%m-%d %H:%M", "--stat=100", rng)

    def _commit(self, message, author, when):
        email = author.split()[0].lower() + "@shoplite.example"
        stamp = when.strftime("%Y-%m-%dT%H:%M:%S%z")
        self._git("add", "-A")
        self._git("-c", f"user.name={author}", "-c", f"user.email={email}", "commit", "-q", "-m", message,
                  env={"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})
        return self._git("rev-parse", "--short", "HEAD")

    def prepare(self):
        ensure_seed()
        shutil.copytree(SHOPLITE, self.repo, ignore=IGNORE)
        self.state.mkdir(parents=True)
        self.logs.mkdir()
        shutil.copy(SEED_DB, self.state / "shop.db")
        self._git("init", "-q", "-b", "main")
        self._git("config", "core.autocrlf", "false")
        self._git("config", "user.name", "NightShift")
        self._git("config", "user.email", "nightshift@shoplite.example")
        t = _now() - timedelta(days=12)
        self._commit("ShopLite 1.4.0: products, orders, payments", "Asha Iyer", t)
        for i, c in enumerate(scenarios.expand([{"harmless": "readme"}, {"harmless": "seed"}])):
            scenarios.apply_edits(self.repo, c["edits"])
            self._commit(c["message"], c["author"], t + timedelta(days=3 + 2 * i))
        self._git("tag", "v1.4.0")
        self._event("deploy", version="1.4.0", sha=self._git("rev-parse", "--short", "HEAD"), by="ci")
        (self.dir / "run.json").write_text(json.dumps({"scenario": self.sid, "port": self.port}, indent=2))

    def _event(self, kind, **kw):
        with open(self.logs / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": _now().isoformat(timespec="seconds"), "event": kind, **kw}) + "\n")

    # ---------- process supervision ----------

    def env(self):
        return dict(os.environ, DB_PATH=str(self.state / "shop.db"), LOG_PATH=str(self.logs / "app.log"),
                    PYTHONUNBUFFERED="1")

    def _spawn(self):
        self._service_log = open(self.logs / "service.log", "a", encoding="utf-8")
        self._service_log.write(f"--- {_now().isoformat(timespec='seconds')} starting shoplite\n")
        self._service_log.flush()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=self.repo, env=self.env(), stdout=self._service_log, stderr=subprocess.STDOUT)

    def _wait_up(self, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.proc.poll() is not None:
                return False
            try:
                httpx.get(self.base + "/metrics", timeout=1)
                return True
            except Exception:
                time.sleep(0.3)
        return False

    def _supervisor(self):
        backoff = 2
        while self._supervise.is_set():
            time.sleep(1)
            if not self._supervise.is_set():
                break
            if self.proc.poll() is not None:
                code = self.proc.returncode
                self._service_log.write(f"--- process exited with code {code}, restarting in {backoff}s\n")
                self._service_log.flush()
                self._event("crash", exit_code=code)
                time.sleep(backoff)
                backoff = min(backoff * 2, 16)
                if self._supervise.is_set():
                    self._spawn()
                continue
            try:
                rss = psutil.Process(self.proc.pid).memory_info().rss / 1e6
            except psutil.Error:
                continue
            if rss > OOM_LIMIT_MB:
                self.proc.kill()
                self._service_log.write(f"--- OOMKilled: rss {rss:.0f}MB over limit {OOM_LIMIT_MB}MB\n")
                self._service_log.flush()
                self._event("oom_killed", rss_mb=round(rss))

    def start_app(self):
        self._spawn()
        up = self._wait_up()
        self._supervise.set()
        self._sup_thread = threading.Thread(target=self._supervisor, daemon=True)
        self._sup_thread.start()
        return up

    def stop_app(self):
        self._supervise.clear()
        if self._sup_thread:
            self._sup_thread.join(timeout=5)
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._service_log:
            self._service_log.close()

    def restart_app(self):
        """What a deploy does: stop the old process, start the new code."""
        self.stop_app()
        return self.start_app()

    # ---------- the incident ----------

    def start_traffic(self, warmup=20):
        self.loadgen = LoadGen(self.base, workers=6, seed=7)
        self.loadgen.start()
        self.monitor = Monitor(self.base, self.loadgen.stats, self.logs / "metrics.jsonl",
                               self.logs / "alerts.jsonl", warmup=warmup)
        self.monitor.start()

    def deploy_scenario(self, scenario):
        """Commit the scenario's changes as a release and deploy it."""
        commits = scenarios.expand(scenario["commits"])
        t = _now() - timedelta(hours=len(commits) + 1)
        culprit = None
        for i, c in enumerate(commits):
            scenarios.apply_edits(self.repo, c["edits"])
            sha = self._commit(c["message"], c["author"], t + timedelta(hours=i))
            if c.get("culprit"):
                culprit = sha
        version = "1.4.1"
        scenarios.apply_edits(self.repo, [{"file": "VERSION", "content": version + "\n"}])
        sha = self._commit(f"release {version}", "ci-bot", _now() - timedelta(minutes=2))
        self._git("tag", f"v{version}")
        self.truth = {**scenario.get("truth", {}), "culprit_sha": culprit, "release_sha": sha}
        (self.dir / "truth.json").write_text(json.dumps(self.truth, indent=2))
        self.monitor.quiet(10)
        self._event("deploy", version=version, sha=sha, by="ci")
        return self.restart_app()

    def close(self):
        if self.monitor:
            self.monitor.stop()
        if self.loadgen:
            self.loadgen.stop()
        self.stop_app()


BASELINE = {"id": "baseline", "commits": [{"harmless": "coupon"}, {"harmless": "products_cap"}], "truth": {}}


def cmd_run(args):
    scenario = BASELINE if args.scenario == "baseline" else scenarios.load(args.scenario)
    run = Run(scenario["id"], port=args.port)
    run.prepare()
    print(f"run dir: {run.dir}")
    t0 = time.time()
    try:
        if not run.start_app():
            print("baseline app failed to start; see", run.logs / "service.log")
            return 1
        run.start_traffic(warmup=args.warmup)
        time.sleep(args.warmup + 4)
        print(f"[{time.time() - t0:5.1f}s] baseline learned: {json.dumps(run.monitor.baseline)}")
        up = run.deploy_scenario(scenario)
        t_deploy = time.time()
        print(f"[{time.time() - t0:5.1f}s] deployed {scenario['id']} (app up after deploy: {up})")
        while time.time() - t_deploy < args.watch:
            time.sleep(1)
            if run.monitor.alerts and not args.full:
                break
        for a in run.monitor.alerts:
            print(f"[{a['ts'] - t0:5.1f}s] ALERT {a['name']}: {a['summary']}  "
                  f"(+{a['ts'] - t_deploy:.0f}s after deploy)")
        if not run.monitor.alerts:
            print(f"no alerts within {args.watch}s of deploy")
        last = run.loadgen.stats.summary(20)
        print(f"client view now: {last['rps']} rps, {last['error_rate']:.1%} errors, p95 {last['p95_ms']}ms")
        summary = {"scenario": scenario["id"], "alerts": run.monitor.alerts,
                   "detect_s": round(run.monitor.alerts[0]["ts"] - t_deploy, 1) if run.monitor.alerts else None}
        (run.dir / "detect.json").write_text(json.dumps(summary, indent=2))
        if args.keep:
            print("leaving it running; Ctrl+C to stop")
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        run.close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="nightshift.lab")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("scenario")
    r.add_argument("--port", type=int, default=8100)
    r.add_argument("--warmup", type=int, default=20)
    r.add_argument("--watch", type=int, default=90)
    r.add_argument("--full", action="store_true", help="keep watching after the first alert")
    r.add_argument("--keep", action="store_true", help="leave app and traffic running")
    sub.add_parser("list")
    args = p.parse_args(argv)
    if args.cmd == "list":
        for sid in scenarios.all_ids("all"):
            s = scenarios.load(sid)
            print(f"{sid}  {s['title']}")
        return 0
    return cmd_run(args)


if __name__ == "__main__":
    sys.exit(main())
