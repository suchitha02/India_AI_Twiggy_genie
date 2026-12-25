"""When the model's reply promises alternatives but shows none, code shows up to three real
dishes from the latest search (intent 15: "here are some other options:" and nothing after it).
With no results, code says nothing matched and offers one change."""
import asyncio

import pytest

from app import auth, genie, service
from tests.test_genie import Script, calls, says

PROMISE = "No chicken biryani is open now, but here are some other options:"


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(diet="nonveg", allergens=()):
    token = auth.create_user(dict(diet=diet, allergens=list(allergens), city="Bengaluru", budget=5000))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    return asyncio.run(genie.chat(who[0], who[1], "c1", text, model))


def base(name):
    return name.split(" (")[0]


@pytest.mark.parametrize("text, promises", [
    (PROMISE, True),
    ("Here are a few alternatives.", True),
    ("I found an alternative for you:", True),
    ("Would you like to see other options?", False),  # a question, not a promise
    ("Some dishes contain peanuts.", False),
    ("Here is your order.", False),
])
def test_promises_options(text, promises):
    assert genie.promises_options(text) is promises


def test_a_promise_without_options_gets_up_to_three_real_options():
    who = new_user()
    result = chat(who, "chicken biryani for two", Script(calls(("search_restaurants", {})), says(PROMISE)))
    found = [d for r in service.search(who[0]) for d in r["dishes"]]
    assert result["reply"] == PROMISE
    assert 1 <= len(result["option_details"]) <= 3
    names = [o["name"] for o in result["option_details"]]
    assert len({base(n) for n in names}) == len(names)  # different dishes, not sizes of one
    assert set(names) <= {d["name"] for d in found}  # only dishes the search really returned
    assert result["options"].startswith("1. ")  # the same option rows as usual
    code = [t for t in result["tool_calls"] if t["tool"] == "show_options"]
    assert code and code[0]["by"] == "code"


def test_a_code_shown_option_can_be_picked_with_the_request_quantity():
    who = new_user()
    result = chat(who, "chicken biryani for two", Script(calls(("search_restaurants", {})), says(PROMISE)))
    chat(who, "1", Script(calls(("preview_order", {})), says("Done.")))
    line = service.view_cart(who[0])["lines"][0]
    assert line["name"] == result["option_details"][0]["name"] and line["quantity"] == 2


def test_the_options_come_from_the_latest_search_only():
    who = new_user()
    model = Script(calls(("search_restaurants", {})), calls(("search_restaurants", {"cuisine": "Desserts"})),
                   says(PROMISE))
    result = chat(who, "something", model)
    desserts = {d["name"] for r in service.search(who[0], cuisine="Desserts") for d in r["dishes"]}
    assert {o["name"] for o in result["option_details"]} <= desserts


def test_dishes_already_shown_are_not_shown_again():
    who = new_user()
    found = [d for r in service.search(who[0]) for d in r["dishes"]]
    first = chat(who, "something", Script(calls(("search_restaurants", {})), says(PROMISE)))
    again = chat(who, "more?", Script(calls(("search_restaurants", {})), says("Here are a few alternatives.")))
    assert not {o["name"] for o in first["option_details"]} & {o["name"] for o in (again["option_details"] or [])}
    assert found  # the search had dishes to choose from


def test_no_results_says_nothing_matched_and_offers_one_change():
    who = new_user()
    model = Script(calls(("search_restaurants", {"query": "zzzz"})), says(PROMISE))
    result = chat(who, "zzzz", model)
    assert result["reply"] == ('Nothing matched your search for "zzzz". '
                               "Would you like to try a different cuisine?")
    assert result["options"] is None


def test_options_the_model_showed_are_left_alone():
    who = new_user()
    found = [d for r in service.search(who[0]) for d in r["dishes"]]
    pair = [found[0]["id"], next(d["id"] for d in found if base(d["name"]) != base(found[0]["name"]))]
    result = chat(who, "something", Script(calls(("search_restaurants", {})),
                                           calls(("show_options", {"dish_ids": pair})), says(PROMISE)))
    assert [t["by"] for t in result["tool_calls"] if t["tool"] == "show_options"] == ["model"]
    assert len(result["option_details"]) == 2


def test_a_question_about_options_is_not_answered_with_options():
    who = new_user()
    result = chat(who, "something", Script(calls(("search_restaurants", {})),
                                           says("Would you like to see other options?")))
    assert result["options"] is None


def test_code_shown_options_respect_diet_and_allergens():
    """They come from the search, which already leaves out what this user cannot eat."""
    who = new_user(diet="veg", allergens=["dairy"])
    result = chat(who, "something", Script(calls(("search_restaurants", {})), says(PROMISE)))
    found = {d["name"]: d for r in service.search(who[0], limit=100) for d in r["dishes"]}
    for option in result["option_details"]:
        assert option["veg_type"] != "nonveg" and "dairy" not in found[option["name"]]["allergens"]
