# Genie evaluation results

- Run: 2026-12-24 14:59 IST against https://twiggy-genie-klng.onrender.com
- Model: gemini-3.5-flash-lite expected (rerun of errored intents 15 and 20)
- Intents: 2 of data/intents.json (15, 20)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 1/2 (50%)
- Errors (Genie or its AI service failed): 1
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 9.5 (model 8.5, code 1.0)
- Average latency per intent: 12.2 s (per turn 6.1 s)
- Tokens: 76458 in, 394 out, over 19 model calls
- Model calls by provider: gemini 19
- Cost: 0.0239 USD (prices from flags: 0.3 in, 2.5 out, per million tokens)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 15 | pass | no | 3 | 9+2 | 13.3 | 11 | gemini 11 | 63370/234 | ordered after preview and yes (Rs 92) |
| 20 | ERROR | no | 1 | 8+0 | 11.1 | 8 | gemini 8 | 13088/160 | Genie failed: Sorry, that took too many steps. Could you say it more simply? |

## Failures

### Intent 20: Genie failed: Sorry, that took too many steps. Could you say it more simply?

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Mumbai"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"max_price": 150, "query": "dessert"}) -> ok
  [model] search_restaurants({"query": "cake", "max_price": 150}) -> ok
  [model] search_restaurants({"max_price": 150, "query": "sweet"}) -> ok
  [model] search_restaurants({"max_price": 150}) -> ok
  [model] search_restaurants({"query": "dessert"}) -> ok
  [model] search_restaurants({"query": "ice cream"}) -> ok
  [model] search_restaurants({"query": "chocolate"}) -> ok
  [model] search_restaurants({"query": "gulab jamun"}) -> ok
< genie: Sorry, that took too many steps. Could you say it more simply?

Error: Genie failed: Sorry, that took too many steps. Could you say it more simply?

Orders: []
```
