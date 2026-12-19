"""The conversation, stored and reloaded.

A chat with the concierge is one JSON document: the slots understood so far,
which stay is being discussed, the results that were shown, the booking being
filled in, and the transcript. It is written to SQLite after every turn and
read back on every request, so a conversation survives a page reload, a
restart, or a link opened on another device.

That is not a detail. It is what stops a booking being completed against the
wrong stay or the wrong dates: the booking is built from the document, and the
document is the only thing that says which stay the traveller chose.
"""
import json
import secrets
from datetime import datetime

from . import demo

MAX_MESSAGES = 80

ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def now():
    return datetime.now().isoformat(timespec="seconds")


def new_id():
    return "cv-" + "".join(secrets.choice(ID_ALPHABET) for _ in range(10))


def blank_slots():
    return {
        "place": None,
        "state": None,
        "type": None,
        "min_price": None,
        "max_price": None,
        "guests": None,
        "check_in": None,
        "check_out": None,
        "features": [],
    }


def blank_state():
    return {
        "owner": None,          # browser that started this chat, in demo mode
        "stage": "start",       # start | collecting | results | viewing | planning | booking | booked
        "slots": blank_slots(),
        "focus": None,          # slug of the stay being discussed
        "results": [],          # slugs, in the order they were shown
        "result_query": "",     # the words that produced those results
        "plan": None,
        "booking": None,        # the draft being filled in
        "reference": None,      # the booking reference, once it exists
        "asked": [],            # which questions have been asked
        "turns": 0,
        "messages": [],
    }


def greeting(state):
    """The first thing the page says, before the traveller types anything."""
    return {
        "role": "agent",
        "kind": "text",
        "text": (
            "Tell me the trip you have in mind and I will find the stays, "
            "answer what you ask about them, plan the days and book it. "
            "Where are you thinking of going?"
        ),
        "chips": [
            "A quiet homestay in Coorg for two",
            "Backwaters near Alleppey, next weekend",
            "A beach weekend under 8,000 a night",
        ],
        "ts": now(),
    }


def add(state, role, text="", kind="text", payload=None, chips=None, source=""):
    if demo.enabled():
        # A stored transcript must never hold someone's email or phone number.
        text = demo.redact(text)
        payload = demo.redact_payload(payload)
    message = {"role": role, "kind": kind, "text": text, "ts": now()}
    if payload:
        message["payload"] = payload
    if chips:
        message["chips"] = chips
    if source:
        message["source"] = source
    state["messages"].append(message)
    if len(state["messages"]) > MAX_MESSAGES:
        # Keep the opening line and the recent turns.
        state["messages"] = state["messages"][:1] + state["messages"][-(MAX_MESSAGES - 1):]
    return message


def create(conn, owner=None):
    state = blank_state()
    state["owner"] = owner
    add(state, "agent", greeting(state)["text"], chips=greeting(state)["chips"])
    conv = {"id": new_id(), "state": state}
    save(conn, conv)
    return conv


def save(conn, conv):
    state = conv["state"]
    conn.execute(
        "INSERT INTO conversations (id, updated_at, stage, state) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET updated_at = excluded.updated_at, "
        "stage = excluded.stage, state = excluded.state",
        (conv["id"], now(), state.get("stage", "start"),
         json.dumps(state, ensure_ascii=False)),
    )
    conn.commit()


def load(conn, conv_id):
    row = conn.execute(
        "SELECT id, state FROM conversations WHERE id = ?", (conv_id or "",)
    ).fetchone()
    if row is None:
        return None
    try:
        state = json.loads(row["state"])
    except ValueError:
        return None
    if not isinstance(state, dict):
        return None
    base = blank_state()
    base.update(state)
    return {"id": row["id"], "state": base}


def exists(conn, conv_id):
    row = conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conv_id or "",)).fetchone()
    return row is not None


def reset(conv):
    """Start over in the same chat: the history stays, the state does not."""
    state = blank_state()
    state["owner"] = conv["state"].get("owner")
    state["messages"] = conv["state"]["messages"]
    add(state, "agent", "Right, starting fresh. Where are you thinking of going?",
        chips=greeting(state)["chips"])
    conv["state"] = state
    return conv


def public_state(state):
    """What the page and the JSON API may show about the conversation."""
    slots = state["slots"]
    return {
        "stage": state["stage"],
        "place": slots.get("place"),
        "state": slots.get("state"),
        "type": slots.get("type"),
        "guests": slots.get("guests"),
        "min_price": slots.get("min_price"),
        "max_price": slots.get("max_price"),
        "check_in": slots.get("check_in"),
        "check_out": slots.get("check_out"),
        "features": [name for group in slots.get("features") or [] for name in group],
        "focus": state.get("focus"),
        "results": state.get("results") or [],
        "reference": state.get("reference"),
    }
