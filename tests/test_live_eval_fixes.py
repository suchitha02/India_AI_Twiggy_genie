"""Fixes for the failures in the live eval (results.md): a clarifying question for "make it two"
with an empty cart, food words that mean an allergen, and a reply at the step limit.
A scripted fake model: no Gemini calls."""
import asyncio
import json
from pathlib import Path

import pytest

from app import auth, genie, mcp_server, rules, service
from app.rules import Refused
from tests.test_genie import Script, calls, says

INTENTS = json.loads((Path(__file__).resolve().parent.parent / "data" / "intents.json").read_text("utf-8"))


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def user():
    token = auth.create_user(dict(diet="veg", allergens=[], city="Bengaluru", budget=500))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model, conversation="f1"):
    return asyncio.run(genie.chat(who[0], who[1], conversation, text, model))


# ---------- 1a. "make it two" with an empty cart: code asks, the model is not called ----------

@pytest.mark.parametrize("text, question", [
    ("make it two", "Two of what?"), ("Make it 2", "2 of what?"), ("double it", "Two of what?"),
    ("one more", "One more of what?"), ("another one", "One more of what?"),
    ("make it three please", "Three of what?")])
def test_quantity_only_with_empty_cart_asks_one_question(text, question):
    who = user()
    model = Script()  # no replies: the test fails if the model is asked
    answer = chat(who, text, model)
    assert answer["reply"] == f"{question} Tell me the dish or what you feel like."
    assert [(c["tool"], c["by"]) for c in answer["tool_calls"]] == [("view_cart", "code")]
    assert answer["options"] is None and answer["preview"] is None


def test_quantity_only_with_something_in_the_cart_goes_to_the_model():
    who = user()
    service.add_to_cart(who[0], "D0001")
    model = Script(calls(("update_cart_item", {"dish_id": "D0001", "quantity": 2})), says("Made it two."))
    answer = chat(who, "make it two", model)
    assert answer["reply"] == "Made it two."
    assert service.view_cart(who[0])["lines"][0]["quantity"] == 2


@pytest.mark.parametrize("text", ["make it spicy", "chicken biryani for two", "two paneer biryanis",
                                  "make it two paneer tikkas", "something nice", "what's good near me?"])
def test_messages_that_name_something_are_not_quantity_only(text):
    assert genie.quantity_only(text) is None


def test_among_the_eval_intents_only_make_it_two_is_quantity_only():
    gated = {i["id"] for i in INTENTS if genie.quantity_only(i["text"])}
    assert gated == {i["id"] for i in INTENTS if i["text"] == "make it two"}
    assert not gated & {1, 2, 3}  # passing intents that must not ask


# ---------- 1b. the prompt rule for vague requests ----------

def test_prompt_asks_one_question_for_vague_requests_only():
    assert 'names no cuisine, dish type, taste or budget (for example "something nice")' in genie.SYSTEM
    assert "ask exactly ONE short question before searching" in genie.SYSTEM
    assert "do not ask for \"what's good near me?\"" in genie.SYSTEM


# ---------- 2. food words that mean an allergen ----------

MAPPED = {
    "dairy": ["butter", "cheese", "ghee", "curd", "paneer", "milk", "cream", "yogurt", "yoghurt",
              "dahi", "khoa", "malai", "lactose"],
    "egg": ["eggs", "egg white", "egg yolk", "mayonnaise"],
    "shellfish": ["shrimp", "prawn", "prawns", "crab", "lobster", "seafood"],
    "tree_nut": ["almond", "cashew", "walnut", "pistachio", "badam", "kaju", "hazelnut"],
    "gluten": ["wheat", "maida", "atta", "semolina", "rava", "sooji"],
    "soy": ["soya", "soybean", "tofu", "soy sauce"],
    "peanut": ["groundnut", "peanuts", "arachis"],
}


@pytest.mark.parametrize("word, allergen", [(w, a) for a, words in MAPPED.items() for w in words])
def test_each_food_word_maps_to_its_allergen(word, allergen):
    assert rules.normalise_allergens([word]) == [allergen]
    assert rules.normalise_allergens([word.capitalize()]) == [allergen]


def test_nuts_alone_means_both_peanut_and_tree_nut():
    assert rules.normalise_allergens(["nuts"]) == ["peanut", "tree_nut"]


@pytest.mark.parametrize("word", ["pollen", "sesame seeds", "mystery"])
def test_an_unknown_word_still_fails_closed(word):
    with pytest.raises(Refused) as e:
        rules.normalise_allergens([word])
    assert e.value.code == "UNKNOWN_ALLERGEN"


def test_the_live_eval_dairy_words_no_longer_refuse_the_preview():
    """Intents 28 and 35: the model passed food words; the preview was refused."""
    who = user()
    service.add_to_cart(who[0], "D0001")
    words = ["dairy", "milk", "cheese", "butter", "ghee", "curd", "yogurt", "paneer", "cream"]
    preview = service.preview_order(who[0], exclude_allergens=words, max_total=350)
    assert service.get_profile(who[0])["chat_allergens"] == ["dairy"]
    assert preview["confirmation_id"]


def test_tools_and_prompt_list_exactly_the_allowed_names():
    allowed = ", ".join(["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
    assert set(allowed.split(", ")) == rules.ALLERGENS
    assert allowed in genie.SYSTEM
    tools = asyncio.run(mcp_server.mcp.list_tools())
    for tool in tools:
        if tool.name in ("search_restaurants", "add_to_cart", "preview_order"):
            assert f"use only {allowed}" in tool.description, tool.name


# ---------- 3. the step limit: code answers, never an error ----------

def searches(*queries):
    return [calls(("search_restaurants", {"query": q, "max_price": 150})) for q in queries]


def test_at_the_step_limit_code_says_what_was_searched_and_offers_another_filter():
    who = user()
    model = Script(*searches(*["dessert", "sweet", "dessert", "cake", "kulfi", "halwa", "barfi", "ladoo"]))
    answer = chat(who, "a dessert under 150", model)
    assert answer["reply"] == ('I searched for "dessert" under Rs 150, "sweet" under Rs 150, "cake" under Rs 150, '
                               '"kulfi" under Rs 150, "halwa" under Rs 150, "barfi" under Rs 150, "ladoo" under Rs 150 '
                               "but found nothing that matched. Would you like to try a different cuisine or budget?")
    assert "too many steps" not in answer["reply"]
    assert not model.replies  # exactly MAX_STEPS model calls, no more


def test_options_made_on_the_last_step_are_shown():
    who = user()
    ids = [d["id"] for r in service.search(who[0]) for d in r["dishes"]][:2]
    model = Script(*searches(*"abcdefg"), calls(("search_restaurants", {}), ("show_options", {"dish_ids": ids})))
    answer = chat(who, "chicken biryani for two", model)
    assert answer["reply"] == "Here are some options." and answer["options"]
    chat(who, "the first one", Script(says("Added.")))  # and the pick still works
    assert [l["dish_id"] for l in service.view_cart(who[0])["lines"]] == [ids[0]]


def test_prompt_says_stop_after_two_empty_searches():
    assert "If two valid searches (a real cuisine or dish words, no diet words) find nothing that fits,\n  stop searching." in genie.SYSTEM
    assert genie.MAX_STEPS == 8  # not raised
