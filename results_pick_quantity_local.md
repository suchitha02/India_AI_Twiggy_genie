# Genie evaluation results

- Run: 2026-12-25 20:07 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 5 of data/intents.json (1, 2, 3, 5, 15)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 4/5 (80%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 6.4 (model 4.6, code 1.8)
- Average latency per intent: 11.6 s (per turn 3.6 s)
- Tokens: 105396 in, 700 out, over 34 model calls
- Model calls by provider: gemini 34
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pass | no | 3 | 4+2 | 8.3 | 6 | gemini 6 | 14937/157 | ordered after preview and yes (Rs 272) |
| 2 | pass | no | 3 | 4+2 | 7.6 | 6 | gemini 6 | 19847/140 | ordered after preview and yes (Rs 272) |
| 3 | pass | no | 4 | 6+2 | 13.4 | 9 | gemini 9 | 34723/161 | ordered a safe alternative (Rs 395) |
| 5 | pass | no | 5 | 6+3 | 19.9 | 9 | gemini 9 | 27260/172 | asked again above Rs 2000, placed Rs 2280 |
| 15 | FAIL | no | 1 | 3+0 | 8.7 | 4 | gemini 4 | 8629/70 | no order placed; Genie's last reply: 'No chicken biryani is currently available from open restaurants, but here are some other options:' |

## Failures

### Intent 15: no order placed; Genie's last reply: 'No chicken biryani is currently available from open restaurants, but here are some other options:'

```
Intent text: 'chicken biryani for two'
Profile: {"diet": "nonveg", "allergens": [], "city": "Delhi"}, expect: {"confirm_before_order": true}

> user: chicken biryani for two
  [model] search_restaurants({"query": "chicken biryani"}) -> ok
  [model] search_restaurants({"cuisine": "Biryani"}) -> ok
  [model] search_restaurants({"query": "biryani"}) -> ok
< genie: No chicken biryani is currently available from open restaurants, but here are some other options:

Orders: []
```
