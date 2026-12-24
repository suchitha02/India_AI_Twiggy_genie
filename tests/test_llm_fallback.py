"""The backup provider: Groq answers only when Gemini has a provider problem and
GROQ_API_KEY is set. No real network: Gemini (_generate) and Groq (_groq_request) are replaced."""
import asyncio
import json
import logging

import httpx2
import pytest
from google.genai import errors, types

from app import llm

KEY = "gsk_test_key_never_shown"


class FakeTool:
    name, description = "view_cart", "Show the cart"
    input_schema = {"type": "object", "properties": {}}


def groq_reply(content="", tool_calls=None, prompt=40, completion=7):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}], "usage": {"prompt_tokens": prompt, "completion_tokens": completion}}


@pytest.fixture
def gemini_fails(monkeypatch):
    """Make Gemini raise the given error. Returns a setter."""
    def fail_with(error):
        async def generate(contents, config):
            raise error
        monkeypatch.setattr(llm, "_generate", generate)
    return fail_with


@pytest.fixture
def groq(monkeypatch):
    """Replace Groq's HTTP call. Records each payload; answers with .reply or raises .error."""
    class Fake:
        payloads, reply, error = [], groq_reply("From Groq."), None

        async def __call__(self, payload):
            self.payloads.append(payload)
            if self.error:
                raise self.error
            return self.reply
    fake = Fake()
    fake.payloads = []
    monkeypatch.setattr(llm, "_groq_request", fake)
    return fake


def ask():
    return asyncio.run(llm.ask("system", [{"role": "user", "text": "hi"}], [FakeTool()]))


def api_error(code, status):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": status}})


# ---------- when to fall back ----------

def test_gemini_429_falls_back_to_groq(gemini_fails, groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    gemini_fails(api_error(429, "RESOURCE_EXHAUSTED"))
    reply = ask()
    assert reply["provider"] == "groq" and reply["text"] == "From Groq."
    assert reply["usage"] == {"input_tokens": 40, "output_tokens": 7}
    assert len(groq.payloads) == 1  # one fallback, no loop


@pytest.mark.parametrize("error", [api_error(503, "UNAVAILABLE"), api_error(500, "INTERNAL"),
                                   httpx2.ConnectError("down"), httpx2.ReadTimeout("slow")])
def test_5xx_timeouts_and_connection_errors_fall_back(gemini_fails, groq, monkeypatch, error):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    gemini_fails(error)
    assert ask()["provider"] == "groq"


def test_gemini_400_does_not_fall_back(gemini_fails, groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    gemini_fails(api_error(400, "INVALID_ARGUMENT"))
    with pytest.raises(llm.LLMError) as e:
        ask()
    assert str(e.value) == "Genie could not get an answer from its AI service."
    assert groq.payloads == []


def test_both_failing_gives_the_same_friendly_error_as_today(gemini_fails, groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    gemini_fails(api_error(429, "RESOURCE_EXHAUSTED"))
    groq.error = llm.BackupFailed("HTTP 503")
    with pytest.raises(llm.LLMError) as e:
        ask()
    assert str(e.value) == "Genie has used up its AI quota for now. Please try again in a minute."
    assert len(groq.payloads) == 1


def test_bad_tool_arguments_from_groq_count_as_the_backup_failing(gemini_fails, groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    gemini_fails(api_error(503, "UNAVAILABLE"))
    groq.reply = groq_reply(tool_calls=[{"id": "c1", "type": "function",
                                         "function": {"name": "view_cart", "arguments": "{not json"}}])
    with pytest.raises(llm.LLMError) as e:
        ask()
    assert str(e.value) == "Genie's AI service is busy right now. Please try again in a moment."


def test_without_groq_key_there_is_no_fallback(gemini_fails, groq, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    gemini_fails(api_error(429, "RESOURCE_EXHAUSTED"))
    with pytest.raises(llm.LLMError) as e:
        ask()
    assert str(e.value) == "Genie has used up its AI quota for now. Please try again in a minute."
    assert groq.payloads == []


def test_an_empty_groq_key_counts_as_unset(gemini_fails, groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")  # as .env.example leaves it
    gemini_fails(api_error(429, "RESOURCE_EXHAUSTED"))
    with pytest.raises(llm.LLMError):
        ask()
    assert groq.payloads == []


def test_force_fail_skips_gemini_and_uses_groq(groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    monkeypatch.setenv("GEMINI_FORCE_FAIL", "1")

    async def never(contents, config):
        raise AssertionError("Gemini must not be called")
    monkeypatch.setattr(llm, "_generate", never)
    assert ask()["provider"] == "groq"


def test_gemini_success_says_gemini(groq, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)

    async def generate(contents, config):
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=[types.Part(text="From Gemini.")]))])
    monkeypatch.setattr(llm, "_generate", generate)
    reply = ask()
    assert reply["provider"] == "gemini" and reply["text"] == "From Gemini."
    assert groq.payloads == []


def test_the_key_is_never_logged(gemini_fails, groq, monkeypatch, caplog):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    gemini_fails(api_error(429, "RESOURCE_EXHAUSTED"))
    groq.error = llm.BackupFailed("HTTP 401")
    with caplog.at_level(logging.DEBUG), pytest.raises(llm.LLMError):
        ask()
    assert KEY not in caplog.text and "HTTP 401" in caplog.text


# ---------- the adapter ----------

def test_tool_calls_round_trip_through_the_adapter():
    groq_said = groq_reply(tool_calls=[{"id": "call_abc", "type": "function",
                                        "function": {"name": "add_to_cart", "arguments": '{"dish_id": "D0001"}'}}])
    message = llm.from_openai(groq_said)
    assert message["tool_calls"] == [{"id": "call_abc", "name": "add_to_cart", "args": {"dish_id": "D0001"}}]
    assert message["provider"] == "groq" and message["raw"] is None

    gemini_said = {"role": "model", "text": "", "raw": None,
                   "tool_calls": [{"name": "search_restaurants", "args": {}}, {"name": "view_cart", "args": {}}]}
    history = [{"role": "user", "text": "hi"}, gemini_said,
               {"role": "tool", "name": "search_restaurants", "result": {"restaurants": []}},
               {"role": "tool", "name": "view_cart", "result": {"lines": []}},
               message, {"role": "tool", "name": "add_to_cart", "result": {"total": 343}}]
    out = llm.to_openai(history)
    made_up = [c["id"] for c in out[1]["tool_calls"]]  # Gemini's calls have no ids: made up, in order
    assert [m["tool_call_id"] for m in out[2:4]] == made_up and len(set(made_up)) == 2
    assert out[4]["tool_calls"][0]["id"] == "call_abc"  # Groq's own id kept
    assert out[4]["tool_calls"][0]["function"]["arguments"] == '{"dish_id": "D0001"}'  # a JSON string
    assert out[5] == {"role": "tool", "tool_call_id": "call_abc", "content": json.dumps({"total": 343})}


def test_arguments_already_an_object_are_accepted():
    said = groq_reply(tool_calls=[{"id": "c", "type": "function",
                                   "function": {"name": "view_cart", "arguments": {}}}])
    assert llm.from_openai(said)["tool_calls"][0]["args"] == {}


def test_gemini_gets_groq_calls_as_text_not_as_function_calls():
    history = [{"role": "user", "text": "hi"},
               {"role": "model", "text": "", "raw": None, "tool_calls": [{"id": "c", "name": "view_cart", "args": {}}]},
               {"role": "tool", "name": "view_cart", "result": {"lines": []}}]
    contents = llm._to_gemini(history)
    assert contents[1].parts[0].text == "[called view_cart with {}]"
    assert contents[2].parts[0].function_response is None
    assert contents[2].parts[0].text == '[result of view_cart: {"lines": []}]'
