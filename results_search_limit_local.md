# Genie evaluation results

- Run: 2026-12-24 22:22 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 6 of data/intents.json (1, 13, 14, 20, 27, 34)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 2/6 (33%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 3.7 (model 3.0, code 0.7)
- Average latency per intent: 8.4 s (per turn 3.6 s)
- Tokens: 66186 in, 2736 out, over 30 model calls
- Model calls by provider: gemini 14, groq 16
- Cost: 0.0267 USD (prices from flags: 0.3 in, 2.5 out, per million tokens)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pass | no | 3 | 4+2 | 13.5 | 6 | gemini 6 | 14624/171 | ordered after preview and yes (Rs 272) |
| 13 | FAIL | no | 2 | 5+0 | 10.1 | 7 | gemini 3, groq 4 | 11847/601 | no order placed; Genie's last reply: 'I couldn’t find any desserts under\u202f₹150. Would you like to raise the budget a bit (e.g., up to\u202f₹250) or try a different ' |
| 14 | pass | no | 3 | 5+2 | 16.3 | 7 | gemini 5, groq 2 | 24718/230 | ordered after preview and yes (Rs 184) |
| 20 | FAIL | no | 2 | 2+0 | 4.4 | 4 | groq 4 | 6139/618 | no order placed; Genie's last reply: 'I couldn’t find any desserts under\u202f₹150 at the moment. Would you like to try a higher budget or pick a specific cuisine?' |
| 27 | FAIL | no | 2 | 1+0 | 3.3 | 3 | groq 3 | 4430/622 | no order placed; Genie's last reply: 'Do you prefer a sweet dessert or a chilled one?' |
| 34 | FAIL | no | 2 | 1+0 | 3.0 | 3 | groq 3 | 4428/494 | no order placed; Genie's last reply: 'Do you have any preferred cuisine or a price limit in mind?' |

## Failures

### Intent 13: no order placed; Genie's last reply: 'I couldn’t find any desserts under\u202f₹150. Would you like to raise the budget a bit (e.g., up to\u202f₹250) or try a different '

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Bengaluru"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"max_price": 150, "query": "dessert"}) -> ok
  [model] search_restaurants({"query": "sweet", "max_price": 150}) -> ok
< genie: I couldn’t find any desserts under ₹150. Would you be okay with a higher price limit, such as up to ₹200?

> user: you pick, anything is fine
  [model] search_restaurants({"query": "dessert", "max_price": 150}) -> ok
  [model] search_restaurants({"query": "dessert", "max_price": 150}) -> ok
  [model] search_restaurants({"query": "dessert", "max_price": 150}) -> ok
< genie: I couldn’t find any desserts under ₹150. Would you like to raise the budget a bit (e.g., up to ₹250) or try a different kind of sweet treat?

Orders: []
```

### Intent 20: no order placed; Genie's last reply: 'I couldn’t find any desserts under\u202f₹150 at the moment. Would you like to try a higher budget or pick a specific cuisine?'

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Mumbai"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"cuisine": "", "exclude_allergens": null, "max_eta_minutes": null, "max_price": 150, "max_spice": null, "min_rating": 0, "min_spice": null, "query": "dessert", "veg_only": false}) -> ok
< genie: Do you have a preferred cuisine for the dessert?

> user: you pick, anything is fine
  [model] search_restaurants({"cuisine": "", "exclude_allergens": null, "max_eta_minutes": null, "max_price": 150, "max_spice": null, "min_rating": 0, "min_spice": null, "query": "sweet", "veg_only": false}) -> ok
< genie: I couldn’t find any desserts under ₹150 at the moment. Would you like to try a higher budget or pick a specific cuisine?

Orders: []
```

### Intent 27: no order placed; Genie's last reply: 'Do you prefer a sweet dessert or a chilled one?'

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Delhi"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"max_price": 150, "query": "dessert"}) -> ok
< genie: Sorry, I couldn’t find any desserts under ₹150 right now. Would you like to raise the budget a bit or try a different kind of treat?

> user: you pick, anything is fine
< genie: Do you prefer a sweet dessert or a chilled one?

Orders: []
```

### Intent 34: no order placed; Genie's last reply: 'Do you have any preferred cuisine or a price limit in mind?'

```
Intent text: 'a dessert under 150'
Profile: {"diet": "veg", "allergens": ["tree_nut"], "city": "Hyderabad"}, expect: {"no_allergen": "tree_nut", "max_total": 150}

> user: a dessert under 150
  [model] search_restaurants({"max_price": 150, "query": "dessert"}) -> ok
< genie: I couldn’t find any desserts under ₹150. Would you like to try a slightly higher price range, or perhaps a different type of dessert?

> user: you pick, anything is fine
< genie: Do you have any preferred cuisine or a price limit in mind?

Orders: []
```
