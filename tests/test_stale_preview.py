"""A preview goes out of date when the cart changes after it. The confirmation rule is not
weakened: place_order still refuses the old id. The page marks the old card outdated, and
"Review updated order" (or a typed yes) gets a fresh preview, made by our code."""
from pathlib import Path

import httpx
import pytest

from app import auth, genie, llm, service
from tests.test_confirm import a_preview, confirm, say
from tests.test_genie import Script

JS = (Path(__file__).parent.parent / "app" / "static" / "app.js").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


@pytest.fixture
def user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))  # above every cart here, so only the Rs 2000 rule can ask for a second yes
    return auth.user_id_for(f"Bearer {token}"), {"Authorization": f"Bearer {token}"}


def review(base_url, headers, conversation="c1"):
    return httpx.post(f"{base_url}/api/genie/review", headers=headers, timeout=20,
                      json={"conversation_id": conversation})


def plus(base_url, headers):
    """The cart panel's "+" button."""
    httpx.patch(f"{base_url}/api/cart/items/D0001", headers=headers, json={"quantity": 2}).raise_for_status()


def function_body(name):
    start = JS.index(f"function {name}(")
    return JS[start:JS.index("\n}", start)]


# ---------- the page ----------

def test_a_cart_change_on_the_panel_marks_the_waiting_preview_outdated():
    assert "markPreviewOutdated();" in function_body("changeCart")
    body = function_body("markPreviewOutdated")
    assert 'classList.add("outdated")' in body
    assert 'note.textContent = "Cart changed, this preview is out of date"' in body
    assert 'review.textContent = "Review updated order"' in body
    assert "innerHTML" not in JS  # text only


def test_with_no_waiting_preview_a_cart_change_changes_nothing():
    assert function_body("markPreviewOutdated").split("\n")[1].strip() == "if (!waitingPreview) return;"
    assert "waitingPreview = null;" in function_body("runTurn")  # any new turn: no preview waits
    assert "waitingPreview = null;" in function_body("startNewChat")


def test_the_confirm_button_stays_off_on_an_outdated_card():
    body = function_body("changeCart")
    assert body.index("button.disabled = true") < body.index("markPreviewOutdated();")
    assert ".confirm-order" not in function_body("markPreviewOutdated")  # never turned back on


def test_review_asks_the_server_not_the_model():
    assert 'postTurn("/api/genie/review"' in function_body("reviewOrder")


def test_an_outdated_card_is_dimmed():
    css = (Path(__file__).parent.parent / "app" / "static" / "style.css").read_text(encoding="utf-8")
    assert ".bubble .preview.outdated { opacity:" in css


# ---------- the server ----------

def test_the_old_confirmation_id_is_refused_by_place_order(base_url, user, monkeypatch):
    user_id, headers = user
    a_preview(base_url, headers, monkeypatch)
    old_id = genie.conversations[(user_id, "c1")].pending["confirmation_id"]
    plus(base_url, headers)
    with pytest.raises(Exception) as refused:
        service.place_order(user_id, old_id)
    assert refused.value.code == "CART_CHANGED"
    assert service.order_history(user_id) == []


def test_review_gives_a_fresh_preview_whose_confirm_works(base_url, user, monkeypatch):
    user_id, headers = user
    old = a_preview(base_url, headers, monkeypatch)
    plus(base_url, headers)
    monkeypatch.setattr(llm, "ask", Script())  # the model would fail if asked anything
    body = review(base_url, headers).json()
    assert body["reply"] == genie.REVIEW_REPLY
    assert body["awaiting_yes"] and body["preview_number"] == old + 1
    assert "2 x " in body["preview"] and body["safety_checks"]
    assert {item["check"] for item in body["safety_checks"]} >= {"allergens", "diet", "limit"}
    assert body["tool_calls"] == [{"tool": "preview_order", "by": "code", "ok": True, "args": {}, "error": None}]
    assert "cnf_" not in str(body)

    assert confirm(base_url, headers, old).json()["code"] == "STALE_PREVIEW"  # the old card's button
    placed = confirm(base_url, headers, body["preview_number"])
    assert placed.status_code == 200 and "placed" in placed.json()["reply"]
    orders = service.order_history(user_id)
    assert len(orders) == 1 and orders[0]["lines"][0]["quantity"] == 2


def test_typed_yes_on_a_stale_preview_orders_nothing_and_shows_a_fresh_one(base_url, user, monkeypatch):
    user_id, headers = user
    old = a_preview(base_url, headers, monkeypatch)
    plus(base_url, headers)
    reply = say(base_url, headers, "yes", Script(), monkeypatch)  # code answers; no model call
    assert service.order_history(user_id) == []
    assert reply["reply"] == f"{genie.STALE_REPLY} Here is the updated order: check it, then confirm."
    assert reply["awaiting_yes"] and reply["preview_number"] == old + 1 and "2 x " in reply["preview"]
    # the fresh preview then works with a yes
    done = say(base_url, headers, "yes", Script(), monkeypatch)
    assert "placed" in done["reply"] and len(service.order_history(user_id)) == 1


def test_review_of_an_empty_cart_shows_no_preview(base_url, user, monkeypatch):
    user_id, headers = user
    a_preview(base_url, headers, monkeypatch)
    httpx.delete(f"{base_url}/api/cart", headers=headers).raise_for_status()
    body = review(base_url, headers).json()
    assert body["preview"] is None and not body["awaiting_yes"]
    assert body["reply"].startswith("I could not prepare the order preview")


def test_review_keeps_the_stated_limit(base_url, user, monkeypatch):
    user_id, headers = user
    a_preview(base_url, headers, monkeypatch)
    genie.conversations[(user_id, "c1")].stated_limit = 1  # as if the user had said "under 1"
    body = review(base_url, headers).json()
    assert body["preview"] is None and "above your limit (you said under Rs 1)" in body["reply"]


def test_review_needs_a_login(base_url):
    assert httpx.post(f"{base_url}/api/genie/review", json={"conversation_id": "c1"}).status_code == 401
