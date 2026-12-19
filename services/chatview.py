"""One message, rendered once.

The page renders the whole thread on load; the JSON reply renders only the new
messages, with the same template. That is why a message added without a page
reload looks exactly like one that was there from the start.
"""
from flask import render_template


def message_html(message, conv, chips_on=True):
    return render_template("_chat_message_only.html", m=message, conv=conv, chips_on=chips_on)


def message_json(message, conv):
    return {
        "role": message["role"],
        "kind": message["kind"],
        "text": message.get("text", ""),
        "chips": message.get("chips") or [],
        "ts": message.get("ts"),
        "html": message_html(message, conv),
    }
