"""Tests for the concierge.

    python -m unittest discover -s tests

Two halves, one conversation. The first half runs with no API key: the
guided flow has to ask for what it needs, search the real database, answer
from a stay's row, plan from real places, and write a real booking. The
second half points the app at a fake Gemini endpoint (the same trick as
test_ai_layer.py) and checks the things that matter about the model's half:
that its actions are executed by the app, that a stay or a price it invents
never reaches the page, and that a model failure drops into the guided flow
instead of an error.
"""
import json
import os
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import db as database
import seed
from services import concierge, conversation, guard

DB_PATH = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["DATABASE_PATH"] = DB_PATH
# These tests are about the full flow, where a real guest's details are asked
# for and kept. Demo mode is covered on its own in test_demo_mode.py.
os.environ["DEMO_MODE"] = "0"
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("GEMINI_API_BASE", None)


def setUpModule():
    database.init_db(DB_PATH)
    conn = database.connect(DB_PATH)
    seed.load(conn)
    conn.close()


def connect():
    return database.connect(DB_PATH)


def use_no_model():
    os.environ.pop("GEMINI_API_KEY", None)
    os.environ.pop("GEMINI_API_BASE", None)


class FakeGemini:
    """A stand-in for Gemini that answers with a queued list of JSON objects."""

    replies = []
    status = 200
    requests = []
    server = None

    @classmethod
    def start(cls):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                FakeGemini.requests.append(body)
                reply = FakeGemini.replies[0] if len(FakeGemini.replies) == 1 else FakeGemini.replies.pop(0)
                text = json.dumps(reply)
                payload = json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode("utf-8")
                self.send_response(FakeGemini.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        return "http://127.0.0.1:{}".format(cls.server.server_address[1])

    @classmethod
    def stop(cls):
        if cls.server:
            cls.server.shutdown()
            cls.server.server_close()


class ChatCase(unittest.TestCase):
    """Opens a conversation through the real routes and talks to it."""

    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_PATH"] = DB_PATH
        from app import create_app
        cls.client = create_app().test_client()

    def setUp(self):
        use_no_model()
        self.conn = connect()
        # Every test starts from the seeded stays and no bookings at all.
        self.conn.execute("DELETE FROM bookings")
        self.conn.execute("DELETE FROM conversations")
        self.conn.commit()

    def tearDown(self):
        self.conn.execute("DELETE FROM bookings")
        self.conn.execute("DELETE FROM conversations")
        self.conn.commit()
        self.conn.close()

    # -- helpers -------------------------------------------------------
    def open(self):
        page = self.client.get("/chat/new", follow_redirects=True).get_data(as_text=True)
        match = re.search(r"/chat/(cv-[a-z0-9]+)", page)
        self.assertIsNotNone(match, "the home page should land on a conversation")
        return match.group(1)

    def say(self, conversation_id, text):
        response = self.client.post("/chat/" + conversation_id, data={"message": text})
        self.assertEqual(response.status_code, 302)
        return conversation.load(self.conn, conversation_id)

    def last_agent(self, conv):
        for message in reversed(conv["state"]["messages"]):
            if message["role"] == "agent":
                return message
        return {}

    def texts(self, conv):
        return " ".join(m.get("text") or "" for m in conv["state"]["messages"])


# ------------------------------------------------------------------ guided

class GuidedFlowTests(ChatCase):
    def test_a_conversation_ends_in_a_real_booking(self):
        cid = self.open()
        conv = self.say(cid, "A quiet homestay in Coorg for two, next weekend")
        self.assertIn(conv["state"]["stage"], ("results", "viewing"))
        cards = [m for m in conv["state"]["messages"] if m["kind"] == "cards"]
        self.assertTrue(cards, "a search should show real stays as cards")
        self.assertTrue(cards[-1]["payload"]["items"][0]["slug"])

        self.say(cid, "Book it")
        self.say(cid, "Surya Menon")
        self.say(cid, "surya@example.com")
        conv = self.say(cid, "9847012345")
        summary = self.last_agent(conv)
        self.assertEqual(summary["kind"], "booking")
        self.assertTrue(summary["payload"]["draft"])
        self.assertIsNone(summary["payload"]["reference"])

        conv = self.say(cid, "yes")
        booked = self.last_agent(conv)
        reference = booked["payload"]["reference"]
        self.assertTrue(reference and reference.startswith("SS-"))

        row = self.conn.execute(
            "SELECT * FROM bookings WHERE reference = ?", (reference,)
        ).fetchone()
        self.assertIsNotNone(row, "the reference shown must exist in the database")
        self.assertEqual(row["guest_name"], "Surya Menon")
        self.assertEqual(row["check_in"], summary["payload"]["check_in"])
        self.assertEqual(row["check_out"], summary["payload"]["check_out"])
        self.assertEqual(row["total_amount"], summary["payload"]["total"])
        self.assertEqual(conv["state"]["stage"], "booked")

    def test_it_asks_one_thing_at_a_time(self):
        cid = self.open()
        conv = self.say(cid, "I want a quiet homestay")
        self.assertIn("Where in South India", self.last_agent(conv)["text"])

        conv = self.say(cid, "Coorg")
        self.assertIn("When are you going", self.last_agent(conv)["text"])

        conv = self.say(cid, "24 to 26 December")
        self.assertIn("How many of you", self.last_agent(conv)["text"])

        conv = self.say(cid, "two of us")
        self.assertIn(conv["state"]["stage"], ("results", "viewing"))
        self.assertEqual(conv["state"]["slots"]["guests"], 2)
        self.assertEqual(conv["state"]["slots"]["check_in"], "2026-12-24")

    def test_a_question_is_answered_from_the_row(self):
        cid = self.open()
        self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        self.say(cid, "Tell me about the first one")
        conv = self.say(cid, "Does it have a pool?")

        prop = database.get_property(self.conn, conv["state"]["focus"])
        answer = self.last_agent(conv)
        self.assertIn(prop["name"], answer["text"])
        if "Pool" in prop["amenities"]:
            self.assertIn("Yes", answer["text"])
        else:
            self.assertIn("does not list", answer["text"])
        # Every fact under the answer comes from the row.
        facts = " ".join(answer["payload"]["facts"])
        self.assertIn("a night", facts)
        self.assertIn(prop["address"], facts)

    def test_the_plan_is_built_without_a_model(self):
        cid = self.open()
        self.say(cid, "A resort in Wayanad for two, 24 to 26 December")
        self.say(cid, "Tell me about the first one")
        conv = self.say(cid, "Plan the days")
        plan = self.last_agent(conv)
        self.assertEqual(plan["kind"], "plan")
        self.assertEqual(plan["payload"]["plan"]["state"], "rules")
        self.assertEqual(len(plan["payload"]["plan"]["days"]), 2)
        self.assertIn("not written by the model", plan["text"])
        self.assertTrue(plan["payload"]["plan"]["days"][0]["morning"])

    def test_changing_the_dates_during_a_booking_starts_it_again(self):
        cid = self.open()
        self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        self.say(cid, "Book it")
        conv = self.say(cid, "Change the dates")
        self.assertIsNone(conv["state"]["booking"])
        self.assertIsNone(conv["state"]["slots"]["check_in"])
        self.assertIn("When are you going", self.last_agent(conv)["text"])

    def test_the_booking_belongs_to_the_stay_that_was_confirmed(self):
        cid = self.open()
        conv = self.say(cid, "A resort in Kerala for two, 24 to 26 December")
        self.assertGreaterEqual(len(conv["state"]["results"]), 2)
        self.say(cid, "Book the first one")
        conv = conversation.load(self.conn, cid)
        first = conv["state"]["booking"]["slug"]
        self.say(cid, "Surya Menon")
        self.say(cid, "surya@example.com")
        conv = self.say(cid, "9847012345")
        summary = self.last_agent(conv)
        self.assertEqual(summary["payload"]["card"]["slug"], first)

        # Naming another stay mid-booking drops the draft rather than moving it:
        # the contact details are never carried over to a stay nobody confirmed.
        conv = self.say(cid, "Actually make it the second one")
        self.assertIsNone(conv["state"]["booking"])
        self.assertNotEqual(conv["state"]["focus"], first)
        self.assertIn("cleared the booking details", self.texts(conv))

    def test_a_sold_out_search_says_so_instead_of_inventing_rooms(self):
        cid = self.open()
        self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        conv = self.say(cid, "Book it")
        slug = conv["state"]["booking"]["slug"]
        prop = database.get_property(self.conn, slug)
        # Fill the property with a real booking for the same dates.
        self.conn.execute(
            "INSERT INTO bookings (reference, property_id, guest_name, guest_email, guest_phone, "
            "check_in, check_out, guests, rooms, nights, total_amount) "
            "VALUES ('SS-FULL01', ?, 'Test', 't@example.com', '9847012345', "
            "'2026-12-24', '2026-12-26', 2, ?, 2, 1000)",
            (prop["id"], prop["rooms"]),
        )
        self.conn.commit()

        conv = self.say(cid, "Surya Menon")
        self.say(cid, "surya@example.com")
        conv = self.say(cid, "9847012345")
        conv = self.say(cid, "yes")
        self.assertIsNone(conv["state"]["reference"])
        self.assertIn("did not go through", self.last_agent(conv)["text"])

    def test_start_over_clears_the_trip_but_keeps_the_history(self):
        cid = self.open()
        self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        before = len(conversation.load(self.conn, cid)["state"]["messages"])
        conv = self.say(cid, "start over")
        self.assertEqual(conv["state"]["stage"], "start")
        self.assertIsNone(conv["state"]["slots"]["place"])
        self.assertGreater(len(conv["state"]["messages"]), before)

    def test_the_conversation_survives_a_reload(self):
        cid = self.open()
        self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        page = self.client.get("/chat/" + cid)
        self.assertEqual(page.status_code, 200)
        body = page.get_data(as_text=True)
        self.assertIn("Silver Brook Estate", body)
        self.assertIn("guided", body.lower())


# ------------------------------------------------------------------ model

class ModelFlowTests(ChatCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.base = FakeGemini.start()

    @classmethod
    def tearDownClass(cls):
        FakeGemini.stop()
        use_no_model()

    def use(self, *replies, status=200):
        os.environ["GEMINI_API_KEY"] = "test-key"
        os.environ["GEMINI_API_BASE"] = self.base
        FakeGemini.replies = list(replies)
        FakeGemini.status = status
        FakeGemini.requests = []

    def test_the_model_decides_and_the_app_acts(self):
        self.use({
            "action": "search",
            "slots": {"place": "Munnar", "state": "Kerala", "guests": 2,
                      "check_in": "2026-12-24", "check_out": "2026-12-26", "features": []},
            "slug": None, "clear": [], "booking": {},
            "reply": "Two nights in Munnar for two, coming up.",
        })
        cid = self.open()
        conv = self.say(cid, "somewhere in the tea country for the two of us just before christmas")
        cards = [m for m in conv["state"]["messages"] if m["kind"] == "cards"]
        self.assertTrue(cards)
        self.assertTrue(all(item["slug"] for item in cards[-1]["payload"]["items"]))
        self.assertEqual(conv["state"]["slots"]["place"], "Munnar")
        self.assertEqual(conv["state"]["slots"]["check_in"], "2026-12-24")
        self.assertIn("Two nights in Munnar", self.last_agent(conv)["text"])
        self.assertEqual(FakeGemini.requests[0]["generationConfig"]["responseMimeType"], "application/json")

    def test_an_invented_stay_is_not_shown(self):
        self.use({
            "action": "focus",
            "slots": {}, "slug": "the-tea-estate-that-does-not-exist",
            "clear": [], "booking": {}, "reply": "Here it is.",
        })
        cid = self.open()
        self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        conv = self.say(cid, "that tea estate you mentioned")
        self.assertNotEqual(conv["state"]["focus"], "the-tea-estate-that-does-not-exist")
        self.assertNotIn("the-tea-estate-that-does-not-exist", self.texts(conv))

    def test_an_invented_price_never_reaches_the_page(self):
        self.use({
            "action": "focus",
            "slots": {}, "slug": "windermere-estate",
            "clear": [], "booking": {},
            "reply": "Lovely place, and only 4,999 a night with a free spa.",
        })
        cid = self.open()
        self.say(cid, "A homestay in Munnar for two, 24 to 26 December")
        conv = self.say(cid, "the Windermere one please")
        text = self.last_agent(conv)["text"]
        self.assertNotIn("4,999", text)
        self.assertNotIn("spa", text.lower())
        self.assertIn("Windermere", text)

    def test_the_model_cannot_skip_the_questions(self):
        self.use({
            "action": "search", "slots": {"place": "Munnar"}, "slug": None,
            "clear": [], "booking": {}, "reply": "On it.",
        })
        cid = self.open()
        conv = self.say(cid, "munnar sometime soon")
        self.assertEqual(conv["state"]["stage"], "collecting")
        self.assertIn("When are you going", self.last_agent(conv)["text"])

    def test_a_malformed_answer_falls_back_to_the_rules(self):
        self.use({"action": "search", "slots": ["Munnar", 2], "reply": "Sure."})
        cid = self.open()
        conv = self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        # The slots were unusable, so the rules read the same sentence instead.
        self.assertEqual(conv["state"]["slots"]["place"], "Kodagu")
        self.assertIn(conv["state"]["stage"], ("results", "viewing"))

    def test_a_model_failure_drops_into_the_guided_flow(self):
        self.use({"action": "chat", "slots": {}, "slug": None, "clear": [], "booking": {},
                  "reply": "hi"}, status=500)
        cid = self.open()
        conv = self.say(cid, "A homestay in Coorg for two, 24 to 26 December")
        self.assertIn(conv["state"]["stage"], ("results", "viewing"))
        self.assertTrue(any(m["kind"] == "notice" for m in conv["state"]["messages"]))
        self.assertIn("guided mode", self.texts(conv))


# ------------------------------------------------------------------ the guard

class GuardTests(unittest.TestCase):
    def test_numbers_must_come_from_the_facts(self):
        self.assertTrue(guard.reply_ok("It is 11,000 a night.", allowed_numbers={11000}))
        self.assertFalse(guard.reply_ok("It is 9,000 a night.", allowed_numbers={11000}))

    def test_ratings_and_distances_are_refused(self):
        self.assertFalse(guard.reply_ok("Rated 4.8 out of 5 by guests.", allowed_numbers={4, 8, 5}))
        self.assertFalse(guard.reply_ok("It is 12 km from town.", allowed_numbers={12}))

    def test_an_amenity_the_stay_does_not_have_is_refused(self):
        self.assertFalse(guard.reply_ok(
            "It has a pool and a spa.", allowed_numbers=set(),
            all_amenities=["Pool", "Spa", "Wi-Fi"], property_amenities=["Wi-Fi"]))
        self.assertTrue(guard.reply_ok(
            "It has Wi-Fi.", allowed_numbers=set(),
            all_amenities=["Pool", "Spa", "Wi-Fi"], property_amenities=["Wi-Fi"]))

    def test_another_property_cannot_be_dragged_in(self):
        self.assertFalse(guard.reply_ok(
            "It is nicer than Evolve Back Coorg.", allowed_numbers=set(),
            blocked_names=["Evolve Back Coorg"]))


if __name__ == "__main__":
    unittest.main()
