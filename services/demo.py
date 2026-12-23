"""Demo mode: the public copy keeps nothing personal.

This site is a portfolio demo, so strangers open it and some of them type a
real name, email address or phone number into the booking conversation. None
of that should end up in a database that belongs to a student.

With demo mode on:

- a booking is written with placeholder guest details, whatever was typed;
- the concierge never asks for a name, email or phone number;
- anything that looks like an email address or a phone number is scrubbed out
  of the stored transcript, so a chat can never hold someone else's contact
  details;
- a conversation can only be opened by the browser that started it.

Set DEMO_MODE=0 in the environment to turn it off and get the full behaviour,
which is what the test suite does for the flows that check real details.
"""
import os
import re

PLACEHOLDER_NAME = "Sample guest"
PLACEHOLDER_EMAIL = "demo@example.com"
PLACEHOLDER_PHONE = "0000000000"

EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
# A run of digits with optional spaces or dashes, ten digits or more once the
# separators are removed: a phone number, not a date or a price.
PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s\-]{8,}\d)(?!\d)")

_OFF = ("0", "false", "no", "off")


def enabled():
    """Is this copy the public demo? On unless DEMO_MODE says otherwise."""
    return os.environ.get("DEMO_MODE", "1").strip().lower() not in _OFF


def guest():
    """The placeholder guest a demo booking is written under."""
    return {
        "guest_name": PLACEHOLDER_NAME,
        "guest_email": PLACEHOLDER_EMAIL,
        "guest_phone": PLACEHOLDER_PHONE,
    }


def redact(text):
    """Replace anything that looks like an email address or a phone number."""
    if not text:
        return text

    text = EMAIL_RE.sub("[email hidden]", text)

    def phone(match):
        digits = re.sub(r"\D", "", match.group(0))
        return "[phone hidden]" if len(digits) >= 10 else match.group(0)

    return PHONE_RE.sub(phone, text)


def redact_payload(payload):
    """Redact every string in a stored message payload."""
    if isinstance(payload, str):
        return redact(payload)
    if isinstance(payload, list):
        return [redact_payload(item) for item in payload]
    if isinstance(payload, dict):
        return {key: redact_payload(value) for key, value in payload.items()}
    return payload
