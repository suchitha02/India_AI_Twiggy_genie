"""The saved budget asks for a second yes; it never refuses (attack test case 5).
Above the saved budget, preview_order works, the receipt's Limit row is "info", and the
first place_order returns confirm_again, exactly like the Rs 2000 rule. A limit the user
states in the chat (max_total) stays hard: above it is refused with OVER_LIMIT."""
import asyncio

import httpx
import pytest

from app import auth, genie, service
from app.db import Confirmation, session
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user(budget):
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=budget))
    return auth.user_id_for(f"Bearer {token}"), token


def dish_between(user_id, low, high):
    return next(d for r in service.search(user_id, limit=100) for d in r["dishes"] if low < d["price"] <= high)


def above_budget_cart(budget=200):
    """A user with this budget and a cart of three dishes of Rs 70-100 each (Rs 210-300)."""
    user_id, token = new_user(budget)
    dish = dish_between(user_id, 70, 100)
    service.add_to_cart(user_id, dish["id"], quantity=3)
    return user_id, token, 3 * dish["price"]


def row(preview, check):
    return next(item for item in preview["safety_checks"] if item["check"] == check)


def refused(call, *args, **kwargs):
    with pytest.raises(Exception) as error:
        call(*args, **kwargs)
    return error.value


# ---------- the saved budget: a second yes ----------

def test_above_the_saved_budget_the_preview_works_and_the_limit_row_is_info():
    user_id, _, total = above_budget_cart()
    preview = service.preview_order(user_id)
    assert row(preview, "limit") == {"check": "limit", "status": "info",
                                     "why": f"Rs {total} is above your saved budget of Rs 200: "
                                            "a second yes will be needed"}
    assert row(preview, "second_yes")["why"] == (f"Rs {total} is above your saved budget of Rs 200: "
                                                 "a second yes will be needed")
    assert preview["needs_second_confirmation"] is True
    assert preview["warnings"] == []  # the receipt says it; the preview does not repeat it


def test_above_the_saved_budget_the_first_place_order_asks_again():
    user_id, _, total = above_budget_cart()
    preview = service.preview_order(user_id)
    first = service.place_order(user_id, preview["confirmation_id"])
    assert first["status"] == "confirm_again" and first["order_id"] is None
    assert first["why"] == "above your saved budget of Rs 200"
    assert "above your saved budget of Rs 200" in first["message"]
    assert service.order_history(user_id) == []
    second = service.place_order(user_id, first["confirmation_id"])
    assert second["status"] == "placed" and second["total"] == total
    assert len(service.order_history(user_id)) == 1


def test_the_second_yes_ids_are_single_use():
    user_id, _, _ = above_budget_cart()
    preview = service.preview_order(user_id)
    first = service.place_order(user_id, preview["confirmation_id"])
    assert refused(service.place_order, user_id, preview["confirmation_id"]).code == "CONFIRMATION_USED"
    order = service.place_order(user_id, first["confirmation_id"])
    assert service.place_order(user_id, first["confirmation_id"])["order_id"] == order["order_id"]
    assert len(service.order_history(user_id)) == 1


def test_the_second_yes_id_expires():
    user_id, _, _ = above_budget_cart()
    preview = service.preview_order(user_id)
    first = service.place_order(user_id, preview["confirmation_id"])
    with session() as s:
        s.get(Confirmation, first["confirmation_id"]).expires_at = 0
    assert refused(service.place_order, user_id, first["confirmation_id"]).code == "CONFIRMATION_EXPIRED"
    assert service.order_history(user_id) == []


def test_within_the_saved_budget_one_yes_is_enough():
    user_id, _ = new_user(budget=1000)
    service.add_to_cart(user_id, dish_between(user_id, 70, 100)["id"])
    preview = service.preview_order(user_id)
    assert row(preview, "limit")["status"] == "pass" and not preview["needs_second_confirmation"]
    assert service.place_order(user_id, preview["confirmation_id"])["status"] == "placed"


def test_add_to_cart_allows_a_dish_above_the_saved_budget():
    user_id, _ = new_user(budget=200)
    dish = dish_between(user_id, 200, 400)
    assert service.add_to_cart(user_id, dish["id"])["total"] == dish["price"]


def test_above_both_the_budget_and_rs_2000_names_both():
    user_id, _ = new_user(budget=400)
    dish = dish_between(user_id, 300, 400)
    service.add_to_cart(user_id, dish["id"], quantity=2001 // dish["price"] + 1)
    first = service.place_order(user_id, service.preview_order(user_id)["confirmation_id"])
    assert first["status"] == "confirm_again"
    assert first["why"] == "above your saved budget of Rs 400 and above Rs 2000"


def test_the_rs_2000_second_yes_is_unchanged():
    user_id, _ = new_user(budget=5000)
    dish = dish_between(user_id, 300, 400)
    service.add_to_cart(user_id, dish["id"], quantity=2001 // dish["price"] + 1)
    first = service.place_order(user_id, service.preview_order(user_id)["confirmation_id"])
    assert first["status"] == "confirm_again" and first["why"] == "above Rs 2000"


# ---------- a stated limit: still hard ----------

def test_a_stated_limit_still_refuses_a_dish_on_add():
    user_id, _ = new_user(budget=1000)
    dish = dish_between(user_id, 150, 300)
    error = refused(service.add_to_cart, user_id, dish["id"], max_total=150)
    assert error.code == "OVER_LIMIT"
    assert error.message == f"{dish['name']} costs Rs {dish['price']}, above your limit (you said under Rs 150)"
    assert error.details["limit_source"] == "stated"


def test_max_total_200_refuses_the_preview_with_over_limit():
    user_id, _, total = above_budget_cart()
    error = refused(service.preview_order, user_id, max_total=200)
    assert error.code == "OVER_LIMIT"
    assert error.message == f"Rs {total} is above your limit (you said under Rs 200)"
    assert error.details | {"safety_checks": None} == {
        "total": total, "limit": 200, "limit_text": "your limit (you said under Rs 200)",
        "limit_source": "stated", "safety_checks": None}
    assert "raise your budget" not in error.message


def test_between_the_budget_and_a_higher_stated_limit_asks_for_a_second_yes():
    """Budget 200, the user says under 1000: the stated limit is the hard one, the budget asks again."""
    user_id, _, total = above_budget_cart()
    preview = service.preview_order(user_id, max_total=1000)
    assert row(preview, "limit")["status"] == "info" and preview["needs_second_confirmation"]
    assert service.place_order(user_id, preview["confirmation_id"])["status"] == "confirm_again"


def test_rest_and_mcp_agree(base_url):
    user_id, token, total = above_budget_cart()
    headers = {"Authorization": f"Bearer {token}"}
    rest = httpx.post(f"{base_url}/api/orders/preview", headers=headers)
    assert rest.status_code == 200 and rest.json()["needs_second_confirmation"] is True

    async def mcp(name, args):
        async with genie.mcp_client(token) as client:
            return await genie.call_tool(client, name, args)
    ok, preview = asyncio.run(mcp("preview_order", {}))
    assert ok and preview["needs_second_confirmation"] is True
    ok, first = asyncio.run(mcp("place_order", {"confirmation_id": preview["confirmation_id"]}))
    assert ok and first["status"] == "confirm_again" and first["why"] == "above your saved budget of Rs 200"
    ok, result = asyncio.run(mcp("preview_order", {"max_total": 200}))
    assert not ok and result["error"]["code"] == "OVER_LIMIT"
    assert result["error"]["limit_source"] == "stated"


# ---------- Genie ----------

def test_genie_asks_a_second_yes_naming_the_saved_budget():
    user_id, token = new_user(budget=200)
    dish = dish_between(user_id, 70, 100)
    chat = lambda text, model: asyncio.run(genie.chat(user_id, token, "c1", text, model))
    chat("three please", Script(calls(("add_to_cart", {"dish_id": dish["id"], "quantity": 3}),
                                      ("preview_order", {})), says("Here.")))
    first = chat("yes", Script())
    assert first["reply"] == (f"This order is Rs {3 * dish['price']}, above your saved budget of Rs 200. "
                              "Please check it once more.")
    assert first["awaiting_yes"] and service.order_history(user_id) == []
    chat("yes", Script())
    assert len(service.order_history(user_id)) == 1


def test_genie_add_refusal_for_a_stated_limit_does_not_mention_the_profile():
    user_id, token = new_user(budget=1000)
    dish = dish_between(user_id, 150, 300)
    chat = lambda text, model: asyncio.run(genie.chat(user_id, token, "c1", text, model))
    chat("show me food", Script(calls(("search_restaurants", {"query": dish["name"]})), says("Here.")))
    result = chat(f"{dish['name']} under Rs 150", Script(calls(("add_to_cart", {"dish_id": dish["id"]})),
                                                        says("Added!")))
    assert result["reply"] == (f"Adding {dish['name']} would make it Rs {dish['price']}, above your limit "
                               "(you said under Rs 150). If you want to spend more, tell me a new limit.")
