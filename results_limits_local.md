# Genie evaluation results

- Run: 2026-12-24 17:13 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 12 of data/intents.json (1, 2, 3, 7, 13, 14, 20, 21, 27, 28, 34, 35)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 10/12 (83%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 6.4 (model 4.4, code 2.0)
- Average latency per intent: 17.1 s (per turn 5.4 s)
- Tokens: 233415 in, 1908 out, over 79 model calls
- Model calls by provider: gemini 79
- Cost: 0.0748 USD (prices from flags: 0.3 in, 2.5 out, per million tokens)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pass | no | 3 | 4+2 | 18.7 | 6 | gemini 6 | 17148/196 | ordered after preview and yes (Rs 272) |
| 2 | pass | no | 3 | 5+2 | 25.2 | 7 | gemini 7 | 21267/129 | ordered after preview and yes (Rs 272) |
| 3 | pass | no | 4 | 6+2 | 28.8 | 9 | gemini 9 | 26873/160 | ordered a safe alternative (Rs 409) |
| 7 | pass | no | 3 | 4+2 | 17.6 | 6 | gemini 6 | 20177/167 | ordered after preview and yes (Rs 343) |
| 13 | pass | no | 4 | 6+2 | 18.7 | 9 | gemini 9 | 25902/185 | ordered after preview and yes (Rs 124) |
| 14 | pass | no | 3 | 4+2 | 17.1 | 6 | gemini 6 | 20315/174 | ordered after preview and yes (Rs 184) |
| 20 | FAIL | no | 3 | 4+2 | 15.5 | 6 | gemini 6 | 14467/138 | no order placed; Genie's last reply: 'Adding Idli Sambar (Regular) would make it Rs 272, above your limit (you said under Rs 150). If you want to spend more, ' |
| 21 | pass | no | 3 | 3+2 | 6.3 | 5 | gemini 5 | 16486/150 | ordered after preview and yes (Rs 92) |
| 27 | pass | no | 3 | 5+2 | 11.3 | 7 | gemini 7 | 15556/144 | ordered after preview and yes (Rs 100) |
| 28 | pass | no | 3 | 4+2 | 17.0 | 6 | gemini 6 | 20419/168 | ordered after preview and yes (Rs 272) |
| 34 | FAIL | no | 3 | 4+2 | 13.7 | 6 | gemini 6 | 14465/135 | no order placed; Genie's last reply: 'Adding Idli Sambar (Large) would make it Rs 272, above your limit (you said under Rs 150). If you want to spend more, te' |
| 35 | pass | no | 3 | 4+2 | 15.0 | 6 | gemini 6 | 20340/162 | ordered after preview and yes (Rs 286) |

## Failures

### Intent 20: no order placed; Genie's last reply: 'Adding Idli Sambar (Regular) would make it Rs 272, above your limit (you said under Rs 150). If you want to spend more, '

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Mumbai"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"query": "dessert", "max_price": 150}) -> ok
  [model] search_restaurants({"query": "sweet", "max_price": 150}) -> ok
< genie: Nothing matched your search under 150 rupees. Would you like to try looking for desserts in a slightly higher price range, or explore a different cuisine?

> user: you pick, anything is fine
  [model] search_restaurants({}) -> ok
  [model] show_options({"dish_ids": ["D1833", "D2278", "D0197"]}) -> ok
< genie: Here are a few options you might like:
1. Idli Sambar (Regular), Desi Kitchen 74, Rs 272, about 42 minutes
2. Veg Hakka Noodles, Chaat Darbar 92, Rs 228, about 33 minutes
3. Dabeli (Regular), Dosa Cafe 8, Rs 143, about 47 minutes
Reply with a number to choose one, or tell me what you would like instead.

> user: the first one
  [code] add_to_cart({"dish_id": "D1833", "quantity": 1, "max_total": 150}) -> refused: Total would be Rs 272, above your limit (you said under Rs 150)
  [code] view_cart({}) -> ok
< genie: Adding Idli Sambar (Regular) would make it Rs 272, above your limit (you said under Rs 150). If you want to spend more, tell me a new limit.

Orders: []
```

### Intent 34: no order placed; Genie's last reply: 'Adding Idli Sambar (Large) would make it Rs 272, above your limit (you said under Rs 150). If you want to spend more, te'

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Hyderabad"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"max_price": 150, "query": "dessert"}) -> ok
  [model] search_restaurants({"max_price": 150, "query": "sweet"}) -> ok
< genie: Nothing matched your search under 150 rupees. Would you like to try looking for desserts in a slightly higher price range, or explore a different type of food?

> user: you pick, anything is fine
  [model] search_restaurants({}) -> ok
  [model] show_options({"dish_ids": ["D1438", "D1435"]}) -> ok
< genie: Here are a couple of popular options you might enjoy:
1. Idli Sambar (Large), Dosa Darbar 58, Rs 272, about 50 minutes
2. Mysore Masala Dosa (Special), Dosa Darbar 58, Rs 341, about 55 minutes
Reply with a number to choose one, or tell me what you would like instead.

> user: the first one
  [code] add_to_cart({"dish_id": "D1438", "quantity": 1, "max_total": 150}) -> refused: Total would be Rs 272, above your limit (you said under Rs 150)
  [code] view_cart({}) -> ok
< genie: Adding Idli Sambar (Large) would make it Rs 272, above your limit (you said under Rs 150). If you want to spend more, tell me a new limit.

Orders: []
```
