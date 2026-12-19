"""A day-by-day plan for a stay, built from the places that are really near it.

The places come from the `attractions` table, which is seeded data: real
landmarks in that district, with a rough distance from the town. The model
does not know any places of its own. It is given that list and asked to put it
into days, and the answer is rejected if it names anything that was not on the
list, quotes a distance that was not given, or falls back on ratings and
reviews (there are none in this project).

Without an API key there is no plan. The page shows the same list of real
places and says plainly that the model is what writes the schedule.
"""
import re
from datetime import timedelta

from . import ai, cache, grounding

CACHE_TTL = 7 * 24 * 60 * 60
MAX_DAYS = 4
MAX_LENGTH = 240
MIN_PLACES = 2

SYSTEM = (
    "You plan a short stay for a traveller in South India. You use only the places "
    "and facts you are given. You never invent a place, a distance, a rating or a "
    "review. You answer with JSON only."
)


def nearby(db, prop, limit=8):
    """The places recorded for this town and district, nearest first."""
    rows = db.execute(
        "SELECT name, kind, blurb, approx_km FROM attractions "
        "WHERE district = ? AND (place IS NULL OR place = ?) "
        "ORDER BY (place IS NULL), (approx_km IS NULL), approx_km, position",
        (prop["district"], prop["place"]),
    ).fetchall()
    return [dict(row) for row in rows][:limit]


def for_stay(db, prop, check_in, check_out, forecast=None, generate=False):
    """Everything the page needs to show the plan section."""
    places = nearby(db, prop)
    nights = max((check_out - check_in).days, 1)
    days = min(nights, MAX_DAYS)
    model = ai.status()

    result = {
        "state": "off",
        "message": "",
        "intro": "",
        "days": [],
        "places": places,
        "nights": nights,
        "planned_days": days,
        "model": model["model"],
        "generated": False,
    }

    if not places:
        result["state"] = "empty"
        result["message"] = ("No places around {} are recorded yet, so there is nothing "
                             "honest to plan from.".format(prop["place"]))
        return result

    if not model["enabled"]:
        result["message"] = ("The day-by-day plan is written by Gemini. This copy has no API "
                             "key, so here are the real places within reach of {} instead."
                             .format(prop["place"]))
        return result

    if not generate:
        result["message"] = "Ask for a plan and the model will build one from these places."
        return result

    key = "plan:{}:{}:{}:{}:{}".format(prop["slug"], check_in, check_out, days, model["model"])
    cached = cache.get(db, key, CACHE_TTL)
    if cached is not None:
        return cached

    try:
        raw = ai.generate_json(
            prompt(prop, check_in, check_out, days, places, forecast),
            system=SYSTEM,
            temperature=0.5,
            max_output_tokens=900,
        )
    except ai.AIError:
        result["message"] = ("The language model is not available right now, so no plan was "
                             "written. The places below are real and open to you.")
        return result

    accepted = accept(raw, places, days, known_names(db))
    if accepted is None:
        result["message"] = ("The model's answer did not match the places we have, so it was "
                             "not shown. The real places are listed below.")
        return result

    for index, day in enumerate(accepted["days"]):
        day["date"] = (check_in + timedelta(days=index)).isoformat()

    result.update(
        state="model",
        message="",
        intro=accepted.get("intro", ""),
        days=accepted["days"],
        generated=True,
    )
    cache.put(db, key, result)
    return result


def prompt(prop, check_in, check_out, days, places, forecast=None):
    lines = [
        "stay: {} ({}), {}, {} district, {}".format(
            prop["name"], prop["type"], prop["place"], prop["district"], prop["state"]),
        "amenities at the stay: " + (", ".join(prop["amenities"]) or "none listed"),
        "about the stay: " + prop["description"],
        "dates: {} to {} ({} nights)".format(check_in, check_out, (check_out - check_in).days),
    ]

    weather = []
    if forecast and forecast.get("available"):
        for day in forecast.get("days", [])[:6]:
            weather.append("{}: {}, {} to {} degrees, {} mm rain".format(
                day["date"], day["label"], day["min"], day["max"], day["rain_mm"]))
    if weather:
        lines.append("forecast: " + "; ".join(weather))

    place_lines = []
    for place in places:
        distance = "{} km from town".format(place["approx_km"]) if place.get("approx_km") else "in the district"
        place_lines.append("- {} | {} | {} | {}".format(
            place["name"], place["kind"], distance, place["blurb"]))

    return """Plan a {days}-day stay at the following property.

{facts}

Places you may use, and nothing else:

{places}

Write a plan for {days} day(s). For each day give a morning, an afternoon and
an evening, in one sentence each.

Rules:
- Use only the places in the list. Do not invent a place, a restaurant, a
  guide or a festival.
- Do not give a distance unless it is in the list, and if you do, quote it as
  written.
- No ratings, reviews, awards or "must-see" claims.
- Keep the first day lighter, and keep a rainy day close to the stay.
- The stay's own amenities can fill a slow morning or evening.
- Write like a friend who knows the area, not like a brochure. No exclamation
  marks.

Return JSON: {{"intro": "one sentence", "days": [{{"morning": "...",
"afternoon": "...", "evening": "..."}}]}}""".format(
        days=days, facts="\n".join(lines), places="\n".join(place_lines)
    )


def accept(raw, places, days, known):
    """Validate the model's plan, and attach the real dates."""
    if not isinstance(raw, dict):
        return None
    raw_days = raw.get("days")
    if not isinstance(raw_days, list) or not raw_days:
        return None
    raw_days = raw_days[:days]

    names = {place["name"] for place in places}
    allowed_km = {place["approx_km"] for place in places if place.get("approx_km")}
    mentioned = set()

    cleaned = []
    for index, day in enumerate(raw_days):
        if not isinstance(day, dict):
            return None
        parts = {}
        for slot in ("morning", "afternoon", "evening"):
            text = str(day.get(slot) or "").strip()
            if len(text) > MAX_LENGTH:
                return None
            if text and grounding.forbidden_hits(text):
                return None
            parts[slot] = text
        if sum(1 for text in parts.values() if text) < 2:
            return None
        for text in parts.values():
            for name in names:
                if grounding.mentions(text, name):
                    mentioned.add(name)
        if not distances_ok(parts.values(), allowed_km):
            return None
        cleaned.append(parts)

    if not cleaned:
        return None

    for text in [raw.get("intro") or ""] + [t for day in cleaned for t in day.values()]:
        for name in known:
            if name not in names and grounding.mentions(text, name):
                return None

    if len(mentioned) < min(MIN_PLACES, len(names)):
        return None

    intro = str(raw.get("intro") or "").strip()
    if len(intro) > 200 or grounding.forbidden_hits(intro):
        intro = ""

    return {"intro": intro, "days": cleaned}


def distances_ok(texts, allowed_km):
    """Any "N km" in the text has to be a distance we gave the model."""
    for text in texts:
        for match in re.finditer(r"(\d[\d,]*)\s*(?:km|kilometres|kilometers)", text, re.I):
            value = int(match.group(1).replace(",", ""))
            if value not in allowed_km:
                return False
    return True


def known_names(db):
    return [row["name"] for row in db.execute("SELECT name FROM attractions").fetchall()]


# ------------------------------------------------------- without the model

def rules_plan(db, prop, check_in, check_out, places=None):
    """A plan built by the app from the same real places, with no model.

    This is what runs when there is no API key or the model is unreachable, so
    the conversation can still finish the job. Nothing here is written by a
    language model: each line is the name and the one-line note that the
    `attractions` table already holds, laid out by distance. The message says
    so, so nobody mistakes it for the model's work.
    """
    places = nearby(db, prop) if places is None else places
    nights = max((check_out - check_in).days, 1)
    days = min(nights, MAX_DAYS)

    if not places:
        return {
            "state": "empty",
            "message": ("No places around {} are recorded yet, so there is nothing "
                        "honest to plan from.".format(prop["place"])),
            "intro": "", "days": [], "places": [], "nights": nights,
            "planned_days": days, "generated": False, "model": None,
        }

    queue = list(places)
    built = []
    for index in range(days):
        day = {}
        for slot in ("morning", "afternoon", "evening"):
            if queue:
                place = queue.pop(0)
                distance = ""
                if place.get("approx_km"):
                    distance = " ({} km from town)".format(place["approx_km"])
                day[slot] = "{} \u2014 {}{}".format(place["name"], place["blurb"], distance)
            elif slot == "evening":
                day[slot] = "An evening at the stay, {}.".format(prop["name"])
        day["date"] = (check_in + timedelta(days=index)).isoformat()
        built.append(day)

    return {
        "state": "rules",
        "message": "",
        "intro": ("{} day{} around {}, laid out by distance from the {} real places "
                  "this site has for the area.".format(days, "" if days == 1 else "s",
                                                       prop["place"], len(places))),
        "days": built,
        "places": places,
        "nights": nights,
        "planned_days": days,
        "generated": False,
        "model": None,
    }
