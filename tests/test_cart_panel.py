"""Step 5, the cart panel: the page shows the cart and changes it with the REST cart routes."""
import asyncio
from pathlib import Path

import httpx
import pytest

from app import auth, genie, service
from tests.test_genie import Script, calls, says

STATIC = Path(__file__).parent.parent / "app" / "static"


@pytest.fixture
def user(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()
    token = auth.create_user(dict(diet="veg", allergens=[], city="Pune", budget=1000))  # above the Rs 600 limit used below
    return auth.user_id_for(f"Bearer {token}"), {"Authorization": f"Bearer {token}"}


def cheap_dish(user_id):
    """A dish of Rs 201 to 300, so two fit under a Rs 600 limit and three do not."""
    return next(d for r in service.search(user_id, limit=100) for d in r["dishes"] if 200 < d["price"] <= 300)


def test_the_page_has_a_cart_panel():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for part in ('id="cart-lines"', 'id="cart-total"', 'id="clear-cart"', 'id="cart-empty"'):
        assert part in html
    for route in ('"/api/cart"', "/api/cart/items/"):
        assert route in js


def test_the_panel_reads_and_changes_the_cart(base_url, user):
    user_id, headers = user
    dish = cheap_dish(user_id)
    httpx.post(f"{base_url}/api/cart/items", headers=headers,
               json={"dish_id": dish["id"], "quantity": 2, "max_total": 600}).raise_for_status()

    cart = httpx.get(f"{base_url}/api/cart", headers=headers).json()
    assert cart["lines"][0]["quantity"] == 2 and cart["total"] == 2 * dish["price"]
    assert cart["max_total"] == 600 and cart["restaurant_name"]

    # "+" above the limit is refused, with the numbers the page shows; the cart is kept
    plus = httpx.patch(f"{base_url}/api/cart/items/{dish['id']}", headers=headers, json={"quantity": 3})
    assert plus.status_code == 422
    assert plus.json() | {"message": ""} == {"code": "OVER_LIMIT", "message": "",
                                             "total": 3 * dish["price"], "limit": 600,
                                             "limit_text": "your limit (you said under Rs 600)",
                                             "limit_source": "stated"}
    assert service.view_cart(user_id)["lines"][0]["quantity"] == 2

    minus = httpx.patch(f"{base_url}/api/cart/items/{dish['id']}", headers=headers, json={"quantity": 1})
    assert minus.json()["total"] == dish["price"]
    removed = httpx.patch(f"{base_url}/api/cart/items/{dish['id']}", headers=headers, json={"quantity": 0})
    assert removed.json()["lines"] == []


def test_clear_cart_also_removes_the_limit(base_url, user):
    user_id, headers = user
    httpx.post(f"{base_url}/api/cart/items", headers=headers,
               json={"dish_id": cheap_dish(user_id)["id"], "max_total": 600}).raise_for_status()
    cleared = httpx.delete(f"{base_url}/api/cart", headers=headers).json()
    assert cleared["lines"] == [] and cleared["max_total"] is None


def test_editing_the_cart_on_the_panel_voids_a_waiting_confirm(base_url, user):
    """Preview, then "+" on the panel: the Confirm button for that preview must not order."""
    user_id, headers = user
    token = headers["Authorization"].split()[1]
    dish = cheap_dish(user_id)
    model = Script(calls(("search_restaurants", {})), calls(("add_to_cart", {"dish_id": dish["id"]})),
                   calls(("preview_order", {})), says("ok"))
    answer = asyncio.run(genie.chat(user_id, token, "c1", "one please", model))
    assert answer["awaiting_yes"]

    httpx.patch(f"{base_url}/api/cart/items/{dish['id']}", headers=headers, json={"quantity": 2}).raise_for_status()
    confirm = httpx.post(f"{base_url}/api/genie/confirm", headers=headers,
                         json={"conversation_id": "c1", "preview_number": answer["preview_number"]})
    assert confirm.json()["reply"].startswith(genie.STALE_REPLY)  # nothing ordered; a fresh preview instead
    assert httpx.get(f"{base_url}/api/orders", headers=headers).json() == []
