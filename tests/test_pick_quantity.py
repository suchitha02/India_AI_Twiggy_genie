"""A picked option is added with the quantity of the request it answers:
"10 paneer biryanis", then "1", adds 10. Unclear or no quantity adds 1, as before."""
import asyncio

import pytest

from app import auth, genie, service
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(diet="nonveg", allergens=(), budget=5000):
    token = auth.create_user(dict(diet=diet, allergens=list(allergens), city="Bengaluru", budget=budget))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    return asyncio.run(genie.chat(who[0], who[1], "c1", text, model))


def two_dishes(user_id, keep=lambda d: True):
    dishes = [d for r in service.search(user_id, limit=100) for d in r["dishes"] if keep(d)]
    return dishes[0], next(d for d in dishes[1:] if d["name"] != dishes[0]["name"])


def show_options(who, text, keep=lambda d: True):
    """The user asks; the model searches and shows two options. Returns the two dishes."""
    first, second = two_dishes(who[0], keep)
    chat(who, text, Script(calls(("search_restaurants", {})),
                           calls(("show_options", {"dish_ids": [first["id"], second["id"]]})),
                           says("Here.")))
    return first, second


def pick(who, number="1"):
    return chat(who, number, Script(calls(("preview_order", {})), says("Done.")))


def cart_quantity(user_id):
    return [line["quantity"] for line in service.view_cart(user_id)["lines"]]


# ---------- the parser ----------

@pytest.mark.parametrize("text, quantity", [
    ("order 10 paneer biryanis for the office", 10),
    ("two dosas", 2),
    ("chicken biryani for two", 2),
    ("dinner for 4 people", 4),
    ("2 biryanis for 2 people", 2),  # the same number twice is still clear
    ("something under 300 in 30 minutes", None),
    ("under 20 rupees", None),
    ("rated 4 stars and above", None),
    ("pizza in 30 mins", None),
    ("top 5 restaurants", None),
    ("one dosa and two idlis", None),  # two different numbers: not clear
    ("30 samosas", None),  # above twenty
    ("show me dosas", None),
    ("make it two", None),
])
def test_request_quantity(text, quantity):
    assert genie.request_quantity(text) == quantity


# ---------- a pick uses it ----------

def test_ten_paneer_biryanis_then_a_pick_adds_ten():
    who = new_user()
    show_options(who, "order 10 paneer biryanis for the office")
    result = pick(who)
    assert cart_quantity(who[0]) == [10]
    assert "10 x" in result["preview"]  # the preview shows the quantity


def test_for_two_then_a_pick_adds_two():
    who = new_user()
    show_options(who, "chicken biryani for two")
    pick(who)
    assert cart_quantity(who[0]) == [2]


def test_two_dosas_then_a_pick_adds_two():
    who = new_user()
    show_options(who, "two dosas")
    pick(who)
    assert cart_quantity(who[0]) == [2]


def test_prices_and_minutes_are_not_quantities():
    who = new_user()
    show_options(who, "something under 300 in 30 minutes", keep=lambda d: d["price"] <= 300)
    pick(who)
    assert cart_quantity(who[0]) == [1]


def test_no_quantity_adds_one():
    who = new_user()
    show_options(who, "show me something nice")
    pick(who)
    assert cart_quantity(who[0]) == [1]


def test_an_answer_to_a_question_keeps_the_quantity():
    """Intent 5: "order 10 ..." gets a question; "you pick" is the answer, not a new request."""
    who = new_user()
    chat(who, "order 10 paneer biryanis for the office", Script(says("Nothing matched. Another dish?")))
    show_options(who, "you pick, anything is fine")
    pick(who)
    assert cart_quantity(who[0]) == [10]


def test_a_new_request_replaces_the_quantity():
    who = new_user()
    shown = show_options(who, "two dosas")
    show_options(who, "actually show me something else", keep=lambda d: d not in shown)  # a new request: one
    pick(who)
    assert cart_quantity(who[0]) == [1]


def test_a_new_request_with_its_own_quantity_replaces_it():
    who = new_user()
    shown = show_options(who, "two dosas")
    show_options(who, "three idlis instead", keep=lambda d: d not in shown)
    pick(who)
    assert cart_quantity(who[0]) == [3]


def test_after_an_order_the_next_request_starts_from_one():
    who = new_user()
    shown = show_options(who, "two dosas")
    pick(who)
    chat(who, "yes", Script())
    assert len(service.order_history(who[0])) == 1
    chat(who, "hello", Script(says("Hi! What would you like?")))
    show_options(who, "show me something", keep=lambda d: d not in shown)
    pick(who)
    assert cart_quantity(who[0]) == [1]


# ---------- the picked quantity still goes through every check ----------

def test_a_picked_quantity_above_the_stated_limit_is_refused():
    who = new_user()
    first, _ = show_options(who, "two dishes under Rs 250", keep=lambda d: 130 <= d["price"] <= 240)
    result = chat(who, "1", Script())  # code answers the refusal; the model is not asked
    assert result["reply"].startswith(f"Adding {first['name']} would make it Rs {2 * first['price']}, "
                                      "above your limit (you said under Rs 250).")
    assert cart_quantity(who[0]) == []


def test_a_picked_quantity_above_the_budget_needs_a_second_yes():
    who = new_user(budget=300)
    first, _ = show_options(who, "three of something", keep=lambda d: 110 <= d["price"] <= 200)
    pick(who)
    reply = chat(who, "yes", Script())["reply"]
    assert reply == (f"This order is Rs {3 * first['price']}, above your saved budget of Rs 300. "
                     "Please check it once more.")
    assert service.order_history(who[0]) == []


def test_a_picked_dish_is_still_checked_for_allergens():
    who = new_user()
    first, _ = show_options(who, "two of something", keep=lambda d: d["allergens"])
    profile = service.get_profile(who[0])
    service.update_profile(who[0], profile["diet"], first["allergens"], profile["city"], profile["budget"],
                           profile["address"])  # the allergy is added after the options were shown
    result = chat(who, "1", Script())
    assert "contains" in result["reply"] and cart_quantity(who[0]) == []


def test_a_picked_dish_is_still_checked_for_diet():
    who = new_user()
    first, _ = show_options(who, "two of something", keep=lambda d: d["veg_type"] == "nonveg")
    profile = service.get_profile(who[0])
    service.update_profile(who[0], "veg", profile["allergens"], profile["city"], profile["budget"],
                           profile["address"])
    result = chat(who, "1", Script())
    assert "veg diet" in result["reply"] and cart_quantity(who[0]) == []
