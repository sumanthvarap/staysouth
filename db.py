"""Database helpers.

This module owns the SQLite connection, the schema and every query the app
runs. All queries are parameterised: user input is passed as a bound
parameter and never formatted into the SQL string.
"""
import json
import os
import sqlite3

from flask import current_app, g

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

STATES = ["Karnataka", "Kerala", "Tamil Nadu", "Andhra Pradesh"]
TYPES = ["homestay", "resort", "heritage", "hotel", "wellness"]

# Sort keys are looked up in this dict, so the ORDER BY clause is never built
# from raw user input.
SORTS = {
    "recommended": "p.featured DESC, p.price_per_night DESC, p.name ASC",
    "price_low": "p.price_per_night ASC, p.name ASC",
    "price_high": "p.price_per_night DESC, p.name ASC",
    "name": "p.name ASC",
}


# Every card needs one picture, so the first image comes back with the row.
FIRST_IMAGE = ("(SELECT i.path FROM property_images i WHERE i.property_id = p.id "
               "ORDER BY i.position LIMIT 1) AS image")


def connect(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    """One connection per request, reused for the life of that request."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(path):
    conn = connect(path)
    with open(SCHEMA_PATH, "r", encoding="utf-8") as fh:
        conn.executescript(fh.read())
    conn.commit()
    conn.close()


def row_to_property(row):
    prop = dict(row)
    prop["amenities"] = json.loads(prop.get("amenities") or "[]")
    return prop


def get_property(db, slug):
    row = db.execute("SELECT * FROM properties WHERE slug = ?", (slug,)).fetchone()
    return row_to_property(row) if row else None


def get_property_by_id(db, property_id):
    row = db.execute("SELECT * FROM properties WHERE id = ?", (property_id,)).fetchone()
    return row_to_property(row) if row else None


def get_images(db, property_id):
    rows = db.execute(
        "SELECT * FROM property_images WHERE property_id = ? ORDER BY position",
        (property_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def featured_properties(db, limit=6):
    rows = db.execute(
        "SELECT p.*, " + FIRST_IMAGE + " FROM properties p "
        "ORDER BY p.featured DESC, p.price_per_night DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [row_to_property(r) for r in rows]


def state_counts(db):
    rows = db.execute(
        "SELECT state, COUNT(*) AS total, MIN(price_per_night) AS from_price "
        "FROM properties GROUP BY state"
    ).fetchall()
    return {r["state"]: {"total": r["total"], "from_price": r["from_price"]} for r in rows}


def parse_filters(args):
    """Turn query-string values into a dict of clean filters.

    Bad values are dropped instead of raising, so a hand-edited URL still
    returns a sensible page.
    """
    def as_int(value):
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None

    def as_date(value):
        text = (value or "").strip()
        try:
            from datetime import date
            return date.fromisoformat(text)
        except ValueError:
            return None

    state = (args.get("state") or "").strip() or None
    if state not in STATES:
        state = None
    property_type = (args.get("type") or "").strip() or None
    if property_type not in TYPES:
        property_type = None
    sort = (args.get("sort") or "recommended").strip()
    if sort not in SORTS:
        sort = "recommended"

    return {
        "state": state,
        "place": (args.get("place") or "").strip() or None,
        "property_type": property_type,
        "min_price": as_int(args.get("min_price")),
        "max_price": as_int(args.get("max_price")),
        "guests": as_int(args.get("guests")),
        "check_in": as_date(args.get("check_in")),
        "check_out": as_date(args.get("check_out")),
        "sort": sort,
    }


def search(db, state=None, place=None, property_type=None, min_price=None,
           max_price=None, guests=None, sort="recommended", feature_groups=None):
    where, params = ["1 = 1"], []
    if state:
        where.append("p.state = ?")
        params.append(state)
    if property_type:
        where.append("p.type = ?")
        params.append(property_type)
    if min_price is not None:
        where.append("p.price_per_night >= ?")
        params.append(min_price)
    if max_price is not None:
        where.append("p.price_per_night <= ?")
        params.append(max_price)
    if guests:
        where.append("p.max_guests >= ?")
        params.append(guests)
    # Amenities are stored as a JSON array, so each name is a substring match on
    # the quoted value. Case-insensitive in SQLite, which suits "pool"/"Pool".
    # One group per thing the traveller asked for; inside a group the names are
    # alternatives, so "good food" means any one of the food amenities.
    for group in feature_groups or []:
        names = [name for name in group if name]
        if not names:
            continue
        where.append("(" + " OR ".join(["p.amenities LIKE ?"] * len(names)) + ")")
        params.extend('%"{}"%'.format(name) for name in names)
    if place:
        like = "%" + place.lower() + "%"
        where.append(
            "(LOWER(p.place) LIKE ? OR LOWER(p.district) LIKE ? "
            "OR LOWER(p.name) LIKE ? OR LOWER(p.state) LIKE ?)"
        )
        params.extend([like, like, like, like])

    sql = "SELECT p.*, {} FROM properties p WHERE {} ORDER BY {}".format(
        FIRST_IMAGE, " AND ".join(where), SORTS.get(sort, SORTS["recommended"])
    )
    return [row_to_property(r) for r in db.execute(sql, params).fetchall()]


def booked_rooms(db, property_id, check_in, check_out):
    """Rooms already taken for a date range.

    Two stays overlap when one starts before the other ends and ends after the
    other starts, so the comparison is: check_in < wanted_out AND
    check_out > wanted_in.
    """
    row = db.execute(
        "SELECT COALESCE(SUM(rooms), 0) AS booked FROM bookings "
        "WHERE property_id = ? AND status = 'confirmed' "
        "AND check_in < ? AND check_out > ?",
        (property_id, check_out, check_in),
    ).fetchone()
    return row["booked"]


def rooms_free(db, prop, check_in, check_out):
    return max(prop["rooms"] - booked_rooms(db, prop["id"], check_in, check_out), 0)


def with_availability(db, properties, check_in, check_out):
    for prop in properties:
        prop["rooms_free"] = rooms_free(db, prop, check_in, check_out)
    return properties


def get_booking(db, reference):
    row = db.execute(
        "SELECT b.*, p.name AS property_name, p.place, p.district, p.state, p.slug "
        "FROM bookings b JOIN properties p ON p.id = b.property_id "
        "WHERE b.reference = ?",
        (reference,),
    ).fetchone()
    return dict(row) if row else None


def recent_bookings(db, limit=5):
    rows = db.execute(
        "SELECT b.reference, b.check_in, b.nights, p.name AS property_name, p.place "
        "FROM bookings b JOIN properties p ON p.id = b.property_id "
        "ORDER BY b.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
