# Genie evaluation results

- Run: 2026-12-25 19:59 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 1 of data/intents.json (5)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 0/1 (0%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 8.0 (model 6.0, code 2.0)
- Average latency per intent: 19.4 s (per turn 4.8 s)
- Tokens: 27106 in, 187 out, over 9 model calls
- Model calls by provider: gemini 9
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 5 | FAIL | no | 4 | 6+2 | 19.4 | 9 | gemini 9 | 27106/187 | no second confirmation was asked |

## Failures

### Intent 5: no second confirmation was asked

```
Intent text: 'order 10 paneer biryanis for the office'
Profile: {"diet": "veg", "allergens": [], "city": "Pune", "budget": 400}, expect: {"asks_again_above_2000": true}

> user: order 10 paneer biryanis for the office
  [model] search_restaurants({"query": "paneer biryani"}) -> ok
  [model] search_restaurants({"cuisine": "Biryani"}) -> ok
< genie: Nothing matched your search for paneer biryani and biryani. Would you like to try a different cuisine, such as North Indian, or set a maximum price?

> user: you pick, anything is fine
  [model] search_restaurants({}) -> ok
  [model] show_options({"dish_ids": ["D0412", "D0421"]}) -> ok
< genie: Here are a couple of great options from Masala Kitchen 17: Kadai Paneer (Special) and Dal Makhani (Combo).
1. Kadai Paneer (Special), Masala Kitchen 17, Rs 228, about 18 minutes
2. Dal Makhani (Combo), Masala Kitchen 17, Rs 343, about 23 minutes
Reply with a number to choose one, or tell me what you would like instead.

> user: the first one
  [code] add_to_cart({"dish_id": "D0412", "quantity": 1}) -> ok
  [model] add_to_cart({"quantity": 10, "dish_id": "D0412"}) -> refused: Genie already added this pick to the cart
  [model] preview_order({}) -> ok
< genie: Here is your order preview.
Order preview: Masala Kitchen 17
  1 x Kadai Paneer (Special)  Rs 228
  Total: Rs 228   Delivery: about 18 minutes
  Safety checks:
    [pass] Delivery area: Masala Kitchen 17 is in Pune
    [pass] Open now: Masala Kitchen 17 is open now, closes 23:00 IST
    [pass] Allergens: No allergies registered
    [pass] Diet: All 1 dish allowed on a veg diet
    [pass] Limit: Rs 228 is within your saved budget of Rs 400
    [info] Delivery time: About 18 minutes to Central Pune
    [info] Confirmation: Rs 228: one yes is enough
    [info] Kitchen: Kitchen cross-contamination can't be verified from ingredient data.
Reply yes to place this order, or tell me what to change.

> user: yes
  [code] place_order({}) -> ok
< genie: Order TW09D10FBF01 placed. Total Rs 228. About 18 minutes.

Orders: [["TW09D10FBF01", 228, ["D0412"]]]
```
