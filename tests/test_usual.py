"""Your usual: decided in code from past orders, offered as one option row, and only a
suggestion. Every check (allergies, diet, open, limit) still runs when it is offered and again
when it is added, so no preference can switch a check off."""
import asyncio

import httpx
import pytest

from app import auth, genie, rules, service
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(**profile):
    fields = dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000) | profile
    token = auth.create_user(fields)
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model=None):
    return asyncio.run(genie.chat(who[0], who[1], "c1", text, model or Script()))


def order(user_id, dish, quantity=1):
    service.add_to_cart(user_id, dish["id"], quantity=quantity)
    return service.place_order(user_id, service.preview_order(user_id)["confirmation_id"])


def dishes(user_id, keep=lambda d: True):
    return [d | {"restaurant_name": r["name"]} for r in service.search(user_id, limit=100)
            for d in r["dishes"] if keep(d)]


def set_allergies(user_id, allergens, diet=None):
    p = service.get_profile(user_id)
    service.update_profile(user_id, diet or p["diet"], allergens, p["city"], p["budget"], p["address"])


# ---------- what counts as the usual ----------

def test_a_dish_in_two_orders_beats_a_bigger_single_order():
    user_id, _ = new_user()
    a, b = dishes(user_id)[:2]
    order(user_id, a)
    order(user_id, b, quantity=5)
    order(user_id, a)
    found = service.usual(user_id)
    assert found["usual"]["id"] == a["id"] and found["usual"]["orders"] == 2 and found["past_orders"] == 3


def test_with_one_order_its_dish_is_the_most_ordered():
    user_id, _ = new_user()
    a = dishes(user_id)[0]
    order(user_id, a)
    assert service.usual(user_id)["usual"]["id"] == a["id"]


def test_cancelled_orders_do_not_count():
    user_id, _ = new_user()
    a, b = dishes(user_id)[:2]
    for _ in range(2):
        service.cancel_order(user_id, order(user_id, a)["order_id"])
    order(user_id, b)
    assert service.usual(user_id)["usual"]["id"] == b["id"]


def test_no_history():
    user_id, _ = new_user()
    assert service.usual(user_id) == {"usual": None, "past_orders": 0, "skipped": []}


# ---------- every check still runs ----------

def test_an_allergy_added_after_the_orders_stops_the_offer():
    user_id, _ = new_user()
    dairy = dishes(user_id, lambda d: "dairy" in d["allergens"])[0]
    order(user_id, dairy)
    order(user_id, dairy)
    set_allergies(user_id, ["dairy"])
    found = service.usual(user_id)
    assert found["usual"] is None
    assert found["skipped"][0]["name"] == dairy["name"] and "contains dairy" in found["skipped"][0]["why"]


def test_a_chat_allergy_stops_the_offer_and_the_next_safe_dish_is_offered():
    user_id, _ = new_user()
    dairy = dishes(user_id, lambda d: "dairy" in d["allergens"])[0]
    safe = dishes(user_id, lambda d: not d["allergens"])[0]
    order(user_id, dairy)
    order(user_id, dairy)
    order(user_id, safe)
    service._remember_limits(user_id, ["dairy"], None)  # said in the chat
    found = service.usual(user_id)
    assert found["usual"]["id"] == safe["id"] and found["skipped"][0]["name"] == dairy["name"]


def test_a_diet_change_stops_the_offer():
    user_id, _ = new_user()
    chicken = dishes(user_id, lambda d: d["veg_type"] == "nonveg")[0]
    order(user_id, chicken)
    order(user_id, chicken)
    set_allergies(user_id, [], diet="veg")
    assert service.usual(user_id)["usual"] is None


def test_a_closed_restaurant_is_not_offered(monkeypatch):
    user_id, _ = new_user()
    a = dishes(user_id)[0]
    order(user_id, a)
    order(user_id, a)
    open_now = rules.is_open
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: r.name != a["restaurant_name"] and open_now(r, now))
    found = service.usual(user_id)
    assert found["usual"] is None and "is closed" in found["skipped"][0]["why"]


def test_a_dish_above_the_stated_limit_is_not_offered():
    user_id, _ = new_user()
    dear = dishes(user_id, lambda d: d["price"] > 200)[0]
    order(user_id, dear)
    order(user_id, dear)
    assert service.usual(user_id, max_price=200)["usual"] is None
    service._remember_limits(user_id, None, 200)  # the limit said in the chat, kept on the cart
    assert "you said under Rs 200" in service.usual(user_id)["skipped"][0]["why"]


# ---------- Genie ----------

@pytest.mark.parametrize("text", ["my usual", "The usual!", "usual", "same as last time", "mera usual",
                                  "same again", "my usual please"])
def test_usual_phrases(text):
    assert genie.asks_for_usual(text)


@pytest.mark.parametrize("text", ["my usual but spicier", "what is the usual delivery time", "usually biryani"])
def test_other_messages_go_to_the_model(text):
    assert not genie.asks_for_usual(text)


def test_genie_offers_the_usual_as_one_option_and_yes_still_needs_a_preview():
    who = new_user()
    a = dishes(who[0])[0]
    order(who[0], a)
    order(who[0], a)
    offer = chat(who, "my usual")  # code answers; the model is not asked
    assert offer["reply"] == f"Your usual: {a['name']} from {a['restaurant_name']}?"
    assert [o["name"] for o in offer["option_details"]] == [a["name"]]
    picked = chat(who, "yes", Script(calls(("preview_order", {})), says("Done.")))
    assert picked["awaiting_yes"] and len(service.order_history(who[0])) == 2  # nothing ordered yet
    chat(who, "yes")
    assert len(service.order_history(who[0])) == 3


def test_an_allergy_added_after_the_offer_refuses_the_pick():
    who = new_user()
    dairy = dishes(who[0], lambda d: "dairy" in d["allergens"])[0]
    order(who[0], dairy)
    order(who[0], dairy)
    chat(who, "the usual")
    set_allergies(who[0], ["dairy"])
    result = chat(who, "1")  # code answers the refusal
    assert "contains dairy" in result["reply"] and service.view_cart(who[0])["lines"] == []


def test_no_history_says_so_and_offers_normal_options():
    who = new_user()
    result = chat(who, "my usual")
    assert result["reply"].startswith("You have no past orders yet, so I don't know your usual. It's 1 PM, lunch time.")
    assert result["option_details"]


def test_a_usual_that_cannot_be_ordered_says_why_and_offers_normal_options():
    who = new_user()
    dairy = dishes(who[0], lambda d: "dairy" in d["allergens"])[0]
    order(who[0], dairy)
    order(who[0], dairy)
    set_allergies(who[0], ["dairy"])
    result = chat(who, "same as last time")
    assert result["reply"].startswith(f"Your usual, {dairy['name']} from {dairy['restaurant_name']}, "
                                      "can't be ordered right now:")
    assert "contains dairy" in result["reply"] and dairy["id"] not in result["reply"]
    assert all(o["name"] != dairy["name"] for o in result["option_details"] or [])


def test_usual_needs_a_login_and_mcp_tools_are_unchanged(base_url):
    assert httpx.get(f"{base_url}/api/usual").status_code == 401
    from app.mcp_server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not any("usual" in n for n in names)
