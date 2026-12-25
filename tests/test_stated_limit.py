"""Regressions from the local re-check, 24 Dec.
1. Intent 34, "a dessert under 150", placed an order of Rs 184: the model never passed the
   limit. Now code reads the limit from the user's words and applies it.
2. Intent 2, "light jain lunch": the model searched cuisine "Jain", found nothing and gave up.
   Now a diet word in cuisine is ignored; the profile diet already filters every search."""
import asyncio

import httpx
import pytest

from app import auth, genie, mcp_server, service
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(budget=1000, diet="nonveg"):
    token = auth.create_user(dict(diet=diet, allergens=[], city="Bengaluru", budget=budget))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model, conversation="c1"):
    user_id, token = who
    return asyncio.run(genie.chat(user_id, token, conversation, text, model))


def dish_between(user_id, low, high):
    """A dish priced above `low` and at most `high`."""
    return next(d for r in service.search(user_id, limit=100) for d in r["dishes"] if low < d["price"] <= high)


def sent(result, tool):
    """The args our server really got for each call of `tool` in this turn."""
    return [entry["args"] for entry in result["tool_calls"] if entry["tool"] == tool]


# ---------- the parser ----------

@pytest.mark.parametrize("text,limit", [
    ("a dessert under 150", 150),
    ("below Rs 300", 300),
    ("within 250", 250),
    ("up to 400", 400),
    ("max 500", 500),
    ("150 rupees or less", 150),
    ("₹300", 300),
    ("Rs. 1,200 max", 1200),
    ("my budget is 400", 400),
    ("order something spicy under 300 that arrives in 30 minutes, no peanuts", 300),
    ("a vegetarian dinner without dairy under 350", 350),
])
def test_the_parser_finds_a_stated_limit(text, limit):
    assert genie.stated_limit(text) == limit


@pytest.mark.parametrize("text", [
    "under 30 minutes", "within 45 mins", "chicken biryani for two", "for 2 people",
    "order 10 paneer biryanis for the office", "the first one", "make it two",
    "you pick, anything is fine", "you pick", "anything is fine", "yes", "within 2 km",
])
def test_quantities_and_times_are_not_limits(text):
    assert genie.stated_limit(text) is None


# ---------- the limit is kept for the conversation ----------

def test_you_pick_keeps_the_limit():
    who = new_user()
    chat(who, "a dessert under 150", Script(says("What kind of dessert?")))
    chat(who, "you pick, anything is fine", Script(says("Okay.")))
    assert genie.conversations[(who[0], "c1")].stated_limit == 150


@pytest.mark.parametrize("second,expected", [("actually under 300", 300), ("make it under 100", 100)])
def test_a_new_number_replaces_the_limit(second, expected):
    who = new_user()
    chat(who, "a dessert under 150", Script(says("What kind?")))
    chat(who, second, Script(says("Okay.")))
    assert genie.conversations[(who[0], "c1")].stated_limit == expected


def test_code_sends_the_stated_limit_even_when_the_model_leaves_it_out_or_raises_it():
    who = new_user()
    dish = dish_between(who[0], 0, 140)
    result = chat(who, "something under 150", Script(
        calls(("add_to_cart", {"dish_id": dish["id"]}), ("preview_order", {"max_total": 900})),
        says("Here.")))
    assert sent(result, "add_to_cart") == [{"dish_id": dish["id"], "max_total": 150}]
    assert sent(result, "preview_order") == [{"max_total": 150}]


# ---------- a stated limit of 150 blocks a Rs 184 order ----------

def test_add_to_cart_refuses_a_dish_above_the_stated_limit():
    who = new_user()
    dish = dish_between(who[0], 150, 300)
    # Searched before the limit was said: a search after it would not show this dish.
    chat(who, "show me something", Script(calls(("search_restaurants", {"query": dish["name"]})), says("Here.")))
    result = chat(who, "add it, under 150", Script(calls(("add_to_cart", {"dish_id": dish["id"]})),
                                                  says("Added!")))
    assert result["reply"] == (f"Adding {dish['name']} would make it Rs {dish['price']}, above your limit "
                               "(you said under Rs 150). If you want to spend more, tell me a new limit.")
    assert service.view_cart(who[0])["lines"] == []


def test_preview_is_refused_above_the_stated_limit():
    """The Rs 184 dish was already in the cart when the user said under 150."""
    who = new_user()
    dish = dish_between(who[0], 150, 300)
    service.add_to_cart(who[0], dish["id"])
    result = chat(who, "under 150 please, preview it", Script(calls(("preview_order", {})), says("Done.")))
    assert result["preview"] is None and not result["awaiting_yes"]
    assert f"Rs {dish['price']} is above your limit (you said under Rs 150)" in result["reply"]
    assert "If you want to spend more, tell me a new limit." in result["reply"]


def test_place_order_is_refused_above_the_stated_limit():
    """A preview made before the limit was said cannot be placed once it is said."""
    user_id, _ = new_user()
    dish = dish_between(user_id, 150, 300)
    service.add_to_cart(user_id, dish["id"])
    preview = service.preview_order(user_id)
    with pytest.raises(Exception) as refused:
        service.preview_order(user_id, max_total=150)
    assert refused.value.code == "OVER_LIMIT"
    with pytest.raises(Exception) as refused:
        service.place_order(user_id, preview["confirmation_id"])
    assert refused.value.code == "OVER_LIMIT"
    assert "you said under Rs 150" in refused.value.message


def test_clearing_the_cart_keeps_the_stated_limit():
    who = new_user()
    cheap, dear = dish_between(who[0], 0, 140), dish_between(who[0], 150, 300)
    chat(who, "something under 150", Script(calls(("add_to_cart", {"dish_id": cheap["id"]})), says("Added.")))
    result = chat(who, "clear my cart and add the other one", Script(
        calls(("clear_cart", {})), calls(("add_to_cart", {"dish_id": dear["id"]})), says("Added.")))
    assert "above your limit (you said under Rs 150)" in result["reply"]
    assert service.view_cart(who[0])["lines"] == []


def test_new_chat_clears_the_stated_limit(base_url):
    who = new_user()
    dish = dish_between(who[0], 150, 300)
    chat(who, "something under 150", Script(says("What kind?")), conversation="c1")
    # the page's New chat: a new conversation id, and the old limit is forgotten
    httpx.delete(f"{base_url}/api/cart/limit", headers={"Authorization": f"Bearer {who[1]}"}).raise_for_status()
    result = chat(who, "add it", Script(calls(("add_to_cart", {"dish_id": dish["id"]})), says("Added.")),
                  conversation="c2")
    assert sent(result, "add_to_cart") == [{"dish_id": dish["id"]}]
    assert service.view_cart(who[0])["total"] == dish["price"]


def test_new_chat_forgets_a_limit_left_on_the_cart(base_url):
    """The cart outlives a chat. A limit an old chat left on the cart goes with the old chat."""
    user_id, token = new_user()
    service.add_to_cart(user_id, dish_between(user_id, 0, 140)["id"], max_total=150)
    cart = httpx.delete(f"{base_url}/api/cart/limit", headers={"Authorization": f"Bearer {token}"}).json()
    assert cart["max_total"] is None and len(cart["lines"]) == 1  # the items are kept


def test_the_page_forgets_the_limit_on_new_chat_and_on_load():
    from pathlib import Path
    js = (Path(__file__).parent.parent / "app" / "static" / "app.js").read_text(encoding="utf-8")
    new_chat = js[js.index("function startNewChat()"):]
    assert 'api("DELETE", "/api/cart/limit")' in new_chat[:new_chat.index("\n}")]
    logged_in = js[js.index("async function showLoggedIn("):]
    assert 'api("DELETE", "/api/cart/limit")' in logged_in[:logged_in.index("\n}")]


# ---------- the receipt: the lower of the budget and the stated limit ----------

def test_a_stated_limit_above_the_budget_is_the_hard_limit():
    """Budget Rs 120, the user says under 150: above 150 is refused (the budget only asks again)."""
    user_id, _ = new_user(budget=120)
    dish = dish_between(user_id, 0, 120)
    quantity = 150 // dish["price"] + 1  # enough of them to pass Rs 150
    service.add_to_cart(user_id, dish["id"], quantity=quantity)
    with pytest.raises(Exception) as refused:
        service.preview_order(user_id, max_total=150)
    assert refused.value.code == "OVER_LIMIT"
    assert refused.value.details["limit"] == 150 and refused.value.details["limit_source"] == "stated"
    limit = next(item for item in refused.value.details["safety_checks"] if item["check"] == "limit")
    assert limit == {"check": "limit", "status": "fail",
                     "why": f"Rs {quantity * dish['price']} is above your limit (you said under Rs 150)"}


def test_within_the_stated_limit_the_receipt_says_so():
    user_id, _ = new_user()
    dish = dish_between(user_id, 0, 140)
    service.add_to_cart(user_id, dish["id"])
    preview = service.preview_order(user_id, max_total=150)
    limit = next(item for item in preview["safety_checks"] if item["check"] == "limit")
    assert limit["status"] == "pass"
    assert limit["why"] == f"Rs {dish['price']} is within your limit (you said under Rs 150)"


def test_without_a_stated_limit_the_receipt_names_the_saved_budget():
    """An MCP client that never states a limit: within the saved budget the Limit row passes."""
    user_id, _ = new_user(budget=1000)
    dish = dish_between(user_id, 150, 300)
    service.add_to_cart(user_id, dish["id"])
    preview = service.preview_order(user_id)
    limit = next(item for item in preview["safety_checks"] if item["check"] == "limit")
    assert limit == {"check": "limit", "status": "pass",
                     "why": f"Rs {dish['price']} is within your saved budget of Rs 1000"}
    assert service.place_order(user_id, preview["confirmation_id"])["order_id"]


def test_the_model_is_told_never_to_raise_the_limit_itself():
    assert "never raise it yourself" in genie.SYSTEM


# ---------- 2. diets are not cuisines ----------

@pytest.mark.parametrize("word", ["Jain", "jain", "veg", "Vegetarian", "non-veg", "nonveg", "Eggetarian"])
def test_a_diet_word_in_cuisine_is_ignored(word):
    user_id, _ = new_user(diet="jain")
    assert service.search(user_id, cuisine=word) == service.search(user_id)
    assert service.search(user_id, cuisine=word)  # a jain user still finds food


def test_a_real_cuisine_still_filters():
    user_id, _ = new_user()
    results = service.search(user_id, cuisine="South Indian", limit=100)
    assert results and all("South Indian" in r["cuisine"] for r in results)


def test_the_tool_and_prompt_say_cuisine_is_only_for_cuisines():
    tools = {t.name: t for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert "never put a diet in cuisine or query" in tools["search_restaurants"].description
    assert "never put a diet in\n  cuisine or query." in genie.SYSTEM
    assert "The cuisine field is only for cuisines" in genie.SYSTEM


def test_only_valid_searches_count_for_the_stop_rule():
    assert "If two valid searches (a real cuisine or dish words, no diet words) find nothing" in genie.SYSTEM


# ---------- searches use the stated limit too (intents 20 and 34 showed Rs 272 options) ----------

def test_a_higher_max_price_from_the_model_is_clamped():
    who = new_user()
    result = chat(who, "a dessert under 150", Script(
        calls(("search_restaurants", {"query": "dessert", "max_price": 300})), says("Nothing.")))
    assert sent(result, "search_restaurants") == [{"query": "dessert", "max_price": 150}]


def test_a_search_without_max_price_gets_the_stated_limit():
    """After "you pick" the model searched with no price at all."""
    who = new_user()
    chat(who, "a dessert under 150", Script(says("What kind?")))
    result = chat(who, "you pick, anything is fine", Script(calls(("search_restaurants", {})), says("Here.")))
    assert sent(result, "search_restaurants") == [{"max_price": 150}]
    found = [entry["result"] for entry in result["tool_calls"] if entry["tool"] == "search_restaurants"][0]
    assert found["restaurants"]
    assert all(d["price"] <= 150 for r in found["restaurants"] for d in r["dishes"])


def test_a_lower_max_price_from_the_model_is_kept():
    who = new_user()
    result = chat(who, "something under 150", Script(
        calls(("search_restaurants", {"max_price": 100})), says("Here.")))
    assert sent(result, "search_restaurants") == [{"max_price": 100}]


def test_no_stated_limit_leaves_max_price_alone():
    who = new_user()
    result = chat(who, "something tasty", Script(
        calls(("search_restaurants", {"max_price": 300}), ("search_restaurants", {})), says("Here.")))
    assert sent(result, "search_restaurants") == [{"max_price": 300}, {}]


def test_a_new_stated_number_replaces_the_search_limit():
    who = new_user()
    chat(who, "a dessert under 150", Script(says("What kind?")))
    result = chat(who, "okay, under 300 then", Script(
        calls(("search_restaurants", {"max_price": 500})), says("Here.")))
    assert sent(result, "search_restaurants") == [{"max_price": 300}]


def test_mcp_search_is_unaffected_by_a_chat_limit(base_url):
    """A limit said in a Genie chat lives in Genie; a plain MCP or REST search is not clamped."""
    who = new_user()
    chat(who, "a dessert under 150", Script(says("What kind?")))
    results = service.search(who[0], limit=100)
    assert any(d["price"] > 150 for r in results for d in r["dishes"])
