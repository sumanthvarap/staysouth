"""Tests for the AI layer.

    python -m unittest discover -s tests

No API key and no real network: the Gemini calls are pointed at a small HTTP
server started inside the test, so the request the app builds and the JSON it
parses are both exercised for real. The rest is about what the app refuses:
filters that are not in the data, reasons that claim an amenity the property
does not have, and plans that name a place nobody gave the model.
"""
import json
import os
import tempfile
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import db as database
import seed
from services import ai, nlsearch, planner, reasons

DB_PATH = os.path.join(tempfile.mkdtemp(), "test.db")


def setUpModule():
    database.init_db(DB_PATH)
    conn = database.connect(DB_PATH)
    seed.load(conn)
    conn.close()


def connect():
    return database.connect(DB_PATH)


class FakeGemini:
    """A stand-in for the Gemini endpoint that records what it was sent."""

    reply = {}
    status = 200
    requests = []
    server = None
    thread = None

    @classmethod
    def start(cls):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                FakeGemini.requests.append({
                    "path": self.path,
                    "key": self.headers.get("x-goog-api-key"),
                    "body": body,
                })
                text = json.dumps(FakeGemini.reply)
                payload = json.dumps({
                    "candidates": [{"content": {"parts": [{"text": text}]}}]
                }).encode("utf-8")
                self.send_response(FakeGemini.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        return "http://127.0.0.1:{}".format(cls.server.server_address[1])

    @classmethod
    def stop(cls):
        if cls.server:
            cls.server.shutdown()
            cls.server.server_close()


def use_model(reply, status=200):
    """Point the app at the fake endpoint and say what it should answer."""
    os.environ["GEMINI_API_KEY"] = "test-key"
    os.environ["GEMINI_API_BASE"] = FAKE_BASE
    FakeGemini.reply = reply
    FakeGemini.status = status
    FakeGemini.requests = []


def use_no_model():
    os.environ.pop("GEMINI_API_KEY", None)
    os.environ.pop("GEMINI_API_BASE", None)


FAKE_BASE = ""


class FakeServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FAKE_BASE
        FAKE_BASE = FakeGemini.start()

    @classmethod
    def tearDownClass(cls):
        FakeGemini.stop()
        use_no_model()


class RulesTests(FakeServerTests):
    def setUp(self):
        use_no_model()
        self.conn = connect()
        self.vocab = nlsearch.vocabulary(self.conn)

    def tearDown(self):
        self.conn.close()

    def parse(self, text):
        return nlsearch.parse_rules(text, self.vocab)

    def test_state_place_type_and_budget(self):
        filters, groups = self.parse("a quiet homestay near Munnar in Kerala under 15000 for two")
        self.assertEqual(filters["state"], "Kerala")
        self.assertEqual(filters["place"], "Munnar")
        self.assertEqual(filters["property_type"], "homestay")
        self.assertEqual(filters["max_price"], 15000)
        self.assertEqual(filters["guests"], 2)

    def test_coorg_is_kodagu(self):
        filters, _ = self.parse("cheap homestay in coorg")
        self.assertEqual(filters["place"], "Kodagu")
        self.assertEqual(filters["max_price"], 6000)

    def test_range_and_short_units(self):
        filters, _ = self.parse("resort between 8k and 20k a night")
        self.assertEqual((filters["min_price"], filters["max_price"]), (8000, 20000))

    def test_features_become_groups(self):
        _, groups = self.parse("resort with a pool and good food")
        self.assertIn(["Pool"], groups)
        food = [group for group in groups if "Restaurant" in group]
        self.assertEqual(len(food), 1)
        self.assertIn("Home-cooked meals", food[0])

    def test_a_place_that_does_not_exist_is_not_guessed(self):
        filters, _ = self.parse("beach resort in goa")
        self.assertIsNone(filters["place"])
        self.assertEqual(filters["property_type"], "resort")

    def test_empty_query(self):
        reading = nlsearch.interpret(self.conn, "")
        self.assertEqual(reading["source"], "rules")
        self.assertIn("Nothing specific", reading["sentence"])


class ModelFilterTests(FakeServerTests):
    def setUp(self):
        self.conn = connect()
        self.vocab = nlsearch.vocabulary(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_unknown_values_are_dropped(self):
        filters, groups, dropped = nlsearch.clean_model({
            "state": "Karnataka",
            "place": "Atlantis",
            "property_type": "castle",
            "min_price": None,
            "max_price": "9000",
            "guests": 2,
            "features": ["Pool", "Helipad"],
        }, self.vocab)
        self.assertEqual(filters["state"], "Karnataka")
        self.assertIsNone(filters["place"])
        self.assertIsNone(filters["property_type"])
        self.assertEqual(filters["max_price"], 9000)
        self.assertEqual(groups, [["Pool"]])
        self.assertTrue(any("Atlantis" in item for item in dropped))
        self.assertTrue(any("Helipad" in item for item in dropped))

    def test_nonsense_guests_are_dropped(self):
        filters, _, _ = nlsearch.clean_model({"guests": 99}, self.vocab)
        self.assertIsNone(filters["guests"])

    def test_interpret_uses_the_model_and_caches_it(self):
        use_model({
            "state": "Kerala", "place": "Munnar", "property_type": "homestay",
            "min_price": None, "max_price": 15000, "guests": 2,
            "features": ["Breakfast"],
        })
        first = nlsearch.interpret(self.conn, "a homestay in munnar with breakfast")
        self.assertEqual(first["source"], "model")
        self.assertEqual(first["filters"]["place"], "Munnar")
        self.assertEqual(first["filters"]["max_price"], 15000)
        self.assertEqual(first["feature_groups"], [["Breakfast"]])

        sent = FakeGemini.requests[0]
        self.assertIn(":generateContent", sent["path"])
        self.assertEqual(sent["key"], "test-key")
        self.assertIn("Munnar", json.dumps(sent["body"]))

        before = len(FakeGemini.requests)
        second = nlsearch.interpret(self.conn, "a homestay in munnar with breakfast")
        self.assertEqual(second["sentence"], first["sentence"])
        self.assertEqual(len(FakeGemini.requests), before, "the second read should come from the cache")

    def test_model_failure_falls_back_to_keywords(self):
        use_model({}, status=500)
        reading = nlsearch.interpret(self.conn, "heritage stay in tamil nadu for 3")
        self.assertEqual(reading["source"], "rules")
        self.assertEqual(reading["filters"]["property_type"], "heritage")
        self.assertEqual(reading["filters"]["guests"], 3)
        self.assertIn("keyword", reading["notice"].lower())

    def test_no_key_says_so(self):
        use_no_model()
        reading = nlsearch.interpret(self.conn, "resort in kerala with a pool")
        self.assertEqual(reading["source"], "rules")
        self.assertIn("keyword matching", reading["notice"].lower())


class ReasonTests(FakeServerTests):
    def setUp(self):
        self.conn = connect()
        self.prop = database.get_property(self.conn, "windermere-estate")
        self.amenities = reasons.all_amenities_in(self.conn)
        self.names = [row["name"] for row in self.conn.execute("SELECT name FROM properties")]

    def tearDown(self):
        self.conn.close()

    def accepts(self, text):
        return reasons.accepts(text, self.prop, self.amenities, self.names)

    def test_facts_only_sentence_is_accepted(self):
        self.assertTrue(self.accepts(
            "A homestay in Munnar for up to 3 guests, \u20b911,000 a night, with breakfast."))

    def test_invented_amenity_is_rejected(self):
        self.assertFalse(self.accepts("A homestay in Munnar with a pool and a spa."))

    def test_invented_price_is_rejected(self):
        self.assertFalse(self.accepts("A homestay in Munnar at \u20b99,000 a night."))

    def test_distance_is_rejected(self):
        self.assertFalse(self.accepts("Ten minutes from the tea museum, with breakfast."))

    def test_another_property_is_rejected(self):
        self.assertFalse(self.accepts("Like The Tamara Coorg, but in Munnar."))

    def test_fallback_line_is_built_from_the_row(self):
        line = reasons.data_reason(self.prop)
        self.assertIn("Munnar", line)
        self.assertIn("11,000", line)

    def test_model_line_replaces_the_fallback_only_when_it_passes(self):
        use_model({"reasons": [
            {"slug": "windermere-estate", "text": "Breakfast, plantation walks and 3 rooms."},
        ]})
        props = [dict(self.prop)]
        reasons.for_results(self.conn, "quiet homestay in munnar", props)
        self.assertEqual(props[0]["reason_source"], "model")

        use_model({"reasons": [
            {"slug": "windermere-estate", "text": "A pool and a spa, 5 minutes from town."},
        ]})
        props = [dict(self.prop)]
        reasons.for_results(self.conn, "quiet homestay in munnar", props)
        self.assertEqual(props[0]["reason_source"], "data")
        self.assertIn("11,000", props[0]["reason"])


class PlannerTests(FakeServerTests):
    def setUp(self):
        self.conn = connect()
        self.prop = database.get_property(self.conn, "windermere-estate")
        self.check_in = date(2027, 1, 10)
        self.check_out = date(2027, 1, 13)
        # Plans are cached per stay and dates, so start each test with a clean one.
        self.conn.execute("DELETE FROM api_cache")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_without_a_key_there_is_no_plan_but_real_places(self):
        use_no_model()
        plan = planner.for_stay(self.conn, self.prop, self.check_in, self.check_out)
        self.assertEqual(plan["state"], "off")
        self.assertEqual(plan["days"], [])
        self.assertGreaterEqual(len(plan["places"]), 2)
        self.assertIn("without a key", plan["message"].lower())

    def test_a_good_plan_is_accepted_and_dated(self):
        use_model({
            "intro": "Two slow days in the tea country.",
            "days": [
                {"morning": "Breakfast at the estate, then the garden.",
                 "afternoon": "Eravikulam National Park, entry by park bus.",
                 "evening": "Tea on the verandah."},
                {"morning": "KDHP Tea Museum on the Munnar road.",
                 "afternoon": "Mattupetty Dam for the boats.",
                 "evening": "Back before dark."},
            ],
        })
        plan = planner.for_stay(self.conn, self.prop, self.check_in, self.check_out, generate=True)
        self.assertEqual(plan["state"], "model")
        self.assertEqual(len(plan["days"]), 2)
        self.assertEqual(plan["days"][0]["date"], "2027-01-10")
        self.assertEqual(plan["days"][1]["date"], "2027-01-11")

    def test_a_plan_that_names_somewhere_else_is_rejected(self):
        use_model({
            "intro": "Two days.",
            "days": [
                {"morning": "Eravikulam National Park.",
                 "afternoon": "Kodaikanal Lake in the afternoon.",
                 "evening": "Dinner."},
                {"morning": "Mattupetty Dam.", "afternoon": "Tea.", "evening": "Rest."},
            ],
        })
        plan = planner.for_stay(self.conn, self.prop, self.check_in, self.check_out, generate=True)
        self.assertEqual(plan["state"], "off")
        self.assertIn("did not match", plan["message"])

    def test_an_invented_distance_is_rejected(self):
        use_model({
            "intro": "Two days.",
            "days": [
                {"morning": "Eravikulam National Park, 3 km up the road.",
                 "afternoon": "Mattupetty Dam.", "evening": "Tea."},
                {"morning": "KDHP Tea Museum.", "afternoon": "Rest.", "evening": "Rest."},
            ],
        })
        plan = planner.for_stay(self.conn, self.prop, self.check_in, self.check_out, generate=True)
        self.assertEqual(plan["state"], "off")

    def test_generic_filler_with_no_places_is_rejected(self):
        use_model({
            "intro": "Enjoy your stay.",
            "days": [
                {"morning": "Relax.", "afternoon": "Relax more.", "evening": "Dinner."},
                {"morning": "Walk.", "afternoon": "Read.", "evening": "Sleep."},
            ],
        })
        plan = planner.for_stay(self.conn, self.prop, self.check_in, self.check_out, generate=True)
        self.assertEqual(plan["state"], "off")


class ClientTests(FakeServerTests):
    def test_fenced_json_is_parsed(self):
        use_model("ignored")
        FakeGemini.reply = {}
        text = "```json\n{\"a\": 1}\n```"
        self.assertEqual(ai._parse_json(text), {"a": 1})
        self.assertEqual(ai._parse_json('Sure: {"a": 2}'), {"a": 2})

    def test_no_key_raises(self):
        use_no_model()
        with self.assertRaises(ai.AIError):
            ai.generate_json("hello")


class RouteTests(FakeServerTests):
    """The pages and the JSON API, end to end, with no model."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        os.environ["DATABASE_PATH"] = DB_PATH
        use_no_model()
        from app import app
        cls.client = app.test_client()

    def test_trip_page_shows_what_it_understood(self):
        response = self.client.get("/trip?q=homestay%20near%20munnar%20for%20two")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("What it understood", body)
        self.assertIn("Windermere Estate", body)
        self.assertIn("keyword matching", body)

    def test_stay_page_offers_the_plan_without_a_key(self):
        response = self.client.get("/stays/windermere-estate")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("A plan for your days", body)
        self.assertIn("Eravikulam", body)
        self.assertIn("Without a key", body)

    def test_api_trip_reports_its_source(self):
        payload = self.client.get("/api/trip?q=resort%20in%20kerala%20with%20a%20pool").get_json()
        self.assertEqual(payload["source"], "rules")
        self.assertEqual(payload["filters"]["state"], "Kerala")
        self.assertGreater(payload["count"], 0)

    def test_api_plan_returns_the_places(self):
        payload = self.client.get("/api/plan?property=evolve-back-coorg").get_json()
        self.assertEqual(payload["plan"]["state"], "off")
        self.assertGreaterEqual(len(payload["plan"]["places"]), 2)


if __name__ == "__main__":
    unittest.main()
