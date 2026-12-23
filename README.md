# StaySouth

A booking site for homestays, resorts and heritage stays across Karnataka, Kerala, Tamil Nadu and Andhra Pradesh, where the front door is a conversation instead of a form. You say the trip in your own words, and the concierge searches the real database, shows the real stays inside the chat, answers questions from each stay's own record, builds a day plan from real places nearby, and writes the booking with a reference you can look up again.

The model is not a chat bubble bolted onto a booking site. It is the only interface: it reads the message and decides the next step, and the application does every piece of work that follows. That split is the whole design, and it is what the rest of this README is about.

![The concierge](screenshots/01-concierge.jpg)

## What it does

- **Takes the trip in plain words.** "A quiet homestay in Coorg for two, next weekend." No form to fill in first.
- **Asks for what it still needs, one question at a time.** Place, dates, guests, and nothing it can work out for itself.
- **Shows real stays as cards inside the conversation.** Every card is a row from SQLite: the picture, the price, the guest limit and the rooms actually free for your dates.
- **Answers questions about a stay from that stay's record.** "Does it have a pool?" is answered from the amenities column, and the facts it answered from are printed under the answer so you can check it.
- **Builds the day plan** from the 102 real places in the attractions table, not from the model's memory of Munnar.
- **Books through the conversation.** It asks for name, email and phone, shows the summary, and only writes the row when you say yes. You get a reference like `SS-4KQ7PM`.
- **Remembers the conversation.** Every turn is saved in SQLite, so a reload, a restart or the same link on your phone carries on where you were.
- **Keeps the old pages.** `/browse`, `/search`, `/trip` and the stay pages are still there, linked from the header, for anyone who would rather use filters.

| The search, inside the chat | The plan it builds |
| --- | --- |
| ![Stays in the conversation](screenshots/02-conversation.jpg) | ![Day plan](screenshots/03-plan.jpg) |

| The booking it writes | On a phone |
| --- | --- |
| ![Booking](screenshots/04-booking.jpg) | ![Mobile](screenshots/06-mobile.jpg) |

The screenshots are from a copy with no API key, so the line under the composer says guided mode and the sentences are the app's own. With a key the same page shows the model name and the model writes the sentences; the cards, the facts, the plan and the booking are the same either way.

## The architecture

One message in, one turn out. The loop is the same whether a model reads the message or the rules do:

```
                     your message
                          |
                   1. read the turn            <- Gemini, or the rules
                          |                       (what did they mean, what next)
                   2. merge the slots          <- only values that exist in the data
                          |
                   3. run the action           <- code: search, load, answer, plan, book
                          |
                   4. write the reply          <- the model's sentence, if it passes the check
                          |                       otherwise a line built from the row
                   5. save the conversation    <- SQLite, one JSON document
                          |
                       the page
```

### What the model decides

- What the traveller means: place, dates, guests, budget, the things they want.
- Which action to take next: search, look at a stay, answer a question, plan, book, confirm, start over.
- Which question to ask when something is missing.
- How to say it, in one or two sentences.

It returns JSON and nothing else:

```json
{"action": "search",
 "slots": {"place": "Munnar", "guests": 2, "check_in": "2026-12-24", "check_out": "2026-12-26"},
 "slug": null,
 "clear": [],
 "booking": {"guest_name": null, "guest_email": null, "guest_phone": null},
 "reply": "Two nights in the tea country it is. Here is what I have."}
```

### What the code decides

- **Which stays exist.** The model never returns a property. It can only pick a slug that is already in the database, and an unknown slug is dropped and the search runs instead.
- **What a stay costs and whether it is free.** Price, guest limit, rooms and availability are read from the row at the moment they are shown, and checked again inside the booking transaction.
- **Whether a search can run at all.** If place, dates or guests are still missing, the app asks, whatever the model wanted to do.
- **Whether the model understood anything at all.** If its slots come back empty, the same sentence is read by the rules before the traveller is asked to repeat themselves.
- **Whether the model's sentence is true.** Before a sentence is shown it is checked against the facts it was given: every number in it has to be a number we supplied, it may not mention a rating, a review or a distance, it may not give the stay an amenity the stay does not have, and it may not name a different property. A sentence that fails is replaced by one built from the row.
- **What the booking contains.** The booking is written from the draft the app captured when the booking started, not from whatever the conversation says now.
- **The reference.** Generated by the app, unique in the database.

The reason for the split is simple: the model is good at language and unreliable about facts. A sentence that sounds right can put a pool in a homestay that has none, or a price that is 4,999 instead of 11,000. So the model is given the facts, and the facts are checked after it speaks.

### The conversation state

The whole conversation is one JSON document in the `conversations` table:

```json
{"stage": "booking",
 "slots": {"place": "Munnar", "state": "Kerala", "guests": 2,
           "check_in": "2026-12-24", "check_out": "2026-12-26",
           "max_price": null, "features": []},
 "focus": "windermere-estate",
 "results": ["windermere-estate"],
 "booking": {"slug": "windermere-estate", "check_in": "2026-12-24",
             "check_out": "2026-12-26", "guests": 2, "rooms": 1,
             "guest_name": "Priya Nair", "guest_email": "priya@example.com",
             "guest_phone": "98470 12345"},
 "messages": [ ... ]}
```

`stage` moves through `start`, `collecting`, `results`, `viewing`, `planning`, `booking` and `booked`. `focus` is the stay being discussed, `results` is what was on screen, which is how "the second one" resolves.

The id in the URL is the conversation, which is what makes it shareable and what makes a reload work. It also means anyone with the link can read that chat, so the demo does not treat a conversation as private.

The `booking` draft is what makes the confirmation trustworthy. It is created when the booking starts, from the slug, dates and guests in `slots`. If any of those change, the draft is cleared and the traveller is told so. A confirmation and the row that gets written are therefore the same four values, by construction, not by careful coding.

### Without an API key

The site runs the same conversation with no key at all. `rules_turn()` reads the message with keyword matching and a small date parser ("next weekend", "24 to 26 December", "for three nights from 3 January"), and the same actions run. The replies are plainer because the app writes them, and a line under the composer says **guided mode** so nobody is confused about what they are looking at. The plan falls back to the app's own layout of the real places.

A key is one environment variable:

```
GEMINI_API_KEY=...
```

With it set, the header shows the model name and the same page is read and phrased by the model. Nothing else changes, which is the point: the model is the reader, not the engine.

## Stack

| Layer | Choice | Why |
| --- | --- | --- |
| Web | Flask 3 | A URL maps to a function and the function returns HTML. Small enough to read end to end. |
| Data | SQLite | A real SQL database in one file. The schema is plain SQL you can read in a minute. |
| Templates | Jinja2 | Server-rendered, so the conversation works with JavaScript off. |
| Front end | Hand-written CSS, two small JS files | No build step. The chat's JS only appends what the server sends back. |
| Model | Gemini `gemini-2.5-flash` | Free tier, one HTTPS call per message, no SDK. |
| Weather | [Open-Meteo](https://open-meteo.com/) | Free, no key. |
| Geocoding | [Nominatim](https://nominatim.openstreetmap.org/) | Free, no key, used for place suggestions on the browse pages. |
| Maps | OpenStreetMap embed | Free, no key. |

## Run it locally

You need Python 3.9 or newer.

```bash
git clone https://github.com/sumanthvarap/staysouth.git
cd staysouth

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python seed.py                   # builds instance/stays.db: 23 stays, 102 places to visit
python app.py                    # http://127.0.0.1:5000

# optional: cp .env.example .env and paste a free Gemini key into it.
# It runs without one, in guided mode.
```

Then open `http://127.0.0.1:5000` and type something like *a quiet homestay in Coorg for two, next weekend*.

## Configuration

| Variable | What it does |
| --- | --- |
| `GEMINI_API_KEY` | Switches the concierge from guided mode to the model. Free key from [aistudio.google.com/apikey](https://aistudio.google.com/apikey). |
| `GEMINI_MODEL` | Model name. Defaults to `gemini-2.5-flash`. |
| `SECRET_KEY` | Flask session key. Any long random string. |
| `DATABASE_PATH` | Where the SQLite file lives. Defaults to `instance/stays.db`. |
| `GOOGLE_MAPS_API_KEY` | Optional. If set, the stay pages use Google Maps instead of the keyless OpenStreetMap embed. |
| `PORT` | Port for `python app.py`. Defaults to 5000. |
| `DEMO_MODE` | On by default. Keeps a public copy from holding anyone's contact details. Set `0` for the full behaviour. See below. |

### Demo mode

The copy that goes on the internet is a portfolio demo, which means strangers will open it,
and some of them will type their real name, email address and phone number into a booking
form on a site that belongs to me. Demo mode is on by default so that nothing of theirs ends
up in my database:

- a booking is written under the placeholder guest `Sample guest / demo@example.com`, whatever
  was typed, and the notes field is dropped;
- the concierge never asks for a name, an email or a phone number, because it has nothing to
  ask for;
- any email address or phone number typed into the chat is replaced with `[email hidden]` or
  `[phone hidden]` before the conversation is saved, so a stored transcript cannot hold
  someone's contact details;
- a conversation belongs to the browser that started it. Open someone else's chat link and
  you get an explanation, not their trip.

Set `DEMO_MODE=0` to turn all of that off and get the full flow, where the guest's own details
are asked for and kept. That is what the tests use for the booking flow they check.

## Project structure

```
app.py                  routes: the chat, and the pages underneath it
api.py                  the JSON API, including /api/chat
db.py                   connection, schema, every query
schema.sql              five tables plus the conversations table
seed.py                 loads the stays and the places
seed_data.py            23 real properties
attractions_data.py     102 real places to visit
services/
  concierge.py          one turn end to end: read, merge, act, reply
  chatmodel.py          the prompt, and cleaning what comes back
  guard.py              the check every model sentence has to pass
  conversation.py       the state document: load, save, reset
  nlsearch.py           sentence -> filters, by model or by rules
  dates.py              dates out of a sentence, for the rules path
  planner.py            the day plan, from the attractions table
  reasons.py            one line per result, checked against the row
  bookings.py           validation and the booking transaction
  grounding.py          the small text checks
  weather.py, geo.py, cache.py, env.py, format.py, chatview.py
templates/
  chat.html             the conversation
  _chat_message.html    one message, used by the page and by the JSON reply
  index.html, search.html, property.html, booking.html, ...  the pages underneath
tests/
  test_concierge.py     the conversation, with and without a model
  test_ai_layer.py      the search reading, the reasons and the plan
```

## The data model

Five tables plus the conversation store.

- `properties` — the 23 stays: name, type, state, district, place, address, coordinates, price, guest limit, rooms, amenities (a JSON array), the property's own website.
- `property_images` — pictures with their credit and licence.
- `bookings` — the reference, the stay, the guest, the dates, the money, the status.
- `attractions` — 102 real places with the district they belong to and a rough distance from the town. The planner may only use these.
- `api_cache` — weather and geocoding answers, with a timestamp.
- `conversations` — one row per chat: the JSON document above.

There is no "available" column, and no rating, review or distance field on a property. The site cannot show a rating because there is nowhere to get one from.

## How availability works

Availability is a query, not a flag. Two stays overlap when one starts before the other ends and ends after the other starts:

```sql
check_in < your_check_out AND check_out > your_check_in
```

The rooms of the overlapping bookings are summed and compared with the property's room count. The check and the insert happen inside one `BEGIN IMMEDIATE` transaction, so two people booking the last room at the same moment cannot both succeed. The second gets a message asking for other dates, and the conversation says plainly that nothing was booked.

## The pages underneath

The conversation is the front door, but everything is still reachable by URL:

- `/browse` — the original home page: featured stays, the state tiles, the filter form.
- `/search` — filters in the URL, so a search can be bookmarked or shared.
- `/trip` — the sentence-to-filters page from the previous version, which shows what it understood as chips you can edit.
- `/stays/<slug>` — photos, address, map, amenities, the forecast for your dates, the day plan, and the booking form.
- `/booking/<reference>` and `/find-booking` — the confirmation and the lookup.
- `/credits` — photo credits.

| The pages underneath | |
| --- | --- |
| ![Browse](screenshots/05-browse.jpg) | ![Stay page](screenshots/07-stay.jpg) |
| ![Sentence search](screenshots/08-trip.jpg) | |

Keeping them is deliberate. The chat is the better way in, but a page that works without JavaScript and can be linked to is worth keeping, and the booking service behind both is the same code.

## The API

```bash
# one message in, the new messages out
curl -s localhost:5000/api/chat -H 'Content-Type: application/json' \
  -d '{"message": "a homestay in Coorg for two, 24 to 26 December"}' | jq

# carry on with the id it returned
curl -s localhost:5000/api/chat -H 'Content-Type: application/json' \
  -d '{"conversation_id": "cv-...", "message": "the first one"}' | jq

# the rest of the API
curl -s 'localhost:5000/api/properties?state=Kerala&type=resort' | jq
curl -s 'localhost:5000/api/availability?property=windermere-estate&check_in=2026-12-24&check_out=2026-12-26' | jq
curl -s 'localhost:5000/api/trip?q=backwaters%20for%20two' | jq
curl -s 'localhost:5000/api/plan?property=windermere-estate&plan=1' | jq
```

## Tests

```bash
python -m unittest discover -s tests
```

47 tests, no API key and no network. The Gemini endpoint is replaced by a small HTTP server inside the test, so the request the app builds and the JSON it parses are exercised for real.

The conversation tests are the ones worth reading:

- a full conversation that ends in a booking, and the reference it shows is then read back out of the database, with the same dates and the same total;
- it asks one thing at a time, and never asks for something it was already told;
- a question is answered from the row, and the facts under the answer match the row;
- changing the dates mid-booking clears the draft and asks again;
- naming a different stay mid-booking clears the draft rather than moving the booking;
- a sold-out property says so and writes nothing;
- the plan is built without a model, from real places;
- the conversation survives a reload.

And for the model's half:

- its action is executed by the app, and its sentence is used;
- a stay it invents is not shown;
- a price it invents never reaches the page;
- an amenity the stay does not have is replaced by the factual answer;
- it cannot skip the questions the app still needs answered;
- a model failure drops into the guided flow instead of an error page.

## Deploying for free

Render's free tier is enough, and the repo has everything it needs.

1. Push this repo to GitHub.
2. On [Render](https://render.com), **New → Web Service**, connect the repo.
3. Build command `pip install -r requirements.txt`, start command `python seed.py && gunicorn app:app --bind 0.0.0.0:$PORT`.
4. Add `GEMINI_API_KEY` in the environment tab if you want the model. Without it the site runs in guided mode.
5. Add a persistent disk mounted at `/opt/render/project/src/instance` if you want bookings to survive a redeploy. The free tier restarts the service, and a SQLite file on the ephemeral disk goes with it.

PythonAnywhere works too: a Flask app, the same commands, and the SQLite file lives in your home directory.

## What I would add next

- **Accounts**, so a booking belongs to a person and they can see their trips.
- **Payment**, held as pending until it succeeds, released if it does not. Right now the booking stops at a confirmed reservation, and the site says so.
- **A real inventory model.** A property has room types, not one number of rooms.
- **Postgres**, when there is more than one writer.
- **Streaming the reply**, so the model's sentence appears as it is written instead of after it is finished.
- **A second action the model can take: compare.** "Which of these two is better for us" is the one question the app cannot answer yet, because "better" is a judgement and the app only holds facts.

## About the data

The 23 properties are real places in the four states, with their real addresses and links, checked in December 2026. The prices are indicative and the room counts are sample inventory. The bookings are demo bookings: no money changes hands and nothing reaches the properties. The 102 places to visit are real landmarks, with a rough road distance from the town.

## Photo credits

The pictures are Creative Commons photographs of the area, credited per image on the [credits page](templates/credits.html) and in the `property_images` table. They are pictures of the region, not of the specific property.

## Licence

MIT.
