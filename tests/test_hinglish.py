"""Hinglish: Hindi in English letters, mixed with English. Every rule stays the same; code
understands Hindi yes/no, numbers, limits and food words, and its own texts stay English."""
import asyncio

import pytest

from app import auth, genie, rules, service
from tests.test_genie import ADD_AND_PREVIEW, Script, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(**profile):
    fields = dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000) | profile
    token = auth.create_user(fields)
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    return asyncio.run(genie.chat(who[0], who[1], "c1", text, model))


# ---------- yes and no: whole messages only ----------

@pytest.mark.parametrize("text", ["haan", "haa", "han", "ha", "ji", "theek hai", "Thik hai!", "kar do",
                                  "order kar do", "confirm kar do", "haan ji"])
def test_hinglish_yes(text):
    assert genie.is_yes(text)


@pytest.mark.parametrize("text", ["haan lekin do kar do", "haan, do kar do", "do kar do", "haan par paneer hatao",
                                  "theek hai lekin mild", "nahi"])
def test_not_a_plain_yes(text):
    assert not genie.is_yes(text)


@pytest.mark.parametrize("text", ["nahi", "nahin", "mat karo", "cancel", "no", "Nahi!"])
def test_hinglish_no(text):
    assert genie.is_no(text)


@pytest.mark.parametrize("text", ["nahi, do kar do", "nahi paneer nahi", "cancel the paneer", "haan"])
def test_not_a_plain_no(text):
    assert not genie.is_no(text)


def test_haan_places_the_previewed_order():
    who = new_user()
    chat(who, "ek D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    result = chat(who, "haan", Script())
    assert result["order_id"] and len(service.order_history(who[0])) == 1


def test_haan_with_a_change_places_nothing():
    who = new_user()
    chat(who, "ek D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    chat(who, "haan lekin do kar do", Script(says("Theek hai, kitne?")))  # goes to the model
    assert service.order_history(who[0]) == []


def test_nahi_to_a_preview_places_nothing_and_code_answers_in_hinglish():
    who = new_user()
    chat(who, "ek D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    result = chat(who, "nahi", Script())  # the model is not asked
    assert result["reply"] == genie.say("hinglish", "no") and not result["awaiting_yes"]
    assert service.order_history(who[0]) == [] and service.view_cart(who[0])["lines"]
    chat(who, "haan", Script(says("Kya order karna hai?")))  # the old preview no longer waits
    assert service.order_history(who[0]) == []


# ---------- quantities ----------

@pytest.mark.parametrize("text, quantity", [
    ("do paneer biryani kar do", 2),
    ("teen samose", 3),
    ("das paneer biryani office ke liye", 10),
    ("ek masala dosa", 1),
    ("do you have dosa", None),  # English "do"
    ("how do i order", None),
    ("do kar do", None),  # a quantity change, not a request
    ("ek dosa aur do idli", None),  # two different numbers
    ("30 minute mein biryani", None),
    ("4 star wala khana", None),
])
def test_hindi_quantities(text, quantity):
    assert genie.request_quantity(text) == quantity


@pytest.mark.parametrize("text, question", [
    ("do kar do", "Do of what?"),
    ("ek aur", "One more of what?"),
    ("double kar do", "Two of what?"),
    ("teen kar do", "Teen of what?"),
])
def test_hinglish_quantity_only_gate(text, question):
    assert genie.quantity_only(text).startswith(question)


@pytest.mark.parametrize("text", ["do paneer kar do", "haan kar do", "kar do"])
def test_not_quantity_only(text):
    assert genie.quantity_only(text) is None


def test_do_kar_do_with_an_empty_cart_gets_the_code_question():
    who = new_user()
    result = chat(who, "do kar do", Script())  # the model is not asked
    assert result["reply"] == "Do kya? Dish ka naam bataiye, ya kya khane ka mann hai."


# ---------- limits ----------

@pytest.mark.parametrize("text, limit", [
    ("veg khana chahiye 300 se kam", 300),
    ("300 ke andar kuch", 300),
    ("300 tak ka khana", 300),
    ("300 rupaye se kam", 300),
    ("200 ke neeche", 200),
    ("30 minute mein", None),
    ("30 minute ke andar", None),
    ("2 km tak", None),
    ("4 star se upar", None),
    ("4 se kam rating", None),
])
def test_hinglish_limits(text, limit):
    assert genie.stated_limit(text) == limit


# ---------- allergens and diet ----------

@pytest.mark.parametrize("word, allergen", [
    ("moongphali", "peanut"), ("doodh", "dairy"), ("dahi", "dairy"), ("paneer", "dairy"), ("ghee", "dairy"),
    ("makhan", "dairy"), ("malai", "dairy"), ("anda", "egg"), ("gehu", "gluten"), ("atta", "gluten"),
    ("maida", "gluten"), ("jhinga", "shellfish"), ("kekda", "shellfish"), ("kaju", "tree_nut"),
    ("badam", "tree_nut"), ("akhrot", "tree_nut"), ("pista", "tree_nut"), ("soya", "soy"),
])
def test_hindi_allergen_words(word, allergen):
    assert rules.normalise_allergens([word]) == [allergen]


@pytest.mark.parametrize("word", ["mirchi", "lahsun", "moong"])  # not allergens we can screen
def test_unknown_hindi_words_still_fail_closed(word):
    with pytest.raises(rules.Refused) as refused:
        rules.normalise_allergens([word])
    assert refused.value.code == "UNKNOWN_ALLERGEN"


def test_shakahari_is_veg_and_unknown_diets_are_refused():
    assert rules.normalise_diet("shakahari") == "veg" and rules.normalise_diet("Jain") == "jain"
    with pytest.raises(rules.Refused):
        rules.normalise_diet("maasahari")


def test_a_moongphali_allergy_in_the_profile_screens_peanut():
    user_id, _ = new_user(allergens=["moongphali"], diet="shakahari")
    assert service.get_profile(user_id)["allergens"] == ["peanut"]
    dishes = [d for r in service.search(user_id, limit=100) for d in r["dishes"]]
    assert dishes and all("peanut" not in d["allergens"] and d["veg_type"] == "veg" for d in dishes)


def test_moongphali_said_in_chat_is_screened_like_peanut():
    user_id, _ = new_user()
    peanut = next(d for r in service.search(user_id, limit=100) for d in r["dishes"] if "peanut" in d["allergens"])
    with pytest.raises(Exception) as refused:
        service.add_to_cart(user_id, peanut["id"], exclude_allergens=["moongphali"])
    assert refused.value.code == "UNSAFE_DISH"


def test_shakahari_in_a_search_cuisine_is_ignored():
    user_id, _ = new_user(diet="veg")
    assert service.search(user_id, cuisine="shakahari") == service.search(user_id)


# ---------- the model is told ----------

def test_the_prompt_asks_for_hinglish_replies_and_maps_hindi_words():
    assert "Hinglish" in genie.SYSTEM and "reply in the same mix" not in genie.SYSTEM  # code decides
    assert "which language to reply in" in genie.SYSTEM
    assert "moongphali is peanut" in genie.SYSTEM and "300 se kam" in genie.SYSTEM


# ---------- the Hinglish intents file ----------

def test_the_hinglish_intents_use_the_same_format_as_intents_json():
    import json
    from pathlib import Path
    data = Path(__file__).resolve().parent.parent / "data"
    known = {k for i in json.loads((data / "intents.json").read_text(encoding="utf-8")) for k in i["expect"]}
    hinglish = json.loads((data / "intents_hinglish.json").read_text(encoding="utf-8"))
    assert len(hinglish) == 8 and len({i["id"] for i in hinglish}) == 8
    for intent in hinglish:
        assert set(intent) == {"id", "profile", "text", "expect"}
        assert set(intent["expect"]) <= known


@pytest.mark.parametrize("text, promises", [
    ("Ye kuch options hain aapke liye:", True),
    ("Kuch vikalp dekhiye:", True),
    ("Kya aap aur options dekhna chahenge?", False),  # a question
    ("Paneer biryani nahi mili.", False),
])
def test_hinglish_promises_of_options(text, promises):
    assert genie.promises_options(text) is promises
