"""Validation and creation of bookings.

The same functions serve the HTML form and the JSON API, so the rules live in
one place: dates in the future, check-out after check-in, guests within the
property's limit, and never more rooms than are actually free.
"""
import re
import secrets
import sqlite3
from datetime import date

from . import demo

MAX_NIGHTS = 30
MAX_ROOMS = 3
SERVICE_FEE_RATE = 0.02
REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def parse_date(value):
    try:
        return date.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        return None


def to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def quote(prop, nights, rooms):
    nightly = prop["price_per_night"] * nights * rooms
    fee = round(nightly * SERVICE_FEE_RATE)
    return {"nightly_total": nightly, "service_fee": fee, "total": nightly + fee}


def validate(prop, form):
    """Return (clean_data, errors). errors is empty when the booking is valid."""
    errors = {}
    today = date.today()

    check_in = parse_date(form.get("check_in"))
    check_out = parse_date(form.get("check_out"))
    if check_in is None:
        errors["check_in"] = "Pick a check-in date."
    elif check_in < today:
        errors["check_in"] = "Check-in cannot be in the past."

    if check_out is None:
        errors["check_out"] = "Pick a check-out date."
    elif check_in and check_out <= check_in:
        errors["check_out"] = "Check-out has to be after check-in."
    elif check_in and (check_out - check_in).days > MAX_NIGHTS:
        errors["check_out"] = "This demo caps a stay at {} nights.".format(MAX_NIGHTS)

    guests = to_int(form.get("guests"))
    if guests is None or guests < 1:
        errors["guests"] = "How many people are staying?"
    elif guests > prop["max_guests"]:
        errors["guests"] = "This stay takes up to {} guests.".format(prop["max_guests"])

    rooms = to_int(form.get("rooms")) or 1
    if rooms < 1 or rooms > MAX_ROOMS:
        errors["rooms"] = "Choose between 1 and {} rooms.".format(MAX_ROOMS)
    elif rooms > prop["rooms"]:
        errors["rooms"] = "This stay does not have that many rooms."

    if demo.enabled():
        # The public demo never keeps a real person's contact details: the
        # booking is written under a placeholder and the notes box is dropped,
        # whatever was typed into it.
        placeholder = demo.guest()
        name = placeholder["guest_name"]
        email = placeholder["guest_email"]
        phone = placeholder["guest_phone"]
        notes = ""
    else:
        name = (form.get("guest_name") or "").strip()
        if len(name) < 2:
            errors["guest_name"] = "Enter the name the booking is for."

        email = (form.get("guest_email") or "").strip()
        if not EMAIL_RE.match(email):
            errors["guest_email"] = "Enter an email we can send the confirmation to."

        phone = (form.get("guest_phone") or "").strip()
        if not 7 <= len(re.sub(r"\D", "", phone)) <= 15:
            errors["guest_phone"] = "Enter a phone number with 7 to 15 digits."

        notes = (form.get("notes") or "").strip()[:500]

    if errors:
        return None, errors

    nights = (check_out - check_in).days
    money = quote(prop, nights, rooms)
    data = {
        "check_in": check_in.isoformat(),
        "check_out": check_out.isoformat(),
        "guests": guests,
        "rooms": rooms,
        "nights": nights,
        "guest_name": name,
        "guest_email": email,
        "guest_phone": phone,
        "notes": notes,
        "nightly_total": money["nightly_total"],
        "service_fee": money["service_fee"],
        "total_amount": money["total"],
    }
    return data, {}


def make_reference():
    return "SS-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))


def create(db, prop, data):
    """Insert the booking, refusing to oversell the property.

    BEGIN IMMEDIATE takes the write lock before the availability check, so two
    people booking the last room at the same moment cannot both succeed.
    """
    if db.in_transaction:
        db.commit()
    db.execute("BEGIN IMMEDIATE")
    try:
        booked = db.execute(
            "SELECT COALESCE(SUM(rooms), 0) AS booked FROM bookings "
            "WHERE property_id = ? AND status = 'confirmed' "
            "AND check_in < ? AND check_out > ?",
            (prop["id"], data["check_out"], data["check_in"]),
        ).fetchone()["booked"]

        if booked + data["rooms"] > prop["rooms"]:
            db.execute("ROLLBACK")
            return None, "Those dates were taken while you were filling the form. Try fewer rooms or another date."

        for _ in range(5):
            reference = make_reference()
            try:
                db.execute(
                    "INSERT INTO bookings (reference, property_id, guest_name, guest_email, "
                    "guest_phone, check_in, check_out, guests, rooms, nights, total_amount, notes) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (reference, prop["id"], data["guest_name"], data["guest_email"],
                     data["guest_phone"], data["check_in"], data["check_out"], data["guests"],
                     data["rooms"], data["nights"], data["total_amount"], data["notes"]),
                )
                db.execute("COMMIT")
                return reference, None
            except sqlite3.IntegrityError:
                continue

        db.execute("ROLLBACK")
        return None, "Could not create a booking reference. Please try again."
    except Exception:
        db.execute("ROLLBACK")
        raise
