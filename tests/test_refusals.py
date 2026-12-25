"""Live test, 22 Dec: the cart already held Rs 544, a pick of Rs 272 was refused as over the
Rs 600 limit, and the model blamed the dish and offered a dish id of its own.
Now code writes the reply to a refused add, and the model's text never offers unshown dishes."""
import asyncio
import re
from pathlib import Path

import pytest

from app import auth, genie, service
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


@pytest.fixture
def who():
    # Budget above the Rs 600 stated below, so the stated limit is the one that counts.
    token = auth.create_user(dict(diet="nonveg", allergens=["peanut"], city="Bengaluru", budget=1000))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    user_id, token = who
    return asyncio.run(genie.chat(user_id, token, "c1", text, model))


def over_limit_setup(user_id):
    """A cart of 2 x a dish (Rs 201-300 each) with a Rs 600 limit, so one more is too much.
    Returns (dish, another dish from the same restaurant)."""
    for restaurant in service.search(user_id, limit=100):
        cheap = [d for d in restaurant["dishes"] if 200 < d["price"] <= 300]
        if cheap and len(restaurant["dishes"]) >= 2:
            dish = cheap[0]
            other = next(d for d in restaurant["dishes"] if d["id"] != dish["id"])
            if 2 * dish["price"] + other["price"] > 600:
                service.add_to_cart(user_id, dish["id"], quantity=2, max_total=600)
                return dish, other
    raise AssertionError("no suitable dishes in the seed data")


def limit_reply(cart_lines, cart_total, name, new_total):
    return (f"Your cart already has {cart_lines}, Rs {cart_total}. Adding {name} would make it "
            f"Rs {new_total}, above your limit (you said under Rs 600). Say \"clear my cart\" to start fresh, "
            "or tell me a new limit if you want to spend more.")


# ---------- 1. a refused add: code writes the reply ----------

def test_a_pick_over_the_limit_gets_a_code_reply(who):
    user_id = who[0]
    dish, other = over_limit_setup(user_id)
    chat(who, "something", Script(calls(("search_restaurants", {})),
                                  calls(("show_options", {"dish_ids": [dish["id"], other["id"]]})),
                                  says("Here.")))
    result = chat(who, "1", Script())  # code answers; the model is not asked
    assert result["reply"] == limit_reply(f"2 x {dish['name']}", 2 * dish["price"], dish["name"],
                                          3 * dish["price"])
    assert service.view_cart(user_id)["lines"][0]["quantity"] == 2  # the cart is kept


def test_a_model_add_over_the_limit_gets_a_code_reply(who):
    user_id = who[0]
    dish, other = over_limit_setup(user_id)
    model = Script(calls(("search_restaurants", {})), calls(("add_to_cart", {"dish_id": other["id"]})),
                   says("That dish exceeds your limit. Would you like D2101 instead?"))
    result = chat(who, f"add {other['name']}", model)
    assert result["reply"] == limit_reply(f"2 x {dish['name']}", 2 * dish["price"], other["name"],
                                          2 * dish["price"] + other["price"])
    assert "D2101" not in result["reply"]


def test_a_single_dish_over_the_limit(who):
    user_id = who[0]
    dish = service.search(user_id)[0]["dishes"][0]
    # Searched before the limit was said: a search after it would not show this dish.
    chat(who, "show me something", Script(calls(("search_restaurants", {})), says("Here.")))
    model = Script(calls(("add_to_cart", {"dish_id": dish["id"], "max_total": 100})), says("Hmm."))
    result = chat(who, "add it, under Rs 100 please", model)
    assert result["reply"] == (f"Adding {dish['name']} would make it Rs {dish['price']}, above your limit "
                               "(you said under Rs 100). If you want to spend more, tell me a new limit.")


def test_any_other_refused_add_is_explained_by_code(who):
    """The user is allergic to peanut; the model tries a peanut dish by id anyway."""
    user_id = who[0]
    no_allergies = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=500))
    everything = service.search(auth.user_id_for(f"Bearer {no_allergies}"), limit=100)
    peanut = next(d for r in everything for d in r["dishes"] if "peanut" in d["allergens"])
    model = Script(calls(("add_to_cart", {"dish_id": peanut["id"]})), says("Added, enjoy!"))
    result = chat(who, "add it", model)
    assert result["reply"].startswith("I could not add that dish:") and "peanut" in result["reply"]
    assert "enjoy" not in result["reply"] and peanut["id"] not in result["reply"]
    assert service.view_cart(user_id)["lines"] == []


def test_over_limit_refusal_carries_the_numbers(who):
    user_id = who[0]
    dish, other = over_limit_setup(user_id)
    with pytest.raises(Exception) as refused:
        service.add_to_cart(user_id, other["id"])
    assert refused.value.code == "OVER_LIMIT"
    assert refused.value.details == {"total": 2 * dish["price"] + other["price"], "limit": 600,
                                     "limit_text": "your limit (you said under Rs 600)",
                                     "limit_source": "stated"}


# ---------- 2. the model's text offers only dishes code has shown ----------

@pytest.mark.parametrize("text,kept", [
    ("Would you like the Mysore Masala Dosa from Sweet Corner 85 (D2101, Rs 272) instead?",
     "Would you like the Mysore Masala Dosa from Sweet Corner 85 (Rs 272) instead?"),
    ("I added Kadai Paneer (D2114) to your cart.", "I added Kadai Paneer to your cart."),
    ("Dish D0001 and D0002 are good.", "Dish and are good."),
    ("Delivery in 30 minutes.", "Delivery in 30 minutes."),
])
def test_remove_dish_ids(text, kept):
    assert genie.remove_dish_ids(text) == kept


def test_the_model_cannot_offer_a_dish_that_was_not_shown(who):
    user_id = who[0]
    dishes = [d for r in service.search(user_id) for d in r["dishes"]]
    base = lambda dish: dish["name"].split(" (")[0]  # "Medu Vada (Regular)" -> "Medu Vada"
    shown = dishes[:2]
    hidden = next(d for d in dishes if base(d) not in {base(s) for s in shown})
    chat(who, "suggest", Script(calls(("search_restaurants", {})),
                                calls(("show_options", {"dish_ids": [d["id"] for d in shown]})), says("Here.")))
    result = chat(who, "anything else?", Script(says(
        f"You could also try {hidden['name']}. Option 1, {shown[0]['name']}, is popular.")))
    assert base(hidden) not in result["reply"]
    assert shown[0]["name"] in result["reply"]  # a dish from the options may be named


def test_a_reply_that_only_offered_unshown_dishes_gets_a_plain_line(who):
    user_id = who[0]
    dish = service.search(user_id)[0]["dishes"][0]
    result = chat(who, "spicy?", Script(calls(("search_restaurants", {})), says(f"Try {dish['name']}!")))
    assert result["reply"] == "Would you like me to show you some options?"


def test_the_dish_in_the_cart_may_be_named(who):
    user_id = who[0]
    dish = service.search(user_id)[0]["dishes"][0]
    model = Script(calls(("search_restaurants", {})), calls(("add_to_cart", {"dish_id": dish["id"]})),
                   says(f"I added {dish['name']}."))
    assert chat(who, f"one {dish['name']}", model)["reply"] == f"I added {dish['name']}."


# ---------- refusal messages reach users word for word ----------

def test_no_refusal_message_tells_the_reader_to_call_a_tool():
    """Refusal messages reach users word for word, so they state the problem only."""
    source = (Path(__file__).parent.parent / "app" / "service.py").read_text(encoding="utf-8")
    messages = re.findall(r'Refused\("\w+", f?"([^"]*)"', source)
    assert messages and not [m for m in messages if re.search(r"\b(call|preview_order|place_order)\b", m, re.I)]
