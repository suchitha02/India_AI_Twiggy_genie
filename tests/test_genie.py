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
    assert "Total: Rs" in first["preview"]  # the same preview is shown again for the second yes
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


# ---------- a failed turn leaves nothing behind (live bugs, 21 Dec) ----------

def crash_after(*replies):
    """A fake model that gives these replies, then crashes the way Gemini's empty reply did."""
    script = Script(*replies)

    async def model(system, messages, tools):
        if script.replies:
            return await script(system, messages, tools)
        raise TypeError("'NoneType' object is not iterable")
    return model


def test_crash_after_a_preview_leaves_nothing_pending(person):
    who = person()
    result = chat(who, "one D0001", crash_after(ADD_AND_PREVIEW))
    assert "went wrong" in result["reply"]  # a friendly reply, not an exception
    assert result["preview"] is None and not result["awaiting_yes"]
    chat(who, "yes", Script(says("What would you like?")))
    assert service.order_history(who[0]) == []  # the bug: this "yes" used to place an order


def test_busy_model_after_a_preview_leaves_nothing_pending(person):
    who = person()

    async def busy_after_preview(system, messages, tools):
        if messages[-1]["role"] == "tool":
            raise llm.LLMError("Genie's AI service is busy right now.")
        return ADD_AND_PREVIEW
    result = chat(who, "one D0001", busy_after_preview)
    assert result["preview"] is None and not result["awaiting_yes"]
    chat(who, "yes", Script(says("What would you like?")))
    assert service.order_history(who[0]) == []


def test_failed_turn_is_removed_from_the_history(person):
    who = person()
    chat(who, "hi", Script(says("Hello!")))
    before = list(genie.conversations[(who[0], "c1")].messages)

    async def busy_after_a_tool(system, messages, tools):
        if messages[-1]["role"] == "tool":
            raise llm.LLMError("Genie's AI service is busy right now.")
        return calls(("view_cart", {}))
    chat(who, "add the first one", busy_after_a_tool)
    # the bug: a model tool call was left with no answer, which broke the next turn
    assert genie.conversations[(who[0], "c1")].messages == before


def test_crash_while_confirming_leaves_nothing_pending(person, monkeypatch):
    who = person()
    chat(who, "one D0001", Script(ADD_AND_PREVIEW, says("Ready.")))

    async def broken_tool(client, name, args):
        raise RuntimeError("connection reset")
    monkeypatch.setattr(genie, "call_tool", broken_tool)
    result = chat(who, "yes", Script())
    assert "went wrong" in result["reply"] and not result["awaiting_yes"]
    assert genie.conversations[(who[0], "c1")].pending is None


# ---------- Gemini replies (no network: a fake client) ----------

def fake_gemini(monkeypatch, *outcomes):
    """Each call to Gemini returns or raises the next outcome."""
    from types import SimpleNamespace as NS
    outcomes = list(outcomes)

    async def generate_content(**kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(llm, "_get_client", lambda: NS(aio=NS(models=NS(generate_content=generate_content))))
    monkeypatch.setattr(llm, "RETRY_DELAY", 0)
    return outcomes


def gemini_reply(parts):
    from google.genai import types
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=parts), finish_reason="STOP")])


def busy():
    from google.genai import errors
    return errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})


def test_empty_gemini_reply_does_not_crash(monkeypatch):
    fake_gemini(monkeypatch, gemini_reply(None))
    reply = asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], []))
    assert reply["text"] == "" and reply["tool_calls"] == []


def test_gemini_503_is_retried(monkeypatch):
    from google.genai import types
    left = fake_gemini(monkeypatch, busy(), busy(), gemini_reply([types.Part(text="Hello")]))
    assert asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], []))["text"] == "Hello"
    assert left == []


def test_gemini_503_gives_up_after_two_retries(monkeypatch):
    fake_gemini(monkeypatch, busy(), busy(), busy())
    with pytest.raises(llm.LLMError, match="busy"):
        asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], []))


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


def test_unexpected_error_is_not_a_500(base_url, person, monkeypatch):
    monkeypatch.setattr(llm, "ask", crash_after())
    _, token = person()
    response = httpx.post(f"{base_url}/api/genie/chat", timeout=10,
                          json={"conversation_id": "web-2", "message": "show me the preview"},
                          headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200 and "went wrong" in response.json()["reply"]
