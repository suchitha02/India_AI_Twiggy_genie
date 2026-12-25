"""Devanagari, e.g. from Hindi voice input: whole-message yes and no, and number words एक to दस
for quantities. A Devanagari yes is a typed yes: it places only a waiting preview, and a yes
with a change in it goes to the model."""
import asyncio

import pytest

from app import auth, genie, service
from tests.test_genie import ADD_AND_PREVIEW, Script, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    return asyncio.run(genie.chat(who[0], who[1], "c1", text, model))


# ---------- yes and no: whole messages only ----------

@pytest.mark.parametrize("text", ["हाँ", "हां", "जी", "ठीक है", "कर दो", "कर दीजिए", "हाँ।", "ठीक है!"])
def test_devanagari_yes(text):
    assert genie.is_yes(text)


@pytest.mark.parametrize("text", ["हाँ लेकिन दो कर दो", "हाँ, दो कर दो", "दो कर दो", "ठीक है पर पनीर हटाओ", "नहीं", "ह"])
def test_not_a_plain_devanagari_yes(text):
    assert not genie.is_yes(text)


@pytest.mark.parametrize("text", ["नहीं", "नही", "मत", "नहीं।"])
def test_devanagari_no(text):
    assert genie.is_no(text)


@pytest.mark.parametrize("text", ["नहीं, दो कर दो", "पनीर नहीं", "हाँ", "मत डालो प्याज"])
def test_not_a_plain_devanagari_no(text):
    assert not genie.is_no(text)


def test_haan_in_devanagari_places_the_previewed_order():
    who = new_user()
    chat(who, "ek D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    result = chat(who, "हाँ", Script())
    assert result["order_id"] and len(service.order_history(who[0])) == 1


def test_haan_with_a_change_in_devanagari_places_nothing():
    who = new_user()
    chat(who, "ek D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    chat(who, "हाँ लेकिन दो कर दो", Script(says("Theek hai.")))  # goes to the model
    assert service.order_history(who[0]) == []


def test_nahin_in_devanagari_places_nothing():
    who = new_user()
    chat(who, "ek D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    result = chat(who, "नहीं", Script())  # the model is not asked
    assert result["reply"] == genie.say("hinglish", "no") and not result["awaiting_yes"]
    assert service.order_history(who[0]) == []


def test_a_yes_with_nothing_waiting_places_nothing():
    who = new_user()
    chat(who, "हाँ", Script(says("Kya order karna hai?")))
    assert service.order_history(who[0]) == []


# ---------- quantities ----------

@pytest.mark.parametrize("text, quantity", [
    ("एक मसाला डोसा", 1), ("दो पनीर बिरयानी", 2), ("तीन समोसे", 3), ("चार रोटी", 4),
    ("पाँच इडली", 5), ("पांच इडली", 5), ("छह पराठे", 6), ("सात लड्डू", 7), ("आठ वड़ा", 8),
    ("नौ पूरी", 9), ("दस पनीर बिरयानी office ke liye", 10),
    ("दो कर दो", None),  # a quantity change, not a request
    ("दो पनीर और तीन डोसा", None),  # two different numbers: unclear
    ("चार", None),  # no dish after it
])
def test_devanagari_quantities(text, quantity):
    assert genie.request_quantity(text) == quantity


@pytest.mark.parametrize("text, question", [
    ("दो कर दो", "2 of what? Tell me the dish or what you feel like."),
    ("पांच कर दो", "5 of what? Tell me the dish or what you feel like."),
    ("do kar do", "Do of what? Tell me the dish or what you feel like."),  # unchanged
])
def test_devanagari_quantity_only_gate(text, question):
    assert genie.quantity_only(text) == question


@pytest.mark.parametrize("text", ["10 paneer biryanis", "two dosas", "do you have dosa", "make it two"])
def test_english_and_hinglish_are_unchanged(text):
    expected = {"10 paneer biryanis": 10, "two dosas": 2, "do you have dosa": None, "make it two": None}
    assert genie.request_quantity(text) == expected[text]
