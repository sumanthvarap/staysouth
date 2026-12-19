"""The check every model-written sentence has to pass before a person sees it.

The model is good at sounding right. These functions are how the app decides
whether it is right: a sentence may only use numbers that came out of the
database for this turn, it may not mention a rating, a review or a distance
(there are none in this project), it may not give a stay an amenity that stay
does not have, and it may not drag in a different property.

A sentence that fails is not shown. The caller falls back to a line the app
builds from the same row, so the traveller still gets an answer, just a
plainer one. Nothing here writes text; it only says yes or no.
"""
import re

from . import grounding

MAX_LENGTH = 420


def reply_ok(text, allowed_numbers=(), blocked_names=(), all_amenities=(),
             property_amenities=None):
    """True when a model sentence stays inside the facts it was given."""
    text = (text or "").strip()
    if len(text) < 3 or len(text) > MAX_LENGTH:
        return False
    if not re.search(r"[a-zA-Z]", text):
        return False
    if grounding.forbidden_hits(text):
        return False

    allowed = {int(value) for value in allowed_numbers if value is not None}
    if not grounding.numbers(text) <= allowed:
        return False

    for name in blocked_names:
        if name and grounding.mentions(text, name):
            return False

    if property_amenities is not None:
        if grounding.amenity_claims(text, list(all_amenities), list(property_amenities)):
            return False
    return True


def numbers_in(*values):
    """Every whole number in the strings and numbers handed to the model."""
    found = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            found |= numbers_in(*value)
            continue
        for match in re.findall(r"\d[\d,]*", str(value)):
            try:
                found.add(int(match.replace(",", "")))
            except ValueError:
                continue
    return found
