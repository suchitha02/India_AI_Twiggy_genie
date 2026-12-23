"""What the model sees of a search result is shortened to cut tokens; Genie's own code keeps
the full result. A scripted fake model: no Gemini calls."""
import asyncio

import pytest

from app import auth, genie, service
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch, midday):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def user(diet):
    token = auth.create_user(dict(diet=diet, allergens=[], city="Bengaluru", budget=500))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    return asyncio.run(genie.chat(who[0], who[1], "v1", text, model))


def search_and_show(who):
    ids = [d["id"] for r in service.search(who[0]) for d in r["dishes"]][:3]
    return ids, Script(calls(("search_restaurants", {})), calls(("show_options", {"dish_ids": ids})),
                       says("Here are three."))


def model_view(who, tool):
    """The tool result as it went to the model, from the conversation history."""
    convo = genie.conversations[(who[0], "v1")]
    return next(m["result"] for m in convo.messages if m["role"] == "tool" and m["name"] == tool)


def model_dishes(who):
    return [d for r in model_view(who, "search_restaurants")["restaurants"] for d in r["dishes"]]


def test_veg_user_sees_veg_type_once_and_no_prep_minutes():
    who = user("veg")
    chat(who, "suggest something", search_and_show(who)[1])
    view = model_view(who, "search_restaurants")
    assert view["every_dish"]["veg_type"] == "veg"
    for dish in model_dishes(who):
        assert "veg_type" not in dish and "prep_minutes" not in dish
        assert {"id", "name", "price", "rating", "allergens", "eta_minutes", "spice_level"} <= set(dish)


def test_jain_user_sees_both_diet_fields_once():
    who = user("jain")
    chat(who, "suggest something", search_and_show(who)[1])
    assert model_view(who, "search_restaurants")["every_dish"] == {"veg_type": "veg", "jain_friendly": True}
    assert all("veg_type" not in d and "jain_friendly" not in d for d in model_dishes(who))


def test_nonveg_user_keeps_veg_type_on_each_dish():
    who = user("nonveg")
    chat(who, "suggest something", search_and_show(who)[1])
    dishes = model_dishes(who)
    assert len({d["veg_type"] for d in dishes}) > 1  # a mixed result: veg and nonveg
    assert "veg_type" not in model_view(who, "search_restaurants").get("every_dish", {})


def test_the_model_view_has_fewer_fields_but_genie_keeps_them_all():
    who = user("veg")
    ids, script = search_and_show(who)
    chat(who, "suggest something", script)
    found = genie.conversations[(who[0], "v1")].found[ids[0]]
    shown = next(d for d in model_dishes(who) if d["id"] == ids[0])
    assert {"veg_type", "jain_friendly", "prep_minutes"} <= set(found)
    assert len(shown) < len(found)


def test_get_menu_is_not_shortened():
    who = user("veg")
    restaurant = service.search(who[0])[0]["id"]
    chat(who, "show the menu", Script(calls(("get_menu", {"restaurant_id": restaurant})), says("Here.")))
    dish = model_view(who, "get_menu")["dishes"][0]
    assert {"veg_type", "jain_friendly", "prep_minutes", "orderable"} <= set(dish)


def test_options_and_picks_still_work():
    who = user("veg")
    ids, script = search_and_show(who)
    answer = chat(who, "suggest something", script)
    first = next(d for r in service.search(who[0]) for d in r["dishes"] if d["id"] == ids[0])
    line = answer["options"].splitlines()[0]
    assert first["name"] in line and f"Rs {first['price']}" in line and f"{first['eta_minutes']} minutes" in line
    chat(who, "the first one", Script(says("Added it.")))
    assert [l["dish_id"] for l in service.view_cart(who[0])["lines"]] == [ids[0]]
