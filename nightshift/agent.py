"""The on-call agent: investigate -> reproduce (red) -> fix (green), driven by any chat LLM with tools."""
import json
import time

from . import tools as T
from .llm import parse_args

SYSTEM = """You are NightShift, the on-call engineer for ShopLite, a FastAPI + SQLite shop API.
You were paged by an alert. Work like a careful senior engineer, in three phases:

1. INVESTIGATE. Find the root cause from evidence: error signatures and tracebacks, warnings that changed,
   metrics vs baseline, deploy events, the commits since the last good release (open the suspicious diff
   with git_show), the code, and the database (query_db). Several commits are harmless; the newest commit
   is not automatically the culprit. When the evidence is solid, call submit_diagnosis.
2. REPRODUCE. Call write_repro_test with a pytest test that reproduces the failure on the CURRENT code.
   It must FAIL now, the same way production fails (same exception or same bad behaviour), and PASS on the
   last good release. Read the code first and use the API exactly as it is defined (field names, routes).
3. FIX. Make the smallest safe fix. Change only what the bug needs: no new fields, no API changes, no
   unrelated clean-ups. Revert the culprit commit when it is clearly bad and nothing depends
   on it; otherwise fix forward. Remember: a migration that already ran is not undone by reverting code,
   so database damage needs a NEW migration. Never edit existing tests. Call run_tests, then finish_fix.

After finish_fix the verifier checks your test is red on the old code and green on yours, runs the whole
suite, deploys, and watches live traffic for recovery and for any NEW error. If it reports a problem,
keep fixing.

Call one tool at a time. Be concise in your reasoning. Don't stop until finish_fix is accepted."""

PHASE_TOOLS = {
    "investigate": T.READ_TOOLS + [T.DIAGNOSE],
    "repro": T.READ_TOOLS + [T.WRITE_TEST],
    "fix": T.READ_TOOLS + T.FIX_TOOLS,
}


class Agent:
    def __init__(self, llm, toolbox, log_path, max_steps=45):
        self.llm = llm
        self.tb = toolbox
        self.log_path = log_path
        self.max_steps = max_steps
        self.steps = 0
        self.phase = "investigate"
        self.messages = []
        self.marks = {}  # phase -> time reached
        self.summary = None

    def _log(self, **kw):
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "phase": self.phase, **kw}, default=str) + "\n")

    def _set_phase(self, p):
        self.phase = p
        self.tb.phase = p
        self.marks.setdefault(p, time.time())
        self._log(event="phase", to=p)

    def start(self, packet):
        self.marks["investigate"] = time.time()
        self.tb.phase = "investigate"
        self.messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": packet + "\n\nPhase: INVESTIGATE. Start by looking at the evidence."},
        ]
        return self._loop()

    def resume(self, feedback):
        self._set_phase("fix")
        self.messages.append({"role": "user", "content": feedback})
        self._log(event="feedback", text=feedback)
        return self._loop()

    def _loop(self):
        while self.steps < self.max_steps:
            self.steps += 1
            msg = self.llm.chat(self.messages, PHASE_TOOLS[self.phase])
            if msg["content"]:
                self._log(event="thought", text=msg["content"][:2000])
            calls = msg["tool_calls"]
            entry = {"role": "assistant", "content": msg["content"]}
            if calls:
                entry["tool_calls"] = calls
            self.messages.append(entry)
            if not calls:
                self.messages.append({"role": "user", "content":
                                      f"Phase: {self.phase.upper()}. Continue by calling one of your tools."})
                continue
            for call in calls:
                name = call["function"]["name"]
                args = parse_args(call)
                result, done = self._dispatch(name, args)
                self._log(event="tool", tool=name, args={k: (str(v)[:600]) for k, v in args.items()},
                          result=result[:1500])
                self.messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": result})
                if done:
                    return {"status": "ready", "summary": self.summary}
        return {"status": "out_of_steps", "summary": None}

    def _dispatch(self, name, args):
        allowed = {t["function"]["name"] for t in PHASE_TOOLS[self.phase]}
        if name not in allowed:
            return f"{name} isn't available in the {self.phase.upper()} phase.", False
        if name == "finish_fix":
            return self._finish(args.get("summary", ""))
        result = self.tb.call(name, args)
        if name == "submit_diagnosis" and self.tb.diagnosis:
            self._set_phase("repro")
            result += "\nPhase: REPRODUCE."
        elif name == "write_repro_test" and self.tb.repro_ok:
            self._set_phase("fix")
            result += "\nPhase: FIX."
        return result, False

    def _finish(self, summary):
        green, out = T.run_pytest(self.tb.repo, T.INCIDENT_TEST, timeout=45)
        if not green:
            return "Rejected: your repro test still FAILS on the fixed code (not green yet).\n" + out, False
        ok, full = T.run_pytest(self.tb.repo)
        if not ok:
            return "Rejected: the full test suite fails with your change (a regression).\n" + full, False
        self.summary = summary
        self.marks["fix_ready"] = time.time()
        return "Accepted for deploy: repro test green, full suite green.", True
