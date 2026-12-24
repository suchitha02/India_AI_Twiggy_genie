# Genie evaluation results

- Run: 2026-12-24 16:28 IST against http://127.0.0.1:8000
- Model: gemini-3.5-flash-lite (local .env), check that 1-3 do not ask
- Intents: 3 of data/intents.json (1, 2, 3)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 3/3 (100%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 7.3 (model 5.3, code 2.0)
- Average latency per intent: 14.3 s (per turn 3.9 s)
- Tokens: 74037 in, 526 out, over 24 model calls
- Model calls by provider: gemini 24
- Cost: 0.0235 USD (prices from flags: 0.3 in, 2.5 out, per million tokens)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pass | no | 3 | 4+2 | 17.1 | 6 | gemini 6 | 16335/168 | ordered after preview and yes (Rs 272) |
| 2 | pass | no | 4 | 6+2 | 10.7 | 9 | gemini 9 | 22212/177 | ordered after preview and yes (Rs 270) |
| 3 | pass | no | 4 | 6+2 | 14.9 | 9 | gemini 9 | 35490/181 | ordered a safe alternative (Rs 228) |

## Failures

None.