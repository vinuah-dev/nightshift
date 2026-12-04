"""Record the demo video: a real incident on the dashboard, with on-screen captions and a voice-over.

    python scripts/record_demo.py --scenario F04          # needs the dashboard running (see --url)
    python scripts/record_demo.py --edit-only             # redo the edit from the last raw recording

Drives Microsoft Edge (or Chromium) with Playwright and records the page. Waiting is marked while recording
and played back faster in the final cut, with a badge on screen saying so; nothing is staged: the incident,
the agent and the checks are the real thing.
The voice-over is synthesized with edge-tts (falls back to the offline Windows voice). The edit stretches a
scene, or holds its last frame, when the narration for it runs longer than the scene.
Output: docs/video/raw1.webm (live incident), raw2.webm (tour), docs/video/segments.json, docs/video/voice/, docs/video/nightshift-demo.mp4
"""
import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "video"
W, H = 1440, 900
VOICE = "en-US-AndrewNeural"
GAP = 0.6  # silence after each narration line
# the most each stage of a live incident is sped up; a stage never ends before its narration line does
SPEEDS = {"warmup": 6, "fault": 1, "agent-investigate": 4, "agent-repro": 6, "agent-fix": 6,
          "proving": 6, "watching": 8, "verified": 3, "rejected": 6, "rollback": 3}

NARRATION = {
    "intro": "This is NightShift, an AI on-call engineer. When production breaks at three in the morning, someone "
             "usually wakes up, reads the logs, hunts for the bad commit, writes a fix, and hopes it works. NightShift "
             "takes that page instead. And it doesn't just patch things: it has to prove the bug with a failing test, "
             "and then prove the fix in live traffic, before it closes the incident.",
    "start": "Let's break production, for real. I'll pick a scenario and page NightShift, running on a free Gemini "
             "model. Nothing here is staged: a real service, real traffic, and a real agent.",
    "warmup": "This is ShopLite, a small but real shop API, serving about seventy-five requests a second. The monitor "
              "is learning what normal looks like: latency, errors, and memory.",
    "fault": "Now a bad release goes out. It has three commits from different authors, and only one of them is the "
             "bug. Watch the charts start to climb.",
    "agent-investigate": "The monitor fires, and NightShift is paged. It investigates the way an engineer would: logs "
                         "and tracebacks, metrics against the baseline, the git history and diffs, and the database. "
                         "Then it names the culprit commit.",
    "agent-repro": "Next, it has to reproduce the bug with a test. The test must fail on the broken release and pass "
                   "on the last good one. If it fails on both, it's rejected, because it isn't testing this bug.",
    "agent-fix": "Bug reproduced. Now it writes the smallest fix it can. It can't touch the existing tests, and the "
                 "whole suite has to pass.",
    "proving": "Before anything ships, the same test runs on three versions. The last good release passes, the broken "
               "release fails with the same error as production, and the fix passes.",
    "watching": "The fix is deployed on its own branch, and now live traffic decides. For forty-five seconds there must "
                "be no alert, the original error must be gone, and no new error may appear.",
    "verified": "Verified in production. NightShift closes the incident and writes the report.",
    "rejected": "The live check rejected that fix, so the failure goes straight back to the agent as feedback.",
    "rollback": "It ran out of attempts, so it rolls back its own fixes and escalates to a human.",
    "escalated": "NightShift could not verify a fix, so it rolled back and handed the incident to a human.",
    "timeline": "Here's the whole incident on one timeline: bad release, page, investigate, reproduce, fix, verify, "
                "resolved. On the charts, red marks the bad release, orange the page, and green the fix going live. "
                "Latency and errors fall back to the baseline.",
    "feed": "This is every step the agent took, and how the guardrails answered each one. Here's its diagnosis: "
            "the culprit commit, and the root cause in plain words.",
    "proof": "And this is the proof. The same test passes on the last good release, fails on the broken one with the "
             "production error, and passes with the fix. Then forty-five seconds of live traffic: no alert, the old "
             "error gone, and nothing new.",
    "grade": "Finally, the run is graded against hidden ground truth that the agent never sees: did it blame the right "
             "commit, and did the fix stay inside the incident?",
    "rejected-run": "Passing tests isn't enough. In this earlier run with a memory leak, the first fix passed every "
                    "test, but memory kept climbing in production. The live check rejected it, and the second fix "
                    "verified clean.",
    "escalated-run": "And when NightShift can't fix something, it doesn't guess. Here, with a forced failure, it rolls "
                     "back its own fix, so production is never left worse than it found it, and hands the incident to "
                     "a human with all the evidence.",
    "outro": "Across eight scenarios and repeat trials, NightShift resolved and verified eighteen out of eighteen "
             "incidents. On six held-out scenarios, written after the agent was frozen, it went six for six. It found "
             "the right culprit every time, kept every fix in scope, and took about two minutes from page to verified "
             "fix. All on a free model. The code is on GitHub.",
}


def _ff():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def duration(path):
    import re
    err = subprocess.run([_ff(), "-i", str(path)], capture_output=True, text=True).stderr
    h, m, sec = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err).groups()
    return int(h) * 3600 + int(m) * 60 + float(sec)


def synth(key, text):
    """Narration line -> wav in docs/video/voice/, cached by text. Returns (path, seconds)."""
    import wave
    vdir = OUT / "voice"
    vdir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1((VOICE + text).encode()).hexdigest()[:8]
    wav = vdir / f"{key}-{h}.wav"
    if not wav.exists():
        src = vdir / f"{key}-{h}.mp3"
        try:
            import asyncio
            from concurrent.futures import ThreadPoolExecutor
            import edge_tts
            # own thread: Playwright's sync API already runs an event loop in this one
            with ThreadPoolExecutor(1) as ex:
                ex.submit(lambda: asyncio.run(edge_tts.Communicate(text, VOICE).save(str(src)))).result()
        except Exception as e:  # offline: the Windows voice
            print("edge-tts failed, using the offline voice:", e)
            import pyttsx3
            eng = pyttsx3.init()
            src = vdir / f"{key}-{h}.offline.wav"
            eng.save_to_file(text, str(src))
            eng.runAndWait()
        subprocess.run([_ff(), "-y", "-i", str(src), "-ar", "48000", "-ac", "1", str(wav)], check=True,
                       capture_output=True)
    with wave.open(str(wav)) as w:
        return str(wav), w.getnframes() / w.getframerate()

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
    def __init__(self, page, base, voice):
        self.page = page
        self.base = base
        self.t0 = time.time()
        self.marks = []  # [raw time, speed, narration key or None]; each mark starts a new piece of the cut
        self.voice = voice  # key -> [wav, seconds], shared by all parts
        self.said = set()
        self._speed = 1
        self._say_end = 0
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

    def mark(self, key=None):
        now = self.t()
        if self.marks and now - self.marks[-1][0] < .3:  # same moment: merge
            self.marks[-1][1] = self._speed
            self.marks[-1][2] = key or self.marks[-1][2]
        else:
            self.marks.append([now, self._speed, key])

    def say(self, key, text=None, sub=None, line=None):
        """Show a caption and start its narration line (once per key)."""
        if text is not None or sub is not None:
            self.caption(text, sub)
        if key in self.said:
            return
        self.said.add(key)
        wav, dur = synth(key, line or NARRATION[key])
        self.voice[key] = [wav, dur]
        self.mark(key)
        self._say_end = self.t() + dur + GAP

    def hold(self, extra=0):
        """At real-time speed: wait until the current narration line has finished."""
        left = self._say_end - self.t() + extra
        if left > 0:
            self.wait(left)

    def fast(self, speed):
        """Mark from now on as played back up to `speed` times faster (1 = real time)."""
        if speed == self._speed:
            return
        self._speed = speed
        self.mark()
        label = "⏩ fast-forward" if speed != 1 else ""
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
    for k, v in NARRATION.items():  # synthesize up front, so recording never waits on it
        synth(k, v)
    base = args.url.rstrip("/")
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=not args.show)
        except Exception:
            browser = p.chromium.launch(headless=not args.show)
        voice = {}

        def open_part():
            ctx = browser.new_context(viewport={"width": W, "height": H}, color_scheme="dark",
                                      record_video_dir=str(OUT / "_tmp"), record_video_size={"width": W, "height": H},
                                      device_scale_factor=1)
            page = ctx.new_page()
            rec = Recorder(page, base, voice)
            page.goto(base + "/")
            page.wait_for_selector("#scn option", state="attached")
            rec.overlay()
            return ctx, page, rec

        def close_part(ctx, page, rec, name):
            end, video = rec.t(), page.video
            ctx.close()
            raw = OUT / f"{name}.webm"
            if raw.exists():
                raw.unlink()
            Path(video.path()).rename(raw)
            got = duration(raw)
            short = got < end - 5
            if short:  # Chromium stopped sending frames (seen once under heavy CPU load)
                print(f"WARNING: {name}.webm is {got:.0f} s but recording ran {end:.0f} s: frames were lost")
            print("recorded", raw)
            return {"raw": str(raw), "marks": rec.marks, "end": min(end, got), "short": short}

        if args.tour_only:  # re-record only the tour, keep the recorded live incident
            old = json.loads((OUT / "segments.json").read_text())
            parts, rid = [old["parts"][0]], old["run"]
            voice.update(old["voice"])
        else:
            parts = []
            ctx, page, rec = open_part()
            # ---- intro
            rec.card("<h1><span>NightShift</span></h1><p>The AI on-call engineer.</p>"
                     "<p style='font-size:20px'>It takes the 3 AM page, finds the bad commit, <b>proves the bug with a failing "
                     "test</b>, ships the smallest fix, and <b>proves the fix in live traffic</b> before it closes the incident.</p>")
            rec.say("intro")
            rec.hold()
            # start from a quiet screen, not whatever run the dashboard opened last
            page.evaluate("""() => { clearTimeout(state.timer); state.sel = null; state.view = null;
                document.querySelectorAll('.runitem.sel').forEach(b => b.classList.remove('sel'));
                document.querySelector('#main').innerHTML = '<div class="empty"><b>All quiet. ShopLite is healthy.</b>'
                  + 'Pick a scenario at the top right and break it.</div>'; }""")
            rec.card(None)
            rec.wait(1)

            # ---- start a real incident
            rec.say("start", f"Let's break production. Scenario {args.scenario}, with a free Gemini model as the agent.",
                    "Everything below is live: real service, real traffic, real agent.")
            page.evaluate("([s]) => { document.querySelector('#scn').value = s; document.querySelector('#mode').value = arguments_llm; }".replace("arguments_llm", repr(args.llm)),
                          [args.scenario])
            rec.hold(-3)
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
            speeds = SPEEDS
            while time.time() < t_end:
                d = rec.run(rid)
                st = stage_of(d)
                if st == "done":
                    break
                if st != last:
                    rec.fast(speeds.get(st, 1))
                    cap = CAPTIONS.get(st)
                    if cap:
                        rec.say(st, *cap)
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
            parts.append(close_part(ctx, page, rec, "raw1"))

        # ---- part 2: the outcome, from the finished run
        ctx, page, rec = open_part()
        page.evaluate("([id]) => select(id)", [rid])
        page.wait_for_selector("#v-hero")

        # ---- outcome
        d = rec.run(rid)
        page.evaluate("([id]) => select(id)", [rid])
        rec.wait(1)
        r = d.get("result") or {}
        status = r.get("status")
        rec.scroll_top()
        if status == "resolved":
            mttr = round(r.get("mttr_s") or 0)
            calls = (r.get("usage") or {}).get("calls")
            line = (f"Resolved, and verified in live traffic: {mttr} seconds from the page to a proven fix"
                    + (f", with {calls} model calls." if calls else "."))
            rec.say("outcome", f"Resolved and verified in live traffic: {r.get('mttr_s')} s from the page to a proven fix.",
                    f"{calls or '?'} model calls, {len(r.get('attempts', []))} attempt(s).", line=line)
        else:
            rec.say("escalated", "NightShift could not verify a fix, so it stopped and escalated.", None)
        rec.hold(1)
        rec.say("timeline", "The timeline: bad release → paged → investigate → reproduce → fix → verify → resolved.",
                "Charts: the red line is the bad release, orange the page, green the fix going live.")
        rec.scroll_to(".track", "center")
        rec.wait(4)
        rec.scroll_to(".charts", "center")
        for f in (.25, .45, .65, .85):
            rec.hover_chart(f)
            rec.wait(1.2)
        rec.hold()
        page.mouse.move(10, 10)

        rec.say("feed", "Every step the agent took, and how the guardrails answered.",
                "A repro test that also fails on the last good release is rejected: it isn't testing this bug.")
        rec.scroll_to("#v-feed", "center")
        page.evaluate("() => { const f = document.querySelector('#v-feed'); f.scrollTop = 0; }")
        rec.wait(3)
        step = page.locator(".step.tool:has-text('submit_diagnosis')").first
        if step.count():
            step.click()
            rec.hold(1)
            step.click()
        page.evaluate("() => { const f = document.querySelector('#v-feed'); f.scrollTo({top: f.scrollHeight, behavior: 'smooth'}); }")
        rec.wait(3)

        rec.say("proof", "The proof: the same test fails on the broken release and passes with the fix,",
                "then 45 s of live traffic with no alert, no old error and no new one.")
        rec.scroll_to("#v-proof", "start")
        rec.wait(8)
        page.evaluate("() => { const m = document.querySelector('main'); m.scrollBy({top: 420, behavior: 'smooth'}); }")
        rec.hold()
        rec.say("grade", "Graded against hidden ground truth the agent never sees:",
                "the right culprit commit, and a fix that stayed inside the incident.")
        rec.scroll_to("#v-grade", "center")
        rec.hold(.5)

        # ---- the safety nets, from earlier real runs
        for key, rid2, cap, sub, sel in [
            ("rejected-run", args.rejected_run, "Tests passing isn't enough. In this F05 run the first fix passed every test,",
             "but memory kept climbing in production. The live check rejected it; the second fix verified clean.", "#v-proof"),
            ("escalated-run", args.escalated_run, "And when it can't fix something, it doesn't guess.",
             "Here a forced failure: NightShift rolls back its own fix and escalates to a human with the evidence.", "#v-proof"),
        ]:
            if not rid2:
                continue
            page.evaluate("([id]) => select(id)", [rid2])
            rec.wait(1)
            rec.cap_text = None
            rec.say(key, cap, sub)
            rec.wait(1)
            rec.scroll_to(".charts", "center")
            rec.wait(5)
            rec.scroll_to(sel, "start")
            rec.wait(5)
            page.evaluate("() => { const m = document.querySelector('main'); m.scrollBy({top: 380, behavior: 'smooth'}); }")
            rec.hold(.5)

        # ---- outro
        rec.caption(None)
        rec.card("<h1><span>NightShift</span> results</h1>"
                 "<div class='grid'><div><b>18 / 18</b><span>main set resolved<br>and verified live</span></div>"
                 "<div><b>6 / 6</b><span>held-out set, written after<br>the agent was frozen</span></div>"
                 "<div><b>~2 min</b><span>median from page<br>to verified fix</span></div></div>"
                 "<p>Correct culprit commit every time · every fix in scope · on a free model</p>"
                 "<p style='font-size:18px'>github.com/vinuah-dev/nightshift</p>")
        rec.say("outro")
        rec.hold(2)
        parts.append(close_part(ctx, page, rec, "raw2"))
        browser.close()
        (OUT / "segments.json").write_text(json.dumps({"parts": parts, "voice": voice, "run": rid}, indent=2))
        if any(x["short"] for x in parts):
            raise SystemExit("frames were lost; record again (--tour-only if only raw2 is short)")


SITE_URL = "https://nightshift-five-roan.vercel.app"
SITE_FEATURED = "20261204-131847-F04"
SITE_NARRATION = {
    "s-open": "Everything in this video is on a public website you can open yourself, with nothing to install. "
              "Each entry on the left is a real incident: a fault injected into a live service, and handled by "
              "NightShift on a free Gemini model. Every evaluation run behind our numbers is here.",
    "s-hero": "Let's open the featured run: a connection leak that exhausts the database pool. It was resolved and "
              "verified in live traffic, but it took two attempts, and the reason is the best part.",
    "s-timeline": "The timeline shows the whole incident. The bad release, the page twenty-two seconds later, then "
                  "investigate, reproduce, fix, verify, and resolved. On the charts, red marks the bad release, "
                  "orange the page, and green each fix going live.",
    "s-feed": "This is every step the agent took, and how the guardrails answered. It read the logs and the git "
              "history, named the culprit commit, and wrote a test that reproduces the leak.",
    "s-att1": "Now the proof. The first fix passed its test on all three versions, and the full suite. But in live "
              "traffic, latency stayed high. So the live check rejected it, and sent the failure back to the agent.",
    "s-att2": "The second fix went through exactly the same proof: the repro test, then forty-five seconds of live "
              "traffic. This time it verified: no alert, the original error gone, and nothing new.",
    "s-grade": "Then the run is graded against hidden ground truth the agent never sees: the right culprit commit, "
               "and a fix that stayed inside the incident.",
    "s-f05": "Here's another one. In this memory leak, the first fix also passed every test, but memory kept "
             "climbing in production. The live check caught it, and the second fix verified clean.",
    "s-f02": "And when NightShift can't fix something, it doesn't guess. In this forced failure, it rolls back its "
             "own fix, so production is never left worse than it found it, and hands the incident to a human with "
             "all the evidence.",
    "s-heldout": "Further down are the held-out scenarios, written after the agent was frozen: bug types it had "
                 "never seen. This one is a half-finished column rename that can't be fixed by reverting code. Each "
                 "run opens the same way, with its full report.",
    "s-outro": "Across eight scenarios and repeat trials, NightShift resolved and verified eighteen out of eighteen "
               "incidents, and six out of six held-out ones. The right culprit every time, every fix in scope, about "
               "two minutes from page to verified fix, on a free model. Try it yourself at the link on screen; the "
               "code and the live mode are on GitHub.",
}

URL_CHIP_JS = """([u]) => { if (document.getElementById('ns-url')) return;
  const c = document.createElement('div'); c.id = 'ns-url'; c.textContent = '🔗 ' + u;
  c.style.cssText = 'position:fixed;top:18px;left:50%;transform:translateX(-50%);z-index:9998;padding:6px 14px;'
    + 'border-radius:99px;background:rgba(98,80,214,.18);border:1px solid rgba(157,147,240,.5);color:#e9e6ff;'
    + 'font:600 14px system-ui,Segoe UI,sans-serif;';
  document.body.appendChild(c); }"""


def record_site(args):
    """A narrated tour of the hosted demo site (recorded runs, no live incident)."""
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    lines = {**{k: NARRATION[k] for k in ("intro",)}, **SITE_NARRATION}
    for k, v in lines.items():
        synth(k, v)
    url = args.site_url.rstrip("/")
    host = url.split("://", 1)[-1]
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=not args.show)
        except Exception:
            browser = p.chromium.launch(headless=not args.show)
        ctx = browser.new_context(viewport={"width": W, "height": H}, color_scheme="dark",
                                  record_video_dir=str(OUT / "_tmp"), record_video_size={"width": W, "height": H},
                                  device_scale_factor=1)
        page = ctx.new_page()
        voice = {}
        rec = Recorder(page, url, voice)
        page.goto(url + "/#" + SITE_FEATURED)
        page.wait_for_selector("#v-hero")
        rec.overlay()

        def say(key, cap=None, sub=None):
            rec.say(key, cap, sub, line=lines[key])

        def open_run(rid):
            item = page.locator(f'.runitem[data-id="{rid}"]')
            item.scroll_into_view_if_needed()
            rec.wait(.6)
            item.click()
            page.wait_for_function("([id]) => state.data && state.data.id === id", arg=[rid])
            rec.wait(.8)
            rec.scroll_top()

        def main_by(px):
            page.evaluate("([y]) => document.querySelector('main').scrollBy({top: y, behavior: 'smooth'})", [px])

        # ---- intro card, with the address
        rec.card("<h1><span>NightShift</span></h1><p>The AI on-call engineer.</p>"
                 "<p style='font-size:20px'>It takes the 3 AM page, finds the bad commit, <b>proves the bug with a "
                 "failing test</b>, ships the smallest fix, and <b>proves the fix in live traffic</b>.</p>"
                 f"<p style='font-size:26px;margin-top:30px'>Try it: <b style='color:#9d93f0'>{host}</b></p>")
        say("intro")
        rec.hold()
        rec.card(None)
        page.evaluate(URL_CHIP_JS, [host])
        rec.wait(.8)

        # ---- the site
        say("s-open", "Every incident here is real: a fault injected into a live service, handled by NightShift.",
            "Every eval run behind the README numbers is on this site. Nothing to install.")
        page.locator(".about").hover()
        rec.wait(3)
        page.evaluate("() => document.querySelector('#side').scrollBy({top: 500, behavior: 'smooth'})")
        rec.wait(3)
        page.evaluate("() => document.querySelector('#side').scrollTo({top: 0, behavior: 'smooth'})")
        rec.hold()

        open_run(SITE_FEATURED)
        say("s-hero", "★ Featured: a connection leak that exhausts the DB pool.",
            "Resolved and verified in live traffic, in two attempts.")
        rec.hold(.5)
        say("s-timeline", "Bad release → paged → investigate → reproduce → fix → verify → resolved.",
            "Red: the bad release · orange: the page · green: each fix going live.")
        rec.scroll_to(".track", "center")
        rec.wait(4)
        rec.scroll_to(".charts", "center")
        rec.wait(1)
        for f in (.15, .35, .55, .75, .9):
            rec.hover_chart(f)
            rec.wait(1.1)
        rec.hold()
        page.mouse.move(10, 10)

        say("s-feed", "Every step the agent took, and how the guardrails answered.",
            "Logs, git history, the culprit commit, then a test that reproduces the bug.")
        rec.scroll_to("#v-feed", "center")
        page.evaluate("() => { const f = document.querySelector('#v-feed'); f.scrollTop = 0; }")
        rec.wait(3)
        step = page.locator(".step.tool:has-text('submit_diagnosis')").first
        if step.count():
            step.click()
            rec.wait(4)
            step.click()
        page.evaluate("() => { const f = document.querySelector('#v-feed'); f.scrollTo({top: f.scrollHeight, behavior: 'smooth'}); }")
        rec.hold()

        say("s-att1", "Attempt 1 passed every test, and was still rejected in live traffic.",
            "Latency stayed high, so the failure went back to the agent as feedback.")
        rec.scroll_to("#v-proof .attempt", "start")
        rec.wait(5)
        main_by(300)
        rec.hold()
        say("s-att2", "Attempt 2: same proof, then 45 s of live traffic. Verified.",
            "No alert, the original error gone, no new error signature, no crash.")
        page.evaluate("() => { const a = document.querySelectorAll('#v-proof .attempt')[1];"
                      " if (a) a.scrollIntoView({behavior: 'smooth', block: 'start'}); }")
        rec.wait(5)
        main_by(300)
        rec.hold()
        say("s-grade", "Graded against hidden ground truth the agent never sees.",
            "The right culprit commit, and a fix that stayed inside the incident.")
        rec.scroll_to("#v-grade", "center")
        rec.hold(.5)

        for key, rid, cap, sub in [
            ("s-f05", args.rejected_run, "F05 · memory leak: the first fix passed every test,",
             "but memory kept climbing in production. Rejected live; the second fix verified."),
            ("s-f02", args.escalated_run, "F02 · forced failure: NightShift rolls back its own fix and escalates.",
             "Production is never left worse than it was found."),
            ("s-heldout", args.heldout_run, "Held-out set: scenarios written after the agent was frozen.",
             "H04: a half-finished column rename that a revert can't fix."),
        ]:
            open_run(rid)
            say(key, cap, sub)
            rec.wait(1)
            rec.scroll_to(".charts", "center")
            rec.wait(4)
            rec.scroll_to("#v-proof", "start")
            rec.wait(4)
            main_by(380)
            rec.hold(.5)

        rec.caption(None)
        rec.card("<h1><span>NightShift</span> results</h1>"
                 "<div class='grid'><div><b>18 / 18</b><span>main set resolved<br>and verified live</span></div>"
                 "<div><b>6 / 6</b><span>held-out set, written after<br>the agent was frozen</span></div>"
                 "<div><b>~2 min</b><span>median from page<br>to verified fix</span></div></div>"
                 "<p>Correct culprit commit every time · every fix in scope · on a free model</p>"
                 f"<p style='font-size:26px'>Try it: <b style='color:#9d93f0'>{host}</b></p>"
                 "<p style='font-size:18px'>github.com/vinuah-dev/nightshift</p>")
        say("s-outro")
        rec.hold(2.5)
        end, video = rec.t(), page.video
        ctx.close()
        browser.close()
        raw = OUT / "raw-site.webm"
        if raw.exists():
            raw.unlink()
        Path(video.path()).rename(raw)
        got = duration(raw)
        if got < end - 5:
            raise SystemExit(f"frames were lost ({got:.0f} s of {end:.0f} s); record again")
        part = {"raw": str(raw), "marks": rec.marks, "end": min(end, got), "short": False}
        (OUT / "segments.json").write_text(json.dumps({"parts": [part], "voice": voice, "run": SITE_FEATURED},
                                                      indent=2))
        print("recorded", raw)


def edit(name="nightshift-demo.mp4"):
    seg = json.loads((OUT / "segments.json").read_text())
    voice, parts = seg["voice"], seg["parts"]
    # each piece runs from one mark to the next; a narrated piece lasts at least as long as its line
    fc, labels, audio, out_t, inputs, badges = [], [], [], 0.0, [], []
    for n, part in enumerate(parts):
        inputs += ["-i", part["raw"]]
        marks, end = part["marks"], part["end"]
        if n and marks:  # later parts: skip the page loading before their first line
            marks = [[max(marks[0][0] - 1, 0), 1, None]] + marks
        elif not marks or marks[0][0] > 0:
            marks = [[0.0, 1, None]] + marks
        for i, (a, speed, key, *flags) in enumerate(marks):
            b = min(marks[i + 1][0] if i + 1 < len(marks) else end, end)
            if b - a < .05:
                continue
            raw_len = b - a
            need = voice[key][1] + GAP if key in voice else 0
            s = speed
            if need and raw_len / s < need:
                s = max(raw_len / need, 1)
            pad = max(need - raw_len / s, 0)
            if key in voice:
                audio.append((voice[key][0], out_t + .3))
            f = f"[{n}:v]trim=start={a:.3f}:end={b:.3f},setpts=(PTS-STARTPTS)/{s:.4f}"
            if pad > .05:
                f += f",tpad=stop_mode=clone:stop_duration={pad:.3f}"
            v = f"[v{len(labels)}]"
            if flags and flags[0] and s > 1.2:  # sped up in the edit only: put the fast-forward badge on it
                badges.append(v)
                f += f"[p{v[1:-1]}];[p{v[1:-1]}][bd{len(badges)}]overlay=1272:76:shortest=1"
            fc.append(f + v)
            labels.append(v)
            out_t += raw_len / s + pad
    fc.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0,fps=30,format=yuv420p[out]")
    first_audio = len(parts)
    if badges:  # the badge as cropped from a recording, looped
        inputs += ["-loop", "1", "-i", str(OUT / "badge.png")]
        fc.insert(0, f"[{len(parts)}:v]split={len(badges)}" + "".join(f"[bd{k + 1}]" for k in range(len(badges)))
                  if len(badges) > 1 else f"[{len(parts)}:v]null[bd1]")
        first_audio += 1
    for j, (wav, at) in enumerate(audio):
        inputs += ["-i", wav]
        ms = int(at * 1000)
        fc.append(f"[{first_audio + j}:a]adelay={ms}:all=1[a{j}]")
    fc.append(f"{''.join(f'[a{j}]' for j in range(len(audio)))}amix=inputs={len(audio)}:normalize=0:"
              f"dropout_transition=0,apad[aout]")
    out = OUT / name
    cmd = [_ff(), "-y", *inputs, "-filter_complex", ";".join(fc), "-map", "[out]", "-map", "[aout]",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-shortest",
           "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr[-3000:])
    print("edited", out, f"{out_t:.0f} s, {len(audio)} narration lines")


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
    ap.add_argument("--tour-only", action="store_true", help="re-record part 2 (outcome tour, outro) only")
    ap.add_argument("--site", action="store_true", help="narrated tour of the hosted demo site instead")
    ap.add_argument("--site-url", default=SITE_URL)
    ap.add_argument("--heldout-run", default="20261129-060719-H04")
    args = ap.parse_args()
    if args.site:
        if not args.edit_only:
            record_site(args)
        edit("nightshift-site-demo.mp4")
        return
    if not args.edit_only:
        record(args)
    edit()


if __name__ == "__main__":
    main()
