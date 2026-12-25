"""Code, not the model, decides the reply language for each message: Hinglish only if the message
has Hindi words (or Devanagari), otherwise English; "yes", "1" or a bare number keep the language
of the previous message. The decision is the last thing the model reads, and code-written replies
follow it."""
import asyncio

import pytest

from app import auth, genie, service
from tests.test_genie import ADD_AND_PREVIEW, Script, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def new_user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))
    return auth.user_id_for(f"Bearer {token}"), token


def chat(who, text, model):
    return asyncio.run(genie.chat(who[0], who[1], "c1", text, model))


class Recorder:
    """A model that answers "OK." and keeps the messages it was given."""

    def __init__(self):
        self.seen = []

    async def __call__(self, system, messages, tools):
        self.seen.append(messages[-1]["text"])
        return {"text": "OK.", "tool_calls": [], "raw": None, "usage": {}, "provider": "test"}


def note_for(who, text):
    model = Recorder()
    chat(who, text, model)
    return model.seen[-1]


ENGLISH = "[Reply in English.]"
HINGLISH = "[Reply in Hinglish: Roman-script Hindi mixed with English.]"


# ---------- the decision ----------

@pytest.mark.parametrize("text", ["Something spicy under 30 rupees", "Something spicy under 300",
                                  "a light lunch ready in 30 minutes", "aloo ki tikki please",
                                  "paneer tikka", "do you have dosa", "Rs 250 max for two people"])
def test_english_messages(text):
    assert genie.reply_language(text) == "english"


@pytest.mark.parametrize("text", ["kuch teekha 250 ke andar", "veg khana chahiye 300 se kam", "haan",
                                  "do kar do", "moongphali nahi", "हाँ", "दो पनीर बिरयानी"])
def test_hinglish_messages(text):
    assert genie.reply_language(text) == "hinglish"


@pytest.mark.parametrize("text", ["yes", "1", "300", "Rs 250", "ok", "the second one", "no", "cancel", "₹300"])
def test_no_clear_signal(text):
    assert genie.reply_language(text) is None


def test_english_money_and_time_words_are_not_hindi():
    for word in ("rupees", "rupee", "rs", "inr", "minutes", "under", "do", "to", "main", "par", "teen",
                 "char", "paneer", "dahi", "garam", "ki", "ka", "ke", "mat"):
        assert word not in genie.HINDI_WORDS, word


# ---------- the instruction the model gets ----------

@pytest.mark.parametrize("text", ["Something spicy under 30 rupees", "Something spicy under 300",
                                  "a light lunch ready in 30 minutes"])
def test_english_messages_get_the_english_instruction(text):
    assert note_for(new_user(), text) == f"{text} {ENGLISH}"


def test_a_hinglish_message_gets_the_hinglish_instruction():
    assert note_for(new_user(), "kuch teekha 250 ke andar") == f"kuch teekha 250 ke andar {HINGLISH}"


def test_yes_after_hinglish_stays_hinglish():
    who = new_user()
    note_for(who, "kuch teekha 250 ke andar")
    assert note_for(who, "yes") == f"yes {HINGLISH}"


def test_yes_after_english_stays_english():
    who = new_user()
    note_for(who, "something spicy under 300")
    assert note_for(who, "yes") == f"yes {ENGLISH}"


def test_a_new_english_message_after_hinglish_switches_back():
    who = new_user()
    note_for(who, "kuch teekha 250 ke andar")
    assert note_for(who, "a light lunch ready in 30 minutes") == f"a light lunch ready in 30 minutes {ENGLISH}"


def test_a_number_keeps_the_language():
    who = new_user()
    note_for(who, "kuch teekha 250 ke andar")
    assert note_for(who, "300") == f"300 {HINGLISH}"


def test_a_new_chat_starts_in_english():
    assert note_for(new_user(), "yes") == f"yes {ENGLISH}"


def test_the_prompt_no_longer_lets_the_model_choose():
    assert "same mix" not in genie.SYSTEM and "always\n  follow that note" in genie.SYSTEM


# ---------- code-written replies follow the decision ----------

def test_both_languages_have_the_same_texts_and_fields():
    english, hinglish = genie.TEXTS["english"], genie.TEXTS["hinglish"]
    assert english.keys() == hinglish.keys()
    for key in english:
        fields = lambda text: sorted(part.split("}")[0] for part in text.split("{")[1:])
        assert fields(english[key]) == fields(hinglish[key]), key


def test_english_texts_are_unchanged():
    assert genie.say("english", "preview") == genie.PREVIEW_REPLY == "Here is your order preview."
    assert genie.say("english", "no") == genie.NO_REPLY


def test_a_hinglish_chat_gets_a_hinglish_preview_and_order_reply():
    who = new_user()
    result = chat(who, "ek D0001 de do", Script(ADD_AND_PREVIEW, says("Ready.")))
    assert result["reply"] == genie.say("hinglish", "preview")
    placed = chat(who, "yes", Script())  # no signal: stays Hinglish
    assert placed["reply"].startswith(f"Order {placed['order_id']} place ho gaya.")


def test_an_english_chat_gets_english_code_replies():
    who = new_user()
    result = chat(who, "one D0001 please", Script(ADD_AND_PREVIEW, says("Ready.")))
    assert result["reply"] == genie.PREVIEW_REPLY
    placed = chat(who, "yes", Script())
    assert placed["reply"].startswith(f"Order {placed['order_id']} placed.")
    assert len(service.order_history(who[0])) == 1


def test_no_after_english_gets_the_english_no_reply():
    who = new_user()
    chat(who, "one D0001 please", Script(ADD_AND_PREVIEW, says("Ready.")))
    assert chat(who, "no", Script())["reply"] == genie.NO_REPLY


def test_quantity_question_in_both_languages():
    assert genie.quantity_only("make it two") == "Two of what? Tell me the dish or what you feel like."
    assert genie.quantity_only("ek aur", "hinglish") == "Ek aur kya? Dish ka naam bataiye, ya kya khane ka mann hai."
