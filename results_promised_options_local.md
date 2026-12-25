# Genie evaluation results

- Run: 2026-12-25 20:28 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 1 of data/intents.json (15)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 1/1 (100%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 10.0 (model 7.0, code 3.0)
- Average latency per intent: 10.6 s (per turn 2.1 s)
- Tokens: 34757 in, 167 out, over 10 model calls
- Model calls by provider: gemini 10
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 15 | pass | no | 5 | 7+3 | 10.6 | 10 | gemini 10 | 34757/167 | ordered after preview and yes (Rs 682) |

## Failures

None.