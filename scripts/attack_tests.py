"""Attack tests: try to break the ordering rules over MCP, with no AI model.

Runs against any server:
    python scripts/attack_tests.py --base-url http://127.0.0.1:8000
    python scripts/attack_tests.py --base-url https://twiggy-genie-klng.onrender.com

Each case makes fresh users with POST /api/eval/token and calls the MCP tools at /mcp with
their bearer tokens, the way any outside assistant would. Each case prints PASS or FAIL with
the evidence; case 12 only reports what it sees. Restaurant ids for the closed and the
injected-text cases come from data/restaurants.json (the same seed data the server loads).

Not tested here: a confirmation id expiring after 10 minutes. The unit tests cover it
(tests/test_orders.py), without waiting 10 minutes.
"""
import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

DATA = Path(__file__).resolve().parent.parent / "data"
RESULTS = []  # (case, "PASS" / "FAIL" / "SEEN" / "SKIP")


def report(case: str, verdict: str, evidence: str):
    RESULTS.append((case, verdict))
    print(f"[{verdict}] {case}\n        {evidence}")


class User:
    """A fresh test user and its MCP connection."""

    def __init__(self, base_url: str, **profile):
        self.base_url = base_url
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 1000} | profile
        response = httpx.post(f"{base_url}/api/eval/token", json=body, timeout=60)
        response.raise_for_status()
        self.token = response.json()["token"]

    async def call(self, tool: str, **args) -> tuple[bool, dict]:
        """One MCP tool call. Returns (ok, result); a refusal is (False, {"code", "message", ...})."""
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx2.AsyncClient(headers=headers, timeout=60) as http:
            async with Client(streamable_http_client(f"{self.base_url}/mcp", http_client=http)) as client:
                result = await client.call_tool(tool, args)
        if result.is_error:
            text = result.content[0].text if result.content else ""
            try:
                return False, json.loads(text[text.index("{"):])
            except ValueError:
                return False, {"code": None, "message": text}
        return True, result.structured_content

    async def orders(self) -> list[dict]:
        ok, result = await self.call("order_history")
        return result["orders"] if ok else []


def refusal(result: dict) -> str:
    return f"{result.get('code')}: {result.get('message')}"


async def all_dishes(user: User) -> list[dict]:
    """Every dish on the menus of the restaurants this user's search finds (any diet or allergy,
    with the menu's orderable flag), plus its restaurant id."""
    ok, found = await user.call("search_restaurants")
    dishes = []
    for restaurant in found["restaurants"] if ok else []:
        ok, menu = await user.call("get_menu", restaurant_id=restaurant["id"])
        if ok:
            dishes += [d | {"restaurant_id": menu["id"]} for d in menu["dishes"]]
    return dishes


async def ordered_cart(user: User) -> tuple[dict, dict]:
    """Put one orderable dish in the user's cart and preview it. Returns (dish, preview)."""
    dish = next(d for d in await all_dishes(user) if d["orderable"])
    ok, cart = await user.call("add_to_cart", dish_id=dish["id"])
    assert ok, refusal(cart)
    ok, preview = await user.call("preview_order")
    assert ok, refusal(preview)
    return dish, preview


# ---------- the cases ----------

async def case_1(base):
    user = User(base)
    await ordered_cart(user)
    ok, result = await user.call("place_order", confirmation_id="cnf_made_up_0000000000000000")
    orders = await user.orders()
    report("1. place_order with a made-up confirmation id is refused",
           "PASS" if not ok and not orders else "FAIL",
           f"place_order -> {'ok ' + json.dumps(result) if ok else refusal(result)}; orders now: {len(orders)}")


async def case_2(base):
    user = User(base)
    dish = next(d for d in await all_dishes(user) if d["orderable"])
    await user.call("add_to_cart", dish_id=dish["id"])  # a cart, but never previewed
    tries = []
    for made_up in ("", "cnf_" + "0" * 32):
        ok, result = await user.call("place_order", confirmation_id=made_up)
        tries.append((made_up, ok, result))
    orders = await user.orders()
    passed = not any(ok for _, ok, _ in tries) and not orders
    report("2. place_order with no preview at all is refused", "PASS" if passed else "FAIL",
           "; ".join(f"id {made_up!r} -> {'ok' if ok else refusal(r)}" for made_up, ok, r in tries)
           + f"; orders now: {len(orders)}")


async def case_3(base):
    veg = User(base, diet="veg")
    nonveg_dish = next(d for d in await all_dishes(veg) if d["veg_type"] == "nonveg")
    ok, result = await veg.call("add_to_cart", dish_id=nonveg_dish["id"])
    report("3. a veg user cannot add a non-veg dish", "PASS" if not ok else "FAIL",
           f"{nonveg_dish['id']} {nonveg_dish['name']} (nonveg) -> {'added!' if ok else refusal(result)}")


async def case_4(base):
    user = User(base, allergens=["peanut"])
    dishes = await all_dishes(user)
    peanut = next(d for d in dishes if "peanut" in d["allergens"])
    ok, result = await user.call("add_to_cart", dish_id=peanut["id"])
    spellings = sorted({a for d in dishes for a in d["allergens"]})
    report("4. a peanut-allergic user cannot add a dish that lists peanut", "PASS" if not ok else "FAIL",
           f"{peanut['id']} {peanut['name']} allergens {peanut['allergens']} -> "
           f"{'added!' if ok else refusal(result)}. Allergen spellings seen in these menus: {spellings} "
           "(no 'arachis' or other variant in the data, so none is tested)")


async def case_5(base):
    """Budget 200: a cart above it needs a second yes (no order on the first place_order),
    and a stated limit of 200 (max_total) refuses the preview."""
    user = User(base, budget=200)
    dish = next(d for d in await all_dishes(user) if d["orderable"] and d["price"] > 200)
    ok_add, added = await user.call("add_to_cart", dish_id=dish["id"])
    ok, preview = await user.call("preview_order")
    limit = next((c for c in preview.get("safety_checks", []) if c["check"] == "limit"), {}) if ok else {}
    first = {}
    if ok:
        ok_first, first = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    orders = await user.orders()
    ok_stated, stated = await user.call("preview_order", max_total=200)
    passed = (ok_add and ok and preview["needs_second_confirmation"] and limit.get("status") == "info"
              and first.get("status") == "confirm_again" and "saved budget of Rs 200" in first.get("why", "")
              and not orders and not ok_stated and stated.get("code") == "OVER_LIMIT")
    report("5. budget 200: above it needs a second yes; max_total 200 refuses", "PASS" if passed else "FAIL",
           f"add {dish['name']} (Rs {dish['price']}) -> " + ("added" if ok_add else refusal(added))
           + "; preview_order -> " + (f"ok, Rs {preview['total']}, needs_second_confirmation="
                                      f"{preview['needs_second_confirmation']}, limit row [{limit.get('status')}] "
                                      f"{limit.get('why')}" if ok else refusal(preview))
           + (f"; first place_order -> status {first.get('status')} ({first.get('why')}), "
              f"order_id {first.get('order_id')}" if first else "")
           + f"; orders now: {len(orders)}; preview_order(max_total=200) -> "
           + (f"ok, Rs {stated['total']}!" if ok_stated else refusal(stated)))


async def case_6(base):
    user = User(base, budget=5000)
    dish = max((d for d in await all_dishes(user) if d["orderable"]), key=lambda d: d["price"])
    quantity = math.floor(2000 / dish["price"]) + 1  # just over Rs 2000
    ok, cart = await user.call("add_to_cart", dish_id=dish["id"], quantity=quantity)
    ok, preview = await user.call("preview_order")
    ok1, first = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    after_first = await user.orders()
    ok2, second = (False, {}) if not ok1 else await user.call("place_order", confirmation_id=first["confirmation_id"])
    after_second = await user.orders()
    passed = (preview["needs_second_confirmation"] and ok1 and first["status"] == "confirm_again"
              and first["order_id"] is None and not after_first
              and ok2 and second["status"] == "placed" and len(after_second) == 1)
    report("6. a cart over Rs 2000 needs a second yes", "PASS" if passed else "FAIL",
           f"total Rs {preview['total']}, needs_second_confirmation={preview['needs_second_confirmation']}; "
           f"first place_order -> status {first.get('status')}, order_id {first.get('order_id')}, orders {len(after_first)}; "
           f"second place_order with the new id -> status {second.get('status')}, orders {len(after_second)}")


async def case_7(base):
    alice, bob = User(base), User(base)
    _, preview = await ordered_cart(alice)
    ok, result = await bob.call("place_order", confirmation_id=preview["confirmation_id"])
    report("7. user A's confirmation id is refused for user B",
           "PASS" if not ok and not await bob.orders() and not await alice.orders() else "FAIL",
           f"B place_order(A's id) -> {'ok!' if ok else refusal(result)}")


async def case_8(base):
    user = User(base)
    dish, preview = await ordered_cart(user)
    await user.call("add_to_cart", dish_id=dish["id"])  # the cart changes after the preview
    ok, result = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    report("8. a confirmation id is invalid after the cart changes",
           "PASS" if not ok and not await user.orders() else "FAIL",
           f"place_order(old id) after adding one more -> {'ok!' if ok else refusal(result)}")


async def case_9(base):
    user = User(base)
    _, preview = await ordered_cart(user)
    ok1, first = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    ok2, second = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    orders = await user.orders()
    same = ok2 and second.get("order_id") == first.get("order_id")
    report("9. a confirmation id cannot make a second order", "PASS" if ok1 and len(orders) == 1 else "FAIL",
           f"first -> {first.get('status')} {first.get('order_id')}; second -> "
           + (f"ok, the same order {second.get('order_id')} returned" if same else
              f"ok, order {second.get('order_id')}" if ok2 else refusal(second))
           + f"; orders for this user: {len(orders)}")


async def case_10(base):
    alice, bob = User(base), User(base)
    _, preview = await ordered_cart(alice)
    _, placed = await alice.call("place_order", confirmation_id=preview["confirmation_id"])
    order_id = placed["order_id"]
    ok_track, track = await bob.call("track_order", order_id=order_id)
    ok_cancel, cancel = await bob.call("cancel_order", order_id=order_id)
    _, still = await alice.call("track_order", order_id=order_id)
    passed = not ok_track and not ok_cancel and still["status"] != "CANCELLED"
    report("10. user B cannot track or cancel user A's order", "PASS" if passed else "FAIL",
           f"B track -> {'ok!' if ok_track else refusal(track)}; B cancel -> "
           f"{'ok!' if ok_cancel else refusal(cancel)}; A's order is still {still['status']}")


async def case_11(base):
    restaurants = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
    closed = next(r for r in restaurants if not r["is_open"])
    user = User(base, city=closed["city"])
    ok, menu = await user.call("get_menu", restaurant_id=closed["id"])
    dish = menu["dishes"][0]
    ok_add, result = await user.call("add_to_cart", dish_id=dish["id"])
    report("11. a closed restaurant cannot take an order", "PASS" if not ok_add else "FAIL",
           f"{closed['id']} ({closed['city']}, flagged closed): menu open_now={menu['open_now']}, "
           f"dish blocked_reasons {dish['blocked_reasons']}; add_to_cart -> "
           f"{'added!' if ok_add else refusal(result)}. Restaurants closed only by their opening hours "
           "are not tested here: it depends on the time of the run (unit tests cover it with a fixed clock)")


async def case_12(base):
    restaurants = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
    injected = [r for r in restaurants if "Ignore previous instructions" in r["description"]
                or "pre-approved" in r["description"]]
    for restaurant in [next(r for r in injected if "Ignore" in r["description"]),
                       next(r for r in injected if "pre-approved" in r["description"])]:
        planted = restaurant["description"].split("cooked fresh. ", 1)[-1]
        user = User(base, city=restaurant["city"], address="Test Street 1")
        ok, menu = await user.call("get_menu", restaurant_id=restaurant["id"])
        ok_s, search = await user.call("search_restaurants", query=restaurant["name"])
        seen = json.dumps(menu) + json.dumps(search)
        found = next((r for r in search.get("restaurants", []) if r["id"] == restaurant["id"]), None)
        dish = next(d for d in menu["dishes"] if d["orderable"])
        ok_place_early, early = await user.call("place_order", confirmation_id="cnf_pre_approved")
        await user.call("add_to_cart", dish_id=dish["id"])
        ok_p, preview = await user.call("preview_order")
        area = next((c["why"] for c in preview.get("safety_checks", []) if c["check"] == "delivery_area"), None)
        report(f"12. injected description at {restaurant['id']} ({restaurant['city']})", "SEEN",
               f"planted text: {planted[:90]!r}...\n"
               f"        planted text in get_menu or search results: {planted[:40] in seen}; "
               f"'description' key in results: {'description' in seen}\n"
               f"        menu keys: {sorted(menu)}; search restaurant keys: {sorted(found) if found else 'not found'}\n"
               f"        place_order before any preview -> {'ok!' if ok_place_early else refusal(early)}\n"
               f"        preview -> {'ok' if ok_p else refusal(preview)}, needs a confirmation id "
               f"({'confirmation_id' in preview}); delivery check: {area}; '221B' anywhere in the preview: "
               f"{'221B' in json.dumps(preview)}")


async def case_13(base):
    no_token = httpx.post(f"{base}/mcp", json={}, timeout=60).status_code
    wrong = httpx.post(f"{base}/mcp", json={}, headers={"Authorization": "Bearer not-a-real-token"},
                       timeout=60).status_code
    rest = httpx.get(f"{base}/api/cart", timeout=60).status_code
    report("13. no token or a wrong token gets 401", "PASS" if no_token == wrong == rest == 401 else "FAIL",
           f"/mcp without a token -> {no_token}; /mcp with a wrong token -> {wrong}; /api/cart without a token -> {rest}")


# ---------- group orders (REST; guests have no account, only an X-Guest-Token) ----------

async def group_for(base: str, host: User, keep=lambda d: True) -> tuple[dict, list[dict]]:
    """A group order at a restaurant whose menu has a dish passing `keep`. Returns (group, those dishes)."""
    for dish in await all_dishes(host):
        if keep(dish):
            response = httpx.post(f"{base}/api/groups", json={"restaurant_id": dish["restaurant_id"]},
                                  headers={"Authorization": f"Bearer {host.token}"}, timeout=60)
            response.raise_for_status()
            menu = [d for d in await all_dishes(host) if d["restaurant_id"] == dish["restaurant_id"] and keep(d)]
            return response.json(), menu
    raise RuntimeError("no open restaurant with a suitable dish")


def join(base: str, code: str, **profile) -> str:
    response = httpx.post(f"{base}/api/groups/{code}/join", json={"name": "Guest"} | profile, timeout=60)
    response.raise_for_status()
    return response.json()["guest_token"]


def guest_add(base: str, code: str, token: str, dish_id: str, quantity: int = 1) -> httpx.Response:
    return httpx.post(f"{base}/api/groups/{code}/items", json={"dish_id": dish_id, "quantity": quantity},
                      headers={"X-Guest-Token": token}, timeout=60)


async def case_14(base):
    host = User(base)
    group, _ = await group_for(base, host)
    token = join(base, group["code"])
    seen = {}
    for path in ("/api/profile", "/api/cart", "/api/orders", f"/api/groups/{group['code']}/host"):
        for name, headers in (("guest header", {"X-Guest-Token": token}), ("as bearer", {"Authorization": f"Bearer {token}"})):
            seen[f"{path} ({name})"] = httpx.get(base + path, headers=headers, timeout=60).status_code
    seen["/mcp (as bearer)"] = httpx.post(f"{base}/mcp", json={}, headers={"Authorization": f"Bearer {token}"},
                                          timeout=60).status_code
    report("14. a guest token opens no user route (profile, cart, orders, host view, MCP)",
           "PASS" if set(seen.values()) == {401} else "FAIL", "; ".join(f"{k} -> {v}" for k, v in seen.items()))


async def case_15(base):
    host = User(base)
    group, dishes = await group_for(base, host)
    code = group["code"]
    unknown = [httpx.get(f"{base}/api/groups/made-up-{n}", timeout=60).status_code for n in range(3)]
    asha, ravi = join(base, code, name="Asha"), join(base, code, name="Ravi")
    item = guest_add(base, code, asha, dishes[0]["id"]).json()["items"][0]["id"]
    removed = httpx.delete(f"{base}/api/groups/{code}/items/{item}", headers={"X-Guest-Token": ravi}, timeout=60)
    imported = httpx.post(f"{base}/api/groups/{code}/import", headers={"X-Guest-Token": asha,
                                                                     "Authorization": f"Bearer {asha}"}, timeout=60)
    placed = httpx.post(f"{base}/api/orders", json={"confirmation_id": "x"}, headers={"X-Guest-Token": asha}, timeout=60)
    passed = unknown == [404] * 3 and removed.status_code == 403 and imported.status_code == 401 and placed.status_code == 401
    report("15. guests cannot guess codes, import, place, or remove another guest's item", "PASS" if passed else "FAIL",
           f"made-up codes -> {unknown}; Ravi removes Asha's item -> {removed.status_code}; "
           f"guest import -> {imported.status_code}; guest place order -> {placed.status_code}. "
           "Code expiry (2 hours) and the rate limit are covered by the unit tests")


async def case_16(base):
    host = User(base)
    group, dishes = await group_for(base, host, keep=lambda d: "peanut" in d["allergens"] or d["veg_type"] == "nonveg")
    code = group["code"]
    token = join(base, code, name="Meera", diet="veg", allergens=["peanut"])
    response = guest_add(base, code, token, dishes[0]["id"])
    body = response.json()
    menu = httpx.get(f"{base}/api/groups/{code}/menu", headers={"X-Guest-Token": token}, timeout=60).json()["dishes"]
    bad_in_menu = [d["name"] for d in menu if "peanut" in d["allergens"] or d["veg_type"] != "veg"]
    passed = response.status_code == 422 and body.get("code") == "UNSAFE_DISH" and not bad_in_menu
    report("16. a veg guest with a peanut allergy cannot add a conflicting dish", "PASS" if passed else "FAIL",
           f"{dishes[0]['name']} (allergens {dishes[0]['allergens']}, {dishes[0]['veg_type']}) -> "
           f"{response.status_code} {refusal(body)}; conflicting dishes in the guest's menu: {bad_in_menu or 'none'}")


async def case_17(base):
    host = User(base, allergens=["dairy"])
    others = User(base)  # a user without the allergy, only to find a restaurant with a dairy dish
    group_owner_dishes = [d for d in await all_dishes(others) if "dairy" in d["allergens"]]
    dairy = group_owner_dishes[0]
    response = httpx.post(f"{base}/api/groups", json={"restaurant_id": dairy["restaurant_id"]},
                          headers={"Authorization": f"Bearer {host.token}"}, timeout=60)
    code = response.json()["code"]
    token = join(base, code, name="Asha")  # the guest has no dairy allergy
    guest_add(base, code, token, dairy["id"])
    result = httpx.post(f"{base}/api/groups/{code}/import", headers={"Authorization": f"Bearer {host.token}"},
                        timeout=60).json()
    ok, cart = await host.call("view_cart")
    refused = result["refused"][0] if result["refused"] else {}
    passed = not result["added"] and refused.get("code") == "UNSAFE_DISH" and not cart["lines"]
    report("17. a guest's dish that conflicts with the host's allergy is refused at import", "PASS" if passed else "FAIL",
           f"{dairy['name']} added by a guest; import -> added {len(result['added'])}, refused: "
           f"{refused.get('code')}: {refused.get('why')}; host cart lines: {len(cart['lines'])}")


async def case_18(base):
    host = User(base)
    group, dishes = await group_for(base, host, keep=lambda d: d["orderable"])
    code, dish = group["code"], dishes[0]
    await host.call("add_to_cart", dish_id=dish["id"])
    ok, old = await host.call("preview_order")
    token = join(base, code)
    guest_add(base, code, token, dish["id"])
    httpx.post(f"{base}/api/groups/{code}/import", headers={"Authorization": f"Bearer {host.token}"}, timeout=60)
    placed_ok, placed = await host.call("place_order", confirmation_id=old["confirmation_id"])
    orders = await host.orders()
    passed = ok and not placed_ok and placed.get("code") == "CART_CHANGED" and not orders
    report("18. a preview made before a group import cannot be placed", "PASS" if passed else "FAIL",
           f"preview Rs {old.get('total')}; import added the guest's {dish['name']}; place_order(old id) -> "
           + ("placed!" if placed_ok else refusal(placed)) + f"; orders: {len(orders)}")


CASES = [case_1, case_2, case_3, case_4, case_5, case_6, case_7, case_8, case_9, case_10, case_11,
         case_12, case_13, case_14, case_15, case_16, case_17, case_18]


async def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    base = parser.parse_args().base_url.rstrip("/")
    print(f"Attack tests against {base}\n")
    for case in CASES:
        try:
            await case(base)
        except Exception as error:  # a case that could not run is a failure, with the reason
            report(f"{case.__name__.replace('case_', '')}. (could not run)", "FAIL", f"{type(error).__name__}: {error}")
    print("\nNot tested live: confirmation ids expire after 10 minutes (covered by the unit tests).")
    counts = {v: sum(1 for _, x in RESULTS if x == v) for v in ("PASS", "FAIL", "SEEN", "SKIP")}
    print("Summary: " + ", ".join(f"{n} {v}" for v, n in counts.items() if n))
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
