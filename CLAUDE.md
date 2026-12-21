# Twiggy Genie: notes for Claude Code

India AI Open, Round 2, AI Engineer (Build). Deadline: Sun 27 Dec 2026, 11:59 PM IST.

## How to work with me
- Minimal, readable code. No clever optimisations. Keep the existing structure.
- One feature at a time: plan it, wait for my OK, build it with a test, run all tests.
- After each feature, explain the code to me simply. I must understand every line.
- Do not commit or push; I do that. Never write secrets into files that are committed.
- Add a row to the AI usage log in README.md for what you did. Never invent results.

## The brief
Three parts: commerce API (done), MCP server at /mcp (done), and Genie, a web agent that
uses the same MCP tools (not started).

Fixed contract, never rename: `POST /api/eval/token` returns `{"token": ...}`; MCP tools
search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order,
cancel_order.

Mandatory:
- M1 sign up, log in, profile (address, diet, allergies, default budget)
- M2 search filters, menus, carts, order lifecycle PLACED > ACCEPTED > PREPARING >
  OUT_FOR_DELIVERY > DELIVERED; closed restaurants take no orders
- M3 typed MCP tools, per-user auth, works in a real client; no order without a valid,
  unexpired confirmation id
- M4 Genie: natural-language, multi-turn ("make it two", "swap the paneer"), one clarifying
  question when ambiguous, always shows a preview and waits for "yes"
- M5 guardrails in code: allergens, diet, ask again above Rs 2000, ignore injected text
- M6 eval script over at least 25 of data/intents.json: task success, constraint violations,
  average tool calls, latency, cost. Results in README.

Good to have: G1 streaming with tool-call trace, G2 "your usual?", G3 live tracking in chat.
Bonus: voice, Hinglish, group orders, time or weather suggestions.

Also required: public repo, live link up until 31 Jan, README (setup, .env.example, test
logins, feature status, AI usage log), ARCHITECTURE.md (diagram, data model, trade-offs).

## Design rules already in the code
- All commerce logic is in app/service.py; REST and MCP both call it. Rules are in app/rules.py.
- Restaurant descriptions are never stored or shown to a model.
- In Genie the model must NOT get place_order. Our code calls it over MCP only after the user
  clicks Confirm or types yes. Above Rs 2000 this takes a second yes.

## Order of work
1. Genie agent: plain tool-calling loop, no framework
2. Web UI: login and profile, streaming chat, tool trace, cart, Confirm button, tracking
3. Eval script
4. Deploy (Postgres), then ARCHITECTURE.md
5. Safety receipt, attack tests, smart fallback, G2, then Hinglish
