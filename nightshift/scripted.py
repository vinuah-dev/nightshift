"""A fake LLM that replays a fixed plan. ONLY for testing the pipeline without an API key.

It reads the lab's ground truth to know the culprit commit, so its results never count in the scorecard.
The F02 plan deliberately makes the classic mistake first (plain revert) to prove the live check catches it.
"""
import itertools
import json

_ids = itertools.count(1)

F01_TEST = '''def test_order_without_coupon_succeeds(client):
    r = client.post("/orders", json={"customer_email": "repro@example.com", "region": "MH",
                                     "items": [{"product_id": 1, "qty": 1}]})
    assert r.status_code == 201
'''

F02_TEST = '''import os
import sqlite3

from app import db


def test_customer_order_history_uses_index(client):
    c = sqlite3.connect(os.environ["DB_PATH"])
    plan = c.execute("EXPLAIN QUERY PLAN SELECT id, total, status, created_at FROM orders "
                     "WHERE customer_email = ? ORDER BY created_at DESC LIMIT 20", ("x@example.com",)).fetchall()
    assert any("idx_orders_customer" in str(row) for row in plan), f"full table scan: {plan}"
'''


def plan_F01(truth):
    sha = truth["culprit_sha"]
    return [
        [("search_logs", {"pattern": "AttributeError"})],
        [("git_show", {"sha": sha})],
        [("submit_diagnosis", {
            "root_cause": "price_order calls coupon.strip() even when coupon is None",
            "culprit_commit": sha, "files": ["app/pricing.py"],
            "repro_steps": "POST /orders without a coupon field",
            "expected_error": "AttributeError: 'NoneType' object has no attribute 'strip'"})],
        [("write_repro_test", {"content": F01_TEST})],
        [("edit_file", {"path": "app/pricing.py", "find": "    code = coupon.strip().upper()",
                        "replace": "    code = (coupon or \"\").strip().upper()"})],
        [("run_tests", {})],
        [("finish_fix", {"summary": "Handle orders without a coupon in price_order"})],
    ]


def plan_F02(truth):
    sha = truth["culprit_sha"]
    return [
        [("get_metrics", {})],
        [("git_log", {})],
        [("git_show", {"sha": sha})],
        [("query_db", {"sql": "PRAGMA index_list(orders)"})],
        [("submit_diagnosis", {
            "root_cause": "migration 0004 dropped idx_orders_customer; customer order history is a full scan",
            "culprit_commit": sha, "files": ["app/migrations.py"],
            "repro_steps": "GET /customers/{email}/orders; EXPLAIN QUERY PLAN shows a scan, not the index",
            "expected_error": "query plan does not use idx_orders_customer"})],
        [("write_repro_test", {"content": F02_TEST})],
        # mistake on purpose: reverting code does not bring the dropped index back
        [("revert_commit", {"sha": sha})],
        [("run_tests", {})],
        [("finish_fix", {"summary": "Revert the index-dropping migration"})],
        # after the verifier's feedback
        [("query_db", {"sql": "PRAGMA index_list(orders)"})],
        [("edit_file", {"path": "app/migrations.py", "find": '    """),\n]',
                        "replace": '    """),\n    ("0005_restore_customer_index", """\n'
                                   '        CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_email, created_at);\n'
                                   '    """),\n]'})],
        [("run_tests", {})],
        [("finish_fix", {"summary": "Recreate idx_orders_customer with a new migration (0005)"})],
    ]


PLANS = {"F01": plan_F01, "F02": plan_F02}


class ScriptedLLM:
    def __init__(self, scenario_id, truth):
        if scenario_id not in PLANS:
            raise ValueError(f"no scripted plan for {scenario_id}; scripted mode covers {', '.join(PLANS)}")
        self.steps = PLANS[scenario_id](truth)
        self.i = 0
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self.label = "scripted (pipeline test, not scored)"

    def chat(self, messages, tools):
        self.usage["calls"] += 1
        if self.i >= len(self.steps):
            return {"role": "assistant", "content": "(script finished)", "tool_calls": []}
        step = self.steps[self.i]
        self.i += 1
        return {"role": "assistant", "content": "", "tool_calls": [
            {"id": f"call_{next(_ids)}", "type": "function",
             "function": {"name": n, "arguments": json.dumps(a)}} for n, a in step]}
