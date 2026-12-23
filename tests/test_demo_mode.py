"""Tests for demo mode.

    python -m unittest discover -s tests

The public copy is a portfolio demo that strangers will open, so it must not
end up holding their contact details. These tests type a real-looking name,
email address and phone number into a full booking and then look in the
database: the row has to hold the placeholder, and the stored transcript has
to hold nothing that could be traced back to a person. They also check that a
chat cannot be read by a browser that did not start it.
"""
import os
import re
import tempfile
import unittest

import db as database
import seed
from services import conversation, demo

DB_PATH = os.path.join(tempfile.mkdtemp(), "demo.db")
os.environ["DATABASE_PATH"] = DB_PATH
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("GEMINI_API_BASE", None)


def setUpModule():
    database.init_db(DB_PATH)
    conn = database.connect(DB_PATH)
    seed.load(conn)
    conn.close()


def connect():
    return database.connect(DB_PATH)


class DemoModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_PATH"] = DB_PATH
        from app import create_app
        cls.app = create_app()
        cls.client = cls.app.test_client()

    def setUp(self):
        self.previous = os.environ.get("DEMO_MODE")
        os.environ["DEMO_MODE"] = "1"
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("GEMINI_API_BASE", None)
        self.conn = connect()
        self.conn.execute("DELETE FROM bookings")
        self.conn.execute("DELETE FROM conversations")
        self.conn.commit()

    def tearDown(self):
        self.conn.execute("DELETE FROM bookings")
        self.conn.execute("DELETE FROM conversations")
        self.conn.commit()
        self.conn.close()
        if self.previous is None:
            os.environ.pop("DEMO_MODE", None)
        else:
            os.environ["DEMO_MODE"] = self.previous

    # -- helpers -------------------------------------------------------
    def open_chat(self, client=None):
        client = client or self.client
        page = client.get("/chat/new", follow_redirects=True).get_data(as_text=True)
        match = re.search(r"/chat/(cv-[a-z0-9]+)", page)
        self.assertIsNotNone(match, "the home page should land on a conversation")
        return match.group(1)

    def say(self, conversation_id, text, client=None):
        client = client or self.client
        response = client.post("/chat/" + conversation_id, data={"message": text})
        self.assertEqual(response.status_code, 302)
        return conversation.load(self.conn, conversation_id)

    def last_agent(self, conv):
        for message in reversed(conv["state"]["messages"]):
            if message["role"] == "agent":
                return message
        return {}

    def transcript(self, conv):
        return " ".join(m.get("text") or "" for m in conv["state"]["messages"])

    # -- the booking itself --------------------------------------------
    def test_a_full_booking_keeps_no_real_contact_details(self):
        cid = self.open_chat()
        self.say(cid, "A quiet homestay in Coorg for two, next weekend")
        conv = self.say(cid, "Book it")
        summary = self.last_agent(conv)
        self.assertEqual(summary["kind"], "booking")
        self.assertTrue(summary["payload"]["draft"])
        # The concierge must not ask for a name, an email or a phone number.
        self.assertNotIn("What name should the booking be under", self.transcript(conv))

        # And if someone types them anyway, they must not be kept.
        conv = self.say(cid, "Surya Menon, surya.menon@gmail.com, 9847012345")
        summary = self.last_agent(conv)
        self.assertEqual(summary["kind"], "booking")
        self.assertTrue(summary["payload"]["draft"])

        conv = self.say(cid, "yes")
        booked = self.last_agent(conv)
        reference = booked["payload"]["reference"]
        self.assertTrue(reference and reference.startswith("SS-"))

        row = self.conn.execute(
            "SELECT * FROM bookings WHERE reference = ?", (reference,)
        ).fetchone()
        self.assertIsNotNone(row, "the booking shown must exist in the database")
        self.assertEqual(row["guest_name"], demo.PLACEHOLDER_NAME)
        self.assertEqual(row["guest_email"], demo.PLACEHOLDER_EMAIL)
        self.assertEqual(row["guest_phone"], demo.PLACEHOLDER_PHONE)
        self.assertEqual(row["notes"], "")

        # Nothing typed by the traveller survives anywhere in the transcript.
        text = self.transcript(conv)
        self.assertNotIn("surya.menon@gmail.com", text)
        self.assertNotIn("9847012345", text)

        # And the page says plainly what it is.
        self.assertIn("nothing is charged", booked["text"].lower())
        self.assertIn("no contact details were stored", booked["text"].lower())

    def test_the_api_books_under_the_placeholder_too(self):
        slug = self.conn.execute("SELECT slug FROM properties ORDER BY id LIMIT 1").fetchone()["slug"]
        response = self.client.post("/api/bookings", json={
            "slug": slug,
            "check_in": "2027-03-04",
            "check_out": "2027-03-06",
            "guests": 2,
            "rooms": 1,
            "guest_name": "Real Person",
            "guest_email": "real.person@example.com",
            "guest_phone": "9876500000",
        })
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        reference = response.get_json()["booking"]["reference"]
        row = self.conn.execute(
            "SELECT * FROM bookings WHERE reference = ?", (reference,)
        ).fetchone()
        self.assertEqual(row["guest_name"], demo.PLACEHOLDER_NAME)
        self.assertEqual(row["guest_email"], demo.PLACEHOLDER_EMAIL)

    # -- the transcript -------------------------------------------------
    def test_contact_details_are_scrubbed_from_a_stored_message(self):
        cid = self.open_chat()
        conv = self.say(cid, "my email is priya.rao@gmail.com and my number is 9900112233")
        text = self.transcript(conv)
        self.assertNotIn("priya.rao@gmail.com", text)
        self.assertNotIn("9900112233", text)
        self.assertIn("[email hidden]", text)
        self.assertIn("[phone hidden]", text)

    def test_a_date_or_a_price_is_not_mistaken_for_a_phone_number(self):
        cid = self.open_chat()
        conv = self.say(cid, "a homestay in Munnar for two, 24 to 26 December, under 8000")
        text = self.transcript(conv)
        self.assertIn("24", text)
        self.assertIn("8000", text)
        self.assertNotIn("[phone hidden]", text)

    # -- who may read a chat --------------------------------------------
    def test_another_browser_cannot_read_the_chat(self):
        cid = self.open_chat()
        self.say(cid, "A quiet homestay in Coorg for two, next weekend")

        other = self.app.test_client()
        response = other.get("/chat/" + cid)
        self.assertEqual(response.status_code, 403)
        page = response.get_data(as_text=True)
        self.assertIn("belongs to another browser", page)
        self.assertNotIn("Coorg", page)

        # The browser that started it still gets its own conversation.
        mine = self.client.get("/chat/" + cid)
        self.assertEqual(mine.status_code, 200)
        self.assertIn("Coorg", mine.get_data(as_text=True))

    def test_the_stay_page_does_not_ask_for_contact_details(self):
        slug = self.conn.execute("SELECT slug FROM properties ORDER BY id LIMIT 1").fetchone()["slug"]
        page = self.client.get("/stays/" + slug).get_data(as_text=True)
        self.assertNotIn('name="guest_email"', page)
        self.assertNotIn('name="guest_phone"', page)
        self.assertIn("No details are collected", page)

    def test_the_confirmation_page_says_sample_details(self):
        cid = self.open_chat()
        self.say(cid, "A quiet homestay in Coorg for two, next weekend")
        self.say(cid, "Book it")
        self.say(cid, "yes")
        conv = conversation.load(self.conn, cid)
        reference = conv["state"]["reference"]
        self.assertTrue(reference)
        page = self.client.get("/booking/" + reference).get_data(as_text=True)
        self.assertIn("No payment was taken", page)
        self.assertIn("no contact details were stored", page)
        self.assertNotIn(demo.PLACEHOLDER_EMAIL, page)


if __name__ == "__main__":
    unittest.main()
