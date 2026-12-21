"""Profile API: read and edit your own profile, and remove an allergy said in chat.
REST only: none of it is an MCP tool, so a model can never change it."""
import asyncio
import uuid

import httpx
import pytest

from app import auth, genie, rules, service

FULL = {"diet": "veg", "allergens": ["dairy"], "city": "Mumbai", "budget": 800, "address": "12 MG Road"}


@pytest.fixture
def user():
    """A signed-up user: returns (user_id, headers)."""
    token = auth.create_user(dict(diet="nonveg", allergens=["peanut"], city="Bengaluru", budget=500),
                             email=f"{uuid.uuid4().hex}@example.com", password="password123")
    return auth.user_id_for(f"Bearer {token}"), {"Authorization": f"Bearer {token}"}


def test_get_profile(base_url, user):
    _, headers = user
    body = httpx.get(f"{base_url}/api/profile", headers=headers).json()
    assert body["diet"] == "nonveg" and body["allergens"] == ["peanut"]
    assert body["city"] == "Bengaluru" and body["budget"] == 500
    assert body["email"].endswith("@example.com") and body["chat_allergens"] == []
    assert "password_hash" not in body and "lat" not in body


def test_profile_needs_a_token(base_url):
    assert httpx.get(f"{base_url}/api/profile").status_code == 401
    assert httpx.put(f"{base_url}/api/profile", json=FULL).status_code == 401
    assert httpx.delete(f"{base_url}/api/profile/chat-allergens/peanut").status_code == 401


def test_edit_profile(base_url, user):
    user_id, headers = user
    response = httpx.put(f"{base_url}/api/profile", json=FULL, headers=headers)
    assert response.status_code == 200
    assert httpx.get(f"{base_url}/api/profile", headers=headers).json() | FULL == response.json()
    assert service.get_profile(user_id)["allergens"] == ["dairy"]  # peanut removed by the user


def test_edit_profile_normalises_like_signup(base_url, user):
    _, headers = user
    body = httpx.put(f"{base_url}/api/profile", headers=headers,
                     json=FULL | {"diet": "Non-Veg", "allergens": ["milk", "nuts"], "city": "bangalore"}).json()
    assert body["diet"] == "nonveg" and body["city"] == "Bengaluru"
    assert body["allergens"] == ["dairy", "peanut", "tree_nut"]


@pytest.mark.parametrize("change,code", [
    ({"city": "Atlantis"}, "UNKNOWN_CITY"), ({"diet": "keto"}, "UNKNOWN_DIET"),
    ({"allergens": ["kryptonite"]}, "UNKNOWN_ALLERGEN"),
])
def test_bad_profile_is_refused_and_nothing_changes(base_url, user, change, code):
    user_id, headers = user
    before = service.get_profile(user_id)
    response = httpx.put(f"{base_url}/api/profile", json=FULL | change, headers=headers)
    assert response.status_code == 422 and response.json()["code"] == code
    assert service.get_profile(user_id) == before


def test_a_missing_field_does_not_reset_it(base_url, user):
    """A partial body would otherwise quietly reset diet and wipe allergies to the defaults."""
    user_id, headers = user
    response = httpx.put(f"{base_url}/api/profile", json={"budget": 900}, headers=headers)
    assert response.status_code == 422
    assert service.get_profile(user_id)["allergens"] == ["peanut"]


def test_editing_my_profile_does_not_touch_another_user(base_url, user, make_user):
    other = make_user(allergens=["egg"])
    _, headers = user
    httpx.put(f"{base_url}/api/profile", json=FULL, headers=headers)
    assert service.get_profile(other)["allergens"] == ["egg"]


# ---------- chat allergies ----------

def a_dish_with(user_id, allergen):
    for restaurant in service.search(user_id, limit=100):
        for dish in restaurant["dishes"]:
            if allergen in dish["allergens"]:
                return dish
    raise AssertionError(f"no orderable dish with {allergen}")


def a_dish_without(user_id, allergen):
    for restaurant in service.search(user_id, limit=100):
        for dish in restaurant["dishes"]:
            if allergen not in dish["allergens"]:
                return dish
    raise AssertionError(f"no orderable dish without {allergen}")


def test_remove_a_chat_allergy(base_url, user):
    user_id, headers = user
    soy_dish, safe_dish = a_dish_with(user_id, "soy"), a_dish_without(user_id, "soy")
    service.add_to_cart(user_id, safe_dish["id"], exclude_allergens=["soya"])  # said in chat
    assert service.get_profile(user_id)["chat_allergens"] == ["soy"]
    service.clear_cart(user_id)
    with pytest.raises(rules.Refused, match="soy"):
        service.add_to_cart(user_id, soy_dish["id"])

    response = httpx.delete(f"{base_url}/api/profile/chat-allergens/soy", headers=headers)
    assert response.status_code == 200 and response.json()["chat_allergens"] == []
    service.add_to_cart(user_id, soy_dish["id"])  # allowed again


def test_remove_a_chat_allergy_by_another_name(make_user):
    user_id = make_user()
    service.add_to_cart(user_id, "D0001", exclude_allergens=["nuts"])
    assert service.remove_chat_allergen(user_id, "nuts")["chat_allergens"] == []


def test_removing_a_chat_allergy_that_is_not_there_is_404(base_url, user):
    _, headers = user
    response = httpx.delete(f"{base_url}/api/profile/chat-allergens/egg", headers=headers)
    assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"


def test_removing_a_chat_allergy_keeps_the_profile_allergy(user):
    """The profile's own allergies are edited with PUT, never by this endpoint."""
    user_id, _ = user
    with pytest.raises(rules.Refused, match="not one of your chat allergies"):
        service.remove_chat_allergen(user_id, "peanut")
    assert service.get_profile(user_id)["allergens"] == ["peanut"]


def test_no_mcp_tool_can_read_or_change_the_profile(base_url, user, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    token = user[1]["Authorization"].split()[1]

    async def tool_names():
        async with genie.mcp_client(token) as client:
            return {t.name for t in (await client.list_tools()).tools}
    names = asyncio.run(tool_names())
    assert names and not any("profile" in n or "allerg" in n for n in names)


# ---------- a profile change cancels a waiting preview ----------

def change_address(user_id):
    p = service.get_profile(user_id)
    service.update_profile(user_id, p["diet"], p["allergens"], p["city"], p["budget"], "99 New Street")


def remove_soy(user_id):
    service.remove_chat_allergen(user_id, "soy")


@pytest.mark.parametrize("change", [change_address, remove_soy])
def test_a_profile_change_cancels_a_waiting_preview(user, change):
    """Saying yes must place what the preview showed: not a new address, not other allergy checks."""
    user_id, _ = user
    service.add_to_cart(user_id, a_dish_without(user_id, "soy")["id"], exclude_allergens=["soy"])
    old_id = service.preview_order(user_id)["confirmation_id"]
    change(user_id)
    with pytest.raises(rules.Refused) as refused:
        service.place_order(user_id, old_id)
    assert refused.value.code == "CART_CHANGED" and "profile" in refused.value.message
    assert service.order_history(user_id) == []

    new_id = service.preview_order(user_id)["confirmation_id"]  # a fresh preview works
    service.place_order(user_id, new_id)
    assert len(service.order_history(user_id)) == 1
