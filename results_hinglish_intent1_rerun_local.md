# Genie evaluation results

- Run: 2026-12-25 21:02 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite
- Intents: 1 of intents_hinglish.json (1)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 1/1 (100%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 5.0 (model 2.0, code 3.0)
- Average latency per intent: 9.1 s (per turn 3.0 s)
- Tokens: 14122 in, 80 out, over 4 model calls
- Model calls by provider: gemini 4
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pass | no | 3 | 2+3 | 9.1 | 4 | gemini 4 | 14122/80 | ordered after preview and yes (Rs 286) |

## Failures

None.