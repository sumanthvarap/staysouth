"""Read dates out of a sentence.

This is the rule-based half of the date understanding. When the model is
available it returns ISO dates directly and this module is only used to check
them; when it is not, these patterns are what turn "next weekend" or "24 to
26 December" into real dates.

Every date that comes out of here is checked again by the caller: in the
future, check-out after check-in, no longer than the stay cap. Nothing here
decides that a date is bookable.
"""
import re
from datetime import date, timedelta

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2,
    "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4,
    "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1,
}

MAX_NIGHTS = 30
DEFAULT_NIGHTS = 2


def read(text, today=None):
    """Return {'check_in': iso|None, 'check_out': iso|None, 'nights': int|None}."""
    today = today or date.today()
    text = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
    found = {"check_in": None, "check_out": None, "nights": None}

    nights = nights_in(text)
    first, second = range_in(text, today)

    if first is None:
        first = single_in(text, today)

    if first is not None:
        found["check_in"] = first.isoformat()
        if second is not None and second > first:
            found["check_out"] = second.isoformat()
            found["nights"] = (second - first).days
        elif nights:
            found["check_out"] = (first + timedelta(days=nights)).isoformat()
            found["nights"] = nights
        else:
            # One date and no length: two nights is the site's default, and the
            # dates are always shown back before anything is booked.
            found["check_out"] = (first + timedelta(days=DEFAULT_NIGHTS)).isoformat()
            found["nights"] = DEFAULT_NIGHTS

    if first is None and nights:
        found["nights"] = nights
    return found


def clamp(check_in, check_out, today=None):
    """Check a pair of dates the way the booking form does."""
    today = today or date.today()
    try:
        start = date.fromisoformat(str(check_in)) if check_in else None
        end = date.fromisoformat(str(check_out)) if check_out else None
    except (TypeError, ValueError):
        return None, None
    if start is None or end is None:
        return None, None
    if start < today or end <= start or (end - start).days > MAX_NIGHTS:
        return None, None
    return start.isoformat(), end.isoformat()


def nights_in(text):
    match = re.search(r"(?:for\s+)?(\d{1,2}|" + "|".join(WORD_NUMBERS) + r")\s*(night|nights)\b", text)
    if match:
        token = match.group(1)
        value = int(token) if token.isdigit() else WORD_NUMBERS[token]
        if 1 <= value <= MAX_NIGHTS:
            return value
    # A length of stay only when it is said as one ("for two weeks"), not when
    # the weeks say when the trip starts ("in two weeks").
    if re.search(r"\b(?:for|of)\s+(?:a|one)\s+week\b", text):
        return 7
    if re.search(r"\b(?:for|of)\s+(?:two|2)\s+weeks\b", text):
        return 14
    return None


def month_number(word):
    return MONTHS.get((word or "").strip(". ").lower())


def date_in_month(day, month, today):
    """A day number and a month, rolled into next year if it has passed."""
    if not (1 <= day <= 31 and month):
        return None
    for year in (today.year, today.year + 1):
        try:
            value = date(year, month, day)
        except ValueError:
            continue
        if value >= today:
            return value
    return None


def range_in(text, today):
    """'24 to 26 dec', '24-26 december', 'from the 24th to the 26th'."""
    months = "|".join(MONTHS)
    pattern = (
        r"(?:from\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s*(?:" + months + r")?\s*"
        r"(?:to|-|until|till|through)\s*"
        r"(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s*(" + months + r")"
    )
    match = re.search(pattern, text)
    if not match:
        return None, None
    month = month_number(match.group(3))
    start = date_in_month(int(match.group(1)), month, today)
    end = date_in_month(int(match.group(2)), month, today)
    if start and end and end <= start:
        end = date_in_month(int(match.group(2)), (month % 12) + 1, today)
    return start, end


def single_in(text, today):
    """One date: ISO, '24 dec', 'dec 24', 'tomorrow', 'next weekend'."""
    match = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text)
    if match:
        try:
            value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            return value if value >= today else None
        except ValueError:
            return None

    if re.search(r"\b(day after tomorrow)\b", text):
        return today + timedelta(days=2)
    if re.search(r"\btomorrow\b", text):
        return today + timedelta(days=1)
    if re.search(r"\b(today|tonight)\b", text):
        return today

    if re.search(r"\bnext weekend\b", text):
        return weekend(today, skip_this=True)
    if re.search(r"\b(this weekend|weekend)\b", text):
        return weekend(today, skip_this=False)

    months = "|".join(MONTHS)
    match = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(" + months + r")\b", text)
    if match:
        return date_in_month(int(match.group(1)), month_number(match.group(2)), today)
    match = re.search(r"\b(" + months + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b", text)
    if match:
        return date_in_month(int(match.group(2)), month_number(match.group(1)), today)

    match = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12:
            return date_in_month(day, month, today)

    match = re.search(r"\bin\s+(\d{1,2}|" + "|".join(WORD_NUMBERS) + r")\s+(day|days|week|weeks)\b", text)
    if match:
        token = match.group(1)
        value = int(token) if token.isdigit() else WORD_NUMBERS[token]
        unit = 7 if match.group(2).startswith("week") else 1
        return today + timedelta(days=value * unit)

    for word, index in sorted(WEEKDAYS.items(), key=lambda item: len(item[0]), reverse=True):
        if re.search(r"\b(?:next|coming|this)\s+" + word + r"\b", text) or \
                re.search(r"\bon\s+" + word + r"\b", text):
            ahead = (index - today.weekday()) % 7
            return today + timedelta(days=ahead or 7)
    return None


def weekend(today, skip_this=False):
    """The Saturday of this weekend, or of the next one."""
    ahead = (5 - today.weekday()) % 7
    if skip_this and ahead < 3:
        ahead += 7
    return today + timedelta(days=ahead)
