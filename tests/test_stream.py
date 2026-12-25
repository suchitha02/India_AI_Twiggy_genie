"""POST /api/genie/chat/stream: tool events as they happen, then one reply event.
Only one turn at a time per conversation. A scripted fake model: no Gemini calls."""
import asyncio
import json
import time

import httpx
import pytest

from app import auth, genie, llm
from tests.test_genie import Script, calls, says


@pytest.fixture(autouse=True)
def genie_uses_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


@pytest.fixture
def headers():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=500))
    return {"Authorization": f"Bearer {token}"}


def events(response_text: str) -> list[tuple[str, dict]]:
    """Parse server-sent events: blocks of 'event: x' and 'data: {...}', ended by a blank line."""
    parsed = []
    for block in response_text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        parsed.append((lines["event"], json.loads(lines["data"])))
    return parsed


def stream(base_url, headers, message, conversation="s1"):
    return httpx.post(f"{base_url}/api/genie/chat/stream", headers=headers, timeout=20,
                      json={"conversation_id": conversation, "message": message})


def suggest_script():
    return Script(calls(("search_restaurants", {})), calls(("show_options", {"dish_ids": []})),
                  says("Tell me more?"))


# ---------- events ----------

def test_tool_events_come_first_then_one_reply(base_url, headers, monkeypatch):
    monkeypatch.setattr(llm, "ask", Script(calls(("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})),
                                           says("Here it is.")))
    response = stream(base_url, headers, "one D0001")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    got = events(response.text)
    assert [name for name, _ in got] == ["tool", "tool", "reply"]
    assert [e["tool"] for _, e in got[:2]] == ["add_to_cart", "preview_order"]
    assert got[0][1] == {"tool": "add_to_cart", "by": "model", "ok": True, "args": {"dish_id": "D0001"},
                         "error": None}
    reply = got[-1][1]
    assert reply["reply"] == genie.PREVIEW_REPLY and "Total: Rs" in reply["preview"] and reply["awaiting_yes"]


def test_reply_event_matches_the_plain_endpoint(base_url, headers, monkeypatch):
    monkeypatch.setattr(llm, "ask", suggest_script())
    streamed = events(stream(base_url, headers, "suggest something", "a").text)[-1][1]
    monkeypatch.setattr(llm, "ask", suggest_script())
    plain = httpx.post(f"{base_url}/api/genie/chat", headers=headers, timeout=20,
                       json={"conversation_id": "b", "message": "suggest something"}).json()
    plain.pop("tool_calls")  # the stream sent those one by one already
    assert streamed == plain


def test_a_refused_tool_shows_its_reason(base_url, headers, monkeypatch):
    monkeypatch.setattr(llm, "ask", Script(calls(("add_to_cart", {"dish_id": "D9999"})), says("No such dish.")))
    tool = events(stream(base_url, headers, "add D9999").text)[0][1]
    assert tool["ok"] is False and "D9999" in tool["error"]


def test_the_stream_never_shows_a_confirmation_id(base_url, headers, monkeypatch):
    monkeypatch.setattr(llm, "ask", Script(calls(("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})),
                                           says("Ready.")))
    first = stream(base_url, headers, "one D0001")
    placed = stream(base_url, headers, "yes")  # our code calls place_order with the id
    assert [e["tool"] for n, e in events(placed.text) if n == "tool"] == ["place_order"]
    assert "cnf_" not in first.text + placed.text and "confirmation_id" not in first.text + placed.text


def test_a_failed_turn_still_ends_with_a_reply(base_url, headers, monkeypatch):
    async def broken(system, messages, tools):
        raise TypeError("boom")
    monkeypatch.setattr(llm, "ask", broken)
    got = events(stream(base_url, headers, "hi").text)
    assert got[-1][0] == "reply" and "went wrong" in got[-1][1]["reply"]


def test_stream_needs_a_token(base_url):
    assert httpx.post(f"{base_url}/api/genie/chat/stream",
                      json={"conversation_id": "x", "message": "hi"}).status_code == 401


# ---------- one turn at a time ----------

def slow_model(seconds=0.6):
    async def model(system, messages, tools):
        await asyncio.sleep(seconds)
        return says("Done.")
    return model


def send_two_at_once(base_url, headers, path, first="c1", second="c1"):
    async def run():
        async with httpx.AsyncClient(base_url=base_url, headers=headers, timeout=20) as client:
            return await asyncio.gather(
                client.post(path, json={"conversation_id": first, "message": "one"}),
                client.post(path, json={"conversation_id": second, "message": "two"}))
    return asyncio.run(run())


@pytest.mark.parametrize("path", ["/api/genie/chat/stream", "/api/genie/chat"])
def test_only_one_turn_at_a_time(base_url, headers, monkeypatch, path):
    monkeypatch.setattr(llm, "ask", slow_model())
    a, b = send_two_at_once(base_url, headers, path)
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    busy = a if a.status_code == 409 else b
    assert busy.json()["code"] == "BUSY" and "still answering" in busy.json()["message"]
    # Exactly one turn ran: one user message in the history, not two.
    history = genie.conversations[(auth.user_id_for(headers["Authorization"]), "c1")].messages
    users = [m["text"] for m in history if m["role"] == "user"]
    assert users in (["one [Reply in English.]"], ["two [Reply in English.]"])  # with code's language note


def test_the_next_turn_works_once_the_first_is_done(base_url, headers, monkeypatch):
    monkeypatch.setattr(llm, "ask", slow_model(0.2))
    send_two_at_once(base_url, headers, "/api/genie/chat/stream")
    assert stream(base_url, headers, "again", "c1").status_code == 200


def test_two_conversations_can_run_together(base_url, headers, monkeypatch):
    monkeypatch.setattr(llm, "ask", slow_model())
    a, b = send_two_at_once(base_url, headers, "/api/genie/chat/stream", "c1", "c2")
    assert a.status_code == b.status_code == 200


def test_the_turn_is_released_after_a_failure(base_url, headers, monkeypatch):
    async def broken(system, messages, tools):
        raise TypeError("boom")
    monkeypatch.setattr(llm, "ask", broken)
    stream(base_url, headers, "hi")
    monkeypatch.setattr(llm, "ask", Script(says("Hello.")))
    assert stream(base_url, headers, "hi again").status_code == 200


def test_the_turn_finishes_and_is_released_if_the_page_stops_reading(base_url, headers, monkeypatch):
    """Closing the tab must not leave the conversation stuck as busy."""
    monkeypatch.setattr(llm, "ask", slow_model(0.3))
    with httpx.Client(base_url=base_url, headers=headers, timeout=20) as client:
        with client.stream("POST", "/api/genie/chat/stream", json={"conversation_id": "c1", "message": "x"}):
            pass  # closed straight away, before reading anything
    user_id = auth.user_id_for(headers["Authorization"])
    deadline = time.time() + 5
    while (user_id, "c1") in genie.running and time.time() < deadline:
        time.sleep(0.05)
    assert (user_id, "c1") not in genie.running
    assert genie.conversations[(user_id, "c1")].messages[-1]["text"] == "Done."  # the turn completed
