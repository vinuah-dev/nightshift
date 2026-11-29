"""Feature flags, read from a JSON file so they can change without a deploy."""
import hashlib
import json
import os

from . import config

_cache = {"mtime": None, "data": {}}


def all_flags():
    try:
        mtime = os.path.getmtime(config.FLAGS_PATH)
    except OSError:
        return {}
    if mtime != _cache["mtime"]:
        with open(config.FLAGS_PATH, encoding="utf-8") as f:
            _cache["data"] = json.load(f)
        _cache["mtime"] = mtime
    return _cache["data"]


def enabled(name, subject=""):
    """True when the flag is on and `subject` falls inside its rollout percentage."""
    f = all_flags()
    if not f.get(name):
        return False
    rollout = f.get(f"{name}_rollout", 100)
    bucket = int(hashlib.md5(subject.encode()).hexdigest(), 16) % 100
    return bucket < rollout
