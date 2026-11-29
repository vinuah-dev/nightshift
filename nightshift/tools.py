"""The on-call agent's tools. Everything is scoped to one run: its repo, logs and database."""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

from . import triage

MAX_OUT = 3500
INCIDENT_TEST = "tests/test_incident.py"


def _cap(s, n=MAX_OUT):
    return s if len(s) <= n else s[:n] + f"\n... [truncated {len(s) - n} chars]"


def run_pytest(repo, target=None, timeout=60):
    """-> (passed: bool, output: str). A hang counts as a failure."""
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short"]
    if target:
        cmd.append(target)
    try:
        p = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else ""
        return False, f"TIMEOUT: tests did not finish in {timeout}s (likely a hang)\n{out[-1500:]}"
    out = (p.stdout + p.stderr).strip()
    return p.returncode == 0, "\n".join(out.splitlines()[-60:])


def run_test_at_commit(run, sha, test_file, name="checkout"):
    """Run the incident test against a clean checkout of `sha` (git worktree). -> (passed, output)"""
    import shutil
    wt = Path(run.dir) / name
    if wt.exists():
        run.git_out("worktree", "remove", "--force", str(wt))
        shutil.rmtree(wt, ignore_errors=True)
    run.git_out("worktree", "add", "--detach", str(wt), sha, check=True)
    try:
        shutil.copy(test_file, wt / INCIDENT_TEST)
        return run_pytest(wt, INCIDENT_TEST, timeout=45)
    finally:
        run.git_out("worktree", "remove", "--force", str(wt))


def last_good_sha(run):
    """The release that was running before the incident's deploy."""
    deps = triage.deploys(triage.read_jsonl(Path(run.logs) / "events.jsonl"))
    return deps[-2]["sha"] if len(deps) >= 2 else None


def spec(name, desc, props=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


S = {"type": "string"}
I = {"type": "integer"}

READ_TOOLS = [
    spec("search_logs", "Search the app's JSON logs (newest first). Matches a regex against the whole line.",
         {"pattern": S, "since_deploy": {"type": "boolean"}, "limit": I}, ["pattern"]),
    spec("get_metrics", "Current client-side and server metrics vs the pre-incident baseline."),
    spec("service_log", "Tail of the process supervisor log (startup errors, crashes, OOM kills).", {"lines": I}),
    spec("git_log", "Commits in a range with changed files.", {"range": S}),
    spec("git_show", "Full diff of one commit.", {"sha": S}, ["sha"]),
    spec("read_file", "Read a repo file with line numbers.", {"path": S, "start": I, "end": I}, ["path"]),
    spec("grep", "Search repo source files for a regex.", {"pattern": S}, ["pattern"]),
    spec("query_db", "Read-only SQL on the production database (SELECT, EXPLAIN QUERY PLAN, PRAGMA).",
         {"sql": S}, ["sql"]),
]

DIAGNOSE = spec(
    "submit_diagnosis", "Record the root cause once the evidence supports it.",
    {"root_cause": S, "culprit_commit": {"type": "string", "description": "short sha of the commit that caused it"},
     "files": {"type": "array", "items": S},
     "repro_steps": {"type": "string", "description": "exact request(s)/steps that trigger the failure"},
     "expected_error": {"type": "string", "description": "the error/behaviour the repro shows, e.g. the exception"}},
    ["root_cause", "culprit_commit", "files", "repro_steps", "expected_error"])

WRITE_TEST = spec(
    "write_repro_test",
    f"Write {INCIDENT_TEST}: a pytest test that reproduces the incident. It is run immediately: it must FAIL "
    "on the CURRENT (broken) code and PASS on the last good release. Use the `client` fixture (FastAPI TestClient; unhandled errors raise "
    "their real exception) and os.environ['DB_PATH'] for the test database (built from app/migrations.py).",
    {"content": S}, ["content"])

FIX_TOOLS = [
    spec("edit_file", "Replace one exact occurrence of `find` with `replace` in a repo file.",
         {"path": S, "find": S, "replace": S}, ["path", "find", "replace"]),
    spec("write_file", "Create or overwrite a repo file.", {"path": S, "content": S}, ["path", "content"]),
    spec("revert_commit", "Revert a commit's changes in the working tree (git revert --no-commit).",
         {"sha": S}, ["sha"]),
    spec("run_tests", "Run the full test suite on the working tree."),
    spec("finish_fix", "Submit the fix. The verifier then checks red->green, the full suite, deploys it and "
         "watches live traffic for regressions.", {"summary": S}, ["summary"]),
]


class Toolbox:
    def __init__(self, run):
        self.run = run
        self.repo = Path(run.repo).resolve()
        self.diagnosis = None
        self.phase = "investigate"
        self.repro_ok = False
        self.repro_output = ""

    # ---------- helpers ----------

    def _path(self, rel, write=False):
        p = (self.repo / rel).resolve()
        if self.repo not in p.parents and p != self.repo:
            raise ValueError("path is outside the repository")
        if ".git" in p.relative_to(self.repo).parts:
            raise ValueError("can't touch .git")
        if write:
            r = p.relative_to(self.repo).as_posix()
            if r.startswith("tests/"):
                raise ValueError("tests can't be changed in this phase; fix the code, not the tests")
        return p

    def call(self, name, args):
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            return f"unknown tool {name}"
        if "_invalid_json" in args:
            return "your arguments were not valid JSON; try again"
        try:
            return _cap(str(fn(**args)))
        except TypeError as e:
            return f"bad arguments: {e}"
        except Exception as e:
            return f"error: {type(e).__name__}: {e}"

    # ---------- read tools ----------

    def t_search_logs(self, pattern, since_deploy=True, limit=15):
        rx = re.compile(pattern, re.I)
        since = None
        if since_deploy:
            dep = triage.deploys(triage.read_jsonl(self.run.logs / "events.jsonl"))
            since = triage.ts(dep[-1]["ts"]) if dep else None
        hits = []
        for rec in reversed(triage.read_jsonl(self.run.logs / "app.log")):
            if since and triage.ts(rec["ts"]) < since:
                break
            line = json.dumps(rec)
            if rx.search(line):
                if "traceback" in rec:
                    rec = dict(rec, traceback="\n".join(rec["traceback"].strip().splitlines()[-6:]))
                hits.append(json.dumps(rec))
                if len(hits) >= min(limit, 40):
                    break
        return "\n".join(hits) or "no matching log lines"

    def t_get_metrics(self):
        m = triage.read_jsonl(self.run.logs / "metrics.jsonl")
        if not m:
            return "no metrics yet"
        return json.dumps({"now": m[-1], "baseline": self.run.monitor.baseline}, indent=1)

    def t_service_log(self, lines=40):
        txt = (self.run.logs / "service.log").read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(txt[-min(lines, 120):])

    def t_git_log(self, range="v1.4.0..HEAD"):
        return self.run.git_out("log", "--format=%h %ad %an: %s", "--date=format:%m-%d %H:%M",
                                "--stat=100", range)

    def t_git_show(self, sha):
        return self.run.git_out("show", "--format=%h %an %ad%n%s%n", sha)

    def t_read_file(self, path, start=1, end=200):
        lines = self._path(path).read_text(encoding="utf-8").splitlines()
        start, end = max(1, start), min(len(lines), end)
        return "\n".join(f"{i:4} {lines[i - 1]}" for i in range(start, end + 1)) or "(empty)"

    def t_grep(self, pattern):
        rx = re.compile(pattern)
        hits = []
        for p in sorted(self.repo.rglob("*")):
            if ".git" in p.parts or p.suffix not in (".py", ".json", ".md", ".txt") or "__pycache__" in p.parts:
                continue
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{p.relative_to(self.repo).as_posix()}:{i}: {line.strip()}")
        return "\n".join(hits[:60]) or "no matches"

    def t_query_db(self, sql):
        if not re.match(r"\s*(select|explain|pragma|with)\b", sql, re.I):
            return "read-only: only SELECT / EXPLAIN / PRAGMA / WITH"
        uri = (Path(self.run.state) / "shop.db").resolve().as_uri() + "?mode=ro"
        c = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            cur = c.execute(sql)
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(30)
        finally:
            c.close()
        return json.dumps({"columns": cols, "rows": rows}, default=str)

    # ---------- phase tools ----------

    def t_submit_diagnosis(self, root_cause, culprit_commit, files, repro_steps, expected_error):
        self.diagnosis = {"root_cause": root_cause, "culprit_commit": culprit_commit, "files": files,
                          "repro_steps": repro_steps, "expected_error": expected_error}
        return "diagnosis recorded. Next: write_repro_test."

    def t_write_repro_test(self, content):
        self._path(INCIDENT_TEST).write_text(content, encoding="utf-8", newline="\n")
        passed, out = run_pytest(self.repo, INCIDENT_TEST, timeout=45)
        self.repro_output = out
        if passed:
            self.repro_ok = False
            return ("The test PASSED on the broken code, so it does not reproduce the incident. "
                    "Rewrite it so it fails the same way production fails.\n" + out)
        if re.search(r"\berror\b.*(import|syntax|fixture)", out, re.I) and "assert" not in out:
            self.repro_ok = False
            return "The test errored before reaching the bug (import/fixture/syntax problem). Fix the test.\n" + out
        good = last_good_sha(self.run)
        if good:
            g_pass, g_out = run_test_at_commit(self.run, good, self.repo / INCIDENT_TEST, "goodcheck")
            if not g_pass:
                self.repro_ok = False
                return (f"The test also FAILS on the last good release ({good}), which was healthy. So it is not "
                        "testing this incident (wrong field names, wrong setup, or a different behaviour). Use "
                        "the API exactly as the code defines it, and make the test pass on the good release and "
                        "fail only because of the bug.\n" + g_out[-1500:])
        self.repro_ok = True
        return ("RED on the broken code and GREEN on the last good release: the test isolates the incident. "
                "Repro accepted. Now fix the code.\n" + out)

    def t_edit_file(self, path, find, replace):
        p = self._path(path, write=True)
        text = p.read_text(encoding="utf-8")
        n = text.count(find)
        if n == 0:
            return "`find` text not found; read_file and copy it exactly (including indentation)"
        if n > 1:
            return f"`find` matches {n} places; include more surrounding lines"
        p.write_text(text.replace(find, replace, 1), encoding="utf-8", newline="\n")
        return "edited " + path

    def t_write_file(self, path, content):
        p = self._path(path, write=True)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="\n")
        return "wrote " + path

    def t_revert_commit(self, sha):
        try:
            self.run.git_out("revert", "--no-commit", sha, check=True)
        except subprocess.CalledProcessError as e:
            self.run.git_out("revert", "--abort")
            return f"revert failed (conflict?): {e.stderr or e}"
        return f"reverted {sha} in the working tree (not committed)"

    def t_run_tests(self):
        passed, out = run_pytest(self.repo)
        return ("PASS\n" if passed else "FAIL\n") + out
