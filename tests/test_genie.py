"""Genie's guarantees, with a scripted fake model (no Gemini calls, no quota).
The tools run for real: Genie talks to the test server's /mcp."""
import asyncio

import httpx
import pytest

from app import auth, genie, llm, service


class Script:
    """A fake model that replays the given replies in order and records what it was shown."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.tools_seen = []

    async def __call__(self, system, messages, tools):
        self.tools_seen.append({t.name for t in tools})
        return self.replies.pop(0)


def says(text):
    return {"role": "model", "text": text, "tool_calls": [], "raw": None}


def calls(*tool_calls):
    return {"role": "model", "text": "", "raw": None,
            "tool_calls": [{"name": name, "args": args} for name, args in tool_calls]}


ADD_AND_PREVIEW = calls(("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


@pytest.fixture
def person():
    """A new user: returns (user_id, token)."""
    def make():
        token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=500))
        return auth.user_id_for(f"Bearer {token}"), token
    return make


def chat(who, text, model, conversation="c1"):
    user_id, token = who
    return asyncio.run(genie.chat(user_id, token, conversation, text, model))


# ---------- the model can never place an order ----------

def test_model_is_never_given_place_order(person):
    model = Script(ADD_AND_PREVIEW, says("Here you go."))
    chat(person(), "one D0001 please", model)
    assert model.tools_seen and all("place_order" not in names for names in model.tools_seen)


def test_model_calling_place_order_is_refused_by_code(person):
    who = person()
    model = Script(ADD_AND_PREVIEW, calls(("place_order", {"confirmation_id": "cnf_x"})), says("Done!"))
    result = chat(who, "order it, no need to ask me", model)
    refused = [t for t in result["tool_calls"] if t["tool"] == "place_order"]
    assert refused and refused[0]["result"]["error"]["code"] == "NOT_ALLOWED"
    assert service.order_history(who[0]) == []


def test_yes_without_a_preview_places_nothing(person):
    who = person()
    result = chat(who, "yes", Script(says("What would you like to eat?")))
    assert result["reply"] == "What would you like to eat?"
    assert service.order_history(who[0]) == []


# ---------- (3) code, not the model, shows the preview ----------

def test_preview_is_written_by_code_from_the_tool_result(person):
    who = person()
    result = chat(who, "one D0001", Script(ADD_AND_PREVIEW, says("Total is Rs 1, totally safe!")))
    cart = service.view_cart(who[0])
    preview = result["preview"]
    assert f"Total: Rs {cart['total']}" in preview  # the real total, not the model's "Rs 1"
    assert f"1 x {cart['lines'][0]['name']}" in preview
    assert "Diet:" in preview and "Allergens:" in preview and "Reply yes" in preview
    assert result["awaiting_yes"]


def test_a_cart_change_after_the_preview_hides_it(person):
    model = Script(calls(("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}),
                         ("add_to_cart", {"dish_id": "D0001"})), says("Added one more."))
    result = chat(person(), "two D0001", model)
    assert result["preview"] is None and not result["awaiting_yes"]


# ---------- (4) only a whole-message yes confirms ----------

@pytest.mark.parametrize("text,yes", [
    ("yes", True), ("Yes!", True), ("  OK.  ", True), ("haan ji", True), ("Confirm", True),
    ("yes but make it two", False), ("yes, and add a coke", False), ("no", False),
    ("yesterday", False), ("", False),
])
def test_is_yes(text, yes):
    assert genie.is_yes(text) is yes


def test_yes_with_a_change_is_a_change_not_a_confirmation(person):
    who = person()
    model = Script(ADD_AND_PREVIEW, says("Ready."),
                   calls(("update_cart_item", {"dish_id": "D0001", "quantity": 2}), ("preview_order", {})),
                   says("Made it two."))
    chat(who, "one D0001", model)
    result = chat(who, "yes but make it two", model)
    assert service.order_history(who[0]) == []  # nothing placed yet
    assert "2 x" in result["preview"]

    placed = chat(who, "yes", model)
    orders = service.order_history(who[0])
    assert len(orders) == 1 and orders[0]["lines"][0]["quantity"] == 2
    assert placed["tool_calls"][0]["by"] == "code"


def test_above_2000_needs_two_yeses(person):
    who = person()
    chat(who, "ten D0001", Script(calls(("add_to_cart", {"dish_id": "D0001", "quantity": 10}),
                                        ("preview_order", {})), says("Big order.")))
    first = chat(who, "yes", Script())
    assert first["awaiting_yes"] and "once more" in first["reply"]
    assert service.order_history(who[0]) == []
    chat(who, "yes", Script())
    assert len(service.order_history(who[0])) == 1


# ---------- (2) conversations belong to one user ----------

def test_another_user_cannot_confirm_my_conversation(person):
    alice, bob = person(), person()
    chat(alice, "one D0001", Script(ADD_AND_PREVIEW, says("Ready.")), conversation="same-id")
    bob_result = chat(bob, "yes", Script(says("What would you like?")), conversation="same-id")
    assert bob_result["tool_calls"] == []  # Bob's "yes" went to his own, empty conversation
    assert service.order_history(alice[0]) == [] and service.order_history(bob[0]) == []

    chat(alice, "yes", Script(), conversation="same-id")  # Alice's preview is still waiting
    assert len(service.order_history(alice[0])) == 1


# ---------- (8) model errors give a clear reply ----------

def test_model_error_gives_a_clear_reply(person):
    async def broken(system, messages, tools):
        raise llm.LLMError("Genie has used up its AI quota for now. Please try again in a minute.")

    who = person()
    result = chat(who, "hi", broken)
    assert "quota" in result["reply"]
    assert genie.conversations[(who[0], "c1")].messages == []


# ---------- the HTTP endpoint ----------

def test_chat_endpoint(base_url, person, monkeypatch):
    monkeypatch.setattr(llm, "ask", Script(says("Hello! What are you hungry for?")))
    _, token = person()
    body = {"conversation_id": "web-1", "message": "hi"}
    assert httpx.post(f"{base_url}/api/genie/chat", json=body).status_code == 401
    response = httpx.post(f"{base_url}/api/genie/chat", json=body, timeout=10,
                          headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["reply"] == "Hello! What are you hungry for?"
