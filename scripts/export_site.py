"""Export the dashboard and recorded runs as a static site (no server, no API key needed to browse).

    python scripts/export_site.py                 # -> site/
    python -m http.server -d site 8000            # browse it locally
    vercel deploy site --prod                     # or any static host

Every finished run made with a real model is included, eval runs too, so anyone can open the evidence
behind the README numbers, plus the scripted forced failure that shows rollback and escalation. Starting a new incident needs the local setup (see README).
"""
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nightshift import dashboard  # noqa: E402

SITE = ROOT / "site"
FEATURED = "20261204-131847-F04"  # first fix rejected by the live check, second verified
REPO_URL = "https://github.com/vinuah-dev/nightshift"
# the video is gitignored (docs/video/); without it the export just leaves the link out
EXTRAS = [("Demo video", ROOT / "docs" / "video" / "nightshift-site-demo.mp4", "nightshift-demo.mp4"),
          ("Pitch deck", ROOT / "docs" / "NightShift-pitch.pdf", "NightShift-pitch.pdf")]


def _path_re(path):
    """A local path as it may appear in logs: any separator style, JSON-escaped or not."""
    parts = [re.escape(x) for x in re.split(r"[\\/]+", str(path).rstrip("\\/")) if x]
    return re.compile(r"(?:\\{1,4}|/)".join(parts), re.IGNORECASE)


# tracebacks in the logs carry local paths; keep the machine's user and folder names off the public site
SCRUB = [(_path_re(ROOT), "<repo>"), (_path_re(Path.home()), "~"),
         (_path_re(Path("Users") / Path.home().name), "Users/<user>"),  # a path wrapped across lines
         (re.compile(r"(?<=[\\/])" + re.escape(Path.home().name) + r"(?=[\\/])", re.IGNORECASE), "<user>")]


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data, separators=(",", ":"))
    for pat, repl in SCRUB:
        text = pat.sub(repl, text)
    path.write_text(text, encoding="utf-8")


def main():
    if SITE.exists():  # keep .vercel (the deploy link)
        for f in SITE.iterdir():
            if f.name != ".vercel":
                shutil.rmtree(f) if f.is_dir() else f.unlink()
    runs = [r for r in dashboard.list_runs()
            if r["scenario"] != "baseline" and r["status"] not in ("no result", "running")
            # scripted runs are pipeline tests; keep the forced failure that shows rollback + escalation
            and (not (r.get("llm") or "").startswith("scripted") or r["status"] == "escalated")]
    for r in runs:
        rid = r["id"]
        write(SITE / "api" / "runs" / f"{rid}.json", dashboard.run_detail(rid))
        for name, fn in (("report", dashboard.run_report), ("packet", dashboard.run_packet)):
            try:
                write(SITE / "api" / "runs" / rid / f"{name}.txt", fn(rid))
            except Exception:
                pass
    write(SITE / "api" / "runs.json", runs)
    write(SITE / "api" / "scenarios.json", dashboard.list_scenarios())
    links = []
    for label, src, name in EXTRAS:  # served next to index.html so they have a direct link
        if src.exists():
            shutil.copy2(src, SITE / name)
            links.append([label, name])
    page = dashboard.PAGE.read_text(encoding="utf-8")
    cfg = json.dumps({"featured": FEATURED, "repo": REPO_URL, "links": links})
    page = page.replace("<script>", f"<script>window.NS_STATIC = {cfg};</script>\n<script>", 1)
    write(SITE / "index.html", page)
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file()) / 1e6
    print(f"exported {len(runs)} runs to {SITE} ({size:.1f} MB)")


if __name__ == "__main__":
    main()
