"""Formatting shared by the pages and the concierge.

Indian prices are written in lakh grouping (1,23,456), and a date in a chat
bubble should be short enough to read in a sentence. Keeping both here means
the chat and the pages never disagree about how a number is written.
"""
from datetime import date


def inr(value):
    """Format a number the way Indian prices are written: 1,23,456."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return value
    digits = str(abs(number))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts) + "," + tail
    return ("-" if number < 0 else "") + "\u20b9" + digits


def nice_date(value):
    try:
        return date.fromisoformat(str(value)).strftime("%a, %d %b %Y")
    except (TypeError, ValueError):
        return value


def short_date(value):
    """24 Dec, for inside a sentence."""
    try:
        return date.fromisoformat(str(value)).strftime("%d %b").lstrip("0")
    except (TypeError, ValueError):
        return str(value)


def date_range(check_in, check_out):
    if not check_in or not check_out:
        return ""
    start, end = short_date(check_in), short_date(check_out)
    try:
        nights = (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
    except (TypeError, ValueError):
        return "{} to {}".format(start, end)
    return "{} to {} ({} night{})".format(start, end, nights, "" if nights == 1 else "s")


def nights(check_in, check_out):
    try:
        return (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
    except (TypeError, ValueError):
        return 0
