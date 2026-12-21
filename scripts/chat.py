"""Chat with Genie in the terminal. Start the server first (uvicorn app.main:app).

    python scripts/chat.py                                  # a fresh test user
    python scripts/chat.py --diet veg --allergens peanut --city Pune --budget 400
    python scripts/chat.py --token tw_...                   # an existing user

Type a message and press Enter. "quit" or Ctrl+C ends the chat.
"""
import argparse
import uuid

import httpx

parser = argparse.ArgumentParser(description="Chat with Genie")
parser.add_argument("--url", default="http://127.0.0.1:8000")
parser.add_argument("--token", help="an existing bearer token; otherwise a test user is made")
parser.add_argument("--diet", default="nonveg")
parser.add_argument("--allergens", default="", help="comma separated, e.g. peanut,dairy")
parser.add_argument("--city", default="Bengaluru")
parser.add_argument("--budget", type=int, default=500)
args = parser.parse_args()

token = args.token
if not token:
    profile = {"diet": args.diet, "city": args.city, "budget": args.budget,
               "allergens": [a.strip() for a in args.allergens.split(",") if a.strip()]}
    response = httpx.post(f"{args.url}/api/eval/token", json=profile)
    response.raise_for_status()
    token = response.json()["token"]
    print(f"Test user: {profile}")

conversation_id = uuid.uuid4().hex
headers = {"Authorization": f"Bearer {token}"}
print("Talk to Genie. Type quit to stop.\n")
while True:
    try:
        text = input("you> ").strip()
    except (EOFError, KeyboardInterrupt):
        break
    if text.lower() in ("quit", "exit"):
        break
    if not text:
        continue
    response = httpx.post(f"{args.url}/api/genie/chat", headers=headers, timeout=120,
                          json={"conversation_id": conversation_id, "message": text})
    if response.status_code != 200:
        print(f"[error {response.status_code}] {response.text}\n")
        continue
    answer = response.json()
    for call in answer["tool_calls"]:
        mark = "ok" if call["ok"] else "refused"
        print(f"  [{call['by']}] {call['tool']}({call['args']}) -> {mark}")
    if answer["reply"]:
        print(f"genie> {answer['reply']}")
    if answer["options"]:
        print(answer["options"])
    if answer["preview"]:
        print(answer["preview"])
    print()
