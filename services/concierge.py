"""The concierge: one turn of the conversation, end to end.

This is the front door of the site. A traveller types a sentence; this module
decides what to do about it, does it against the real database, and writes
back. There are two readers of the sentence and one set of actions:

* with a key, chatmodel.py asks Gemini what the message means and what to say,
  and everything it returns is checked before it is used;
* without a key, rules_turn() reads the same message with keyword matching and
  a small date parser, and the same actions run.

The actions are ordinary functions: search the database, load one stay,
answer from its row, build the plan, fill the booking, write the booking. The
model never performs an action itself. It cannot invent a stay, because the
only stays that can be shown are rows; it cannot change a price, because the
price comes from the row; it cannot finish a booking, because the booking is
written by bookings.create() from the draft this module holds.

The draft is the other half of the safety story. A booking is built from the
slug, dates and guests captured when the booking started, and any change to
those clears the draft. So the confirmation a traveller sees and the row that
gets written are the same four values, by construction.
"""
import re

import db as database
from . import ai, chatmodel, conversation, dates, guard, nlsearch, planner
from . import bookings as booking_service
from . import demo
from . import format as fmt
from . import reasons, weather

MAX_CARDS = 6
MAX_TEXT = 600

CONTACT_FIELDS = ("guest_name", "guest_email", "guest_phone")

FIELD_QUESTIONS = {
    "guest_name": "What name should the booking be under?",
    "guest_email": "Which email should the confirmation go to?",
    "guest_phone": "And a phone number the property can reach you on?",
}

YES = re.compile(
    r"\b(yes|yeah|yep|sure|ok|okay|confirm|confirmed|book it|go ahead|do it|"
    r"that works|perfect|sounds good|please do)\b", re.I)

QUESTION_START = re.compile(
    r"^\s*(does|do|is|are|can|could|what|whats|what's|how|where|when|who|why|"
    r"any|tell me|show me|which)\b", re.I)

RESET_WORDS = re.compile(r"\b(start over|start again|reset|begin again|new search|forget it)\b", re.I)


# ------------------------------------------------------------------ entry

def respond(conn, conv, text):
    """Take one message, leave the conversation updated. Returns the conv."""
    text = re.sub(r"\s+", " ", (text or "")).strip()[:MAX_TEXT]
    if not text:
        return conv

    conversation.add(conv["state"], "user", text)
    reading = read_turn(conn, conv, text)
    apply(conn, conv, reading)
    return conv


def read_turn(conn, conv, text):
    """Who reads the sentence: the model if there is one, otherwise the rules."""
    if ai.enabled():
        try:
            return chatmodel.read_turn(conn, conv, text)
        except ai.AIError as exc:
            reading = rules_turn(conn, conv, text)
            reading["notice"] = (
                "The language model did not answer ({}), so I carried on in guided mode: "
                "the same questions, read by keyword instead.".format(str(exc)[:120])
            )
            return reading
    return rules_turn(conn, conv, text)


# ------------------------------------------------------------------ rules

def rules_turn(conn, conv, text):
    """Read the message without a model. Same shape as the model's answer."""
    state = conv["state"]
    low = text.lower().strip()
    slots = rules_slots(conn, text)
    slug = mentioned_slug(conn, state, low)
    booking, clear, cancel = {}, [], False
    action = "search"

    if RESET_WORDS.search(low):
        action = "reset"
    elif state["stage"] == "booking":
        action, booking, clear = booking_rules(state, low, text)
        if action == "cancel":
            cancel, action = True, "chat"
    elif YES.search(low) and state.get("booking") and booking_ready(state["booking"]):
        action = "confirm"
    elif re.search(r"\b(book|reserve)\b", low):
        action = "book"
    elif re.search(r"\b(plan|itinerary|schedule|things to do|what to do)\b", low):
        action = "plan"
    elif is_question(low):
        action = "answer"
    elif slug:
        action = "focus"

    return {
        "action": action,
        "slots": slots,
        "slug": slug,
        "booking": booking,
        "clear": clear,
        "cancel": cancel,
        "reply": "",
        "source": "rules",
        "model": None,
        "notice": "",
        "dropped": [],
    }


def rules_slots(conn, text):
    return nlsearch.read_slots(conn, text)


def is_question(low):
    return "?" in low or bool(QUESTION_START.match(low))


def mentioned_slug(conn, state, low):
    """The stay the message names, by name or by position in the results."""
    rows = conn.execute("SELECT slug, name FROM properties").fetchall()
    candidates = []
    for row in rows:
        if nlsearch.has_word(" " + low + " ", row["name"].lower()):
            candidates.append((len(row["name"]), row["slug"]))
    if candidates:
        return sorted(candidates, reverse=True)[0][1]

    order = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2,
             "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "last": -1}
    for word, index in order.items():
        if re.search(r"\b(the\s+)?" + word + r"\b", low) or re.search(r"\boption\s+" + word + r"\b", low):
            results = state.get("results") or []
            if results:
                return results[index] if -len(results) <= index < len(results) else None
    match = re.search(r"\b(?:option|number)\s*(\d)\b", low)
    if match:
        results = state.get("results") or []
        index = int(match.group(1)) - 1
        if 0 <= index < len(results):
            return results[index]
    if re.search(r"\b(this one|that one|it)\b", low) and len(state.get("results") or []) == 1:
        return state["results"][0]
    return None


def booking_rules(state, low, text):
    """During a booking: either a confirmation, or the value of the field asked."""
    draft = state["booking"]
    fields = {}
    if demo.enabled():
        # Demo mode books under sample details, so there is no field to fill
        # and nothing is read out of what someone typed. The rest is the same
        # as any other booking: a yes confirms, a no backs out.
        if re.search(r"\b(change|different|another|other)\b.*\b(date|dates|night|nights)\b", low):
            return "search", fields, ["dates"]
        if re.search(r"\b(change|different|another|other)\b.*\b(stay|place|property|hotel)\b", low):
            return "search", fields, ["place"]
        if booking_ready(draft):
            if YES.search(low):
                return "confirm", fields, []
            if re.search(r"\b(no|nope|cancel|stop|wait)\b", low):
                return "cancel", fields, []
            return "book", fields, []
        return "book", fields, []

    email = booking_service.EMAIL_RE.search(text)
    if email:
        fields["guest_email"] = email.group(0)
    phone = re.search(r"(\+?\d[\d\s\-]{7,})", text)
    if phone:
        digits = re.sub(r"\D", "", phone.group(1))
        if 7 <= len(digits) <= 15:
            fields["guest_phone"] = phone.group(1).strip()

    if re.search(r"\b(change|different|another|other)\b.*\b(date|dates|night|nights)\b", low):
        return "search", fields, ["dates"]
    if re.search(r"\b(change|different|another|other)\b.*\b(stay|place|property|hotel)\b", low):
        return "search", fields, ["place"]

    if booking_ready(draft):
        if YES.search(low):
            return "confirm", fields, []
        if re.search(r"\b(no|nope|cancel|stop|wait)\b", low):
            return "cancel", fields, []
        return "book", fields, []

    missing = first_missing(draft)
    if missing == "guest_name":
        rest = text
        if email:
            rest = rest.replace(email.group(0), " ")
        if phone:
            rest = rest.replace(phone.group(1), " ")
        name = clean_name(rest)
        if name:
            fields["guest_name"] = name
    return "book", fields, []


def clean_name(text):
    name = re.sub(r"^(i am|i'm|im|my name is|this is|it's|its)\s+", "", text.strip(), flags=re.I)
    name = name.strip(" .,!?\"'")
    if 2 <= len(name) <= 80 and not re.search(r"[@\d]", name):
        return name
    return ""


# ------------------------------------------------------------------ apply

def apply(conn, conv, reading):
    state = conv["state"]
    state["turns"] = int(state.get("turns") or 0) + 1

    if reading.get("notice"):
        last = state["messages"][-1] if state["messages"] else {}
        if last.get("text") != reading["notice"]:
            conversation.add(state, "agent", reading["notice"], kind="notice")

    action = reading["action"]
    if action == "reset":
        conversation.reset(conv)
        return conv

    if reading.get("cancel") and state.get("booking"):
        state["booking"] = None
        state["stage"] = "viewing"
        conversation.add(state, "agent",
                         "Nothing is booked. Tell me what you would like to change.",
                         kind="notice")
        return conv

    clear = reading.get("clear") or []
    if clear:
        clear_slots(conv, clear)

    merge_slots(conn, conv, reading.get("slots") or {})
    if reading.get("booking"):
        merge_booking(conv, reading["booking"])

    had_draft = bool(state.get("booking"))
    slug = reading.get("slug")
    if slug and slug != state.get("focus"):
        set_focus(conn, conv, slug)
        if action == "focus":
            sync_booking(conv)
            return do_focus(conn, conv, reading)
    elif action == "focus" and not slug:
        action = "search"

    sync_booking(conv)
    if had_draft and not state.get("booking") and action in ("book", "confirm"):
        # They moved to another stay mid-booking: show it, take the details again.
        return do_focus(conn, conv, reading)

    if action == "search":
        return do_search(conn, conv, reading)
    if action == "focus":
        return do_focus(conn, conv, reading)
    if action == "answer":
        return do_answer(conn, conv, reading)
    if action == "plan":
        return do_plan(conn, conv, reading)
    if action in ("book", "confirm"):
        if state["stage"] == "booking" and state.get("booking"):
            return booking_turn(conn, conv, reading)
        return start_booking(conn, conv, reading)
    return do_chat(conn, conv, reading)


def clear_slots(conv, keys):
    """Forget what the traveller asked to change, before the new values land."""
    state = conv["state"]
    slots = state["slots"]
    for key in keys:
        if key == "dates":
            slots["check_in"] = slots["check_out"] = None
            state["plan"] = None
        elif key == "guests":
            slots["guests"] = None
        elif key == "budget":
            slots["min_price"] = slots["max_price"] = None
        elif key == "place":
            slots["place"] = slots["state"] = None
            state["results"] = []
        elif key == "all":
            state["slots"] = conversation.blank_slots()
            state["results"] = []
            state["focus"] = None
            state["plan"] = None
            state["stage"] = "collecting"


def merge_slots(conn, conv, slots):
    state = conv["state"]
    current = state["slots"]
    for key in ("place", "state", "type", "min_price", "max_price", "guests",
                "check_in", "check_out"):
        value = slots.get(key)
        if value is None:
            continue
        current[key] = value
    for group in slots.get("features") or []:
        if group and group not in current["features"]:
            current["features"].append(group)
    if slots.get("place") and not slots.get("state"):
        derived = state_for_place(conn, slots["place"])
        if derived:
            current["state"] = derived
    if slots.get("place") or slots.get("state") or slots.get("check_in") or slots.get("check_out"):
        state["plan"] = None


def state_for_place(conn, place):
    row = conn.execute(
        "SELECT state FROM properties WHERE place = ? OR district = ? "
        "GROUP BY state ORDER BY COUNT(*) DESC LIMIT 1", (place, place)
    ).fetchone()
    return row["state"] if row else None


def merge_booking(conv, fields):
    state = conv["state"]
    if not state.get("booking"):
        return
    if demo.enabled():
        # A demo booking holds no contact details at all.
        return
    for key in CONTACT_FIELDS + ("notes",):
        value = (fields.get(key) or "").strip()
        if not value:
            continue
        if key == "guest_email" and not booking_service.EMAIL_RE.match(value):
            continue
        if key == "guest_phone" and not 7 <= len(re.sub(r"\D", "", value)) <= 15:
            continue
        if key == "guest_name" and len(value) < 2:
            continue
        state["booking"][key] = value[:120]


def sync_booking(conv):
    """A booking draft is tied to one stay, one set of dates, one party size.

    If any of those change, the draft is thrown away, so a confirmation can
    never be written against a stay or a date the traveller did not see.
    """
    state = conv["state"]
    draft = state.get("booking")
    if not draft:
        return
    slots = state["slots"]
    changed = (
        draft.get("slug") != state.get("focus")
        or draft.get("check_in") != slots.get("check_in")
        or draft.get("check_out") != slots.get("check_out")
        or draft.get("guests") != slots.get("guests")
    )
    if changed:
        state["booking"] = None
        if state["stage"] == "booking":
            state["stage"] = "viewing"
            conversation.add(
                state, "agent",
                "You changed the stay or the dates, so I cleared the booking details. "
                "Nothing has been booked.",
                kind="notice",
            )


def set_focus(conn, conv, slug):
    state = conv["state"]
    if slug and slug != state.get("focus"):
        state["focus"] = slug
        state["plan"] = None
        if state["stage"] in ("results", "start", "collecting", "planning", "booked"):
            state["stage"] = "viewing"


# ------------------------------------------------------------------ actions

def do_search(conn, conv, reading):
    state = conv["state"]
    slots = state["slots"]

    if not conn.execute("SELECT 1 FROM properties LIMIT 1").fetchone():
        conversation.add(
            state, "agent",
            "The database is empty, so there is nothing to search yet. "
            "Run python seed.py once in the project folder and reload this page.",
            kind="notice",
        )
        return conv

    missing = next_question(conn, conv)
    if missing:
        return ask(conn, conv, missing, reading)

    results, notes = search_stays(conn, conv)
    if not results:
        text = ("Nothing in the database matches that yet. The stays are in Karnataka, "
                "Kerala, Tamil Nadu and Andhra Pradesh; try another place, a higher "
                "budget, or different dates.")
        conversation.add(state, "agent", text, chips=[
            "Show me everything under 10,000", "Try Kerala", "Start over"])
        state["stage"] = "collecting"
        return conv

    state["focus"] = None
    state["booking"] = None
    cards = [load_card(conn, prop, slots) for prop in results[:MAX_CARDS]]
    state["results"] = [card["slug"] for card in cards]
    state["result_query"] = last_user_text(conv)
    state["stage"] = "results"

    default = search_sentence(conn, slots, len(results))
    if notes:
        default += " " + " ".join(notes)
    text = safe_reply(conn, reading, default, facts=[default], prop=None,
                      allow_names=[card["name"] for card in cards])

    chips = []
    if len(cards) == 1:
        chips = ["Plan the days", "Book it", "Tell me more"]
    else:
        chips = ["Tell me about the first one", "Book the first one", "Plan the first one"]

    conversation.add(state, "agent", text, kind="cards",
                    payload={"items": cards, "total": len(results)}, chips=chips)

    if len(cards) == 1:
        set_focus(conn, conv, cards[0]["slug"])
    return conv


def do_focus(conn, conv, reading):
    state = conv["state"]
    prop = current_property(conn, conv)
    if prop is None:
        return do_search(conn, conv, reading)

    card = load_card(conn, prop, state["slots"])
    facts = fact_lines(conn, conv, prop)
    default = "Here is {}.".format(prop["name"])
    text = safe_reply(conn, reading, default, facts=[default] + facts, prop=prop)

    chips = ["Plan the days", "Book it", "What is the price for my dates?", "Tell me about it"]
    conversation.add(state, "agent", text, kind="cards",
                    payload={"items": [card], "facts": facts}, chips=chips)
    state["stage"] = "viewing"
    return conv


def do_answer(conn, conv, reading):
    state = conv["state"]
    prop = current_property(conn, conv)
    if prop is None:
        if state.get("results"):
            set_focus(conn, conv, state["results"][0])
            prop = current_property(conn, conv)
        else:
            if next_question(conn, conv):
                conversation.add(
                    state, "agent",
                    "I can answer that about a particular stay, once we are looking at one. "
                    "Where are you thinking of going?",
                    chips=["Coorg", "Munnar", "Alleppey", "Hampi"],
                )
                return conv
            return do_search(conn, conv, reading)

    facts = fact_lines(conn, conv, prop)
    default = answer_from_row(conn, conv, prop, reading)
    text = safe_reply(conn, reading, default, facts=[default] + facts, prop=prop)

    conversation.add(state, "agent", text, kind="cards",
                    payload={"items": [], "facts": facts}, chips=[
                        "Plan the days", "Book it", "Start over"])

    if state["stage"] == "booking" and state.get("booking"):
        missing = first_missing(state["booking"])
        if missing:
            conversation.add(state, "agent", FIELD_QUESTIONS[missing],
                            kind="ask", chips=[], source="ask")
    return conv


def do_plan(conn, conv, reading):
    state = conv["state"]
    prop = current_property(conn, conv)
    if prop is None:
        if state.get("results"):
            set_focus(conn, conv, state["results"][0])
            prop = current_property(conn, conv)
        else:
            return ask(conn, conv, "place", reading)

    slots = state["slots"]
    if not (slots.get("check_in") and slots.get("check_out")):
        return ask(conn, conv, "dates", reading)

    check_in = booking_service.parse_date(slots["check_in"])
    check_out = booking_service.parse_date(slots["check_out"])
    forecast = weather.for_stay(conn, prop["lat"], prop["lon"], check_in, check_out)

    if ai.enabled():
        plan = planner.for_stay(conn, prop, check_in, check_out, forecast, generate=True)
        if plan["state"] not in ("model", "rules") or not plan["days"]:
            fallback = planner.rules_plan(conn, prop, check_in, check_out)
            fallback["message"] = plan.get("message") or ""
            plan = fallback
    else:
        plan = planner.rules_plan(conn, prop, check_in, check_out)

    state["plan"] = plan
    state["stage"] = "planning"

    if not plan["days"]:
        conversation.add(state, "agent", plan.get("message") or "No plan is possible for this stay.",
                         kind="notice")
        return conv

    intro = plan.get("intro") or "Here is how the days could go."
    if plan["state"] == "rules":
        intro += " (Built by the app from the real places, not written by the model.)"
    text = safe_reply(conn, reading, intro, facts=[intro], prop=prop)

    conversation.add(state, "agent", text, kind="plan",
                    payload={"plan": plan, "card": load_card(conn, prop, slots)},
                    chips=["Book it", "Another stay", "Start over"])
    return conv


def start_booking(conn, conv, reading):
    state = conv["state"]
    slots = state["slots"]

    if not state.get("focus"):
        if len(state.get("results") or []) == 1:
            set_focus(conn, conv, state["results"][0])
        elif state.get("results"):
            names = [name_of(conn, slug) for slug in state["results"][:MAX_CARDS]]
            conversation.add(
                state, "agent",
                "Which one? " + ", ".join(name for name in names if name) + ".",
                chips=["Book the first one", "Book the second one"],
            )
            return conv
        else:
            return ask(conn, conv, "place", reading)

    prop = current_property(conn, conv)
    if prop is None:
        return do_search(conn, conv, reading)

    if not (slots.get("check_in") and slots.get("check_out")):
        return ask(conn, conv, "dates", reading)
    if not slots.get("guests"):
        return ask(conn, conv, "guests", reading)

    free = database.rooms_free(conn, prop, slots["check_in"], slots["check_out"])
    if free < 1:
        alternatives = other_stays_free(conn, conv, prop)
        text = ("{} has no rooms free for {}. Nothing is booked."
                .format(prop["name"], fmt.date_range(slots["check_in"], slots["check_out"])))
        if alternatives:
            text += " These are free: " + ", ".join(alternatives) + "."
        conversation.add(state, "agent", text, kind="notice", chips=[
            "Change the dates", "Show me other stays"])
        state["stage"] = "viewing"
        return conv

    state["booking"] = {
        "slug": prop["slug"],
        "check_in": slots["check_in"],
        "check_out": slots["check_out"],
        "guests": slots["guests"],
        "rooms": 1,
        "guest_name": None,
        "guest_email": None,
        "guest_phone": None,
        "notes": "",
    }
    state["stage"] = "booking"

    merge_booking(conv, reading.get("booking") or {})
    missing = first_missing(state["booking"])
    if missing:
        return ask_field(conv, missing)
    return show_summary(conn, conv)


def booking_turn(conn, conv, reading):
    state = conv["state"]
    draft = state["booking"]
    prop = current_property(conn, conv)
    if prop is None or prop["slug"] != draft.get("slug"):
        state["booking"] = None
        state["stage"] = "viewing"
        return start_booking(conn, conv, reading)

    merge_booking(conv, reading.get("booking") or {})

    if reading["action"] == "confirm" and booking_ready(draft):
        return write_booking(conn, conv, prop)

    missing = first_missing(draft)
    if missing:
        if reading.get("reply") and reading.get("source") == "model":
            conversation.add(state, "agent", reading["reply"], kind="ask")
        return ask_field(conv, missing)

    if reading["action"] == "confirm":
        return write_booking(conn, conv, prop)
    return show_summary(conn, conv)


def write_booking(conn, conv, prop):
    state = conv["state"]
    draft = state["booking"]
    form = {
        "check_in": draft["check_in"],
        "check_out": draft["check_out"],
        "guests": draft["guests"],
        "rooms": draft.get("rooms") or 1,
        "guest_name": draft.get("guest_name"),
        "guest_email": draft.get("guest_email"),
        "guest_phone": draft.get("guest_phone"),
        "notes": draft.get("notes") or "",
    }
    data, errors = booking_service.validate(prop, form)
    if errors:
        if "check_in" in errors or "check_out" in errors or "guests" in errors:
            state["booking"] = None
            state["stage"] = "viewing"
            clear_slots(conv, ["dates"])
            conversation.add(state, "agent", " ".join(errors.values()), kind="notice")
            return ask(conn, conv, "dates", {"source": "rules"})
        field = next((key for key in CONTACT_FIELDS if key in errors), None)
        if field:
            draft[field] = None
            return ask_field(conv, field, errors[field])
        conversation.add(state, "agent", " ".join(errors.values()), kind="notice")
        return conv

    reference, problem = booking_service.create(conn, prop, data)
    if problem:
        state["booking"] = None
        state["stage"] = "viewing"
        conversation.add(state, "agent",
                         "That did not go through: {}. Nothing has been booked.".format(problem),
                         kind="notice", chips=["Change the dates", "Show me other stays"])
        return conv

    state["reference"] = reference
    state["booking"] = None
    state["stage"] = "booked"
    conversation.add(
        state, "agent",
        ("Booked. Your reference is {}. This is a demo booking: nothing is charged, "
         "the property is not contacted, and it is held under sample guest details, "
         "so no contact details were stored.").format(reference)
        if demo.enabled() else
        "Booked. Your reference is {}.".format(reference),
        kind="booking",
        payload={
            "reference": reference,
            "card": load_card(conn, prop, state["slots"]),
            "check_in": data["check_in"],
            "check_out": data["check_out"],
            "nights": data["nights"],
            "guests": data["guests"],
            "rooms": data["rooms"],
            "nightly_total": data["nightly_total"],
            "service_fee": data["service_fee"],
            "total": data["total_amount"],
            "guest_name": data["guest_name"],
            # In demo mode these are placeholders, and there is nothing to show.
            "guest_email": None if demo.enabled() else data["guest_email"],
            "guest_phone": None if demo.enabled() else data["guest_phone"],
            "url": "/booking/" + reference,
        },
        chips=["Plan the days", "Start over"],
    )
    return conv


def show_summary(conn, conv):
    state = conv["state"]
    draft = state["booking"]
    prop = current_property(conn, conv)
    data, errors = booking_service.validate(prop, {
        "check_in": draft["check_in"], "check_out": draft["check_out"],
        "guests": draft["guests"], "rooms": draft.get("rooms") or 1,
        "guest_name": draft.get("guest_name"), "guest_email": draft.get("guest_email"),
        "guest_phone": draft.get("guest_phone"), "notes": draft.get("notes") or "",
    })
    if errors:
        if "check_in" in errors or "check_out" in errors or "guests" in errors:
            state["booking"] = None
            state["stage"] = "viewing"
            clear_slots(conv, ["dates"])
            conversation.add(state, "agent", " ".join(errors.values()), kind="notice")
            return ask(conn, conv, "dates", {"source": "rules"})
        field = next((key for key in CONTACT_FIELDS if key in errors), None)
        if field:
            draft[field] = None
            return ask_field(conv, field, errors[field])
        conversation.add(state, "agent", " ".join(errors.values()), kind="notice")
        return conv

    conversation.add(
        state, "agent",
        ("Here is the booking. It goes in under sample guest details, so no contact "
         "details are stored. Say yes and it is written.")
        if demo.enabled() else
        "Here is the booking. Say yes and it is written.",
        kind="booking",
        payload={
            "reference": None,
            "card": load_card(conn, prop, state["slots"]),
            "check_in": data["check_in"],
            "check_out": data["check_out"],
            "nights": data["nights"],
            "guests": data["guests"],
            "rooms": data["rooms"],
            "nightly_total": data["nightly_total"],
            "service_fee": data["service_fee"],
            "total": data["total_amount"],
            "guest_name": data["guest_name"],
            # In demo mode these are placeholders, and there is nothing to show.
            "guest_email": None if demo.enabled() else data["guest_email"],
            "guest_phone": None if demo.enabled() else data["guest_phone"],
            "url": None,
            "draft": True,
        },
        chips=["Yes, book it", "Change the dates"],
    )
    return conv


def do_chat(conn, conv, reading):
    state = conv["state"]
    default = "Tell me where you would like to go and roughly when, and I will find the stays."
    text = safe_reply(conn, reading, default, facts=[default], prop=None)
    conversation.add(state, "agent", text, chips=[
        "A homestay in Coorg", "Backwaters near Alleppey", "Beaches near Gokarna"])
    return conv


# ------------------------------------------------------------------ asking

def next_question(conn, conv):
    slots = conv["state"]["slots"]
    if not (slots.get("place") or slots.get("state") or slots.get("features")):
        return "place"
    if not (slots.get("check_in") and slots.get("check_out")):
        return "dates"
    if not slots.get("guests"):
        return "guests"
    return None


QUESTION_TEXT = {
    "place": ("Where in South India? The stays are in Karnataka, Kerala, Tamil Nadu "
              "and Andhra Pradesh, or name a town: Coorg, Munnar, Hampi, Alleppey."),
    "dates": ("When are you going? Give me two dates, or say something like "
              "\"next weekend\" or \"for three nights from 24 December\"."),
    "guests": "How many of you are travelling?",
}


def ask(conn, conv, slot, reading):
    state = conv["state"]
    if slot in state["asked"] and state["messages"][-1].get("kind") == "ask":
        return conv
    state["asked"].append(slot)
    if state["stage"] in ("start", "collecting", "results"):
        state["stage"] = "collecting"
    default = QUESTION_TEXT[slot]
    # The model may phrase the question, but only if it really is a question:
    # a chatty "On it." must never replace the thing the app still needs.
    reply = (reading.get("reply") or "").strip()
    if reading.get("source") == "model" and reply.endswith("?") and guard.reply_ok(
            reply, guard.numbers_in(default), [], [], None):
        text = reply
    else:
        text = default
    chips = {
        "place": ["Coorg", "Munnar", "Alleppey", "Hampi"],
        "dates": ["Next weekend", "24 to 26 December", "For three nights from 3 January"],
        "guests": ["Just me", "Two of us", "Four of us"],
    }[slot]
    conversation.add(state, "agent", text, kind="ask", chips=chips)
    return conv


def ask_field(conv, field, problem=""):
    state = conv["state"]
    text = FIELD_QUESTIONS[field]
    if problem:
        text = problem + " " + text
    conversation.add(state, "agent", text, kind="ask")
    return conv


def first_missing(draft):
    if demo.enabled():
        # Nothing is asked for and nothing is kept: the booking is written
        # under the placeholder guest.
        return None
    for field in CONTACT_FIELDS:
        if not draft.get(field):
            return field
    return None


def booking_ready(draft):
    return bool(draft) and first_missing(draft) is None


# ------------------------------------------------------------------ lookups

def search_stays(conn, conv):
    """Run the search the slots describe, relaxing in a fixed order."""
    slots = conv["state"]["slots"]
    notes = []

    def run(features=True, prices=True, state=True):
        return database.search(
            conn,
            state=slots.get("state") if state else None,
            place=slots.get("place"),
            property_type=slots.get("type"),
            min_price=slots.get("min_price") if prices else None,
            max_price=slots.get("max_price") if prices else None,
            guests=slots.get("guests"),
            feature_groups=slots.get("features") if features else None,
        )

    results = run()
    if not results and slots.get("features"):
        results = run(features=False)
        if results:
            notes.append("Nothing had {} as well, so I dropped that.".format(
                " and ".join(" or ".join(group) for group in slots["features"]).lower()))
    if not results and (slots.get("min_price") or slots.get("max_price")):
        results = run(features=False, prices=False)
        if results:
            notes.append("Nothing came in at that budget, so these are the closest, cheapest first.")
    if not results and slots.get("state") and slots.get("place") is None:
        results = run(features=False, prices=False, state=False)
        if results:
            notes.append("Nothing is listed in {} yet, so these are from the other states.".format(
                slots["state"]))

    if slots.get("check_in") and slots.get("check_out"):
        database.with_availability(conn, results, slots["check_in"], slots["check_out"])
        results = [prop for prop in results if prop["rooms_free"] >= 1]
        if not results:
            notes.append("Every stay that matched is fully booked for those dates.")
    return results, notes


def search_sentence(conn, slots, count):
    where = " across South India"
    if slots.get("place"):
        district = conn.execute(
            "SELECT 1 FROM properties WHERE district = ? LIMIT 1", (slots["place"],)
        ).fetchone()
        where = (" in " if district else " near ") + slots["place"]
    elif slots.get("state"):
        where = " in " + slots["state"]
    guests = ""
    if slots.get("guests"):
        guests = " for {} guest{}".format(slots["guests"], "" if slots["guests"] == 1 else "s")
    when = ""
    if slots.get("check_in") and slots.get("check_out"):
        when = ", " + fmt.date_range(slots["check_in"], slots["check_out"])
    budget = ""
    if slots.get("max_price"):
        budget = ", under {} a night".format(fmt.inr(slots["max_price"]))
    elif slots.get("min_price"):
        budget = ", from {} a night".format(fmt.inr(slots["min_price"]))
    return "{} stay{}{}{}{}{}.".format(count, "" if count == 1 else "s", where, guests, when, budget)


def load_card(conn, prop, slots=None):
    slots = slots or {}
    image = conn.execute(
        "SELECT path FROM property_images WHERE property_id = ? ORDER BY position LIMIT 1",
        (prop["id"],),
    ).fetchone()
    card = {
        "slug": prop["slug"],
        "name": prop["name"],
        "place": prop["place"],
        "state": prop["state"],
        "type": prop["type"],
        "price": prop["price_per_night"],
        "guests": prop["max_guests"],
        "rooms": prop["rooms"],
        "summary": prop["summary"],
        "image": image["path"] if image else None,
        "rooms_free": None,
        "check_in": slots.get("check_in"),
        "check_out": slots.get("check_out"),
    }
    if slots.get("check_in") and slots.get("check_out"):
        card["rooms_free"] = database.rooms_free(conn, prop, slots["check_in"], slots["check_out"])
    return card


def current_property(conn, conv):
    slug = conv["state"].get("focus")
    if not slug:
        return None
    return database.get_property(conn, slug)


def last_user_text(conv):
    for message in reversed(conv["state"]["messages"]):
        if message.get("role") == "user":
            return message.get("text") or ""
    return ""


def name_of(conn, slug):
    row = conn.execute("SELECT name FROM properties WHERE slug = ?", (slug,)).fetchone()
    return row["name"] if row else ""


def other_stays_free(conn, conv, prop):
    slots = conv["state"]["slots"]
    if not (slots.get("check_in") and slots.get("check_out")):
        return []
    rows = database.search(conn, state=prop["state"], guests=slots.get("guests"))
    database.with_availability(conn, rows, slots["check_in"], slots["check_out"])
    return [row["name"] for row in rows if row["rooms_free"] > 0 and row["slug"] != prop["slug"]][:3]


def fact_lines(conn, conv, prop):
    """The facts under an answer, so the traveller can check it against the row."""
    slots = conv["state"]["slots"]
    lines = ["{} a night, up to {} guests.".format(fmt.inr(prop["price_per_night"]), prop["max_guests"])]
    if slots.get("check_in") and slots.get("check_out"):
        free = database.rooms_free(conn, prop, slots["check_in"], slots["check_out"])
        lines.append("{} of {} rooms free for {}.".format(
            free, prop["rooms"], fmt.date_range(slots["check_in"], slots["check_out"])))
    if prop["amenities"]:
        lines.append("Listed amenities: " + ", ".join(prop["amenities"]) + ".")
    if prop.get("address"):
        lines.append("Address: " + prop["address"] + ".")
    return lines


def answer_from_row(conn, conv, prop, reading):
    """The rule-based answer: built from the row, one topic at a time."""
    text = last_user_text(conv).lower()
    slots = conv["state"]["slots"]
    name = prop["name"]

    if re.search(r"\b(price|cost|rate|how much|charge|tariff|expensive)\b", text):
        line = "{} is {} a night.".format(name, fmt.inr(prop["price_per_night"]))
        if slots.get("check_in") and slots.get("check_out"):
            nights = fmt.nights(slots["check_in"], slots["check_out"])
            money = booking_service.quote(prop, nights, 1)
            line += " {} nights is {}, including the 2% service fee.".format(
                nights, fmt.inr(money["total"]))
        return line

    if re.search(r"\b(guest|people|sleep|capacity|fit|how many)\b", text):
        return "{} takes up to {} guests.".format(name, prop["max_guests"])

    if re.search(r"\b(available|free|vacan|rooms? left|booked)\b", text):
        if slots.get("check_in") and slots.get("check_out"):
            free = database.rooms_free(conn, prop, slots["check_in"], slots["check_out"])
            if free:
                return "{} of {} rooms are free for {}.".format(
                    free, prop["rooms"], fmt.date_range(slots["check_in"], slots["check_out"]))
            return "No rooms are free for {}.".format(
                fmt.date_range(slots["check_in"], slots["check_out"]))
        return "{} has {} rooms in total. Give me dates and I will check what is free.".format(
            name, prop["rooms"])

    if re.search(r"\b(where|address|located|location)\b", text):
        return "{} is in {}, {} district, {}.".format(
            name, prop["place"], prop["district"], prop["state"])

    if prop["amenities"]:
        wanted = [amenity for amenity in prop["amenities"]
                  if nlsearch.has_word(" " + text + " ", amenity.lower().split()[0])]
        if wanted:
            return "Yes: {} lists {}.".format(name, ", ".join(wanted))
        asked = re.search(r"\b(?:have|has|with|there)\s+(?:a|an)?\s*([a-z\- ]{3,20})\b", text)
        if asked and re.search(r"\b(pool|spa|wifi|wi-fi|parking|breakfast|restaurant|"
                               r"pet|yoga|kitchen|tv|gym|ac|bar)\b", asked.group(1)):
            return "{} does not list {} among its amenities.".format(name, asked.group(1).strip())
    return "{} is a {} in {}, {}. {}".format(
        name, prop["type"], prop["place"], prop["state"], prop["summary"])


# ------------------------------------------------------------------ the guard

def safe_reply(conn, reading, default, facts=(), prop=None, allow_names=()):
    """Use the model's sentence only if it stays inside the facts it was given."""
    text = (reading.get("reply") or "").strip()
    if reading.get("source") != "model" or not text:
        return default

    allowed = guard.numbers_in(default) | guard.numbers_in(list(facts))
    blocked = []
    allowed_names = {str(name) for name in allow_names}
    if conn is not None:
        for row in conn.execute("SELECT name FROM properties").fetchall():
            if row["name"] in allowed_names:
                continue
            if not prop or row["name"] != prop["name"]:
                blocked.append(row["name"])
    amenities = reasons.all_amenities_in(conn) if (conn is not None and prop) else []
    if guard.reply_ok(text, allowed, blocked, amenities,
                      prop["amenities"] if prop else None):
        return text
    return default
