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
