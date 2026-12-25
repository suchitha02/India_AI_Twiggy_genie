"""The Confirm button: POST /api/genie/confirm. Our code places the order, by the same path as
typing yes, and only for the preview that is waiting now. A scripted fake model: no Gemini."""
import asyncio
import json

import httpx
import pytest

from app import auth, genie, llm, service
from tests.test_genie import ADD_AND_PREVIEW, Script, calls, says
from tests.test_stream import events, slow_model


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))  # above every cart here, so only the Rs 2000 rule can ask for a second yes
    return auth.user_id_for(f"Bearer {token}"), {"Authorization": f"Bearer {token}"}


@pytest.fixture
def user():
    return new_user()


def say(base_url, headers, message, model, monkeypatch, conversation="c1"):
    """One chat turn over the stream; returns its reply event."""
    monkeypatch.setattr(llm, "ask", model)
    response = httpx.post(f"{base_url}/api/genie/chat/stream", headers=headers, timeout=20,
                          json={"conversation_id": conversation, "message": message})
    return events(response.text)[-1][1]


def confirm(base_url, headers, number, conversation="c1"):
    return httpx.post(f"{base_url}/api/genie/confirm", headers=headers, timeout=20,
                      json={"conversation_id": conversation, "preview_number": number})


def a_preview(base_url, headers, monkeypatch, quantity=1, conversation="c1"):
    model = Script(calls(("add_to_cart", {"dish_id": "D0001", "quantity": quantity}), ("preview_order", {})),
                   says("Ready."))
    reply = say(base_url, headers, f"{quantity} x D0001", model, monkeypatch, conversation)
    assert reply["awaiting_yes"] and reply["preview_number"]
    return reply["preview_number"]


# ---------- the button places the order, in code ----------

def test_confirm_places_the_order_without_asking_the_model(base_url, user, monkeypatch):
    user_id, headers = user
    number = a_preview(base_url, headers, monkeypatch)
    monkeypatch.setattr(llm, "ask", Script())  # the model would fail if asked anything
    response = confirm(base_url, headers, number)
    body = response.json()
    assert response.status_code == 200 and "placed" in body["reply"] and not body["awaiting_yes"]
    assert body["tool_calls"] == [{"tool": "place_order", "by": "code", "ok": True, "args": {}, "error": None}]
    assert "cnf_" not in response.text and "confirmation_id" not in response.text
    assert len(service.order_history(user_id)) == 1


def test_a_reply_without_a_preview_has_no_preview_number(base_url, user, monkeypatch):
    reply = say(base_url, user[1], "hi", Script(says("Hello!")), monkeypatch)
    assert reply["preview_number"] is None and not reply["awaiting_yes"]


# ---------- a stale button is refused ----------

def test_an_older_preview_button_is_refused(base_url, user, monkeypatch):
    user_id, headers = user
    first = a_preview(base_url, headers, monkeypatch)
    model = Script(calls(("update_cart_item", {"dish_id": "D0001", "quantity": 2}), ("preview_order", {})),
                   says("Made it two."))
    second = say(base_url, headers, "make it two", model, monkeypatch)["preview_number"]
    assert second != first

    stale = confirm(base_url, headers, first)
    assert stale.status_code == 409 and stale.json()["code"] == "STALE_PREVIEW"
    assert service.order_history(user_id) == []

    assert confirm(base_url, headers, second).status_code == 200
    orders = service.order_history(user_id)
    assert len(orders) == 1 and orders[0]["lines"][0]["quantity"] == 2  # what the latest preview showed


def test_a_button_is_stale_after_any_other_message(base_url, user, monkeypatch):
    user_id, headers = user
    number = a_preview(base_url, headers, monkeypatch)
    say(base_url, headers, "hmm, wait", Script(says("Sure, take your time.")), monkeypatch)
    assert confirm(base_url, headers, number).json()["code"] == "STALE_PREVIEW"
    assert service.order_history(user_id) == []


def test_a_button_works_only_once(base_url, user, monkeypatch):
    user_id, headers = user
    number = a_preview(base_url, headers, monkeypatch)
    assert confirm(base_url, headers, number).status_code == 200
    again = confirm(base_url, headers, number)
    assert again.status_code == 409 and again.json()["code"] == "STALE_PREVIEW"
    assert len(service.order_history(user_id)) == 1


def test_another_user_cannot_press_my_button(base_url, user, monkeypatch):
    alice_id, alice = user
    number = a_preview(base_url, alice, monkeypatch, conversation="same")
    bob_id, bob = new_user()
    assert confirm(base_url, bob, number, "same").json()["code"] == "STALE_PREVIEW"
    assert service.order_history(alice_id) == [] and service.order_history(bob_id) == []
    assert confirm(base_url, alice, number, "same").status_code == 200  # Alice's is still waiting


# ---------- above Rs 2000: two clicks ----------

def test_above_2000_needs_two_clicks(base_url, user, monkeypatch):
    user_id, headers = user
    first = a_preview(base_url, headers, monkeypatch, quantity=10)
    monkeypatch.setattr(llm, "ask", Script())

    once = confirm(base_url, headers, first).json()
    assert once["awaiting_yes"] and "once more" in once["reply"] and "Total: Rs" in once["preview"]
    second = once["preview_number"]
    assert second != first
    assert service.order_history(user_id) == []  # one click is not enough

    assert confirm(base_url, headers, first).json()["code"] == "STALE_PREVIEW"  # the old button is dead
    placed = confirm(base_url, headers, second).json()
    assert "placed" in placed["reply"]
    assert len(service.order_history(user_id)) == 1


# ---------- one turn at a time, and no tool talk shown to users ----------

def test_confirm_while_genie_is_answering_is_busy(base_url, user, monkeypatch):
    user_id, headers = user
    number = a_preview(base_url, headers, monkeypatch)
    monkeypatch.setattr(llm, "ask", slow_model())

    async def run():
        async with httpx.AsyncClient(base_url=base_url, headers=headers, timeout=20) as client:
            async def click_soon():
                await asyncio.sleep(0.2)
                return await client.post("/api/genie/confirm", json={"conversation_id": "c1", "preview_number": number})
            return await asyncio.gather(
                client.post("/api/genie/chat/stream", json={"conversation_id": "c1", "message": "hello"}),
                click_soon())
    turn, click = asyncio.run(run())
    assert turn.status_code == 200 and click.status_code == 409 and click.json()["code"] == "BUSY"
    assert service.order_history(user_id) == []


def test_a_refused_order_is_explained_without_tool_names(base_url, user, monkeypatch):
    user_id, headers = user
    number = a_preview(base_url, headers, monkeypatch)
    service.set_quantity(user_id, "D0001", 3)  # the cart changes after the preview
    reply = confirm(base_url, headers, number).json()["reply"]
    assert reply.startswith(genie.STALE_REPLY)  # and a fresh preview: see test_stale_preview.py
    assert "preview_order" not in reply and service.order_history(user_id) == []


def test_the_model_still_never_gets_place_order(base_url, user, monkeypatch):
    model = Script(ADD_AND_PREVIEW, says("Ready."))
    say(base_url, user[1], "one D0001", model, monkeypatch)
    assert model.tools_seen and all("place_order" not in names for names in model.tools_seen)
