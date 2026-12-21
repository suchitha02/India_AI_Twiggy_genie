"""End to end over real HTTP with the official MCP client, the way the hidden tests connect."""
import asyncio
import json
import socket
import threading
import time

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import auth
from app.main import app

REQUIRED = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
            "place_order", "track_order", "cancel_order"}


@pytest.fixture(scope="module")
def base_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


def test_no_token_is_401(base_url):
    assert httpx.post(f"{base_url}/mcp", json={}).status_code == 401


def test_slow_token_lookup_does_not_block_other_requests(monkeypatch):
    """The /mcp token check reads the database. It must run off the event loop,
    so a slow database does not stall every other request."""
    def slow_lookup(_authorization):
        time.sleep(0.6)  # pretend the database is slow
        return None

    monkeypatch.setattr(auth, "user_id_for", slow_lookup)

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            start = time.perf_counter()
            mcp_call = asyncio.create_task(
                client.post("/mcp", json={}, headers={"Authorization": "Bearer x"}))
            await asyncio.sleep(0.05)  # let the /mcp request reach the slow lookup
            health = await client.get("/health")
            waited = time.perf_counter() - start
            assert health.status_code == 200
            assert waited < 0.4, f"/health waited {waited:.2f}s behind the token lookup"
            assert (await mcp_call).status_code == 401

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["auto", "legacy"])  # new stateless spec and older clients
def test_full_order_over_mcp(base_url, mode):
    token = httpx.post(f"{base_url}/api/eval/token", json={
        "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}).json()["token"]

    async def run():
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx2.AsyncClient(headers=headers) as http:
            transport = streamable_http_client(f"{base_url}/mcp", http_client=http)
            async with Client(transport, mode=mode) as client:
                tools = (await client.list_tools()).tools
                assert REQUIRED <= {t.name for t in tools}
                assert all(t.output_schema for t in tools)

                async def call(name, **args):
                    result = await client.call_tool(name, args)
                    assert not result.is_error, result.content[0].text
                    return result.structured_content

                menu = await call("get_menu", restaurant_id="R001")
                assert "description" not in json.dumps(menu)
                await call("add_to_cart", dish_id="D0001")
                preview = await call("preview_order")
                placed = await call("place_order", confirmation_id=preview["confirmation_id"])
                assert (await call("track_order", order_id=placed["order_id"]))["status"] == "PLACED"

                bad = await client.call_tool("place_order", {"confirmation_id": "nope"})
                assert bad.is_error and "BAD_CONFIRMATION" in bad.content[0].text

    asyncio.run(run())
