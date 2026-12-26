# Twiggy Genie: architecture

One Python service (FastAPI) holds the three pieces of the brief: the commerce API, the MCP
server at `/mcp`, and Genie, the web agent. All commerce rules live in one place, so the web
page, Genie and any outside AI assistant get exactly the same checks.

## Diagram

```mermaid
flowchart LR
    subgraph Clients
        B[Browser: Genie web page<br/>app/static]
        X[Any MCP client<br/>Claude Desktop, Cursor, Inspector]
        G[Group guest page<br/>/group/code]
    end

    subgraph Server["FastAPI service (app/main.py), one process"]
        REST[REST routes<br/>/api/...]
        MCP[MCP server<br/>/mcp, Streamable HTTP<br/>app/mcp_server.py]
        GEN[Genie agent loop<br/>app/genie.py]
        LLM[app/llm.py<br/>Gemini, Groq backup]
        SVC[app/service.py<br/>all commerce logic]
        RULES[app/rules.py<br/>allergens, diet, limits, hours, ETA]
        AUTH[app/auth.py<br/>users, hashed tokens]
    end

    DB[(Postgres on Render<br/>SQLite locally)]
    AI[(Gemini API<br/>Groq API)]
    W[(Open-Meteo weather<br/>app/weather.py)]

    B -- "chat, SSE stream, Confirm" --> REST
    G -- "X-Guest-Token" --> REST
    X -- "Bearer token" --> MCP
    REST --> GEN
    GEN -- "MCP tools over HTTP,<br/>with the user's own token<br/>(never place_order)" --> MCP
    GEN -- "place_order only after<br/>the user's yes" --> MCP
    GEN --> LLM --> AI
    REST --> SVC
    MCP --> SVC
    SVC --> RULES
    SVC --> AUTH
    SVC --> DB
    AUTH --> DB
    REST -. "suggestions only" .-> W
```

Genie calls the same `/mcp` endpoint as an outside assistant, with the signed-in user's token.
So anything Genie can do, Claude Desktop can do, and the other way round. Nothing is special
about Genie except that its code, not its model, holds `place_order`.

## Modules

| File | What it does |
| --- | --- |
| `app/main.py` | FastAPI app: REST routes, the page, SSE streams, rate limits, security headers; mounts the MCP app at `/` (so `/mcp` works) |
| `app/mcp_server.py` | The MCP tools. Each finds the user from the bearer token and calls `service`. Typed input and output schemas from `app/schemas.py` |
| `app/service.py` | Every commerce action: search, menu, cart, preview, place, track, cancel, profile, group orders, audit of refusals |
| `app/rules.py` | Pure rules with no database: allergen names and synonyms, diets, opening hours, ETA, spice words, areas, meal times |
| `app/auth.py` | Sign-up, login (argon2 password hash), bearer tokens (only a SHA-256 hash is stored, 60 days), `POST /api/eval/token` users |
| `app/genie.py` | The agent: a plain tool-calling loop (no framework), at most 8 model steps per turn, plus the code that reads yes/no, picks, quantities, limits and language |
| `app/llm.py` | The only file that talks to a model. Gemini first; one try on Groq if Gemini has a quota, 5xx, timeout or connection error |
| `app/seed.py` | Loads `data/restaurants.json` and `data/dishes.json` once. Restaurant descriptions are not stored |
| `app/weather.py` | Open-Meteo weather for suggestions (2 s timeout, 30 min cache, skipped if down) |
| `app/static/` | Plain HTML, CSS and JS. `textContent` only, never `innerHTML`; CSP `default-src 'self'` |

## Data model

```mermaid
erDiagram
    users ||--o{ tokens : "logs in with"
    users ||--|| carts : has
    users ||--o{ confirmations : "gets from preview"
    users ||--o{ orders : places
    users ||--o{ group_orders : hosts
    restaurants ||--o{ dishes : serves
    group_orders ||--o{ group_guests : "joined by"
    group_orders ||--o{ group_items : contains
    group_guests ||--o{ group_items : adds
    confirmations ||--o| orders : "used once by"
```

| Table | Key columns | Notes |
| --- | --- | --- |
| `restaurants` | id, name, city, cuisine, lat, lng, rating, open_hours, is_open | From the dataset; no description column |
| `dishes` | id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens (JSON), price, prep_minutes, rating | From the dataset |
| `users` | id, email, password_hash, address, city, lat, lng, diet, allergens (JSON), budget | lat/lng is the delivery spot: city centre, a picked area, or the browser's location |
| `tokens` | token_hash, user_id, expires_at | The raw token is never stored |
| `carts` | user_id, restaurant_id, items (dish id to quantity), extra_allergens, max_total, version | One cart per user. `version` goes up on every change, which kills older confirmation ids |
| `confirmations` | id, user_id, cart_version, total, high_value_ok, expires_at, used | Made by `preview_order`. Random id, 10 minutes, single use |
| `orders` | id, user_id, confirmation_id (unique), restaurant_id, lines (JSON), total, eta_minutes, placed_at, cancelled | Status is worked out from `placed_at` and the clock (the simulator) |
| `group_orders` | code, host_id, restaurant_id, expires_at | A shared link `/group/<code>`; the code is unguessable and lasts 2 hours (`GROUP_SECONDS`) |
| `group_guests` | token, group_code, name, diet, allergens | Not users: the guest token (sent as `X-Guest-Token`) opens no user route |
| `group_items` | id, group_code, guest_token, dish_id, quantity | Dishes guests added; only the host can import them into their own cart |
| `audit_log` | id, user_id, code, message, at | Every refusal, written outside the rolled-back transaction (`service.audited`) |

Every cart, order and confirmation row has a `user_id`, and every query filters on the user from
the token. A tool argument can never name another user.

## The order flow and the confirmation id

1. `add_to_cart` checks the dish against the user's diet, profile allergies, allergies said in
   chat and the stated limit, and that the restaurant is open. A failing dish is refused.
2. `preview_order` checks everything again and stores a `confirmations` row: random id, the
   cart's `version`, the total, 10 minutes to live.
3. `place_order(confirmation_id)` refuses, each with its own code, when the id is unknown or
   belongs to another user (`BAD_CONFIRMATION`), was already used (`CONFIRMATION_USED`), has
   expired (`CONFIRMATION_EXPIRED`), the cart or profile changed since the preview
   (`CART_CHANGED`: any change bumps `carts.version`), the safety receipt now fails (for example
   the restaurant has closed), or the total changed (`PRICE_CHANGED`).
4. **Single use.** The cart row is locked first (`SELECT ... FOR UPDATE` on Postgres, in
   `service._cart`), so calls for one user queue up. The id is then claimed with one
   `UPDATE ... WHERE used = false`, so two simultaneous calls cannot both win. `orders.confirmation_id`
   is unique, and a retry of a successful call gets the same order back, never a second one.
5. **Second yes.** Above Rs 2000 (`HIGH_VALUE`) or above the saved budget, an id not issued for
   a second yes places nothing: the call returns `confirm_again` with a new id
   (`high_value_ok = True`), and only that id can place the order.

The id is made in `service._new_confirmation` (`cnf_` plus 18 random bytes, `CONFIRM_SECONDS = 600`).
Genie's code removes it from every tool result before the model sees it (`genie._for_model`).

**Why the confirmation id lives in code.** A model can be talked into anything: a prompt
injection in restaurant data, a confused multi-turn chat, or a tool call it invents. If the rule
"preview first, then yes" lived in the prompt, one bad model step could place an order. Here it
is a database row the model cannot forge: `place_order` without a matching, fresh, unused
preview fails for every caller, whether that's Genie, an outside MCP client, or a hand-written
HTTP request. In Genie the model does not even have `place_order`. The app shows the preview
itself and calls `place_order` only when the user's whole message is a yes (or they press
Confirm). Over MCP the server cannot prove a human said yes; the id proves a matching preview
was made and shown to the client.

## Guardrails, all in code

| Trap | Where it is stopped | Code |
| --- | --- | --- |
| Allergen | `service` refuses any add or preview whose dish lists a profile or chat allergy; synonyms (groundnut, maida, paneer...) map to the 7 allergen names in `rules`. An allergy said in chat is saved before the request is checked, in its own transaction, so a refused request cannot lose it | `service._check_dish`, `rules.dish_problems`, `rules.normalise_allergens`, `service._remember_limits` |
| Diet | Search filters by the profile diet; add and preview refuse a dish that breaks it | `service.search`, `rules.diet_allows` |
| Budget | A limit the user states is hard (`OVER_LIMIT`); Genie's code reads it from the user's words and sends it on every add, preview and search. Above Rs 2000 or the saved budget: a second yes | `service._checked_view`, `service._limit_check`, `service._second_yes_reasons`, `genie.stated_limit`, `genie._with_limit` |
| Closed restaurant | Must be flagged open and inside its hours (IST) at add, preview and place | `rules.is_open`, `service._check_restaurant`, `service._safety_checks` |
| No order without a fresh preview | Confirmation id checks above; in Genie the model never gets `place_order` | `service.place_order`, `genie.HIDDEN_TOOLS`, `genie._confirm`, `genie.confirm` |
| Injected text | Descriptions are never stored, so no tool returns them. Tool results are labelled as data in the prompt, and dish names the model writes that were not in the results are removed from its reply. Options must be 2 or 3 dishes from this chat's search results | `seed.seed`, `genie.SYSTEM`, `genie.remove_unshown_dishes`, `genie._check_options` |
| Other users | Every query filters on the token's user; tokens are hashed; guest tokens open nothing else | `mcp_server.call`, `auth.user_id_for`, `service._own_order` |
| Group guests | A guest can only add dishes that fit their own diet and allergies; the host's import checks every dish again against the host's profile and limit, and a preview made before the import cannot be placed | `service.add_group_item`, `service.import_group` |

`scripts/attack_tests.py` tries each of these over MCP against any server, with no model.

## The safety receipt

`service._safety_checks` builds one list for the whole cart, each item with a status and a
reason:

- **pass or fail:** delivery area, open now (with the closing time), allergens (each allergy
  marked "profile" or "said in chat"), diet, limit;
- **info:** delivery time, whether a second yes is needed, and always "Kitchen
  cross-contamination can't be verified from ingredient data."

`service._validate` refuses at the first failing item, for both preview and place, and the
refusal carries the whole receipt (`REFUSAL_CODES` gives each check its code). So the receipt
a preview shows can never disagree with what `place_order` allows. MCP clients get it as
`safety_checks`; Genie shows it as the preview's checklist (`genie.format_preview`).

## How Genie decides to ask or act

The order is: code first, then the model, then code checks the model's reply.

- **Code decides before the model** when the meaning is clear from the words alone: a whole
  message that is a yes or no (also in Hinglish and Devanagari), a pick ("the second one", "2"),
  a quantity-only message with an empty cart ("make it two" gets "Two of what?", no model
  call), "my usual", "what's good right now", and a price limit.
- **The model decides** the rest with one rule in the prompt: if the request names no cuisine,
  dish type, taste or budget ("something nice"), ask exactly one short question; otherwise
  search and act. It never asks about what the profile already says (diet, allergies, budget,
  city).
- **Code checks after the model**: it never lets the model place an order, drops dishes the
  model named but no tool returned, shows real options when the reply promises options but has
  none, and at the 8-step limit says what was searched instead of looping.
- Every order goes through a preview the app draws itself, then a yes.

## One eval failure and what changed

In the 24 Dec live run (`results.md`, 29/40), intents 4 ("something nice") and 11 ("make it two"
with an empty cart) failed: the first reply asked no question, the model just searched. Two
changes followed. For "make it two", code now asks "Two of what?" when the whole message only
changes a quantity and the cart is empty, without calling the model. For vague requests, the
prompt got the explicit "ask exactly ONE question" rule above. A local rerun of the 11 failed
intents passed 10 (`results_fixes_local.md`). Both cases have unit tests
(`tests/test_live_eval_fixes.py`). The final live numbers are in the README.

## Deployment

- **Web service:** Render, free web service, started with
  `python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1` (`Procfile`). One
  worker, because Genie's chats, the one-turn-at-a-time lock and the rate limits are kept in
  memory. Each push to `main` redeploys.
- **Database:** Neon Postgres, given as `DATABASE_URL`. On first start the app creates the
  tables and loads the dataset (`seed.seed`); later starts leave the data alone.
- **Keeping it awake:** the free service sleeps when idle, so UptimeRobot calls `/health` every
  5 minutes. `/health` runs `SELECT 1` and returns 503 if the database does not answer.
- **Environment variables (names only, set in Render's dashboard, never committed):**
  `DATABASE_URL`, `GOOGLE_API_KEY`, `GENIE_MODEL`, `GROQ_API_KEY`, `GROQ_MODEL`, `TRUST_PROXY`,
  `SIM_STEP_SECONDS`, `GENIE_MCP_URL` (optional; defaults to the server's own loopback address),
  and `PORT` (set by Render).
- **Rate limits (per address, per minute, in memory):** 60 for sign-up, login and
  `POST /api/eval/token`; 120 for the group routes guests use without an account.

## Trade-offs

| Choice | Why | Cost |
| --- | --- | --- |
| One service, one process (`--workers 1`) | Simple to run and deploy; chats, the one-turn-at-a-time lock and rate limits live in memory | No horizontal scaling; a restart forgets open chats (carts and orders are in the database) |
| Genie calls its own `/mcp` over HTTP | Proves the MCP server works for a real client; one code path for Genie and outside assistants | An extra local HTTP hop per tool call |
| Plain tool loop, no agent framework | Every step is readable and testable; code can step in before and after the model | We wrote the loop, step limit and retries ourselves |
| Rules in code, prompt only guides | The model cannot break allergen, diet, budget or confirmation rules | More code than a prompt-only agent |
| Order status from the clock | No background worker; status is always consistent with `placed_at` | Stages are fixed time steps (`SIM_STEP_SECONDS`), not real events |
| Gemini with a Groq backup | A Gemini quota error (429), server error, timeout or connection error gets one try on Groq instead of stopping the chat; Groq's errors are logged without the request, which holds the key | Two providers' formats to keep in step (all in `app/llm.py`) |
| Stateless MCP (`stateless_http=True`, JSON responses) | No MCP session to keep; any request stands alone, and the user comes from the bearer token every time | Each tool call re-reads the token and the cart from the database |
| No RAG, plain SQL filters | 120 restaurants and 3,000 dishes fit exact filters (city, open, diet, allergens, price, rating, spice, ETA); results are checkable and there is nothing for injected text to hide in | Free-text matching is only on dish and restaurant names |
| SQLite locally, Postgres live (`DATABASE_URL`) | Nothing to install to try it; Postgres live for its row locks | A host may wipe a local SQLite file on each deploy, so live uses Postgres |
| Provider quotas | `app/llm.py` retries a busy (503) answer twice and a network error once; search results are shortened before the model sees them (`genie._short_search`); the eval script waits between calls (`--delay`) | Quotas still cap how many chats and eval runs fit in a minute or a day |
| SSE for tool trace and tracking | Works over plain HTTP, no WebSocket server | Reply text arrives whole, not word by word |
| Delivery spot: centre, hand-written areas, or browser location | No outside geocoding service gets users' addresses | Area points are approximate; a typed address only helps if it names a listed area |
| JSON columns for allergens and cart items | Matches the dataset; short lists | Not queryable by SQL index |
| Postgres row lock on the cart | Two requests at once cannot both place from one preview | SQLite (local) has no row locks; fine for one user |

## Known limits

- Word-by-word reply streaming is not done (tool calls do stream).
- The dataset cannot tell "no allergens" from "not recorded", so the receipt always says kitchen
  cross-contamination cannot be verified.
- Over MCP the server cannot prove a human said yes, only that a matching preview was made.
