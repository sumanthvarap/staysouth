"""Read a local .env file.

A dozen lines instead of a dependency: one KEY=VALUE per line, # for comments,
optional quotes around the value. A variable that is already set in the real
environment always wins, so a host's dashboard settings are never overridden
by a stale file on disk.
"""
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(path=None):
    """Load .env from the project root. Returns how many keys were added."""
    path = path or os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return 0

    added = 0
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value
                added += 1
    return added
