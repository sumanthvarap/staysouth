"""Small checks that keep generated text inside the data.

A language model writes a good sentence and is unreliable about what it was
told. These helpers are how a sentence is tested before it is shown: every
number has to be a number we supplied, every amenity it names has to be an
amenity the property actually has, and it may not mention distances, ratings
or reviews, because the database has none of those.
"""
import re

FORBIDDEN = (
    "km", "kilometre", "kilometer", "minutes", "rating", "rated", "review",
    "reviews", "stars", "award", "#1", "number one", "guarantee", "tripadvisor",
    "booking.com", "best in",
)

# Words too generic to prove a claim either way.
SKIP_WORDS = {"free", "guided", "the", "and", "access", "in", "this", "demo"}


def numbers(text):
    return {int(match.replace(",", "")) for match in re.findall(r"\d[\d,]*", text or "")}


def mentions(text, phrase):
    pattern = r"(?<![a-z0-9])" + re.escape((phrase or "").lower()) + r"(?![a-z0-9])"
    return re.search(pattern, (text or "").lower()) is not None


def forbidden_hits(text):
    lowered = (text or "").lower()
    return [word for word in FORBIDDEN if word in lowered]


def tokens(amenities):
    words = set()
    for amenity in amenities:
        for word in re.split(r"[^a-z0-9]+", amenity.lower()):
            if len(word) > 2 and word not in SKIP_WORDS:
                words.add(word)
    return words


def amenity_claims(text, all_amenities, property_amenities):
    """Amenity words in the sentence that this property does not have."""
    allowed = tokens(property_amenities)
    missing = []
    for word in sorted(tokens(all_amenities)):
        if word in allowed:
            continue
        if mentions(text, word):
            missing.append(word)
    return missing
