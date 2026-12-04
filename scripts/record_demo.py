"""Record the demo video: a real incident on the dashboard, with on-screen captions.

    python scripts/record_demo.py --scenario F04          # needs the dashboard running (see --url)
    python scripts/record_demo.py --edit-only             # redo the edit from the last raw recording

Drives Microsoft Edge (or Chromium) with Playwright and records the page. Waiting is marked while recording
and played back faster in the final cut, with a badge on screen saying so; nothing is staged: the incident,
the agent and the checks are the real thing.
Output: docs/video/raw.webm, docs/video/segments.json, docs/video/nightshift-demo.mp4
"""
import argparse
import json
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "video"
W, H = 1440, 900

OVERLAY_CSS = """
#ns-cap { position: fixed; left: 50%; bottom: 28px; transform: translateX(-50%); z-index: 9999; max-width: 1040px;
  background: rgba(10,10,18,.88); color: #f4f3ff; border: 1px solid rgba(157,147,240,.45); border-radius: 14px;
  padding: 14px 22px; font: 600 21px/1.4 system-ui, "Segoe UI", sans-serif; text-align: center;
  box-shadow: 0 18px 50px -12px rgba(0,0,0,.7); transition: opacity .35s, transform .35s; backdrop-filter: blur(6px); }
#ns-cap small { display: block; font-weight: 400; font-size: 16px; color: #c9c6ea; margin-top: 4px; }
#ns-cap.hide { opacity: 0; transform: translateX(-50%) translateY(12px); }
#ns-ff { position: fixed; top: 78px; right: 26px; z-index: 9999; background: #6250d6; color: #fff; font: 700 15px system-ui;
  padding: 6px 12px; border-radius: 99px; box-shadow: 0 8px 20px -8px rgba(98,80,214,.9); transition: opacity .3s; }
#ns-ff.hide { opacity: 0; }
#ns-card { position: fixed; inset: 0; z-index: 10000; display: grid; place-items: center; text-align: center;
  background: radial-gradient(900px 600px at 70% 0%, rgba(98,80,214,.35), transparent 70%), #0b0b12; color: #f4f3ff;
  font-family: system-ui, "Segoe UI", sans-serif; transition: opacity .7s; }
#ns-card.hide { opacity: 0; pointer-events: none; }
#ns-card h1 { font-size: 64px; margin: 0; letter-spacing: -.03em; }
#ns-card h1 span { background: linear-gradient(135deg, #9d93f0, #4c94ec); -webkit-background-clip: text; color: transparent; }
#ns-card p { font-size: 24px; color: #c9c6ea; margin: 14px auto 0; max-width: 900px; line-height: 1.45; }
#ns-card .grid { display: grid; grid-template-columns: repeat(3, 250px); gap: 18px; margin: 34px auto 0; justify-content: center; }
#ns-card .grid div { background: rgba(255,255,255,.05); border: 1px solid rgba(157,147,240,.3); border-radius: 16px; padding: 18px; }
#ns-card .grid b { display: block; font-size: 40px; letter-spacing: -.02em; }
#ns-card .grid span { color: #c9c6ea; font-size: 15px; }
#ns-card .in > * { animation: nsrise .8s cubic-bezier(.2,.8,.2,1) both; }
#ns-card .in > *:nth-child(2) { animation-delay: .25s; } #ns-card .in > *:nth-child(3) { animation-delay: .5s; }
#ns-card .in > *:nth-child(4) { animation-delay: .75s; }
@keyframes nsrise { from { opacity: 0; transform: translateY(16px); } }
"""

OVERLAY_JS = """
(css) => {
  if (document.getElementById('ns-cap')) return;
  const s = document.createElement('style'); s.textContent = css; document.head.appendChild(s);
  const c = document.createElement('div'); c.id = 'ns-cap'; c.className = 'hide'; document.body.appendChild(c);
  const f = document.createElement('div'); f.id = 'ns-ff'; f.className = 'hide'; document.body.appendChild(f);
  const k = document.createElement('div'); k.id = 'ns-card'; k.className = 'hide'; document.body.appendChild(k);
}
"""


class Recorder:
    def __init__(self, page, base):
        self.page = page
        self.base = base
        self.t0 = time.time()
        self.segments = []  # [start, end, speed]
        self._fast_from = None
        self._fast_speed = 1
        self.cap_text = None

    def t(self):
        return time.time() - self.t0

    def overlay(self):
        self.page.evaluate(OVERLAY_JS, OVERLAY_CSS)

    def caption(self, text, sub=None):
        key = (text, sub)
        if key == self.cap_text:
            return
        self.cap_text = key
        html = (text or "") + (f"<small>{sub}</small>" if sub else "")
        self.page.evaluate("""([h]) => { const c = document.getElementById('ns-cap');
            if (!h) { c.className = 'hide'; return; }
            c.className = 'hide'; setTimeout(() => { c.innerHTML = h; c.className = ''; }, 250); }""", [html])

    def card(self, html):
        self.page.evaluate("""([h]) => { const k = document.getElementById('ns-card');
            if (!h) { k.className = 'hide'; return; } k.innerHTML = '<div class="in">' + h + '</div>'; k.className = ''; }""",
                           [html])

    def fast(self, speed):
        """Mark from now on as played back `speed` times faster (1 = real time)."""
        if speed == self._fast_speed:
            return
        now = self.t()
        if self._fast_speed != 1 and self._fast_from is not None:
            self.segments.append([self._fast_from, now, self._fast_speed])
        self._fast_from, self._fast_speed = (now, speed) if speed != 1 else (None, 1)
        label = f"⏩ waiting sped up {speed}×" if speed != 1 else ""
        self.page.evaluate("""([l]) => { const f = document.getElementById('ns-ff');
            f.textContent = l; f.className = l ? '' : 'hide'; }""", [label])

    def wait(self, s):
        self.page.wait_for_timeout(int(s * 1000))

    def scroll_to(self, selector, block="start"):
        self.page.evaluate("""([s, b]) => { const el = document.querySelector(s);
            if (el) el.scrollIntoView({behavior: 'smooth', block: b}); }""", [selector, block])

    def scroll_top(self):
        self.page.evaluate("() => { const m = document.querySelector('main'); m.scrollTo({top: 0, behavior: 'smooth'}); }")

    def run(self, rid):
        return httpx.get(f"{self.base}/api/runs/{rid}", timeout=10).json()

    def hover_chart(self, frac):
        box = self.page.locator("#c-lat svg").bounding_box()
        if box:
            self.page.mouse.move(box["x"] + box["width"] * frac, box["y"] + box["height"] * .5, steps=12)


def stage_of(d):
    if d.get("finished"):
        return "done"
    prog = [p["stage"] for p in d["progress"]]
    last = prog[-1] if prog else None
    if last in ("fix_ready", "red_green"):
        return "proving"
    if last == "verified":
        return "verified"
    if last == "fix_deployed":
        return "watching"
    if last == "live_failed":
        return "rejected"
    if last in ("rolling_back", "rolled_back"):
        return "rollback"
    if "paged" in prog or d["alerts"]:
        phase = d["agent"][-1]["phase"] if d["agent"] else "investigate"
        if d["agent"] and d["agent"][-1].get("tool") == "submit_diagnosis":
            phase = "investigate"
        return "agent-" + phase
    if "fault_deployed" in prog:
        return "fault"
    return "warmup"


CAPTIONS = {
    "warmup": ("ShopLite, a real FastAPI + SQLite shop API, is serving ~75 requests a second.",
               "The monitor learns a normal baseline for latency, errors and memory."),
    "fault": ("A bad release (1.4.1) just shipped. It has 3 commits by different authors.",
              "Only one of them is the bug. Watch the charts."),
    "agent-investigate": ("Paged. NightShift investigates like an engineer would:",
                          "logs and tracebacks, metrics vs baseline, git history and diffs, the database."),
    "agent-repro": ("Root cause found. Now it must REPRODUCE the bug with a test.",
                    "The test has to fail on the broken release and pass on the last good one, or it is rejected."),
    "agent-fix": ("Reproduced. Now the smallest fix. Existing tests are read-only.",
                  "Then the full test suite must pass."),
    "proving": ("Before deploying, the same repro test runs on three versions:",
                "last good release: pass · broken release: fail (same error as prod) · with the fix: pass"),
    "watching": ("The fix is deployed on its own branch. Now 45 s of real traffic decide.",
                 "No alert, the original error gone, no new error signature, no crash. Otherwise it goes back to the agent."),
    "verified": ("Verified in live traffic. Closing the incident and writing the report.", None),
    "rejected": ("The live check rejected that fix. The failure goes back to the agent as feedback.", None),
    "rollback": ("Out of attempts: NightShift rolls back its own fixes and escalates to a human.", None),
}


def record(args):
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    base = args.url.rstrip("/")
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=not args.show)
        except Exception:
            browser = p.chromium.launch(headless=not args.show)
        ctx = browser.new_context(viewport={"width": W, "height": H}, color_scheme="dark",
                                  record_video_dir=str(OUT / "_tmp"), record_video_size={"width": W, "height": H},
                                  device_scale_factor=1)
        page = ctx.new_page()
        rec = Recorder(page, base)
        page.goto(base + "/")
        page.wait_for_selector("#scn option", state="attached")
        rec.overlay()

        # ---- intro
        rec.card("<h1><span>NightShift</span></h1><p>The AI on-call engineer.</p>"
                 "<p style='font-size:20px'>It takes the 3 AM page, finds the bad commit, <b>proves the bug with a failing "
                 "test</b>, ships the smallest fix, and <b>proves the fix in live traffic</b> before it closes the incident.</p>")
        rec.wait(7)
        # start from a quiet screen, not whatever run the dashboard opened last
        page.evaluate("""() => { clearTimeout(state.timer); state.sel = null; state.view = null;
            document.querySelectorAll('.runitem.sel').forEach(b => b.classList.remove('sel'));
            document.querySelector('#main').innerHTML = '<div class="empty"><b>All quiet. ShopLite is healthy.</b>'
              + 'Pick a scenario at the top right and break it.</div>'; }""")
        rec.card(None)
        rec.wait(1)

        # ---- start a real incident
        rec.caption(f"Let's break production. Scenario {args.scenario}, with a free Gemini model as the agent.",
                    "Everything below is live: real service, real traffic, real agent.")
        page.evaluate("([s]) => { document.querySelector('#scn').value = s; document.querySelector('#mode').value = arguments_llm; }".replace("arguments_llm", repr(args.llm)),
                      [args.scenario])
        rec.wait(3)
        page.click("#go")
        rid = None
        for _ in range(60):
            a = httpx.get(base + "/api/active", timeout=5).json()
            if a.get("run"):
                rid = a["run"]
                break
            rec.wait(.5)
        if not rid:
            raise SystemExit("incident did not start; is the dashboard running with a model configured?")
        page.evaluate("([id]) => select(id)", [rid])
        page.wait_for_selector("#v-hero")

        last, shown_feed, shown_proof, t_end = None, False, False, time.time() + args.timeout
        speeds = {"warmup": 4, "fault": 1, "agent-investigate": 3, "agent-repro": 4, "agent-fix": 4,
                  "proving": 2, "watching": 6, "verified": 2, "rejected": 1, "rollback": 3}
        while time.time() < t_end:
            d = rec.run(rid)
            st = stage_of(d)
            if st == "done":
                break
            if st != last:
                rec.fast(speeds.get(st, 1))
                cap = CAPTIONS.get(st)
                if cap:
                    rec.caption(*cap)
                if st == "fault":
                    rec.scroll_to(".charts", "center")
                elif st == "agent-investigate" and not shown_feed:
                    rec.scroll_to("#v-feed", "center")
                    shown_feed = True
                elif st == "proving":
                    rec.scroll_to("#v-proof", "start")
                    shown_proof = True
                elif st == "watching":
                    rec.scroll_to(".charts", "center")
                elif st == "rejected":
                    rec.scroll_to("#v-proof", "start")
                last = st
            if st.startswith("agent") and shown_feed:
                page.evaluate("() => { const f = document.querySelector('#v-feed'); if (f) f.scrollTop = f.scrollHeight; }")
            rec.wait(1)
        rec.fast(1)

        # ---- outcome
        d = rec.run(rid)
        page.evaluate("([id]) => select(id)", [rid])
        rec.wait(1)
        r = d.get("result") or {}
        status = r.get("status")
        rec.scroll_top()
        if status == "resolved":
            rec.caption(f"Resolved and verified in live traffic: {r.get('mttr_s')} s from the page to a proven fix.",
                        f"{(r.get('usage') or {}).get('calls', '?')} model calls, {len(r.get('attempts', []))} attempt(s).")
        else:
            rec.caption("NightShift could not verify a fix, so it stopped and escalated.", None)
        rec.wait(6)
        rec.caption("The timeline: bad release → paged → investigate → reproduce → fix → verify → resolved.",
                    "Charts: the red line is the bad release, orange the page, green the fix going live.")
        rec.scroll_to(".track", "center")
        rec.wait(4)
        rec.scroll_to(".charts", "center")
        for f in (.25, .45, .65, .85):
            rec.hover_chart(f)
            rec.wait(1.2)
        page.mouse.move(10, 10)

        rec.caption("Every step the agent took, and how the guardrails answered.",
                    "A repro test that also fails on the last good release is rejected: it isn't testing this bug.")
        rec.scroll_to("#v-feed", "center")
        page.evaluate("() => { const f = document.querySelector('#v-feed'); f.scrollTop = 0; }")
        rec.wait(3)
        step = page.locator(".step.tool:has-text('submit_diagnosis')").first
        if step.count():
            step.click()
            rec.wait(4)
            step.click()
        page.evaluate("() => { const f = document.querySelector('#v-feed'); f.scrollTo({top: f.scrollHeight, behavior: 'smooth'}); }")
        rec.wait(4)

        rec.caption("The proof: the same test fails on the broken release and passes with the fix,",
                    "then 45 s of live traffic with no alert, no old error and no new one.")
        rec.scroll_to("#v-proof", "start")
        rec.wait(7)
        page.evaluate("() => { const m = document.querySelector('main'); m.scrollBy({top: 420, behavior: 'smooth'}); }")
        rec.wait(6)
        rec.caption("Graded against hidden ground truth the agent never sees:",
                    "the right culprit commit, and a fix that stayed inside the incident.")
        rec.scroll_to("#v-grade", "center")
        rec.wait(6)

        # ---- the safety nets, from earlier real runs
        for rid2, cap, sub, sel in [
            (args.rejected_run, "Tests passing isn't enough. In this F05 run the first fix passed every test,",
             "but memory kept climbing in production. The live check rejected it; the second fix verified clean.", "#v-proof"),
            (args.escalated_run, "And when it can't fix something, it doesn't guess.",
             "Here a forced failure: NightShift rolls back its own fix and escalates to a human with the evidence.", "#v-proof"),
        ]:
            if not rid2:
                continue
            page.evaluate("([id]) => select(id)", [rid2])
            rec.wait(1)
            rec.cap_text = None
            rec.caption(cap, sub)
            rec.wait(4)
            rec.scroll_to(".charts", "center")
            rec.wait(4)
            rec.scroll_to(sel, "start")
            rec.wait(4)
            page.evaluate("() => { const m = document.querySelector('main'); m.scrollBy({top: 380, behavior: 'smooth'}); }")
            rec.wait(5)

        # ---- outro
        rec.caption(None)
        rec.card("<h1><span>NightShift</span> results</h1>"
                 "<div class='grid'><div><b>18 / 18</b><span>main set resolved<br>and verified live</span></div>"
                 "<div><b>6 / 6</b><span>held-out set, written after<br>the agent was frozen</span></div>"
                 "<div><b>~2 min</b><span>median from page<br>to verified fix</span></div></div>"
                 "<p>Correct culprit commit every time · every fix in scope · on a free model</p>"
                 "<p style='font-size:18px'>github.com/vinuah-dev/nightshift</p>")
        rec.wait(9)
        (OUT / "segments.json").write_text(json.dumps({"fast": rec.segments, "run": rid}, indent=2))
        video = page.video
        ctx.close()
        browser.close()
        raw = OUT / "raw.webm"
        if raw.exists():
            raw.unlink()
        Path(video.path()).rename(raw)
        print("recorded", raw, "run", rid)


def edit():
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    seg = json.loads((OUT / "segments.json").read_text())["fast"]
    raw = OUT / "raw.webm"
    # build the cut: real-time pieces between the sped-up ones
    parts, t = [], 0.0
    for a, b, s in sorted(seg):
        if a > t:
            parts.append((t, a, 1))
        parts.append((a, b, s))
        t = b
    parts.append((t, None, 1))
    fc, labels = [], []
    for i, (a, b, s) in enumerate(parts):
        end = f":end={b}" if b is not None else ""
        fc.append(f"[0:v]trim=start={a}{end},setpts=(PTS-STARTPTS)/{s}[v{i}]")
        labels.append(f"[v{i}]")
    fc.append(f"{''.join(labels)}concat=n={len(parts)}:v=1:a=0,fps=30,format=yuv420p[out]")
    out = OUT / "nightshift-demo.mp4"
    cmd = [ff, "-y", "-i", str(raw), "-filter_complex", ";".join(fc), "-map", "[out]",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    print("edited", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="F04")
    ap.add_argument("--url", default="http://127.0.0.1:8300")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--rejected-run", default="20261128-205249-F05")
    ap.add_argument("--escalated-run", default="20261202-111704-F02")
    ap.add_argument("--llm", default="env", choices=["env", "scripted"], help="scripted: smoke test only")
    ap.add_argument("--show", action="store_true", help="show the browser window while recording")
    ap.add_argument("--edit-only", action="store_true")
    args = ap.parse_args()
    if not args.edit_only:
        record(args)
    edit()


if __name__ == "__main__":
    main()
