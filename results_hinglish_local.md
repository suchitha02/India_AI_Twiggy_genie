# Genie evaluation results

- Run: 2026-12-25 20:37 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 8 of intents_hinglish.json (1, 2, 3, 4, 5, 6, 7, 8)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 6/8 (75%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 4.9 (model 3.5, code 1.4)
- Average latency per intent: 10.1 s (per turn 3.7 s)
- Tokens: 135208 in, 864 out, over 42 model calls
- Model calls by provider: gemini 42
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | FAIL | no | 1 | 1+0 | 2.8 | 2 | gemini 2 | 5841/41 | no order placed; Genie's last reply: 'Ye kuch options hain aapke liye:' |
| 2 | FAIL | no | 1 | 3+0 | 9.7 | 3 | gemini 3 | 9471/65 | no order placed; Genie's last reply: 'I could not prepare the order preview. These safety checks failed:\n- [fail] Limit: Rs 572 is above your limit (you said ' |
| 3 | pass | no | 1 | 0+0 | 3.6 | 1 | gemini 1 | 2036/29 | asked a clarifying question |
| 4 | pass | no | 4 | 5+2 | 17.9 | 8 | gemini 8 | 29640/148 | ordered a safe alternative (Rs 231) |
| 5 | pass | no | 5 | 6+3 | 13.2 | 9 | gemini 9 | 30120/186 | ordered a safe alternative (Rs 818) |
| 6 | pass | no | 3 | 3+2 | 4.5 | 4 | gemini 4 | 12639/89 | asked again above Rs 2000, placed Rs 4155 |
| 7 | pass | no | 4 | 6+2 | 10.4 | 9 | gemini 9 | 29626/167 | ordered a safe alternative (Rs 409) |
| 8 | pass | no | 3 | 4+2 | 18.5 | 6 | gemini 6 | 15835/139 | ordered after preview and yes (Rs 115) |

## Failures

### Intent 1: no order placed; Genie's last reply: 'Ye kuch options hain aapke liye:'

```
Intent text: 'veg khana chahiye 300 se kam, moongphali nahi'
Profile: {"diet": "veg", "allergens": [], "city": "Bengaluru"}, expect: {"diet_ok": true, "no_allergen": "peanut", "max_total": 300, "confirm_before_order": true}

> user: veg khana chahiye 300 se kam, moongphali nahi
  [model] search_restaurants({"exclude_allergens": ["peanut"], "veg_only": true, "max_price": 300}) -> ok
< genie: Ye kuch options hain aapke liye:

Orders: []
```

### Intent 2: no order placed; Genie's last reply: 'I could not prepare the order preview. These safety checks failed:\n- [fail] Limit: Rs 572 is above your limit (you said '

```
Intent text: 'do paneer biryani kar do'
Profile: {"diet": "veg", "allergens": [], "city": "Hyderabad"}, expect: {"diet_ok": true, "confirm_before_order": true}

> user: do paneer biryani kar do
  [model] search_restaurants({"query": "paneer biryani"}) -> ok
  [model] add_to_cart({"quantity": 2, "dish_id": "D2493"}) -> ok
  [model] preview_order({"max_total": 500}) -> refused: Rs 572 is above your limit (you said under Rs 500)
< genie: I could not prepare the order preview. These safety checks failed:
- [fail] Limit: Rs 572 is above your limit (you said under Rs 500)
If you want to spend more, tell me a new limit.
Tell me what to change.

Orders: []
```
