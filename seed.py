"""Build or refresh the demo database.

    python seed.py           create the database and add any missing properties
    python seed.py --reset   wipe everything, including bookings, and reload

Run it once after cloning; app.py also creates empty tables on first start.
"""
import argparse
import json
import os

import attractions_data
import db
import seed_data

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PATH = os.path.join(BASE_DIR, "instance", "stays.db")


def load(conn, reset=False):
    if reset:
        conn.executescript(
            "DROP TABLE IF EXISTS bookings;"
            "DROP TABLE IF EXISTS property_images;"
            "DROP TABLE IF EXISTS properties;"
            "DROP TABLE IF EXISTS attractions;"
            "DROP TABLE IF EXISTS api_cache;"
        )
        with open(db.SCHEMA_PATH, "r", encoding="utf-8") as fh:
            conn.executescript(fh.read())

    added = 0
    spots = 0
    for prop in seed_data.PROPERTIES:
        existing = conn.execute(
            "SELECT id FROM properties WHERE slug = ?", (prop["slug"],)
        ).fetchone()
        if existing:
            continue
        cursor = conn.execute(
            "INSERT INTO properties (slug, name, type, state, district, place, address, lat, lon, "
            "summary, description, price_per_night, max_guests, rooms, amenities, website, "
            "source_note, featured) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                prop["slug"], prop["name"], prop["type"], prop["state"], prop["district"],
                prop["place"], prop["address"], prop["lat"], prop["lon"], prop["summary"],
                prop["description"], prop["price_per_night"], prop["max_guests"], prop["rooms"],
                json.dumps(prop["amenities"]), prop["website"], prop["source_note"],
                prop["featured"],
            ),
        )
        property_id = cursor.lastrowid
        for image in prop["images"]:
            conn.execute(
                "INSERT INTO property_images (property_id, path, caption, credit, license, "
                "source_url, position) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (property_id, image["path"], image["caption"], image["credit"],
                 image["license"], image["source_url"], image["position"]),
            )
        added += 1
    for position, spot in enumerate(attractions_data.ATTRACTIONS):
        existing = conn.execute(
            "SELECT id FROM attractions WHERE district = ? AND name = ?",
            (spot["district"], spot["name"]),
        ).fetchone()
        if existing:
            continue
        conn.execute(
            "INSERT INTO attractions (district, place, name, kind, blurb, approx_km, position) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (spot["district"], spot["place"], spot["name"], spot["kind"], spot["blurb"],
             spot["approx_km"], position),
        )
        spots += 1

    conn.commit()
    return added, spots


def main():
    parser = argparse.ArgumentParser(description="Load the StaySouth demo data.")
    parser.add_argument("--reset", action="store_true", help="delete existing data first")
    parser.add_argument("--db", default=os.environ.get("DATABASE_PATH", DEFAULT_PATH))
    args = parser.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.db)), exist_ok=True)
    db.init_db(args.db)
    conn = db.connect(args.db)
    added, spots = load(conn, reset=args.reset)
    total = conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
    nearby = conn.execute("SELECT COUNT(*) FROM attractions").fetchone()[0]
    booked = conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
    conn.close()
    print("database: {}".format(args.db))
    print("properties added: {} ({} in total)".format(added, total))
    print("places to visit added: {} ({} in total)".format(spots, nearby))
    print("bookings kept: {}".format(booked))


if __name__ == "__main__":
    main()
