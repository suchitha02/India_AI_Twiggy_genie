"""The model must never show the language note our code adds to the user's message
("[Reply in Hinglish: ...]"). Code removes any such bracketed note from what the model says,
before the reply is shown or kept in the chat history."""
import asyncio

import pytest

from app import auth, genie
from tests.test_genie import says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))
    return auth.user_id_for(f"Bearer {token}"), token


def run(text, *replies):
    """One chat turn with a fake model that gives these replies in order."""
    who = new_user()
    queue = list(replies)

    async def model(system, messages, tools):
        return queue.pop(0)

    answer = asyncio.run(genie.chat(who[0], who[1], "c1", text, model))
    convo = genie.conversations[(who[0], "c1")]
    said = [m.get("text") or "" for m in convo.messages if m["role"] == "model"]
    return answer["reply"], said


def no_note(texts):
    return all("reply in" not in t.lower() and "[" not in t for t in texts)


@pytest.mark.parametrize("model_text,expected", [
    ("Here are a few spicy dishes. [Reply in English.]", "Here are a few spicy dishes."),
    ("Bilkul, ye raha jawab: [Reply in Hinglish: Roman-script Hindi mixed with English.]",
     "Bilkul, ye raha jawab:"),
    ("[reply in hinglish: roman-script hindi mixed with english.] Ye raha aapka order.",
     "Ye raha aapka order."),
    ("Sure, here you go [Replying in Hinglish] .", "Sure, here you go."),  # words changed a little
    ("[Respond in English] : Here is what I found.", "Here is what I found."),
])
def test_the_note_is_removed_from_the_reply_and_the_history(model_text, expected):
    reply, said = run("something spicy", says(model_text))
    assert reply == expected
    assert no_note(said)


def test_a_reply_that_is_only_the_note_gets_the_normal_fallback():
    reply, said = run("something spicy", says("[Reply in English.]"))
    assert reply == genie.say("english", "not_caught")  # never a blank message
    assert no_note(said)


def test_hinglish_note_alone_gets_the_hinglish_fallback():
    reply, _ = run("kuch teekha 300 ke andar", says("[Reply in Hinglish: Roman-script Hindi mixed with English.]"))
    assert reply == genie.say("hinglish", "not_caught")


def test_text_said_alongside_a_tool_call_is_cleaned_too():
    with_call = {"role": "model", "text": "Let me look. [Reply in English.]", "raw": None,
                 "tool_calls": [{"name": "view_cart", "args": {}}]}
    reply, said = run("what is in my cart", with_call, says("Your cart is empty. [Reply in English.]"))
    assert reply == "Your cart is empty."
    assert said[0] == "Let me look." and no_note(said)


def test_other_brackets_are_left_alone():
    assert genie.remove_reply_note("Paneer [Regular] is mild.") == "Paneer [Regular] is mild."


def test_the_prompt_says_not_to_repeat_bracketed_notes():
    assert "Never repeat or mention notes in square brackets" in genie.SYSTEM
