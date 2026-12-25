"""Suggestions for the time of day (IST) and, if known, the weather. In Genie and REST only;
no new MCP tool. They come from search, so every diet, allergy, open and limit rule applies."""
import asyncio
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from app import auth, genie, rules, service, weather
from app.db import Restaurant, session
from tests.test_genie import Script, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def at(monkeypatch, hour, minute=0):
    """Fix the clock: both the meal and which restaurants are open use this time."""
    moment = datetime(2026, 12, 21, hour, minute, tzinfo=rules.IST)
    frozen = rules.is_open  # the conftest's noon version; given a time, it uses that time
    monkeypatch.setattr(rules, "now_ist", lambda: moment)
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: frozen(r, now or moment))
    return moment


def fake_weather(monkeypatch, kind):
    async def fetch(city):
        return kind
    monkeypatch.setattr(weather, "_fetch", fetch)


def new_user(**profile):
    fields = dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000) | profile
    token = auth.create_user(fields)
    return auth.user_id_for(f"Bearer {token}"), token


def fits(dish, meal):
    return any(w in f"{dish['name']} {dish['cuisine']}".lower() for w in rules.MEAL_WORDS[meal])


# ---------- the rules ----------

@pytest.mark.parametrize("hour, meal", [
    (6, "breakfast"), (10, "breakfast"), (11, "lunch"), (15, "lunch"), (16, "snacks"), (18, "snacks"),
    (19, "dinner"), (22, "dinner"), (23, "late night"), (0, "late night"), (5, "late night"),
])
def test_meal_windows(hour, meal):
    assert rules.meal_for(hour) == meal


def test_every_meal_word_list_matches_real_dishes():
    import json
    data = Path(__file__).resolve().parent.parent / "data"
    names = " | ".join(d["name"].lower() for d in json.loads((data / "dishes.json").read_text(encoding="utf-8")))
    for meal, words in rules.MEAL_WORDS.items():
        assert sum(w in names for w in words) >= 3, meal


@pytest.mark.parametrize("temperature, rain, code, kind", [
    (25, 0.4, 0, "rain"), (25, 0, 63, "rain"), (25, 0, 95, "rain"), (14, 0, 1, "cold"), (35, 0, 0, "hot"),
    (25, 0, 2, None),
])
def test_weather_kind(temperature, rain, code, kind):
    assert rules.weather_kind(temperature, rain, code) == kind


def test_reasons():
    assert rules.moment_reason(datetime(2026, 1, 1, 20), "dinner", "rain") == "It's 8 PM, dinner time, and it's raining."
    assert rules.moment_reason(datetime(2026, 1, 1, 0, 30), "late night", None) == "It's 12 AM, late night."
    assert rules.moment_reason(datetime(2026, 1, 1, 12), "lunch", "hot") == "It's 12 PM, lunch time, and it's hot."


def test_weather_only_adds_a_point_it_never_outweighs_the_meal():
    assert rules.moment_score("Masala Dosa South Indian", "breakfast", "rain") == 3
    assert rules.moment_score("Quinoa Salad Healthy", "breakfast", "hot") == 1  # weather alone
    assert rules.moment_score("Idli Sambar South Indian", "breakfast", None) == 2


# ---------- each meal window, with a fixed clock ----------

@pytest.mark.parametrize("hour", [8, 13, 17, 20, 1])
def test_suggestions_fit_the_meal_and_come_from_open_restaurants(monkeypatch, hour):
    moment = at(monkeypatch, hour)
    user_id, _ = new_user(city="Mumbai")
    found = service.suggest(user_id)
    meal = rules.meal_for(hour)
    assert found["meal"] == meal and found["reason"].startswith(f"It's {hour % 12 or 12} ")
    assert len(found["dishes"]) <= 3
    assert len({d["name"].split(" (")[0] for d in found["dishes"]}) == len(found["dishes"])
    candidates = [d | {"cuisine": r["cuisine"]} for r in service.search(user_id, limit=1000) for d in r["dishes"]]
    if any(fits(d, meal) for d in candidates):
        assert found["dishes"] and fits(found["dishes"][0], meal)
    with session() as s:
        for dish in found["dishes"]:
            restaurant = s.query(Restaurant).filter(Restaurant.name == dish["restaurant_name"]).first()
            assert rules.is_open(restaurant, moment)


# ---------- weather ----------

def test_weather_unavailable_is_skipped(base_url):
    user_id, token = new_user()
    response = httpx.get(f"{base_url}/api/suggestions", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["weather"] is None and body["reason"] == "It's 1 PM, lunch time."
    assert 1 <= len(body["dishes"]) <= 3


def test_rain_is_named_and_reorders(base_url, monkeypatch):
    fake_weather(monkeypatch, "rain")
    user_id, token = new_user()
    body = httpx.get(f"{base_url}/api/suggestions", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["weather"] == "rain" and body["reason"] == "It's 1 PM, lunch time, and it's raining."
    candidates = [d | {"cuisine": r["cuisine"]} for r in service.search(user_id, limit=1000) for d in r["dishes"]]
    best = max(rules.moment_score(f"{d['name']} {d['cuisine']}", "lunch", "rain") for d in candidates)
    first = body["dishes"][0]
    assert rules.moment_score(f"{first['name']} {first['cuisine']}", "lunch", "rain") == best


def test_heat_favours_cold_items():
    user_id, _ = new_user(city="Delhi")
    hot = service.suggest(user_id, weather="hot")
    candidates = [d | {"cuisine": r["cuisine"]} for r in service.search(user_id, limit=1000) for d in r["dishes"]]
    best = max(rules.moment_score(f"{d['name']} {d['cuisine']}", "lunch", "hot") for d in candidates)
    first = hot["dishes"][0]
    assert rules.moment_score(f"{first['name']} {first['cuisine']}", "lunch", "hot") == best


def test_weather_is_cached_for_30_minutes_failures_too(monkeypatch):
    calls = []

    async def broken(city):
        calls.append(city)
        raise TimeoutError("slow")
    monkeypatch.setattr(weather, "_fetch", broken)
    assert asyncio.run(weather.condition("Pune")) is None
    assert asyncio.run(weather.condition("Pune")) is None
    assert calls == ["Pune"]  # asked once
    assert weather.TIMEOUT_SECONDS == 2 and weather.CACHE_SECONDS == 1800
    assert asyncio.run(weather.condition("Atlantis")) is None  # not one of the 6 cities: never asked


# ---------- the same rules as search ----------

@pytest.mark.parametrize("hour", [8, 13, 17, 20, 1])
def test_an_allergic_veg_user_never_sees_a_conflicting_dish(monkeypatch, hour):
    at(monkeypatch, hour)
    user_id, _ = new_user(diet="veg", allergens=["peanut", "dairy"], city="Mumbai")
    service._remember_limits(user_id, ["gluten"], None)  # an allergy said in the chat
    for kind in (None, "rain", "hot"):
        for dish in service.suggest(user_id, weather=kind, warm=True)["dishes"]:
            assert not {"peanut", "dairy", "gluten"} & set(dish["allergens"]), dish["name"]
            assert dish["veg_type"] == "veg"


def test_the_stated_limit_caps_suggestions():
    user_id, _ = new_user()
    service._remember_limits(user_id, None, 150)
    assert all(d["price"] <= 150 for d in service.suggest(user_id)["dishes"])
    assert all(d["price"] <= 120 for d in service.suggest(user_id, max_price=120)["dishes"])


def test_suggestions_need_a_login(base_url):
    assert httpx.get(f"{base_url}/api/suggestions").status_code == 401


def test_no_new_mcp_tool():
    from app.mcp_server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not any("suggest" in n for n in names)


# ---------- Genie ----------

@pytest.mark.parametrize("text", ["What's good right now?", "what should I eat now", "kuch garam", "aaj kya khaun",
                                  "Kya khaun?", "what to eat now"])
def test_trigger_phrases(text):
    assert genie.asks_for_suggestions(text)


@pytest.mark.parametrize("text", ["kuch garam, moongphali nahi", "what's good near me?",
                                  "what should I eat now under 200 without dairy", "biryani"])
def test_other_messages_go_to_the_model(text):
    assert not genie.asks_for_suggestions(text)


def test_genie_shows_up_to_three_options_with_a_reason():
    who = new_user()
    result = asyncio.run(genie.chat(who[0], who[1], "c1", "What's good right now?", Script()))  # model not asked
    assert result["reply"] == "It's 1 PM, lunch time. Here are some ideas."
    assert 1 <= len(result["option_details"]) <= 3
    assert [t["by"] for t in result["tool_calls"]] == ["code"]


def test_a_suggested_option_is_picked_through_the_usual_checks():
    who = new_user(budget=5000)
    first = asyncio.run(genie.chat(who[0], who[1], "c1", "aaj kya khaun", Script()))
    from tests.test_genie import calls
    asyncio.run(genie.chat(who[0], who[1], "c1", "1", Script(calls(("preview_order", {})), says("Done."))))
    line = service.view_cart(who[0])["lines"][0]
    assert line["name"] == first["option_details"][0]["name"]


def test_genie_passes_the_stated_limit():
    who = new_user()
    asyncio.run(genie.chat(who[0], who[1], "c1", "kuch bhi 150 se kam", Script(says("Kya chahiye?"))))
    result = asyncio.run(genie.chat(who[0], who[1], "c1", "kuch garam", Script()))
    assert all(o["price"] <= 150 for o in result["option_details"] or [])


def test_the_chip_says_whats_good_right_now():
    page = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "What's good right now?" in page and "What's good near me?" not in page
