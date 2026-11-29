"""Fault scenarios: commits that break ShopLite, plus ground truth the agent never sees."""
import json
from pathlib import Path

FAULTS_DIR = Path(__file__).resolve().parent.parent / "faults"

# Harmless commits mixed into history so the culprit isn't simply "the latest commit".
HARMLESS = {
    "readme": {
        "author": "Priya Nair", "message": "docs: document local setup",
        "edits": [{"file": "README.md", "find": "Tests: `python -m pytest -q`",
                   "replace": "Tests: `python -m pytest -q`\n\nSeed a database: `python seed.py data/shop.db`"}],
    },
    "coupon": {
        "author": "Rohan Mehta", "message": "feat: add NEWYEAR15 coupon",
        "edits": [{"file": "app/pricing.py", "find": '"FREESHIP": 0.05}',
                   "replace": '"FREESHIP": 0.05, "NEWYEAR15": 0.15}'}],
    },
    "seed": {
        "author": "Asha Iyer", "message": "chore: clarify seed script usage",
        "edits": [{"file": "seed.py", "find": '"""Create and fill a ShopLite database: python seed.py <path> [orders]"""',
                   "replace": '"""Create and fill a ShopLite database.\n\nUsage: python seed.py <path> [orders]\n"""'}],
    },
    "products_cap": {
        "author": "Asha Iyer", "message": "fix: cap product page size at 100",
        "edits": [{"file": "app/main.py", "find": "def list_products(limit: int = 20, offset: int = 0):",
                   "replace": "def list_products(limit: int = 20, offset: int = 0):\n    # page size is capped so a client can't pull the whole catalogue"}],
    },
}


def load(sid):
    for p in FAULTS_DIR.rglob("*.json"):
        doc = json.loads(p.read_text(encoding="utf-8"))
        if doc["id"].lower() == sid.lower():
            return doc
    raise KeyError(f"no scenario {sid}")


def all_ids(which="main"):
    """main: the original set (F*); heldout: written after the agent was frozen (H*); all: both."""
    docs = [json.loads(p.read_text(encoding="utf-8")) for p in FAULTS_DIR.rglob("*.json")]
    keep = {"main": lambda d: not d.get("heldout"), "heldout": lambda d: d.get("heldout"),
            "all": lambda d: True}[which]
    return sorted(d["id"] for d in docs if keep(d))


def expand(commits):
    """Resolve {"harmless": name} entries into full commit specs."""
    return [HARMLESS[c["harmless"]] if "harmless" in c else c for c in commits]


def apply_edits(repo, edits):
    for e in edits:
        path = Path(repo) / e["file"]
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        if "find" in e:
            if e["find"] not in text:
                raise ValueError(f"edit anchor not found in {e['file']}: {e['find'][:60]!r}")
            text = text.replace(e["find"], e["replace"], 1)
        else:
            text = e["content"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
