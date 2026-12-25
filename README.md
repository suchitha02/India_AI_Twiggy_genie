# Twiggy Genie

Food ordering for any MCP client, with allergy, diet and budget rules enforced in code.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
python -m pytest
```

SQLite is used unless `DATABASE_URL` is set (see `.env.example`; settings go in `.env`,
which is loaded automatically). Use Postgres in production: its row locks handle
simultaneous requests. The database is created and seeded on first start.
API docs: http://localhost:8000/docs

Orders are simulated: the status moves one stage every `SIM_STEP_SECONDS` (default 60), so an
order goes PLACED > ACCEPTED > PREPARING > OUT_FOR_DELIVERY > DELIVERED in 4 minutes, and can be
cancelled only in the first two. The ETA on the order card is the estimate quoted at checkout.
The card notes "Demo simulation: each stage advances every minute".

## Deploy

Any host that runs a Python web service works (for example Render, Railway or Fly.io) with a
Postgres database.

- Python version: `.python-version` (3.14.7). Install: `pip install -r requirements.txt`
  (exact versions, checked on a clean virtual environment).
- Start command (also in `Procfile`), one worker:
  `python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`.
  One worker because chats, the one-turn-at-a-time lock and the rate limit are kept in memory.
- On first start the app creates the tables and loads `data/restaurants.json` and
  `data/dishes.json` if the database is empty. Later starts leave the data alone.
- Health check path: `/health`. It runs `SELECT 1` and returns 503 if the database does not answer.

Environment variables (set them in the host's dashboard; never commit `.env`):

| Variable | Needed | What it does |
| --- | --- | --- |
| `DATABASE_URL` | Yes in production | Postgres URL; `postgres://` and `postgresql://` both work. Unset: a local SQLite file `twiggy.db`, which a host may wipe on each deploy |
| `GOOGLE_API_KEY` | Yes, for Genie | Gemini API key. Without it the API and MCP server work, Genie does not |
| `GENIE_MODEL` | No | Gemini model name. Default `gemini-3.8-flash` |
| `GROQ_API_KEY` | No | Backup AI provider (Groq). When set, a Gemini quota error (429), server error (5xx), timeout or connection error gets one try with Groq instead. Unset or empty: no backup, exactly as before |
| `GROQ_MODEL` | No | Groq model name. Default `openai/gpt-oss-120b` (a production Groq model with tool use; it makes one tool call at a time) |
| `GEMINI_FORCE_FAIL` | No, testing only | `1` makes Genie treat Gemini as down, to check the Groq backup by hand. Never set it on the live server |
| `GENIE_MCP_URL` | No | Where Genie calls this server's MCP tools. Default `http://127.0.0.1:$PORT/mcp`, the server's own loopback address, so it does not depend on the public address. A trailing `/mcp` is optional |
| `TRUST_PROXY` | Check your host | `1` only behind exactly one reverse proxy (the host's load balancer): the rate limit then uses the last `X-Forwarded-For` entry. `0` when clients connect directly |
| `SIM_STEP_SECONDS` | No | Seconds per order stage in the delivery simulator. Default `60` (delivered after 4 minutes) |
| `PORT` | Set by the host | The port to listen on; also used for the default `GENIE_MCP_URL` |

### Checking the backup provider by hand

Put `GROQ_API_KEY=...` and `GEMINI_FORCE_FAIL=1` in `.env`, restart the server and chat. Every
model call then goes to Groq: the chat answer's `usage.providers` says `{"groq": N}`, and the
eval table's Provider column says `groq`. Remove `GEMINI_FORCE_FAIL` afterwards.

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

## Try Genie in the terminal

Put `GOOGLE_API_KEY=...` in `.env` (it is loaded automatically and never committed), start the
server, then in a second terminal:

```bash
python scripts/chat.py --diet veg --allergens peanut --city Bengaluru --budget 500
```

Genie can search, fill the cart and preview, but the model never gets `place_order`. The app
shows the preview itself and places the order only when your whole reply is a yes.

## Connect an MCP client

The endpoint is `/mcp` (Streamable HTTP) with `Authorization: Bearer <token>`.

MCP Inspector: run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter
`http://localhost:8000/mcp` and add the Authorization header.

Claude Desktop (`claude_desktop_config.json`):

```json
{"mcpServers": {"twiggy": {
  "command": "npx",
  "args": ["mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${AUTH}"],
  "env": {"AUTH": "Bearer <token>"}
}}}
```

## Tools

Required: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`,
`place_order`, `track_order`, `cancel_order`.
Extra: `update_cart_item`, `remove_from_cart`, `clear_cart`, `order_history`.

## Rules and choices

- The saved budget never refuses; above it, the order needs a second yes, the same way as above
  Rs 2000 (for Genie, REST and MCP alike). The preview works, its Limit row is "info", and the first
  `place_order` returns `confirm_again` with a new id, naming the saved budget. A limit the user
  states (`max_total`) is hard: a dish or cart above it is refused with OVER_LIMIT. Genie's code reads the limit from the user's
  words ("under 150", "₹300", not "30 minutes") and sends it on every add and preview, and caps every
  search's max_price at it; the model cannot drop or raise it. New chat forgets it (`DELETE /api/cart/limit`, items kept).
- A diet word in a search's cuisine (jain, veg, non-veg ...) is ignored: the profile diet already filters.
- Above Rs 2000 (or the saved budget), the first `place_order` returns `confirm_again` with a new id.
- An allergy said in chat is kept for the account: clearing the cart or ordering does not forget it.
- A confirmation id is single use, lasts 10 minutes and dies if the cart changes.
- Restaurants must be flagged open and inside their opening hours (IST).
- In the dataset, no restaurant is open in Bengaluru, Delhi or Pune between 23:00 and 10:00, or in
  Chennai, Hyderabad or Mumbai between 02:00 and 10:00 (IST). A search then finds nothing, and
  Genie's code (not the model) says the city is closed and when the first restaurant opens.
- ETA = prep minutes + 3 minutes per km (20 km/h). The default address is the city centre.
- Restaurant descriptions are never stored or shown to a model.
- Allergens: in `data/dishes.json` an empty list `[]` means "none listed". The data cannot tell
  that apart from "not recorded", so the safety receipt always adds "Kitchen cross-contamination
  can't be verified from ingredient data." Spellings such as groundnut, peanuts, arachis and
  Peanut all count as peanut, for both what users say and what dishes list.
- Over MCP the server cannot prove a human said yes; the id only proves a matching preview.

## Feature status

| Requirement | Status |
| --- | --- |
| M1 sign up, log in, profile | Done: API and web page (sign up, log in, log out, profile form, remove a chat allergy) |
| M2 commerce API and simulator | Done |
| M3 MCP server | Done, tested with the official Python client |
| M4 Genie agent and web app | Agent loop, terminal chat, web chat, Confirm button and live cart panel done |
| M5 guardrails | Done in the backend |
| M6 evals | Pending |
| G1 streaming | Tool calls streamed to the page as they happen (server-sent events), shown as a trace under each reply. Word-by-word text streaming: not done |
| G3 live tracking in chat | Done: after an order is placed, an order card in the chat is updated by server-sent events (GET /api/orders/{id}/stream) until DELIVERED or CANCELLED, with Cancel while allowed; resumes after a refresh; with no active order, the most recent one is shown as a final card (no stream). The simulator moves one stage every SIM_STEP_SECONDS (default 60), so it delivers in about 4 minutes, sooner than the ETA it shows (the checkout estimate); the card says it is a demo simulation |
| Deployment, ARCHITECTURE.md | Pending |

## AI usage log

| Date | Tool | What it did | What I checked or changed |
| --- | --- | --- | --- |
| 21 Dec | Claude | Planned the project; wrote the first backend, MCP server and tests | _fill in_ |
| 21 Dec | Claude | Reviewed the code against the brief; made chat allergies survive clear_cart and place_order, with 2 tests | _fill in_ |
| 21 Dec | Claude | get_menu marks dishes not orderable, with a reason, when the restaurant is closed or in another city; 3 tests | _fill in_ |
| 21 Dec | Claude | Rate limit ignores a client's own X-Forwarded-For; TRUST_PROXY=1 uses the last entry; 4 tests | _fill in_ |
| 21 Dec | Claude | /mcp token check runs in a worker thread, not on the event loop; 1 test | _fill in_ |
| 21 Dec | Claude | Built the Genie agent loop (Gemini, over our own MCP), POST /api/genie/chat and scripts/chat.py; 20 tests with a scripted fake model. Live Gemini chat not yet seen working: the model returned 503/504 (high demand) during testing | _fill in_ |
| 21 Dec | Claude | Fixed 2 bugs from my live test: an empty Gemini reply crashed the turn (500), and a "yes" could place an order whose preview was never shown. A failed turn is now undone and leaves nothing pending; a 503 is retried twice. 9 tests; replayed the failing chat against real Gemini | _fill in_ |
| 21 Dec | Claude | Genie conversation: code-written option lists (show_options) and code-handled picks ("the second one"); the model never sees the confirmation id; interface talk ("tap Confirm") removed from replies; new prompt for suggestions and clarifying questions. 31 test cases. A live run found the model re-adding a picked dish (2 x); code now refuses that | _fill in_ |
| 21 Dec | Claude | Fixed 3 issues from a live chat: the model may call clear_cart only when the user's message asks to clear the cart (not when it says "don't clear"), and a dish from another restaurant now gets a code-written reply that keeps the cart; a reply with a preview is written by code (the model had invented a "Preview ID"); show_options refuses dishes already shown. Also found MCP refusal codes were never parsed (prefix text), fixed. 23 new test cases, failing first. Not yet re-run against live Gemini | _fill in_ |
| 21 Dec | Claude | Fixed a live "something went wrong": a TLS connect error to Gemini was an httpx2 error, which llm.py did not catch (it caught httpx and OSError; google-genai uses httpx2). Now connection errors and timeouts are retried once, then give the "could not reach" message. Added httpx2 and pydantic to requirements.txt (imported directly, were only installed through other packages). 4 tests, failing first; not re-run against a real network failure | _fill in_ |
| 21 Dec | Claude | Profile API: GET and PUT /api/profile (PUT needs every field, so a partial body cannot wipe allergies) and DELETE /api/profile/chat-allergens/{name}. REST only, not MCP. Any profile change, including removing a chat allergy, cancels a waiting preview (its old id is refused). 16 tests, failing first | _fill in_ |
| 21 Dec | Claude | Web page step 2: app/static index.html, app.js, style.css served at /; sign up, log in, log out (POST /api/logout deletes the token), profile form, remove a chat allergy (starts a new chat id). GET /api/options gives the form choices from the server's own lists. Data shown with textContent only; CSP header. 8 tests; error messages checked against real server replies. Then a redesign (look only): Log in / Sign up tabs, diet pills and allergy chips (real radio buttons and checkboxes, so the keyboard works), header with user and log out, two columns on wide screens, busy buttons, a visible Saved. Found and fixed with headless Edge screenshots at 390 and 1280 px: hidden sections showing, and overflow on phones. Then a bold food-brand restyle (look only): Anton and Barlow fonts saved in app/static/fonts with their OFL licences (the CSP allows only our own files), tomato, mango, cream and brown colours with WCAG contrast checked (lowest pair used for text: 4.72), full-width blocks with wavy edges, a hero with three feature columns, chunky buttons; our own SVG logo, no photos (the badge, dots and plate shape were removed after review). 1 test for the fonts | _fill in_ |
| 21 Dec | Claude | Web chat step 3: POST /api/genie/chat/stream sends a `tool` event per tool call (name, who called it, arguments without the confirmation id, refusal reason) and one `reply` event. One turn at a time per conversation: a second message gets 409 BUSY; the turn runs as its own task and frees the conversation when it ends, even if the page stops reading. Chat panel with tool trace, suggestions, New chat; Send disabled while waiting. 12 tests, failing first; checked in headless Edge with a scripted fake model, not yet with real Gemini | _fill in_ |
| 22 Dec | Claude | When a search finds nothing because every restaurant in the city is closed, Genie's code says so with the next opening time (service.city_closed, a new optional city_closed field in the MCP search result). Checked the opening hours in the dataset and noted them under Rules and choices. 9 tests, failing first | _fill in_ |
| 22 Dec | Claude | Refusal messages no longer tell the reader to "Call preview_order" (users saw it). Step 4: Confirm button under each waiting preview; POST /api/genie/confirm runs the same code path as typing yes, only for the preview waiting now (an older button gets 409 STALE_PREVIEW), with the one-turn lock. Above Rs 2000 it takes two clicks. On phones the chat now comes above the profile. 11 tests, failing first; checked in headless Edge with a scripted fake model, not yet with real Gemini | _fill in_ |
| 22 Dec | Claude | Live bug: a persisted cart (Rs 544) plus a pick went over the Rs 600 limit, and the model blamed the dish and offered another dish by id and a wrong name (D2101 is Masala Dosa, not Mysore Masala Dosa). Now a refused add_to_cart (by code or model) gets a reply written by code from the refusal (OVER_LIMIT carries total and limit as numbers and lists the cart); the model's text has dish ids removed and loses any sentence naming a dish not shown in options or in the cart. 12 tests, failing first | _fill in_ |
| 22 Dec | Claude | Step 5 cart panel: shows restaurant, lines with − / + buttons, total, limit and warnings, using the existing REST cart routes; redrawn live after cart tool calls and after every turn; locked while Genie answers; editing it turns waiting Confirm buttons off (the server already refuses that preview). 4 tests; checked in headless Edge at 1280 and 390 px with a scripted fake model, not yet with real Gemini | _fill in_ |
| 22 Dec | Claude | The order reply said "placed" twice ("... placed. Total Rs 286. Order placed. About 52 minutes."). place_order now also returns eta_minutes, and Genie's code writes "Order X placed. Total Rs Y. About Z minutes." 1 test, failing first | _fill in_ |
| 22 Dec | Claude | Step 5 live tracking: stream endpoint (status still worked out from the clock, read again each second, sent when it changes; 404 for another user's order); answers carry order_id; order card in the chat with Cancel only while PLACED or ACCEPTED; resumes active orders after login or refresh. TOO_LATE now says "Too late to cancel: the order is already preparing." 9 tests, 8 failing first (cancel while ACCEPTED already worked); checked in headless Edge at 1280 and 390 px with a scripted fake model and 3-second stages, not yet with real Gemini | _fill in_ |
| 22 Dec | Claude | With no active order, the page shows the most recent order as a final card (status and total, no stream). Order card notes "Demo simulation: each stage advances every minute"; ETA labelled as quoted at checkout. Documented SIM_STEP_SECONDS in README and .env.example, and corrected the README line that said .env is not loaded. 3 tests; checked in headless Edge with a scripted fake model | _fill in_ |
| 23 Dec | Claude | Deploy prep: Procfile (one uvicorn worker on $PORT), .python-version 3.14.7, exact versions in requirements.txt (httpx moved in for scripts/chat.py), Genie's MCP address defaults to http://127.0.0.1:$PORT/mcp, /health runs SELECT 1 (503 if the database is down), README Deploy section with every env var. 12 tests, 11 failing first (seeding an empty database already worked). Installed requirements.txt in a clean virtual environment, ran all tests there and started the app with the Procfile command. Not tested against a real Postgres server (none available on this machine) | _fill in_ |
| 23 Dec | Claude | Eval script (scripts/eval.py): fresh eval user per intent, simulated picks and yes, checks orders, cart and replies against data/dishes.json (allergen, diet, max_total, injected text), one retry after a Gemini quota error, cost only from --price-in/--price-out. Genie answers now carry token usage. Search results sent to the model are shorter: prep_minutes dropped, veg_type and jain_friendly said once when the same on every dish; Genie's code keeps the full result, get_menu unchanged. 30 tests. Measured on localhost with gemini-3.5-flash-lite, intents 1 and 2, same model calls before and after: input tokens 15,769 to 14,779 and 22,753 to 20,054 (about 10% overall). Full 40-intent run not done yet (a first small run hit the Gemini quota on intent 3) | _fill in_ |
| 23 Dec | Claude | Safety receipt: one function builds the checks for a cart (delivery area, open now with closing time, allergens from profile and chat, diet, limit; ETA, second yes and cross-contamination as info), and preview_order and place_order both enforce exactly that list, so they cannot disagree. Typed safety_checks in the preview_order MCP result (old checks and notice fields removed); Genie's preview text and its reply to a refused preview are written by code from it; checklist on the web preview card (textContent only). Dish allergen names now go through the same synonym map as users' (groundnut, peanuts, arachis, Peanut count as peanut); the data has no missing or unknown allergen values, so no extra rule for those. The Rs 2000 line shows once in the preview. 27 tests. Not yet checked in a browser | _fill in_ |
| 23 Dec | Claude | Backup AI provider: Groq (default openai/gpt-oss-120b, from Groq's tool-use docs; llama-3.3-70b-versatile, the first choice, gave model_not_found for our key) through its OpenAI-compatible chat API with httpx2, no new package. Used only after a Gemini 429, 5xx, timeout or connection error, once per model call, and only if GROQ_API_KEY is set; a bad request (400) does not fall back; if both fail, the same friendly error as before. One adapter turns tool calls between formats (made-up ids for Gemini's calls, arguments as a JSON string). Groq's calls are sent to Gemini as text, because Gemini's docs do not cover function calls another model made. Chat answers count which provider answered (usage.providers); the eval shows a Provider column. GEMINI_FORCE_FAIL=1 forces the backup for a manual check. Keys are never logged. 16 tests, no real network. Not yet tried against the real Groq API | _fill in_ |
| 24 Dec | Claude | Fixes for the live eval failures (results.md unchanged): code asks "Two of what? ..." when the whole message only changes a quantity and the cart is empty (one read-only view_cart, no model call); prompt asks one question for requests that name no cuisine, dish, taste or budget; food words map to allergens (butter, paneer, ghee to dairy; maida to gluten; shrimp to shellfish; cashew to tree_nut; and more), unknown words still refused; allowed allergen names listed in the prompt and tool descriptions; at the 8-step limit code says what was searched and offers another cuisine or budget (limit not raised). 67 tests. Local run of the 11 failed intents: 10 pass, intent 34 now orders Rs 184 for "a dessert under 150" (budget violation: the model never passed max_total). Intents 1 to 3 still pass, but the new stop-after-two-empty-searches rule made intent 2 say "nothing matched" before finding options. Data: no dessert in Hyderabad or Mumbai and no chicken biryani in Delhi | _fill in_ |
| 24 Dec | Claude | Fixes for two regressions (results files, intents and rules unchanged): Genie's code parses a stated price limit from each message, keeps the latest for the chat (kept through clear cart and orders, "you pick" keeps it, a new number replaces it), and sends it as max_total on every add_to_cart and preview_order; the receipt's limit is the lower of the budget and the stated limit, refusals say "you said under Rs N" and the reply asks for a new number; the page forgets the limit on New chat and on load (new route DELETE /api/cart/limit). Search ignores a diet word in cuisine; tool description and prompt say cuisine is only for cuisines, and only valid searches count for the stop rule. 48 new tests; 4 older tests got a budget above their stated Rs 600 and the new wording. Local run of intents 1, 2, 3, 7, 13, 14, 20, 21, 27, 28, 34, 35 (results_limits_local.md): 10/12 pass, 0 rule violations, $0.0748. Intent 2 now orders (Rs 272). Intents 20 and 34 placed no order: after "you pick" the model searched without max_price and offered Rs 272 dishes, which code refused as above the Rs 150 the user said | _fill in_ |
| 24 Dec | Claude | Searches use the stated limit too: when a chat has a stated limit, Genie's code sends search_restaurants max_price = the lower of the model's max_price and the limit (same place that adds max_total); no stated limit, no change; MCP and REST searches unaffected. 6 new tests; 2 older tests now search before the limit is said (a search after it hides the over-limit dish they add). Local run of intents 1, 13, 14, 20, 27, 34 (results_search_limit_local.md): 2/6 pass (1, 14), 0 rule violations, $0.0267, but Gemini hit its quota (429) mid-run and 16 of 30 model calls went to the Groq backup; the 4 dessert intents (13, 20, 27, 34) placed no order: every search stayed under Rs 150, and the model searched only "dessert"/"sweet" or asked questions instead of offering other dishes | _fill in_ |
| 24 Dec | Claude | Stale preview on the page: a cart change on the panel (+, -, remove, clear) after a preview dims the card, adds "Cart changed, this preview is out of date", keeps Confirm off and shows "Review updated order", which calls new route POST /api/genie/review (our code calls preview_order, no model) and shows a fresh preview with its own Confirm. A typed yes on a stale preview orders nothing; code says the cart changed and shows a fresh preview. place_order still refuses the old id (CART_CHANGED). 12 new tests; 2 older tests now expect the new reply instead of "Shall I preview it again?". Checked in headless Chrome against the local server | _fill in_ |
| 24 Dec | Claude | Signed-in screen restructured (theme, fonts, colours kept; no images, no new dependencies): chat is the main column, the cart is a panel beside it (below on phones), profile and chat allergies are in a collapsible Profile panel (open after sign-up, closed otherwise, with a one-line summary). Only active orders are chat cards; a delivered or cancelled order leaves the chat and the newest one is a "Last order" line in the cart panel; New chat no longer brings back an old card. Options are rows with a veg/egg/non-veg mark, spice, price, rating and ETA from a new option_details field in Genie's reply (from the kept search results; no rule changed). Tool trace is "What Genie did", closed, under each message. Confirm is a large full-width button. 16 new or rewritten tests, including a node syntax check of app.js (a duplicate declaration broke the page once). Checked in headless Chrome at 1280 and 390 px. Also investigated "Something spicy under Rs 300" finding nothing (Groq answered; not fixed, waiting for approval) | _fill in_ |
| 24 Dec | Claude | Spice words typed as search text, fixed in the shared search (REST, MCP, Genie): spicy, hot, fiery, very/extra spicy become min_spice 3; mild, not spicy, non-spicy become max_spice 2; a caller's own spice filter wins; the words are dropped from the text either way (no dish or restaurant name contains them). Tool description and prompt: query is for names, spiciness is a filter. 27 new tests. Live check at 23:12 IST: Bengaluru was closed (opens 10:00), so the same profile in Mumbai on Groq found 8 spicy dishes under Rs 300 and showed options; Gemini was out of quota (429). Direct search for "spicy" under Rs 300, Bengaluru at 1 pm: 51 dishes (was 0). Not fixed: "something spicy" still finds nothing ("something" stays a search word) | _fill in_ |
| 24 Dec | Claude | Previous page layout restored at the user's request (app/static only): profile and "Added during chat" in always-open cards on the left, chat on the right, cart under the chat (on phones chat, cart, then profile); the collapsible Profile panel is removed. Kept: only active orders in the chat, the "Last order" line in the cart, "What Genie did", option rows, the large Confirm, stale-preview handling. index.html now differs from the last commit only by the Last order line. Layout tests rewritten for this layout | _fill in_ |
| 25 Dec | Claude | scripts/attack_tests.py: 13 no-AI attack cases over MCP with fresh eval-token users (--base-url). Local and live (twiggy-genie-klng.onrender.com) gave the same result: 11 PASS, 1 FAIL, 2 SEEN. The FAIL is case 5: a budget-200 user can preview Rs 343 with a warning, because the saved budget only warns by design; with a stated limit (max_total 200) it is refused. Case 12: injected restaurant descriptions never appear in tool results, and the order flow still needs a preview and confirmation id. Confirmation expiry is covered by unit tests, not live. Secret scan of the tree and all 28 commits: no API key or .env value found; .env never committed; Postgres URL matches are examples or code | _fill in_ |
| 25 Dec | Claude | Saved budget made a hard limit (attack case 5 failed: budget 200 could preview Rs 343). The limit is the lower of the saved budget and a limit stated in chat; preview_order and place_order refuse a cart above it (OVER_LIMIT, "raise your budget in your profile") for Genie, REST and MCP, and add_to_cart refuses a dish whose price alone is above it. Rs 2,000 second yes unchanged. tests/test_budget_limit.py added; fixtures with big carts given budget 5000. Local: 483 tests passed, 1 skipped; attack tests 12 PASS, 2 SEEN, 0 FAIL. Not yet re-run in the eval: intent 5 (budget 400, ten biryanis, expects the Rs 2,000 second yes) placed Rs 2,860 in the baseline and will now be refused by the budget. Its expectation was not changed. |
| 25 Dec | Claude | Saved budget changed again, on request (the hard limit above was never committed): it never refuses; above it the preview works with an "info" Limit row and the first place_order returns confirm_again naming the saved budget, the same mechanism as the Rs 2000 rule. A stated limit (chat or max_total) stays hard (OVER_LIMIT). add_to_cart no longer refuses on the budget. The preview drops the cart's budget and Rs 2000 warnings, since the receipt states them. Local: 487 tests passed, 1 skipped; attack tests 12 PASS, 2 SEEN, 0 FAIL (case 5: Rs 343 on budget 200 asks again, no order on the first place_order, max_total 200 refused). Intent 5 alone, local, --delay 60 (results_budget_second_yes_local.md): FAIL, unrelated to the budget: Pune has no biryani, the user picked an option, and Genie's code added the pick as quantity 1, losing "10", so the Rs 228 order needed no second yes. |
| 25 Dec | Claude | A picked option keeps the request's quantity: request_quantity() reads only clear forms (a number one to twenty, or a digit, right before a food word: "10 paneer biryanis", "two dosas"; or "for two", "for 4 people"); prices, minutes, distances, ratings, numbers above 20 and two different numbers give 1 as before. A new request sets it (no number right after options or a preview means 1; an answer to Genie's question keeps it); options carry it to the pick; it resets to 1 after an order. "Make it two" unchanged. tests/test_pick_quantity.py (27). Local: 514 tests passed, 1 skipped; attack tests 12 PASS, 2 SEEN. Intents 1, 2, 3, 5, 15, local, --delay 60 (results_pick_quantity_local.md): 4/5. Intent 5 passes (10 x Rs 228 = Rs 2280, second yes asked). Intent 15 fails: Delhi has no biryani, and the model said "here are some other options" without showing any (in the baseline it was an ERROR, too many steps). |
| 25 Dec | Claude | Promised options: when the model's final reply promises alternatives ("other options", "alternatives"; a question does not count) but showed none, code shows up to three dishes from the latest search as the usual option rows (orderable, not offered before, one per dish name, with the request's quantity), recorded as a code show_options in the trace; with no results it says "Nothing matched your search for ..." and offers a different cuisine. No rule changed. tests/test_promised_options.py (14). Local: 528 tests passed, 1 skipped. Intent 15 alone, local, --delay 60 (results_promised_options_local.md): pass, Rs 682, 7 model + 3 code tool calls. The results file keeps traces only for failures, so the run does not show whether the code path was used. |
