"""StaySouth - a homestay and resort booking demo for South India.

Run it with:  python app.py    (then open http://127.0.0.1:5000)
"""
import os
import secrets
from datetime import date, timedelta

from flask import (Flask, Blueprint, abort, jsonify, redirect, render_template,
                   request, session, url_for)

import db as database
from api import api
from services import ai, concierge, conversation, demo, env, nlsearch, planner, reasons
from services.chatview import message_json
from services import bookings as booking_service
from services import weather
from services.format import inr, nice_date, short_date

# Read .env before anything asks for a key.
env.load()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")

pages = Blueprint("pages", __name__)


# ---------------------------------------------------------------- helpers

def chat_owner():
    """A token for this browser.

    In demo mode a conversation belongs to the browser that started it, so a
    link to someone else's chat opens an explanation instead of their
    transcript.
    """
    token = session.get("chat_owner")
    if not token:
        token = secrets.token_urlsafe(16)
        session["chat_owner"] = token
    return token


def owned(conv):
    """Chats made before this existed have no owner and stay readable."""
    owner = conv["state"].get("owner")
    return not owner or owner == chat_owner()


def map_embed(prop):
    """OpenStreetMap embed needs no key; Google is used only if a key is set."""
    key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if key and prop.get("lat") and prop.get("lon"):
        return (
            "https://www.google.com/maps/embed/v1/place?key={}&q={},{}&zoom=13".format(
                key, prop["lat"], prop["lon"]
            )
        )
    lat, lon = prop["lat"], prop["lon"]
    d = 0.02
    bbox = "{},{},{},{}".format(lon - d, lat - d * 0.7, lon + d, lat + d * 0.7)
    return (
        "https://www.openstreetmap.org/export/embed.html?bbox={}&layer=mapnik"
        "&marker={},{}".format(bbox, lat, lon)
    )


def default_dates():
    start = date.today() + timedelta(days=7)
    return start, start + timedelta(days=2)


def to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_dates(args):
    check_in = booking_service.parse_date(args.get("check_in"))
    check_out = booking_service.parse_date(args.get("check_out"))
    if check_in is None or check_out is None or check_out <= check_in:
        return None, None
    return check_in, check_out


# ------------------------------------------------------------------ the concierge

def wants_json():
    best = request.accept_mimetypes.best
    return (request.args.get("format") == "json"
            or (best == "application/json"
                and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]))


@pages.get("/")
def home():
    """The chat is the front door: land on a conversation, not a form."""
    conn = database.get_db()
    conv_id = session.get("conversation_id")
    if conv_id and conversation.exists(conn, conv_id):
        return redirect(url_for("pages.chat", conversation_id=conv_id))
    conv = conversation.create(conn, owner=chat_owner())
    session["conversation_id"] = conv["id"]
    return redirect(url_for("pages.chat", conversation_id=conv["id"]))


@pages.get("/chat/new")
def chat_new():
    conn = database.get_db()
    conv = conversation.create(conn, owner=chat_owner())
    session["conversation_id"] = conv["id"]
    return redirect(url_for("pages.chat", conversation_id=conv["id"]))


@pages.get("/chat/<conversation_id>")
def chat(conversation_id):
    conn = database.get_db()
    conv = conversation.load(conn, conversation_id)
    if conv is None:
        abort(404)
    if not owned(conv):
        return render_template("chat_not_owned.html"), 403
    session["conversation_id"] = conv["id"]
    return render_template(
        "chat.html",
        conv=conv,
        messages=conv["state"]["messages"],
        state=conversation.public_state(conv["state"]),
        ai_status=ai.status(),
    )


@pages.post("/chat/<conversation_id>")
def chat_post(conversation_id):
    conn = database.get_db()
    conv = conversation.load(conn, conversation_id)
    if conv is None:
        abort(404)
    if not owned(conv):
        abort(403)

    payload = request.get_json(silent=True) or {}
    text = (request.form.get("message") or payload.get("message") or "").strip()
    before = len(conv["state"]["messages"])
    if text:
        concierge.respond(conn, conv, text)
        conversation.save(conn, conv)

    if wants_json():
        new = conv["state"]["messages"][before:]
        return jsonify({
            "conversation_id": conv["id"],
            "messages": [message_json(message, conv) for message in new],
            "state": conversation.public_state(conv["state"]),
        })
    return redirect(url_for("pages.chat", conversation_id=conv["id"], _anchor="latest"))


@pages.post("/chat/<conversation_id>/reset")
def chat_reset(conversation_id):
    conn = database.get_db()
    conv = conversation.load(conn, conversation_id)
    if conv is None:
        abort(404)
    if not owned(conv):
        abort(403)
    conversation.reset(conv)
    conversation.save(conn, conv)
    return redirect(url_for("pages.chat", conversation_id=conv["id"]))


# ------------------------------------------------------------------ pages

@pages.get("/browse")
def browse():
    """The filter-and-form version of the site, kept as a fallback."""
    conn = database.get_db()
    featured = database.featured_properties(conn, limit=6)
    check_in, check_out = default_dates()
    return render_template(
        "index.html",
        featured=featured,
        counts=database.state_counts(conn),
        states=database.STATES,
        types=database.TYPES,
        check_in=check_in.isoformat(),
        check_out=check_out.isoformat(),
        recent=database.recent_bookings(conn, limit=3),
        ai_status=ai.status(),
    )


@pages.get("/search")
def search():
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
    check_in, check_out = parse_dates(request.args)
    if check_in and check_out:
        database.with_availability(conn, results, check_in.isoformat(), check_out.isoformat())
        results = [p for p in results if p["rooms_free"] >= 1]

    return render_template(
        "search.html",
        results=results,
        filters=filters,
        states=database.STATES,
        types=database.TYPES,
        check_in=request.args.get("check_in", ""),
        check_out=request.args.get("check_out", ""),
        guests=request.args.get("guests", ""),
        sort=filters["sort"],
        total=len(results),
    )


@pages.get("/trip")
def trip():
    """Natural language search: a sentence in, real filters and real results out."""
    conn = database.get_db()
    query = (request.args.get("q") or "").strip()
    reading = nlsearch.interpret(conn, query, guests=to_int(request.args.get("guests")))
    filters = reading["filters"]
    check_in, check_out = parse_dates(request.args)

    def run(groups=None, prices=True):
        return database.search(
            conn,
            state=filters["state"],
            place=filters["place"],
            property_type=filters["property_type"],
            min_price=filters["min_price"] if prices else None,
            max_price=filters["max_price"] if prices else None,
            guests=filters["guests"],
            feature_groups=groups,
            sort="price_low" if not prices else "recommended",
        )

    results = run(reading["feature_groups"])
    relaxed, relaxed_price = [], None
    if not results and reading["feature_groups"]:
        results = run()
        if results:
            relaxed = reading["features"]
    if not results and (filters["min_price"] or filters["max_price"]):
        results = run(None, prices=False)
        if results:
            relaxed_price = (filters["min_price"], filters["max_price"])
            relaxed = []

    if check_in and check_out:
        database.with_availability(conn, results, check_in.isoformat(), check_out.isoformat())
        results = [p for p in results if p["rooms_free"] >= 1]

    reasons.for_results(conn, query, results[:3], check_in, check_out)

    return render_template(
        "trip.html",
        reading=reading,
        filters=filters,
        results=results,
        total=len(results),
        relaxed=relaxed,
        relaxed_price=relaxed_price,
        check_in=check_in.isoformat() if check_in else "",
        check_out=check_out.isoformat() if check_out else "",
        guests=request.args.get("guests", ""),
        states=database.STATES,
        types=database.TYPES,
        ai_status=ai.status(),
    )


@pages.get("/stays/<slug>")
def stay(slug):
    conn = database.get_db()
    prop = database.get_property(conn, slug)
    if prop is None:
        abort(404)

    check_in, check_out = parse_dates(request.args)
    if check_in is None:
        check_in, check_out = default_dates()

    forecast = weather.for_stay(conn, prop["lat"], prop["lon"], check_in, check_out)

    return render_template(
        "property.html",
        p=prop,
        images=database.get_images(conn, prop["id"]),
        map_src=map_embed(prop),
        check_in=check_in.isoformat(),
        check_out=check_out.isoformat(),
        nights=(check_out - check_in).days,
        rooms_free=database.rooms_free(conn, prop, check_in.isoformat(), check_out.isoformat()),
        forecast=forecast,
        plan=planner.for_stay(conn, prop, check_in, check_out, forecast,
                              generate=request.args.get("plan") == "1"),
        form={},
        errors={},
    )


@pages.post("/stays/<slug>/book")
def book(slug):
    conn = database.get_db()
    prop = database.get_property(conn, slug)
    if prop is None:
        abort(404)

    data, errors = booking_service.validate(prop, request.form)
    if not errors:
        reference, problem = booking_service.create(conn, prop, data)
        if problem:
            errors = {"form": problem}
        else:
            return redirect(url_for("pages.booking", reference=reference))

    check_in, check_out = parse_dates(request.form)
    if check_in is None:
        check_in, check_out = default_dates()

    forecast = weather.for_stay(conn, prop["lat"], prop["lon"], check_in, check_out)

    return render_template(
        "property.html",
        p=prop,
        images=database.get_images(conn, prop["id"]),
        map_src=map_embed(prop),
        check_in=check_in.isoformat(),
        check_out=check_out.isoformat(),
        nights=(check_out - check_in).days,
        rooms_free=database.rooms_free(conn, prop, check_in.isoformat(), check_out.isoformat()),
        forecast=forecast,
        plan=planner.for_stay(conn, prop, check_in, check_out, forecast, generate=False),
        form=request.form,
        errors=errors,
    ), 409 if "form" in errors else 400


@pages.get("/booking/<reference>")
def booking(reference):
    record = database.get_booking(database.get_db(), reference.upper())
    if record is None:
        abort(404)
    return render_template("booking.html", b=record)


@pages.get("/find-booking")
def find_booking():
    return render_template("find_booking.html", reference="", error=None)


@pages.post("/find-booking")
def find_booking_post():
    reference = (request.form.get("reference") or "").strip().upper()
    if not reference:
        return render_template(
            "find_booking.html", reference="",
            error="Enter the reference from your confirmation."
        ), 400
    record = database.get_booking(database.get_db(), reference)
    if record is None:
        return render_template(
            "find_booking.html", reference=reference,
            error="No booking found for {}. Check the reference and try again.".format(reference),
        ), 404
    return redirect(url_for("pages.booking", reference=record["reference"]))


@pages.get("/credits")
def credits():
    conn = database.get_db()
    rows = conn.execute(
        "SELECT i.*, p.name AS property_name, p.slug FROM property_images i "
        "JOIN properties p ON p.id = i.property_id ORDER BY p.name, i.position"
    ).fetchall()
    return render_template("credits.html", rows=[dict(r) for r in rows])


# ------------------------------------------------------------- app factory

def create_app():
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-key-change-me"),
        DATABASE=os.environ.get("DATABASE_PATH", os.path.join(INSTANCE_DIR, "stays.db")),
    )
    os.makedirs(os.path.dirname(os.path.abspath(app.config["DATABASE"])), exist_ok=True)
    database.init_db(app.config["DATABASE"])

    app.jinja_env.filters["inr"] = inr
    app.jinja_env.filters["nice_date"] = nice_date
    app.jinja_env.filters["short_date"] = short_date
    app.teardown_appcontext(database.close_db)

    @app.context_processor
    def inject_demo_mode():
        return {"demo_mode": demo.enabled()}
    app.register_blueprint(pages)
    app.register_blueprint(api)

    @app.errorhandler(404)
    def not_found(err):
        return render_template("404.html"), 404

    @app.errorhandler(500)
    def server_error(err):
        return render_template("404.html", message="Something broke on our side."), 500

    return app


app = create_app()


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", 5000)),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
    )
