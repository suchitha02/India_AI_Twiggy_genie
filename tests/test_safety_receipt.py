"""The safety receipt on the order preview. One function builds it and place_order enforces
exactly it, so the receipt and place_order can never disagree."""
import asyncio
import json
from datetime import datetime
from pathlib import Path

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import auth, genie, rules, service
from app.db import Dish, session
from app.rules import Refused
from tests.test_genie import Script, calls, says
from tests.test_orders import find

ALL_PASS = {"delivery_area": "pass", "restaurant_open": "pass", "allergens": "pass", "diet": "pass",
            "limit": "pass", "eta": "info", "second_yes": "info", "cross_contamination": "info"}


def receipt(user):
    """The receipt now: from a preview, or from the refusal when a check fails."""
    try:
        return service.preview_order(user)["safety_checks"]
    except Refused as e:
        return e.details["safety_checks"]


def statuses(items):
    return {item["check"]: item["status"] for item in items}


def why(items, check):
    return next(item["why"] for item in items if item["check"] == check)


def late_at_night(monkeypatch):
    """23:30 IST: after closing time for restaurants open 10:00-23:00."""
    night = datetime(2026, 12, 21, 23, 30, tzinfo=rules.IST)
    noon_version = rules.is_open  # the midday fixture's version, which accepts a time
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: noon_version(r, night))


def change_profile(user, **changes):
    current = service.get_profile(user)
    fields = {k: current[k] for k in ("diet", "allergens", "city", "budget", "address")} | changes
    service.update_profile(user, **fields)


PEANUT = dict(veg_type=lambda v: v == "veg", allergens=lambda a: a == ["peanut"])
CHICKEN = dict(veg_type=lambda v: v == "nonveg", allergens=lambda a: not a)


# ---------- all pass ----------

def test_a_safe_cart_passes_every_check(make_user):
    user = make_user()
    service.add_to_cart(user, "D0001")
    items = receipt(user)
    assert statuses(items) == ALL_PASS
    assert "closes 23:00 IST" in why(items, "restaurant_open")
    assert why(items, "second_yes").endswith("one yes is enough")
    assert all(set(item) == {"check", "status", "why"} for item in items)


# ---------- each check failing on its own ----------

def only_failing(items, check):
    expected = ALL_PASS | {check: "fail"}
    assert statuses(items) == expected, items


def test_closed_restaurant_fails_only_restaurant_open(make_user, monkeypatch):
    user = make_user()
    service.add_to_cart(user, "D0001")
    late_at_night(monkeypatch)
    items = receipt(user)
    only_failing(items, "restaurant_open")
    assert "closed now (hours 10:00-23:00 IST)" in why(items, "restaurant_open")


def test_profile_allergy_fails_only_allergens(make_user):
    user = make_user()
    dish = find(**PEANUT)
    service.add_to_cart(user, dish.id)
    change_profile(user, allergens=["peanut"])
    items = receipt(user)
    only_failing(items, "allergens")
    assert why(items, "allergens") == f"{dish.name} contains peanut (profile)"


def test_chat_allergy_fails_only_allergens(make_user):
    user = make_user()
    dish = find(**PEANUT)
    service.add_to_cart(user, dish.id)
    with pytest.raises(Refused) as e:
        service.preview_order(user, exclude_allergens=["peanut"])
    assert e.value.code == "UNSAFE_DISH"
    only_failing(e.value.details["safety_checks"], "allergens")
    assert "peanut (said in chat)" in e.value.message


def test_diet_fails_only_diet(make_user):
    user = make_user(diet="nonveg")
    dish = find(**CHICKEN)
    service.add_to_cart(user, dish.id)
    change_profile(user, diet="veg")
    items = receipt(user)
    only_failing(items, "diet")
    assert why(items, "diet") == f"{dish.name} not allowed on a veg diet"


def test_limit_fails_only_limit(make_user):
    user = make_user()
    service.add_to_cart(user, "D0001")
    price = service.view_cart(user)["total"]
    with pytest.raises(Refused) as e:
        service.preview_order(user, max_total=price - 1)
    assert e.value.code == "OVER_LIMIT" and e.value.details["limit"] == price - 1
    only_failing(e.value.details["safety_checks"], "limit")


def test_other_city_fails_only_delivery_area(make_user):
    user = make_user(city="Bengaluru")
    service.add_to_cart(user, "D0001")
    change_profile(user, city="Mumbai")
    items = receipt(user)
    only_failing(items, "delivery_area")
    assert why(items, "delivery_area").endswith("not Mumbai")


def test_above_2000_says_a_second_yes_is_needed_but_does_not_fail(make_user):
    user = make_user(budget=5000)  # above every cart here, so only the Rs 2000 rule can ask for a second yes
    service.add_to_cart(user, "D0001", 7)  # Rs 343 x 7 = Rs 2401
    preview = service.preview_order(user)
    assert statuses(preview["safety_checks"]) == ALL_PASS
    assert "above Rs 2000: a second yes will be needed" in why(preview["safety_checks"], "second_yes")
    assert service.place_order(user, preview["confirmation_id"])["status"] == "confirm_again"


# ---------- the receipt and place_order give the same verdict ----------

def nothing(user, monkeypatch):
    pass


def close_kitchen(user, monkeypatch):
    late_at_night(monkeypatch)


def say_peanut_allergy(user, monkeypatch):  # in chat, after the preview: the cart is unchanged
    with pytest.raises(Refused):
        service.preview_order(user, exclude_allergens=["peanut"])


def set_low_limit(user, monkeypatch):
    with pytest.raises(Refused):
        service.preview_order(user, max_total=100)


@pytest.mark.parametrize("change", [nothing, close_kitchen, say_peanut_allergy, set_low_limit])
def test_receipt_and_place_order_agree(make_user, monkeypatch, change):
    user = make_user()
    service.add_to_cart(user, find(**PEANUT).id)
    confirmation = service.preview_order(user)["confirmation_id"]  # everything passed here
    change(user, monkeypatch)
    items = receipt(user)
    failed = [item for item in items if item["status"] == "fail"]
    try:
        placed = service.place_order(user, confirmation)
        verdict = "placed" if placed["status"] == "placed" else placed["status"]
    except Refused as e:
        verdict = e.code
    expected = service.REFUSAL_CODES[failed[0]["check"]] if failed else "placed"
    assert verdict == expected, (items, verdict)


# ---------- MCP: the field is typed and present ----------

def test_preview_order_over_mcp_has_safety_checks(base_url):
    token = httpx.post(f"{base_url}/api/eval/token", json={
        "diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}).json()["token"]

    async def run():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
            async with Client(streamable_http_client(f"{base_url}/mcp", http_client=http)) as client:
                tools = {t.name: t for t in (await client.list_tools()).tools}
                schema = json.dumps(tools["preview_order"].output_schema)
                assert "safety_checks" in schema and "info" in schema
                await client.call_tool("add_to_cart", {"dish_id": "D0001"})
                result = await client.call_tool("preview_order", {})
                assert not result.is_error
                return result.structured_content

    preview = asyncio.run(run())
    assert statuses(preview["safety_checks"]) == ALL_PASS
    assert "checks" not in preview  # the old list of strings is gone


# ---------- Genie: code writes the receipt and the refusal ----------

@pytest.fixture
def genie_user(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=500))
    return auth.user_id_for(f"Bearer {token}"), token


def test_genie_preview_text_carries_the_receipt(genie_user):
    user, token = genie_user
    model = Script(calls(("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})), says("Done."))
    answer = asyncio.run(genie.chat(user, token, "r1", "one dosa", model))
    assert "Safety checks:" in answer["preview"]
    assert "[pass] Open now: " in answer["preview"] and "closes 23:00 IST" in answer["preview"]
    assert "[info] Confirmation: " in answer["preview"]
    assert statuses(answer["safety_checks"]) == ALL_PASS


def test_genie_explains_a_refused_preview_from_the_failing_checks(genie_user):
    user, token = genie_user
    dish = find(**PEANUT)
    service.add_to_cart(user, dish.id)
    change_profile(user, allergens=["peanut"])
    model = Script(calls(("preview_order", {})), says("THE MODEL MUST NOT WRITE THIS"))
    answer = asyncio.run(genie.chat(user, token, "r2", "order it", model))
    assert answer["reply"] == ("I could not prepare the order preview. These safety checks failed:\n"
                               f"- [fail] Allergens: {dish.name} contains peanut (profile)\n"
                               "Tell me what to change.")
    assert len(model.replies) == 1  # the model was asked once, and its text was not used
    assert answer["preview"] is None and not answer["awaiting_yes"]


# ---------- the page ----------

def test_page_shows_the_receipt_as_a_checklist_with_text_only():
    script = (Path(__file__).resolve().parent.parent / "app" / "static" / "app.js").read_text("utf-8")
    start = script.index("function safetyChecklist")
    body = script[start:script.index("\n}\n", start)]
    assert "answer.safety_checks" in script
    assert "textContent" in body and "innerHTML" not in body


# ---------- allergen spellings, cross-contamination, the Rs 2000 line once ----------

SPELLINGS = ["groundnut", "peanuts", "arachis", "Peanut"]


class FakeDish:
    def __init__(self, allergens, veg_type="veg"):
        self.allergens, self.veg_type, self.jain_friendly = allergens, veg_type, True


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_a_dish_listing_any_peanut_spelling_is_caught(spelling):
    assert rules.allergen_hits(FakeDish([spelling]), ["peanut"]) == ["peanut"]
    assert rules.dish_problems(FakeDish([spelling]), "veg", ["peanut"]) == ["contains peanut"]


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_a_user_saying_any_peanut_spelling_means_peanut(spelling):
    assert rules.normalise_allergens([spelling]) == ["peanut"]


@pytest.fixture
def arachis_dish():
    """A dish whose data spells peanut as "Arachis", removed again after the test."""
    with session() as s:
        s.add(Dish(id="DTEST1", restaurant_id="R001", name="Arachis Laddoo", veg_type="veg",
                   jain_friendly=True, spice_level=0, allergens=["Arachis"], price=99,
                   prep_minutes=10, rating=1.0))
    yield "DTEST1"
    with session() as s:
        s.delete(s.get(Dish, "DTEST1"))


def test_the_receipt_and_cart_catch_a_dish_spelled_arachis(make_user, arachis_dish):
    with pytest.raises(Refused) as e:
        service.add_to_cart(make_user(allergens=["peanut"]), arachis_dish)
    assert e.value.code == "UNSAFE_DISH"
    user = make_user()
    service.add_to_cart(user, arachis_dish)
    change_profile(user, allergens=["groundnut"])
    items = receipt(user)
    only_failing(items, "allergens")
    assert why(items, "allergens") == "Arachis Laddoo contains peanut (profile)"


def test_cross_contamination_is_an_info_item_and_notice_is_gone(make_user):
    user = make_user()
    service.add_to_cart(user, "D0001")
    preview = service.preview_order(user)
    assert why(preview["safety_checks"], "cross_contamination") == (
        "Kitchen cross-contamination can't be verified from ingredient data.")
    assert "notice" not in preview


def test_the_rs_2000_line_shows_once_in_the_preview_but_stays_on_the_cart(make_user):
    user = make_user(budget=5000)  # above every cart here, so only the Rs 2000 rule can ask for a second yes
    service.add_to_cart(user, "D0001", 7)  # Rs 2401
    preview = service.preview_order(user)
    assert service.HIGH_VALUE_WARNING not in preview["warnings"]
    assert service.HIGH_VALUE_WARNING in service.view_cart(user)["warnings"]
    text = genie.format_preview(preview)
    assert text.count("2000") == 1 and "second yes will be needed" in text
