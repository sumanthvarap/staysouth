"""JSON API.

The same rules as the HTML pages, exposed as JSON so the front end (and
anything else) can search, check availability, read a forecast and create a
booking without a page reload.
"""
from datetime import date, timedelta

from flask import Blueprint, jsonify, request

import db as database
from services import bookings as booking_service
from services import concierge, conversation
from services import geo, nlsearch, planner, weather
from services.chatview import message_json

api = Blueprint("api", __name__, url_prefix="/api")


def error(message, status=400, fields=None):
    body = {"error": message}
    if fields:
        body["fields"] = fields
    return jsonify(body), status


def property_json(prop):
    return {
        "slug": prop["slug"],
        "name": prop["name"],
        "type": prop["type"],
        "state": prop["state"],
        "district": prop["district"],
        "place": prop["place"],
        "summary": prop["summary"],
        "price_per_night": prop["price_per_night"],
        "max_guests": prop["max_guests"],
        "rooms": prop["rooms"],
        "amenities": prop["amenities"],
        "lat": prop["lat"],
        "lon": prop["lon"],
        "website": prop["website"],
        "rooms_free": prop.get("rooms_free"),
        "url": "/stays/" + prop["slug"],
    }


@api.get("/health")
def health():
    return jsonify({"status": "ok", "properties": database.get_db().execute(
        "SELECT COUNT(*) FROM properties").fetchone()[0]})


@api.get("/properties")
def list_properties():
    conn = database.get_db()
    filters = database.parse_filters(request.args)
    results = database.search(
        conn,
        state=filters["state"],
        place=filters["place"],
        property_type=filters["property_type"],
        min_price=filters["min_price"],
        max_price=filters["max_price"],
        guests=filters["guests"],
        sort=filters["sort"],
    )
    check_in, check_out = filters["check_in"], filters["check_out"]
    if check_in and check_out and check_out > check_in:
        rooms = booking_service.to_int(request.args.get("rooms")) or 1
        database.with_availability(conn, results, check_in.isoformat(), check_out.isoformat())
        results = [p for p in results if p["rooms_free"] >= rooms]
    return jsonify({
        "count": len(results),
        "filters": {
            "state": filters["state"],
            "place": filters["place"],
            "type": filters["property_type"],
            "check_in": check_in.isoformat() if check_in else None,
            "check_out": check_out.isoformat() if check_out else None,
        },
        "results": [property_json(p) for p in results],
    })


@api.get("/properties/<slug>")
def property_detail(slug):
    conn = database.get_db()
    prop = database.get_property(conn, slug)
    if prop is None:
        return error("No stay called '{}'.".format(slug), 404)
    prop["images"] = database.get_images(conn, prop["id"])
    return jsonify(property_json(prop) | {"description": prop["description"],
                                          "images": prop["images"]})


@api.get("/availability")
def availability():
    conn = database.get_db()
    prop = database.get_property(conn, request.args.get("property", ""))
    if prop is None:
        return error("Unknown property.", 404)

    check_in = booking_service.parse_date(request.args.get("check_in"))
    check_out = booking_service.parse_date(request.args.get("check_out"))
    if check_in is None or check_out is None:
        return error("check_in and check_out are required as YYYY-MM-DD.")
    if check_out <= check_in:
        return error("check_out has to be after check_in.")

    rooms = booking_service.to_int(request.args.get("rooms")) or 1
    free = database.rooms_free(conn, prop, check_in.isoformat(), check_out.isoformat())
    nights = (check_out - check_in).days
    money = booking_service.quote(prop, nights, rooms)

    return jsonify({
        "property": prop["slug"],
        "name": prop["name"],
        "check_in": check_in.isoformat(),
        "check_out": check_out.isoformat(),
        "nights": nights,
        "rooms_requested": rooms,
        "rooms_total": prop["rooms"],
        "rooms_free": free,
        "available": free >= rooms,
        "price_per_night": prop["price_per_night"],
        "quote": money,
    })


@api.post("/bookings")
def create_booking():
    conn = database.get_db()
    payload = request.get_json(silent=True) or request.form
    slug = payload.get("property") or payload.get("slug") or ""
    prop = database.get_property(conn, slug)
    if prop is None:
        return error("Unknown property.", 404)

    data, errors = booking_service.validate(prop, payload)
    if errors:
        return error("Some details need fixing.", 400, errors)

    reference, problem = booking_service.create(conn, prop, data)
    if problem:
        return error(problem, 409)

    booking = database.get_booking(conn, reference)
    return jsonify({
        "reference": reference,
        "booking": booking,
        "url": "/booking/" + reference,
    }), 201


@api.get("/bookings/<reference>")
def get_booking(reference):
    booking = database.get_booking(database.get_db(), reference.upper())
    if booking is None:
        return error("No booking with that reference.", 404)
    return jsonify(booking)


@api.get("/weather")
def forecast():
    conn = database.get_db()
    prop = database.get_property(conn, request.args.get("property", ""))
    if prop is None:
        return error("Unknown property.", 404)
    check_in = booking_service.parse_date(request.args.get("check_in")) or date.today()
    check_out = booking_service.parse_date(request.args.get("check_out")) or (check_in + timedelta(days=2))
    if check_out <= check_in:
        check_out = check_in + timedelta(days=1)
    return jsonify(weather.for_stay(conn, prop["lat"], prop["lon"], check_in, check_out))


@api.get("/trip")
def trip_search():
    """The same natural language search the /trip page uses, as JSON."""
    conn = database.get_db()
    query = (request.args.get("q") or "").strip()
    reading = nlsearch.interpret(conn, query, guests=booking_service.to_int(request.args.get("guests")))
    filters = reading["filters"]

    results = database.search(
        conn,
        state=filters["state"],
        place=filters["place"],
        property_type=filters["property_type"],
        min_price=filters["min_price"],
        max_price=filters["max_price"],
        guests=filters["guests"],
        feature_groups=reading["feature_groups"],
    )
    relaxed, relaxed_price = [], None
    if not results and reading["feature_groups"]:
        results = database.search(
            conn,
            state=filters["state"],
            place=filters["place"],
            property_type=filters["property_type"],
            min_price=filters["min_price"],
            max_price=filters["max_price"],
            guests=filters["guests"],
        )
        if results:
            relaxed = reading["features"]
    if not results and (filters["min_price"] or filters["max_price"]):
        results = database.search(
            conn,
            state=filters["state"],
            place=filters["place"],
            property_type=filters["property_type"],
            guests=filters["guests"],
            sort="price_low",
        )
        if results:
            relaxed_price = [filters["min_price"], filters["max_price"]]
            relaxed = []

    return jsonify({
        "query": query,
        "sentence": reading["sentence"],
        "understood": reading["understood"],
        "filters": filters,
        "features": reading["features"],
        "relaxed_features": relaxed,
        "relaxed_price": relaxed_price,
        "source": reading["source"],
        "model": reading["model"],
        "notice": reading["notice"],
        "dropped": reading["dropped"],
        "count": len(results),
        "results": [property_json(p) for p in results[:20]],
    })


@api.get("/plan")
def plan_for_stay():
    """The places near a stay, and the day plan when ?plan=1 asks for one."""
    conn = database.get_db()
    prop = database.get_property(conn, request.args.get("property", ""))
    if prop is None:
        return error("Unknown property.", 404)

    check_in = booking_service.parse_date(request.args.get("check_in")) or date.today()
    check_out = booking_service.parse_date(request.args.get("check_out")) or (check_in + timedelta(days=2))
    if check_out <= check_in:
        check_out = check_in + timedelta(days=1)

    forecast = weather.for_stay(conn, prop["lat"], prop["lon"], check_in, check_out)
    plan = planner.for_stay(conn, prop, check_in, check_out, forecast,
                            generate=request.args.get("plan") == "1")
    return jsonify({
        "property": prop["slug"],
        "name": prop["name"],
        "check_in": check_in.isoformat(),
        "check_out": check_out.isoformat(),
        "plan": plan,
    })


@api.get("/places")
def places():
    query = request.args.get("q", "")
    results = geo.search(database.get_db(), query)
    return jsonify({"query": query, "count": len(results), "results": results})


@api.get("/states")
def states():
    counts = database.state_counts(database.get_db())
    return jsonify({
        "states": [
            {"name": name, "properties": counts.get(name, {}).get("total", 0),
             "from_price": counts.get(name, {}).get("from_price")}
            for name in database.STATES
        ]
    })


# ---------------------------------------------------------------- the concierge

@api.post("/chat")
def chat_turn():
    """One message in, the new messages out. The chat page uses the same call."""
    conn = database.get_db()
    payload = request.get_json(silent=True) or {}
    conv = conversation.load(conn, payload.get("conversation_id"))
    if conv is None:
        conv = conversation.create(conn)

    text = (payload.get("message") or "").strip()
    if not text:
        return error("message is required.")

    before = len(conv["state"]["messages"])
    concierge.respond(conn, conv, text)
    conversation.save(conn, conv)

    return jsonify({
        "conversation_id": conv["id"],
        "messages": [message_json(message, conv) for message in conv["state"]["messages"][before:]],
        "state": conversation.public_state(conv["state"]),
        "url": "/chat/" + conv["id"],
    })


@api.get("/chat/<conversation_id>")
def chat_state(conversation_id):
    conn = database.get_db()
    conv = conversation.load(conn, conversation_id)
    if conv is None:
        return error("No conversation with that id.", 404)
    return jsonify({
        "conversation_id": conv["id"],
        "state": conversation.public_state(conv["state"]),
        "messages": [
            {"role": m["role"], "kind": m["kind"], "text": m.get("text", ""),
             "chips": m.get("chips") or [], "ts": m.get("ts")}
            for m in conv["state"]["messages"]
        ],
    })
