# Local re-check after dropping an invented max_total (25 Dec)

Two eval runs, reports copied unchanged: Hinglish intent 2 (data/intents_hinglish.json), then English intents 1 and 5 (data/intents.json). Local server, --delay 60.

---

# Genie evaluation results

- Run: 2026-12-25 21:50 IST against http://127.0.0.1:8000
- Model: not recorded (pass --model)
- Intents: 1 of intents_hinglish.json (2)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 1/1 (100%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 5.0 (model 3.0, code 2.0)
- Average latency per intent: 12.3 s (per turn 4.1 s)
- Tokens: 13655 in, 110 out, over 4 model calls
- Model calls by provider: gemini 4
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 2 | pass | no | 3 | 3+2 | 12.3 | 4 | gemini 4 | 13655/110 | ordered after preview and yes (Rs 572) |

## Failures

None.
---

# Genie evaluation results

- Run: 2026-12-25 21:51 IST against http://127.0.0.1:8000
- Model: not recorded (pass --model)
- Intents: 2 of intents.json (1, 5)
- A simulated user says "the first one" to options and "yes" to a preview.
- Restaurants have opening hours, so results depend on the time of the run.

## Totals

- Task success: 2/2 (100%)
- Errors (Genie or its AI service failed): 0
- Retried after a quota error: none
- Rule violations: 0 in 0 intent(s)
- Average tool calls per intent: 7.0 (model 4.5, code 2.5)
- Average latency per intent: 12.9 s (per turn 3.2 s)
- Tokens: 42760 in, 320 out, over 14 model calls
- Model calls by provider: gemini 14
- Cost: not computed (give --price-in and --price-out)

## Per intent

| # | Result | Retried | Turns | Tool calls (model+code) | Seconds | Model calls | Provider | Tokens in/out | Reason |
|---|---|---|---|---|---|---|---|---|---|
| 1 | pass | no | 3 | 3+2 | 10.5 | 5 | gemini 5 | 13509/140 | ordered after preview and yes (Rs 272) |
| 5 | pass | no | 5 | 6+3 | 15.3 | 9 | gemini 9 | 29251/180 | asked again above Rs 2000, placed Rs 2280 |

## Failures

None.