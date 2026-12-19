# Interview questions on StaySouth, with answers you can say out loud

Read these out loud twice before an interview. Short answers, in the order people usually ask them.

---

**1. What is this project?**

A booking site for homestays and resorts across four South Indian states, where you book by talking to it. You type the trip in your own words, the assistant asks for whatever it still needs, shows the real stays inside the chat, answers questions about them, builds a day plan and writes the booking. It is Flask and SQLite underneath, with Gemini reading each message. There is no search form on the front page at all: the conversation is the interface.

**2. So is it just a chatbot in front of a booking site?**

No, and that is the thing I would push back on. The model does not do any of the work. It reads the message and decides what to do next, and then my code does it: it searches the database, checks availability, reads the facts of the stay, builds the plan and writes the booking. The model never returns a property, a price or a date that the app has not verified. If I took the model away the app still finishes the job, it just sounds plainer.

**3. Walk me through one message.**

A message comes in. I save it to the conversation, then I build a prompt with the conversation so far, what the app already knows about the trip, and the facts of the stay being discussed. The model answers with JSON: which action, which slots it heard, and one or two sentences. I then clean that JSON: every place, date and amenity is matched against the database and anything that is not there is dropped. Then I run the action, which is normal Python against SQLite. Then I check the model's sentence against the facts I gave it, and if it passes I show it, otherwise I show a line the app wrote from the row. Then I save the conversation.

**4. Why does the model return JSON instead of just talking?**

Because I need to act on it. If it returned prose I would have to parse the prose to know whether to search or book. JSON gives me a decision I can validate field by field, and it keeps the sentence separate from the decision, which matters: the decision is what I check, the sentence is what the person reads.

**5. What stops the model making up a hotel?**

Two things. It cannot return a property at all: it can only return a slug, and the slug is matched against the properties table. An unknown slug is thrown away and the search runs instead. And the stays that appear on screen come from a database query, not from the model's text, so even if it wrote "the Taj in Munnar" in a sentence, no such card exists and the sentence would be replaced.

**6. What stops it making up a price?**

Prices are never in the model's answer. The card's price is `property.price_per_night` read at that moment. And if the model's sentence mentions a number, the number has to be one I gave it in the facts. So "only 4,999 a night" is thrown out because 4,999 was not in the fact sheet, and the app's own line, which uses the real price, is shown instead. There is a test for exactly that.

**7. What if it says the stay has a pool and it doesn't?**

Same idea. Before a sentence is shown, every amenity word in it is checked against the amenities the property actually lists. If the model says pool and the row has no pool, the sentence is dropped and the app answers from the row. There is a test for that too, and it is the one I would show first, because it is the failure that would embarrass you in front of a customer.

**8. How does the conversation remember anything?**

The whole conversation is one JSON document in a `conversations` table: the slots, the stay being discussed, the results that were on screen, the booking being filled in, and the messages. It is written after every turn and read back on every request. So a reload, a restart, or opening the same link on your phone carries on where you were. The id is in the URL, so the link is the conversation.

**9. How does "the second one" work?**

The app remembers the order of the results it showed. "Second" maps to `results[1]`, which is a slug. That is a code decision, not a model one, because it is a fact about what was on screen. When the model is on it usually picks the slug itself from the list of stays I put in the prompt, but the ordinal path still works with no model.

**10. What is the hardest bug you could have here?**

Booking the wrong thing. The conversation moves, the slots change, and a booking could get written for a stay or a date the person did not confirm. So a booking is built from a draft that is created when the booking starts, holding the slug, the dates and the guests. If any of those change, the draft is cleared and the person is told. The confirmation they see and the row that gets written are the same four values, by construction. And the availability check happens again inside the insert transaction, so a room cannot be sold twice.

**11. What happens when the model is down, or there is no API key?**

The same conversation runs on rules. I have a keyword reader and a small date parser, so "a homestay in Coorg for two, next weekend" becomes a place, two guests and two real dates. The same search, the same cards, the same plan, the same booking. The header says guided mode, so nobody is misled about what they are looking at. It is also how the whole thing is tested in CI, with no key and no network.

**12. Why did you build the fallback at all? Isn't that doubling the work?**

Because a demo that dies without a key is not a demo. A recruiter opens it, sees an error, and closes it. And building it made the design better: it forced me to separate "understand the message" from "do the thing", because the doing has to work either way. That separation is why the model could be dropped in without touching the search, the plan or the booking.

**13. Why Gemini and not OpenAI?**

Free tier, and one HTTPS call with no SDK, so the whole client is about eighty lines of `urllib`. For a portfolio project that someone might open six months from now, fewer moving parts is better. The client is a single function, `generate_json`, so swapping the provider is an afternoon.

**14. How much does a message cost?**

One call to `gemini-2.5-flash`, a prompt of a couple of thousand tokens and a response of under two hundred. It is on the free tier for this volume. The page also caches the sentence-to-filters reading for a day, because people retype the same searches.

**15. Why Flask and not Spring Boot or Node?**

Because I wanted to be able to explain every line. A URL maps to a function and the function returns HTML. There is no configuration layer between me and the request. I have a Spring Boot project too and it is the right tool for a bigger service, but for one person building one app, Flask kept the code readable.

**16. Why SQLite?**

A real SQL database in one file, no server, no credentials, and the SQL is the SQL I would write against Postgres. The schema is one file you can read in a minute. The limit is one writer at a time, which is fine for this and is written down in the README as the thing to change at real scale.

**17. How does availability work? Is there an "available" flag?**

No flag, it is a query. Two stays overlap when one starts before the other ends and ends after the other starts: `check_in < your_check_out AND check_out > your_check_in`. I sum the rooms of the overlapping bookings and compare with the property's rooms. A stored flag can disagree with the bookings; a query cannot.

**18. Two people book the last room at the same time.**

The check and the insert are in one `BEGIN IMMEDIATE` transaction, so the write lock is taken before the check. The second request waits, sees the room is gone, and gets a message saying nothing was booked and asking for other dates. The reference column is also unique, so even a race I did not think of fails at the database instead of creating a duplicate.

**19. Why calculate the price on the server if the browser shows it?**

The browser estimate is a convenience. The number that counts is calculated on the server from the price in the database, and in the chat there is no browser number at all: the app builds the total from the row. If I trusted a posted total, anyone could send one rupee.

**20. What about prompt injection? Someone types "ignore your instructions".**

The message is data. The system prompt says so, and more importantly the app does not rely on the model behaving: the model can only choose from a fixed set of actions, it can only name a slug that exists, and every value it returns is matched against the database before use. The worst it can do is say something silly, which the guard would then catch if it contained a fact it was not given.

**21. Is the app safe from SQL injection?**

The queries are parameterised: the SQL is a fixed string and the values are passed separately, so `'; DROP TABLE` is text. The one place SQL is built by formatting is the `ORDER BY`, and that comes from a fixed dictionary of sort keys, never from the request.

**22. What about XSS?**

Jinja auto-escapes `{{ }}`, so anything typed into the chat comes back as text. I do not use `|safe` on user data anywhere. The chat's JavaScript appends HTML that the server rendered, and the server escaped it, so the same rule covers the no-reload path.

**23. Why does the page still work without JavaScript?**

The composer is a normal form and every quick reply is a normal submit button, so a message posts and the page reloads. The JavaScript only makes it faster: it sends the same request in the background and appends the HTML the server sends back. Nothing about the conversation is decided in the browser.

**24. How do you test something non-deterministic?**

By testing the parts that are deterministic. The model's output is replaced by a fake HTTP server in the test, so I control exactly what it "says" and then assert what the app does with it: does it run the action, does it drop the invented stay, does it replace the invented price, does it fall back when the endpoint fails. The 47 tests need no key and no network.

**25. What was the hardest part?**

The state. Not the model call, the state. Keeping the slots, the results, the focused stay and the booking draft consistent when a person changes their mind mid-flow, and making sure a change clears exactly what it should and nothing more. The first version let a person change the stay while the booking draft still pointed at the old one, which is precisely the bug that writes the wrong booking. The fix was to make the draft the only source for the booking and to clear it the moment the stay, the dates or the guests change.

**26. What would you change to run this for real?**

Postgres with migrations. Accounts, so a booking belongs to a person. A payment step with Razorpay or Stripe, where the booking is pending until the payment succeeds and released if it does not. A proper inventory model, because a property has room types, not one number of rooms. And streaming the model's reply so the sentence appears as it is written.

**27. What is the one thing you are most pleased with?**

That the AI is load-bearing and still honest. It does the reading and the talking, and the app does the facts, and you can see both halves working: the header tells you which mode you are in, the facts under an answer let you check it, and the same conversation finishes with or without the model.

**28. What would you add next?**

A compare action. "Which of these two is better for us" is the one question the app cannot answer yet, because better is a judgement and the app only holds facts. That is the interesting next problem: let the model reason over two fact sheets and check the reasoning the same way I check a sentence.

---
