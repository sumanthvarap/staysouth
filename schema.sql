-- StaySouth schema. SQLite, three data tables plus a small cache for the
-- external APIs (weather and geocoding) so repeat requests stay fast.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS properties (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    slug            TEXT    NOT NULL UNIQUE,
    name            TEXT    NOT NULL,
    type            TEXT    NOT NULL,          -- homestay | resort | heritage | hotel | wellness
    state           TEXT    NOT NULL,
    district        TEXT    NOT NULL,
    place           TEXT    NOT NULL,
    address         TEXT,
    lat             REAL,
    lon             REAL,
    summary         TEXT    NOT NULL,
    description     TEXT    NOT NULL,
    price_per_night INTEGER NOT NULL,          -- INR, the "from" rate
    max_guests      INTEGER NOT NULL DEFAULT 2,
    rooms           INTEGER NOT NULL DEFAULT 1, -- bookable units in this demo
    amenities       TEXT    NOT NULL DEFAULT '[]', -- JSON array of strings
    website         TEXT,
    source_note     TEXT,
    featured        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS property_images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id INTEGER NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
    path        TEXT    NOT NULL,              -- relative to static/
    caption     TEXT,
    credit      TEXT,
    license     TEXT,
    source_url  TEXT,
    position    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bookings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    reference    TEXT    NOT NULL UNIQUE,
    property_id  INTEGER NOT NULL REFERENCES properties(id),
    guest_name   TEXT    NOT NULL,
    guest_email  TEXT    NOT NULL,
    guest_phone  TEXT    NOT NULL,
    check_in     TEXT    NOT NULL,             -- YYYY-MM-DD
    check_out    TEXT    NOT NULL,
    guests       INTEGER NOT NULL,
    rooms        INTEGER NOT NULL,
    nights       INTEGER NOT NULL,
    total_amount INTEGER NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'confirmed',
    notes        TEXT,
    created_at   TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- Availability is a query over this index, not a stored flag.
CREATE INDEX IF NOT EXISTS idx_bookings_property_dates
    ON bookings (property_id, check_in, check_out);

CREATE TABLE IF NOT EXISTS api_cache (
    key        TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    fetched_at INTEGER NOT NULL                -- unix seconds
);

-- Real landmarks per district, used by the day planner. The model is only
-- ever allowed to schedule these; it never supplies a place of its own.
CREATE TABLE IF NOT EXISTS attractions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    district    TEXT    NOT NULL,              -- matches properties.district
    place       TEXT,                          -- NULL means: useful from anywhere in the district
    name        TEXT    NOT NULL,
    kind        TEXT    NOT NULL,              -- viewpoint | waterfall | temple | beach | ...
    blurb       TEXT    NOT NULL,
    approx_km   INTEGER,                       -- rough road distance from the town, NULL when not known
    position    INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_attractions_district
    ON attractions (district, place);

-- One row per conversation with the concierge. The whole conversation (slots,
-- stage, transcript) is one JSON document: a chat is a single object that is
-- read and written as a unit, and SQLite's JSON support means it can still be
-- queried when debugging.
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,              -- cv-xxxxxxxxxx, also the URL
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    stage       TEXT NOT NULL DEFAULT 'start', -- denormalised for debugging only
    state       TEXT NOT NULL DEFAULT '{}'     -- the conversation document
);

CREATE INDEX IF NOT EXISTS idx_conversations_updated
    ON conversations (updated_at);
