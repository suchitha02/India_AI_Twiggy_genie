"""Genie's guarantees, with a scripted fake model (no Gemini calls, no quota).
The tools run for real: Genie talks to the test server's /mcp."""
import asyncio
import json

import httpx
import pytest

from app import auth, genie, llm, service


class Script:
    """A fake model that replays the given replies in order and records what it was shown."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.tools_seen = []
        self.sent = []  # everything the model was shown, as text

    async def __call__(self, system, messages, tools):
        self.tools_seen.append({t.name for t in tools})
        self.sent.append(json.dumps(messages, default=str))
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
        token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))  # above every cart here, so only the Rs 2000 rule can ask for a second yes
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


# ---------- live test, 21 Dec: a TLS connect error to Gemini gave "something went wrong" ----------
# google-genai uses httpx2, whose errors are not httpx or OSError errors, so llm.ask missed them.

def connect_error():
    import httpx2
    return httpx2.ConnectError("TLS handshake failed")


def test_gemini_connect_error_is_retried_once(monkeypatch):
    from google.genai import types
    left = fake_gemini(monkeypatch, connect_error(), gemini_reply([types.Part(text="Hello")]))
    assert asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], []))["text"] == "Hello"
    assert left == []


def test_gemini_timeout_is_retried_once(monkeypatch):
    import httpx2
    from google.genai import types
    left = fake_gemini(monkeypatch, httpx2.ReadTimeout("slow"), gemini_reply([types.Part(text="Hello")]))
    assert asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], []))["text"] == "Hello"
    assert left == []


def test_gemini_connect_error_twice_says_could_not_reach(monkeypatch):
    from google.genai import types
    left = fake_gemini(monkeypatch, connect_error(), connect_error(), gemini_reply([types.Part(text="x")]))
    with pytest.raises(llm.LLMError, match="could not reach"):
        asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], []))
    assert len(left) == 1  # one retry only, not a third try


def test_genie_turn_with_gemini_unreachable_says_could_not_reach(person, monkeypatch):
    """The live bug end to end: the real llm.ask inside a Genie turn, Gemini unreachable."""
    fake_gemini(monkeypatch, connect_error(), connect_error())
    result = chat(person(), "hi", llm.ask)
    assert "could not reach" in result["reply"] and "went wrong" not in result["reply"]


# ---------- the model never sees the confirmation id ----------

def test_model_never_sees_the_confirmation_id(person):
    who = person()
    model = Script(ADD_AND_PREVIEW, says("Ready."), says("Anything else?"))
    result = chat(who, "one D0001", model)
    confirmation_id = genie.conversations[(who[0], "c1")].pending["confirmation_id"]
    chat(who, "what's in it?", model)  # the next turn sends the whole history again
    assert result["preview"] and len(model.sent) == 3
    for sent in model.sent:
        assert confirmation_id not in sent and "confirmation_id" not in sent


def test_yes_still_works_without_the_model_seeing_the_id(person):
    who = person()
    chat(who, "one D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    chat(who, "yes", Script())
    assert len(service.order_history(who[0])) == 1


def test_order_reply_says_placed_once(person):
    who = person()
    chat(who, "one D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    reply = chat(who, "yes", Script())["reply"]
    order = service.order_history(who[0])[0]
    assert reply == (f"Order {order['order_id']} placed. Total Rs {order['total']}. "
                     f"About {order['eta_minutes']} minutes.")


# ---------- no talk of tapping, buttons or an app ----------

LIST = """1. Button Mushroom Masala, Spice Hub, Rs 250, about 30 minutes
2. Paneer Tikka, Grill House, Rs 280, about 35 minutes"""


@pytest.mark.parametrize("text,kept", [
    ("Here it is. Tap Confirm to order.", "Here it is."),
    ("Here it is. Please tap on the Confirm button.", "Here it is."),
    ("Click the button below to place it.", ""),
    ("Press the Confirm button when ready.", ""),
    ("You can also track it in the app.", ""),
    ("Try the Button Mushroom Masala. It is mild.", "Try the Button Mushroom Masala. It is mild."),
    ("Cold pressed juice goes well with it.", "Cold pressed juice goes well with it."),
    ("A happy choice for an appetizer.", "A happy choice for an appetizer."),
    (LIST, LIST),
    (LIST + "\nTap Confirm when you are ready.", LIST),
])
def test_remove_ui_talk(text, kept):
    assert genie.remove_ui_talk(text) == kept


def test_a_refusal_code_from_mcp_reaches_genie(person):
    """Found 21 Dec: MCP prefixes the refusal with "Error executing tool ...", so the code was lost."""
    result = chat(person(), "add D9999", Script(calls(("add_to_cart", {"dish_id": "D9999"})), says("No.")))
    assert result["tool_calls"][0]["result"]["error"]["code"] == "NOT_FOUND"


def test_reply_loses_ui_talk(person):
    result = chat(person(), "hi", Script(says("Hello. Tap the Confirm button to order.")))
    assert result["reply"] == "Hello."


def test_reply_that_is_only_ui_talk_gets_a_plain_line(person):
    result = chat(person(), "one D0001", Script(ADD_AND_PREVIEW, says("Click the button below.")))
    assert result["reply"] and "button" not in result["reply"].lower()


def test_system_prompt_never_mentions_the_interface():
    assert not set(genie.SYSTEM.lower().replace(".", " ").split()) & {"tap", "tapping", "button",
                                                                      "buttons", "click", "app"}


# ---------- options: code shows the list, and a pick adds that exact dish ----------

def three_dishes(user_id):
    dishes = [(d, r) for r in service.search(user_id) for d in r["dishes"]]
    return dishes[:3]


def show_three(user_id):
    ids = [d["id"] for d, _ in three_dishes(user_id)]
    return Script(calls(("search_restaurants", {})), calls(("show_options", {"dish_ids": ids})),
                  says("Here are three good picks."))


def test_options_are_listed_by_code_with_price_restaurant_and_time(person):
    who = person()
    result = chat(who, "suggest something", show_three(who[0]))
    lines = result["options"].splitlines()
    for number, (dish, restaurant) in enumerate(three_dishes(who[0]), 1):
        line = next(l for l in lines if l.startswith(f"{number}. "))
        assert dish["name"] in line and restaurant["name"] in line
        assert f"Rs {dish['price']}" in line and f"{dish['eta_minutes']} minutes" in line
    assert service.view_cart(who[0])["lines"] == []  # suggesting adds nothing


def test_the_second_one_adds_the_second_dish(person):
    who = person()
    chat(who, "suggest something", show_three(who[0]))
    second = three_dishes(who[0])[1][0]
    model = Script(calls(("preview_order", {})), says("Ready."))
    result = chat(who, "The second one!", model)
    assert result["tool_calls"][0] == {**result["tool_calls"][0], "tool": "add_to_cart", "by": "code"}
    assert [l["dish_id"] for l in service.view_cart(who[0])["lines"]] == [second["id"]]
    assert second["name"] in model.sent[0]  # the model is told what was added
    assert result["preview"]


def test_model_cannot_add_the_picked_dish_a_second_time(person):
    """Found live: code added the pick, then the model added it again (2 x instead of 1 x)."""
    who = person()
    chat(who, "suggest something", show_three(who[0]))
    second = three_dishes(who[0])[1][0]
    model = Script(calls(("add_to_cart", {"dish_id": second["id"]}), ("preview_order", {})),
                   says("Ready."))
    result = chat(who, "the second one", model)
    refused = [t for t in result["tool_calls"] if t["by"] == "model" and t["tool"] == "add_to_cart"]
    assert refused[0]["result"]["error"]["code"] == "ALREADY_ADDED"
    assert service.view_cart(who[0])["lines"][0]["quantity"] == 1
    assert "do not add it again" in model.sent[0]


def test_a_pick_counts_only_for_the_options_just_shown(person):
    who = person()
    chat(who, "suggest something", show_three(who[0]))
    chat(who, "hmm, let me think", Script(says("Take your time.")))
    chat(who, "the second one", Script(says("Which one do you mean?")))
    assert service.view_cart(who[0])["lines"] == []


def test_options_must_come_from_search_results(person):
    result = chat(person(), "suggest something",
                  Script(calls(("show_options", {"dish_ids": ["D0001", "D0002"]})), says("Here.")))
    assert result["options"] is None
    assert result["tool_calls"][0]["result"]["error"]["code"] == "NOT_FOUND_IN_SEARCH"


@pytest.mark.parametrize("text,number", [
    ("the second one", 2), ("Second!", 2), ("2", 2), ("option 3", 3), ("number 1", 1),
    ("the first", 1), ("3rd one please", 3),
    ("the second one but spicier", None), ("two", None), ("4", None), ("yes", None),
])
def test_pick_number(text, number):
    assert genie.pick_number(text) == number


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


# ---------- live test, 21 Dec: clear_cart only when asked ----------

@pytest.mark.parametrize("text,asked", [
    ("clear my cart", True), ("Empty the cart please", True), ("remove the cart", True),
    ("clear cart", True), ("clear my cart and add the biryani", True),
    ("show me other suggestions", False), ("something else", False),
    ("remove paneer from my cart", False), ("remove the paneer", False),
    # negated: the user is asking us NOT to clear
    ("don't clear my cart", False), ("do not empty the cart", False), ("Dont clear the cart!", False),
    ("please don’t remove my cart", False), ("never clear my cart", False),
    ("don't ever clear the cart", False),
    ("don't add more, clear my cart", True),  # the "don't" is about something else
])
def test_asks_to_clear(text, asked):
    assert genie.asks_to_clear(text) is asked


def test_model_cannot_clear_the_cart_unasked(person):
    who = person()
    chat(who, "one D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    result = chat(who, "show me other suggestions",
                  Script(calls(("clear_cart", {})), says("Cleared it.")))
    assert result["tool_calls"][0]["result"]["error"]["code"] == "NOT_ASKED"
    assert [l["dish_id"] for l in service.view_cart(who[0])["lines"]] == ["D0001"]


def test_model_may_clear_the_cart_when_asked(person):
    who = person()
    chat(who, "one D0001", Script(ADD_AND_PREVIEW, says("Ready.")))
    chat(who, "please clear my cart", Script(calls(("clear_cart", {})), says("Cleared.")))
    assert service.view_cart(who[0])["lines"] == []


def two_restaurants(user_id):
    """Two dishes from restaurant A and two from restaurant B, from a real search."""
    a, b = [r for r in service.search(user_id) if len(r["dishes"]) >= 2][:2]
    return a, b


def test_picking_a_dish_from_another_restaurant_keeps_the_cart(person):
    who = person()
    a, b = two_restaurants(who[0])
    service.add_to_cart(who[0], a["dishes"][0]["id"])
    ids = [b["dishes"][0]["id"], b["dishes"][1]["id"]]
    chat(who, "something else", Script(calls(("search_restaurants", {})),
                                       calls(("show_options", {"dish_ids": ids})), says("Here.")))
    result = chat(who, "1", Script())  # code answers; the model is not asked
    assert a["name"] in result["reply"] and b["dishes"][0]["name"] in result["reply"]
    assert "clear my cart and add" in result["reply"]
    assert [l["dish_id"] for l in service.view_cart(who[0])["lines"]] == [a["dishes"][0]["id"]]


def test_model_adding_from_another_restaurant_gets_a_code_reply(person):
    who = person()
    a, b = two_restaurants(who[0])
    service.add_to_cart(who[0], a["dishes"][0]["id"])
    model = Script(calls(("add_to_cart", {"dish_id": b["dishes"][0]["id"]})), says("I swapped it."))
    result = chat(who, f"add {b['dishes'][0]['name']}", model)
    assert "swapped" not in result["reply"] and "clear my cart and add" in result["reply"]
    assert a["name"] in result["reply"]
    assert [l["dish_id"] for l in service.view_cart(who[0])["lines"]] == [a["dishes"][0]["id"]]


# ---------- live test, 21 Dec: the model invented a "Preview ID" ----------

def test_reply_with_a_preview_is_written_by_code(person):
    who = person()
    result = chat(who, "one D0001",
                  Script(ADD_AND_PREVIEW, says("Preview ID: PRV-123. Total Rs 1.")))
    assert result["reply"] == genie.PREVIEW_REPLY and result["preview"]
    assert "PRV-123" not in json.dumps(genie.conversations[(who[0], "c1")].messages, default=str)


# ---------- live test, 21 Dec: "something else" repeated dishes ----------

def test_options_never_repeat_dishes_already_shown(person):
    who = person()
    chat(who, "suggest something", show_three(who[0]))
    found = list(genie.conversations[(who[0], "c1")].found)
    shown, fresh = found[:3], found[3:5]
    model = Script(calls(("show_options", {"dish_ids": [shown[0], fresh[0]]})),
                   calls(("show_options", {"dish_ids": fresh})), says("Two new ones."))
    result = chat(who, "something else", model)
    assert result["tool_calls"][0]["result"]["error"]["code"] == "ALREADY_SHOWN"
    assert result["options"]
    assert [d["id"] for d in genie.conversations[(who[0], "c1")].options] == fresh
