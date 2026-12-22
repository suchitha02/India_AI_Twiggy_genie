"""When every restaurant in the user's city is closed, code (not the model) says so and gives
the next opening time. The tests set the clock with rules.now_ist."""
import asyncio
from datetime import datetime

import pytest

from app import auth, genie, rules, service
from tests.test_genie import Script, calls, says

REAL_IS_OPEN = rules.is_open  # the conftest `midday` fixture replaces it during each test


def at(hour, minute=0):
    return datetime(2026, 12, 22, hour, minute, tzinfo=rules.IST)


@pytest.fixture
def clock(monkeypatch):
    """Use the real opening-hours check, with the clock set to the time a test chooses."""
    monkeypatch.setattr(rules, "is_open", REAL_IS_OPEN)

    def set_time(when):
        monkeypatch.setattr(rules, "now_ist", lambda: when)
    return set_time


@pytest.fixture
def person():
    def make(city="Bengaluru"):
        token = auth.create_user(dict(diet="nonveg", allergens=[], city=city, budget=500))
        return auth.user_id_for(f"Bearer {token}"), token
    return make


# ---------- service.city_closed ----------

@pytest.mark.parametrize("city,time,opens_at,day,minutes", [
    ("Bengaluru", at(2, 30), "10:00", "today", 450),
    ("Bengaluru", at(23, 30), "10:00", "tomorrow", 630),
    ("Pune", at(9, 59), "10:00", "today", 1),
    ("Chennai", at(3, 0), "10:00", "today", 420),
])
def test_city_closed_gives_the_next_opening(clock, person, city, time, opens_at, day, minutes):
    clock(time)
    closed = service.city_closed(person(city)[0])
    assert closed == {"city": city, "opens_at": opens_at, "day": day, "opens_in_minutes": minutes}


@pytest.mark.parametrize("city,time", [("Bengaluru", at(12)), ("Chennai", at(1)), ("Bengaluru", at(22, 59))])
def test_city_closed_is_none_while_something_is_open(clock, person, city, time):
    clock(time)
    assert service.city_closed(person(city)[0]) is None


# ---------- Genie ----------

@pytest.fixture
def genie_on_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def chat(who, text, model):
    user_id, token = who
    return asyncio.run(genie.chat(user_id, token, "c1", text, model))


def test_genie_says_the_city_is_closed_in_code(clock, person, genie_on_test_server):
    clock(at(2, 30))
    model = Script(calls(("search_restaurants", {"query": "biryani"})), says("Sorry, nothing found! Try pizza?"))
    result = chat(person(), "biryani please", model)
    assert result["reply"] == ("All restaurants in Bengaluru are closed right now. The first ones open at "
                               "10:00 today, in about 7 h 30 min. Ask me again then and I will find you something.")
    assert "pizza" not in result["reply"]  # the model's own text is not used
    assert result["tool_calls"][0]["result"]["city_closed"]["opens_at"] == "10:00"


def test_an_empty_search_while_open_is_left_to_the_model(clock, person, genie_on_test_server):
    clock(at(12))
    model = Script(calls(("search_restaurants", {"query": "zzzz"})), says("I found nothing called zzzz."))
    result = chat(person(), "zzzz", model)
    assert result["reply"] == "I found nothing called zzzz."
    assert result["tool_calls"][0]["result"]["city_closed"] is None
