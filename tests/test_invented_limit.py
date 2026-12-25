"""Hinglish intent 2, "do paneer biryani kar do": the user stated no limit, but the model
passed the profile budget (500) as max_total, so a Rs 572 preview was refused as if the user
had said "under 500". Now Genie drops a max_total the user never stated. A limit the user
did state still blocks, and a client calling /mcp directly with max_total is still refused."""
import asyncio

import pytest

from app import auth, genie, service
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(budget=500):
    token = auth.create_user(dict(diet="veg", allergens=[], city="Hyderabad", budget=budget))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    user_id, token = who
    return asyncio.run(genie.chat(user_id, token, "c1", text, model))


def sent(result, tool):
    """The args our server really got for each call of `tool` in this turn."""
    return [entry["args"] for entry in result["tool_calls"] if entry["tool"] == tool]


def dish_between(user_id, low, high):
    return next(d for r in service.search(user_id, limit=100) for d in r["dishes"] if low < d["price"] <= high)


def test_the_profile_budget_passed_by_the_model_is_dropped():
    who = new_user(budget=500)
    dish = dish_between(who[0], 260, 400)  # two of them come to more than 500
    result = chat(who, "do paneer biryani kar do", Script(
        calls(("add_to_cart", {"dish_id": dish["id"], "quantity": 2, "max_total": 500}),
              ("preview_order", {"max_total": 500})),
        says("Here.")))
    assert sent(result, "add_to_cart") == [{"dish_id": dish["id"], "quantity": 2}]
    assert sent(result, "preview_order") == [{}]
    assert all(entry["ok"] for entry in result["tool_calls"])
    assert result["reply"] == genie.say("hinglish", "preview")  # the user wrote Hinglish
    assert genie.conversations[(who[0], "c1")].pending["total"] > 500
    assert service.view_cart(who[0])["max_total"] is None


def test_a_stated_limit_still_blocks():
    who = new_user(budget=1000)
    dish = dish_between(who[0], 150, 300)
    chat(who, "show me something", Script(calls(("search_restaurants", {"query": dish["name"]})), says("Here.")))
    result = chat(who, "add it, under 150", Script(calls(("add_to_cart", {"dish_id": dish["id"]})), says("Added!")))
    assert sent(result, "add_to_cart") == [{"dish_id": dish["id"], "max_total": 150}]
    assert "above your limit (you said under Rs 150)" in result["reply"]
    assert service.view_cart(who[0])["lines"] == []


def test_a_limit_stated_earlier_in_the_chat_is_kept():
    who = new_user(budget=1000)
    dish = dish_between(who[0], 0, 290)
    chat(who, "something under 300", Script(says("What kind?")))
    result = chat(who, "any is fine", Script(calls(("add_to_cart", {"dish_id": dish["id"], "max_total": 300})),
                                            says("Added.")))
    assert sent(result, "add_to_cart") == [{"dish_id": dish["id"], "max_total": 300}]


def test_search_args_are_not_touched_without_a_stated_limit():
    who = new_user()
    result = chat(who, "paneer", Script(calls(("search_restaurants", {"query": "paneer", "max_price": 300})),
                                        says("Here.")))
    assert sent(result, "search_restaurants") == [{"query": "paneer", "max_price": 300}]


def test_max_total_sent_directly_over_mcp_is_still_refused():
    user_id, token = new_user(budget=1000)
    dish = dish_between(user_id, 260, 400)
    service.add_to_cart(user_id, dish["id"], quantity=2)

    async def mcp(name, args):
        async with genie.mcp_client(token) as client:
            return await genie.call_tool(client, name, args)
    ok, result = asyncio.run(mcp("preview_order", {"max_total": 500}))
    assert not ok and result["error"]["code"] == "OVER_LIMIT"
    ok, result = asyncio.run(mcp("add_to_cart", {"dish_id": dish["id"], "max_total": 500}))
    assert not ok and result["error"]["code"] == "OVER_LIMIT"
