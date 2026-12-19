"""A tiny cache table in SQLite for the external API responses.

Weather and geocoding answers do not change minute to minute, so they are
stored here with a timestamp and reused until they go stale. This also keeps
the app inside the free tiers' request limits.
"""
import json
import time


def get(db, key, ttl_seconds):
    row = db.execute(
        "SELECT payload, fetched_at FROM api_cache WHERE key = ?", (key,)
    ).fetchone()
    if row and (time.time() - row["fetched_at"]) < ttl_seconds:
        try:
            return json.loads(row["payload"])
        except ValueError:
            return None
    return None


def put(db, key, payload):
    db.execute(
        "INSERT INTO api_cache (key, payload, fetched_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET payload = excluded.payload, "
        "fetched_at = excluded.fetched_at",
        (key, json.dumps(payload), int(time.time())),
    )
    db.commit()
