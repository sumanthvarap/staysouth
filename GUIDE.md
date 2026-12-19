# Guide: run it, understand it, deploy it

This is the walkthrough version of the README. It assumes you have never run a Flask project before.

## 1. Run it on your laptop

You need Python 3.9 or newer. Check with:

```bash
python3 --version
```

Then, from the project folder:

```bash
python3 -m venv .venv          # creates a private Python for this project
source .venv/bin/activate      # macOS/Linux. On Windows: .venv\Scripts\activate
pip install -r requirements.txt
python seed.py                 # builds the database: 23 stays, 102 places to visit
python app.py
```

Open http://127.0.0.1:5000 in a browser. `Ctrl+C` in the terminal stops the server.

The site runs without any API key. The header will say **Guided mode**, and the same conversation runs on keyword rules. To switch the model on, copy `.env.example` to `.env` and paste a free key from [aistudio.google.com/apikey](https://aistudio.google.com/apikey) into `GEMINI_API_KEY`. Then the header shows `gemini-2.5-flash reading the conversation` and the same page is read and phrased by the model. Nothing else changes.

Things to click through when it starts:

1. **The chat.** Type: `A quiet homestay in Coorg for two, next weekend`. It shows the real stays as cards.
2. **Talk to it.** Say `tell me about the first one`, then `does it have a pool?`. The answer comes from the stay's row, and the facts it used are printed under the answer.
3. **Plan.** Say `plan the days`. It builds a plan from the real places near the stay.
4. **Book.** Say `book it`. It asks for your name, then email, then phone, shows the summary, and only writes the booking when you say yes. You get a reference like `SS-4KQ7PM`.
5. **Change your mind mid-booking.** Say `change the dates`. The draft is cleared and it asks again; nothing is booked against the old dates.
6. **Reload the page.** The conversation is still there, because it lives in SQLite and the URL.
7. **Look it up.** Paste the reference into **Find a booking** in the header.
8. **The old way in.** **Browse stays** in the header is the previous version of the site: filters, the stay pages, the booking form, the forecast and the plan.

If something breaks, the terminal shows the traceback. The most common one is a missing `instance/stays.db`, which means `python seed.py` was not run.

## 2. What each file does, in plain words

| File | In plain words |
| --- | --- |
| `app.py` | The routes. `/` opens a conversation, `/chat/<id>` shows it, `POST /chat/<id>` takes one message. The older pages (`/browse`, `/search`, `/trip`, `/stays/<slug>`, `/booking/<reference>`) live here too. |
| `api.py` | The same logic as JSON, under `/api/...`, including `/api/chat`. |
| `services/concierge.py` | **The heart.** One turn: read the message, merge what it understood, run the action, write the reply, save. Both the model path and the rules path end up here. |
| `services/chatmodel.py` | Builds the prompt for one turn, and cleans what comes back: actions, slots, dates, the slug. |
| `services/guard.py` | The check a model sentence has to pass before anyone sees it. |
| `services/conversation.py` | The conversation document: create, load, save, reset, and what the page may show of it. |
| `services/nlsearch.py` | Sentence to filters, by model or by keyword rules. |
| `services/dates.py` | Dates out of a sentence, for the rules path: "next weekend", "24 to 26 December", "for three nights". |
| `services/planner.py` | The day plan from the attractions table, with or without the model. |
| `services/bookings.py` | The booking rules, and the transaction that stops two people taking the last room. |
| `services/reasons.py` | The one-line reason for the top matches, and the check it has to pass. |
| `services/grounding.py` | Small text checks: the numbers we gave it, the amenities the property has, no distances or ratings. |
| `services/weather.py`, `geo.py`, `cache.py` | Open-Meteo, Nominatim, and the cache table that keeps both polite. |
| `services/format.py` | `₹1,23,456` and `24 Dec`, shared by the chat and the pages. |
| `services/chatview.py` | Renders one message once, for the page and for the JSON reply. |
| `db.py` | All the SQL. Connections, search, availability, bookings. One place to look when a number is wrong. |
| `schema.sql` | The tables, as plain SQL you can read top to bottom. |
| `seed.py`, `seed_data.py`, `attractions_data.py` | The 23 stays, the 102 places, and the loader. |
| `templates/chat.html`, `_chat_message.html`, `_chat_card.html` | The conversation and the pieces inside it. |
| `static/css/style.css` | The design, in one file. |
| `static/js/chat.js` | Optional: sends the message without reloading and appends what the server sends back. Turn JavaScript off and the chat still works. |
| `tests/test_concierge.py` | The conversation, with and without a model. |
| `tests/test_ai_layer.py` | The search reading, the reasons and the plan, against a stub Gemini endpoint. |

## 3. What happens when someone books through the chat, step by step

This is the answer to "walk me through a request".

1. **The message** posts to `/chat/cv-xxxxxxxxxx`.
2. **`concierge.respond()`** saves it to the conversation, then asks `chatmodel.read_turn()` (or `rules_turn()` with no key) what it means. The answer is an action, some slots, maybe a slug, maybe contact details, and a sentence.
3. **Cleaning.** Every slot is matched against the database: a place that no property is in is dropped, a date in the past is dropped, an amenity nobody lists is dropped, a slug that does not exist is dropped.
4. **The action runs.** If it is `book`, the app checks the stay is focused, the dates and guests are known, and the rooms are free. It then creates the booking draft, which holds the slug, the dates and the guests, and asks for the first missing contact detail.
5. **Each reply** fills one field, validated the same way the old form validates it: an email has to look like an email, a phone has 7 to 15 digits, a name is at least two characters.
6. **The summary** is built by `bookings.validate()` from the draft, so the nights, the total and the fee are the same numbers the row will get.
7. **"Yes"** calls `bookings.create()`, which opens `BEGIN IMMEDIATE`, re-checks availability inside the transaction, generates a reference, inserts and commits. The chat shows the reference and a link to the confirmation page.
8. **Anything that changes the stay, the dates or the guests** clears the draft first, so a booking can never be written for something the person did not confirm.

The price is always calculated on the server from the property's stored price. In the chat there is no browser number at all.

## 4. Deploy it for free

### Option A - Render

1. Push the project to GitHub.
2. On [render.com](https://render.com), **New → Web Service**, pick the repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `python seed.py && gunicorn app:app --bind 0.0.0.0:$PORT`
5. Environment variables: `SECRET_KEY` with a long random string, and `GEMINI_API_KEY` if you want the model.
6. Deploy.

Two honest caveats. On the free plan the service sleeps after inactivity, so the first visit after a quiet spell takes a few seconds. And the free plan does not keep a disk between deploys, so bookings and conversations reset; for a portfolio demo that is usually fine, and the fix is a paid disk mounted at `instance/` or Postgres.

### Option B - PythonAnywhere

Free tier, files stay on disk, which suits SQLite better.

1. Create a free account, open a **Bash** console.
2. `git clone` your repo, `cd` into it.
3. `mkvirtualenv --python=/usr/bin/python3 staysouth`, then `pip install -r requirements.txt`.
4. **Web → Add a new web app → Flask**, point it at the project folder.
5. In the WSGI file, import `app` from your `app.py`.
6. Run `python seed.py` in the console once.

### Before you show it to anyone

- Set a real `SECRET_KEY`.
- Set `GEMINI_API_KEY`, or the first thing a visitor sees is **Guided mode**.
- Check that `instance/` and `.env` are not in the repository (`.gitignore` already covers them).
- Open the live URL on your phone once. The layout is responsive, but check it anyway.

## 5. How to talk about it in 60 seconds

> "It is a booking site for homestays across South India where the interface is a conversation. There is no search form on the front page: you type the trip, and an assistant asks for what it still needs, shows the real stays inside the chat, answers questions about them, builds a day plan and writes the booking. The model is Gemini, and the important part is what it is not allowed to do. It reads the message and decides the next step, but it never returns a property, a price or a date. It can only pick a slug that exists, and the card on screen comes from a database query. Its sentence is checked against the facts I gave it before it is shown, so if it says a stay has a pool it does not have, the sentence is thrown away and the app answers from the row. The whole conversation is one JSON document in SQLite, and a booking is written from a draft captured when it started, so it can never be written for the wrong stay or the wrong dates. And it runs with no API key at all, on rules, which is also how it is tested."

Then stop. Let them ask. The questions they will ask are in `INTERVIEW.md`.
