"""One line on why a stay suits what the person asked for.

The line is written by the model from a fact sheet, then tested against that
same fact sheet (see grounding.py). A line that uses a number we did not
supply, names an amenity the property does not have, or mentions a distance,
a rating or a review is thrown away and the plain factual line is shown in its
place. So the page can always say where each line came from: the model, or the
database.
"""
import json
import re

from . import ai, grounding

MAX_LENGTH = 240
TOP = 3

SYSTEM = (
    "You write one short sentence about why a homestay suits a traveller. You use "
    "only the facts you are given. You never invent an amenity, a distance, a "
    "rating or a review. You answer with JSON only."
)


def for_results(db, query, props, check_in=None, check_out=None):
    """Attach `reason` and `reason_source` to the first few results."""
    for prop in props:
        prop["reason"] = ""
        prop["reason_source"] = ""
    if not props:
        return props

    top = props[:TOP]
    for prop in top:
        prop["reason"] = data_reason(prop)
        prop["reason_source"] = "data"

    if not ai.enabled():
        return props

    try:
        raw = ai.generate_json(
            prompt(query, top), system=SYSTEM, temperature=0.3, max_output_tokens=500
        )
    except ai.AIError:
        return props

    items = raw.get("reasons") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return props

    all_amenities = all_amenities_in(db)
    other_names = [row["name"] for row in db.execute("SELECT name FROM properties").fetchall()]

    by_slug = {prop["slug"]: prop for prop in top}
    for item in items[:TOP]:
        if not isinstance(item, dict):
            continue
        slug = (item.get("slug") or "").strip()
        text = (item.get("text") or "").strip().strip('"')
        prop = by_slug.get(slug)
        if prop is None or not text:
            continue
        if accepts(text, prop, all_amenities, other_names):
            prop["reason"] = text
            prop["reason_source"] = "model"
    return props


def prompt(query, props):
    lines = []
    for prop in props:
        facts = [
            "slug: " + prop["slug"],
            "name: " + prop["name"],
            "type: " + prop["type"],
            "place: {}, {} district, {}".format(prop["place"], prop["district"], prop["state"]),
            "price: \u20b9{:,} a night".format(prop["price_per_night"]),
            "max guests: {}".format(prop["max_guests"]),
            "amenities: " + (", ".join(prop["amenities"]) or "none listed"),
            "summary: " + prop["summary"],
        ]
        if prop.get("rooms_free") is not None:
            facts.append("rooms free for the dates asked: {}".format(prop["rooms_free"]))
        lines.append("- " + " | ".join(facts))

    return """A traveller asked for: "{query}"

Here are the stays that matched, as facts:

{facts}

Write one sentence for each stay saying why it suits what they asked for.

Rules:
- Use only the facts above. Do not add an amenity, a view, a distance, a rating
  or a review, because none are given.
- If you mention a price or a number, quote it exactly as written above.
- Do not mention any other property.
- 25 words at most per sentence, no exclamation marks.

Return JSON: {{"reasons": [{{"slug": "the slug", "text": "the sentence"}}]}}""".format(
        query=query, facts="\n".join(lines)
    )


def accepts(text, prop, all_amenities, other_names):
    """True when the sentence stays inside the fact sheet."""
    if len(text) > MAX_LENGTH or len(text) < 12:
        return False
    if grounding.forbidden_hits(text):
        return False
    if not re.search(r"[a-z]", text):
        return False

    allowed_numbers = {
        prop["price_per_night"],
        prop["max_guests"],
        prop.get("rooms") or 0,
        prop.get("rooms_free") or 0,
    }
    if not grounding.numbers(text) <= allowed_numbers:
        return False

    if grounding.amenity_claims(text, all_amenities, prop["amenities"]):
        return False

    for name in other_names:
        if name != prop["name"] and grounding.mentions(text, name):
            return False
    return True


def data_reason(prop):
    """The factual line: only fields straight out of the row."""
    bits = ["{} in {}".format(prop["type"].capitalize(), prop["place"])]
    bits.append("up to {} guest{}".format(prop["max_guests"], "" if prop["max_guests"] == 1 else "s"))
    bits.append("\u20b9{:,} a night".format(prop["price_per_night"]))
    if prop.get("rooms_free") is not None:
        bits.append("{} room{} free".format(
            prop["rooms_free"], "" if prop["rooms_free"] == 1 else "s"))
    if prop["amenities"]:
        bits.append("with " + ", ".join(prop["amenities"][:3]))
    return ", ".join(bits) + "."


def all_amenities_in(db):
    names = set()
    for row in db.execute("SELECT amenities FROM properties").fetchall():
        try:
            names.update(json.loads(row["amenities"] or "[]"))
        except ValueError:
            pass
    return sorted(names)
