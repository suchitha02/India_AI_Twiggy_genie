"""Step 5, live tracking: GET /api/orders/{id}/stream pushes each status change as a
server-sent event and closes at DELIVERED or CANCELLED. Status still comes from the clock."""
import asyncio
from pathlib import Path

import httpx
import pytest

from app import auth, genie, main, service
from app.db import Order, session
from tests.test_genie import ADD_AND_PREVIEW, Script, says
from tests.test_orders import order
from tests.test_stream import events

STATIC = Path(__file__).parent.parent / "app" / "static"


@pytest.fixture
def fast(monkeypatch):
    """A stage every 0.3 s, checked every 0.05 s, so a whole delivery takes about a second."""
    monkeypatch.setattr(service, "STEP", 0.3)
    monkeypatch.setattr(main, "TRACK_TICK", 0.05)


def new_user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=500))
    return auth.user_id_for(f"Bearer {token}"), {"Authorization": f"Bearer {token}"}


def placed(user_id):
    return service.place_order(user_id, order(user_id, "D0001"))["order_id"]


def age(order_id, seconds):
    """Pretend the order was placed `seconds` earlier."""
    with session() as s:
        s.get(Order, order_id).placed_at -= seconds


def stream(base_url, headers, order_id):
    response = httpx.get(f"{base_url}/api/orders/{order_id}/stream", headers=headers, timeout=10)
    return response, [data for name, data in events(response.text) if name == "status"]


def test_status_changes_arrive_in_order_and_the_stream_ends_at_delivered(base_url, fast):
    user_id, headers = new_user()
    order_id = placed(user_id)
    response, sent = stream(base_url, headers, order_id)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    assert [e["status"] for e in sent] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert [e["can_cancel"] for e in sent] == [True, True, False, False, False]
    assert all(e["order_id"] == order_id and e["eta_minutes"] for e in sent)


def test_a_delivered_order_sends_one_event_and_ends(base_url):
    user_id, headers = new_user()
    order_id = placed(user_id)
    age(order_id, 10 * service.STEP)
    assert [e["status"] for e in stream(base_url, headers, order_id)[1]] == ["DELIVERED"]


def test_cancelling_while_streaming_ends_the_stream(base_url, monkeypatch):
    monkeypatch.setattr(service, "STEP", 60)
    monkeypatch.setattr(main, "TRACK_TICK", 0.05)
    user_id, headers = new_user()
    order_id = placed(user_id)

    async def run():
        async with httpx.AsyncClient(timeout=10) as client:
            async def cancel_soon():
                await asyncio.sleep(0.3)
                return await client.post(f"{base_url}/api/orders/{order_id}/cancel", headers=headers)
            return await asyncio.gather(client.get(f"{base_url}/api/orders/{order_id}/stream", headers=headers),
                                        cancel_soon())
    response, cancel = asyncio.run(run())
    assert cancel.status_code == 200
    assert [d["status"] for n, d in events(response.text) if n == "status"] == ["PLACED", "CANCELLED"]


def test_another_users_order_is_refused(base_url):
    owner, _ = new_user()
    order_id = placed(owner)
    _, other_headers = new_user()
    response = httpx.get(f"{base_url}/api/orders/{order_id}/stream", headers=other_headers, timeout=10)
    assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"
    assert "event:" not in response.text


def test_the_stream_needs_a_login(base_url):
    order_id = placed(new_user()[0])
    assert httpx.get(f"{base_url}/api/orders/{order_id}/stream", timeout=10).status_code == 401


def test_cancel_is_refused_too_late(base_url):
    user_id, headers = new_user()
    order_id = placed(user_id)
    age(order_id, 2 * service.STEP)  # PREPARING now
    response = httpx.post(f"{base_url}/api/orders/{order_id}/cancel", headers=headers)
    assert response.status_code == 422 and response.json() == {
        "code": "TOO_LATE", "message": "Too late to cancel: the order is already preparing."}
    assert service.track_order(user_id, order_id)["status"] == "PREPARING"


def test_cancel_is_allowed_while_accepted(base_url):
    user_id, headers = new_user()
    order_id = placed(user_id)
    age(order_id, service.STEP)  # ACCEPTED now
    response = httpx.post(f"{base_url}/api/orders/{order_id}/cancel", headers=headers)
    assert response.status_code == 200 and response.json()["status"] == "CANCELLED"


# ---------- the page gets the order id, and tracks it ----------

def test_the_answer_names_the_order_genie_placed(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    user_id, headers = new_user()
    token = headers["Authorization"].split()[1]
    first = asyncio.run(genie.chat(user_id, token, "c1", "one D0001", Script(ADD_AND_PREVIEW, says("Ready."))))
    assert first["order_id"] is None
    answer = asyncio.run(genie.chat(user_id, token, "c1", "yes", Script()))
    assert answer["order_id"] == service.order_history(user_id)[0]["order_id"]


def test_the_page_streams_with_the_token_and_writes_text_only():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "/stream`" in js and "new EventSource" not in js  # fetch with the Authorization header
    assert "AbortController" in js  # a new chat or logout stops tracking
    assert "innerHTML" not in js


# ---------- only active orders are chat cards; the last finished one is a line in the cart ----------

def test_order_list_gives_the_most_recent_order_first_with_its_final_status(base_url):
    """The page shows the newest finished order as the cart panel's "Last order" line."""
    user_id, headers = new_user()
    older = placed(user_id)
    newer = placed(user_id)
    age(older, 10 * service.STEP)  # delivered
    service.cancel_order(user_id, newer)
    orders = httpx.get(f"{base_url}/api/orders", headers=headers).json()
    assert [o["order_id"] for o in orders] == [newer, older]
    assert orders[0]["status"] == "CANCELLED" and orders[0]["total"] > 0
    assert orders[1]["status"] == "DELIVERED"


def js_function(js, name):
    start = js.index(f"function {name}(")
    return js[start:js.index("\n}\n", start)]


def test_a_finished_order_is_never_a_chat_card():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "showFinalOrder" not in js
    resume = js_function(js, "resumeTracking")
    assert "showLastOrder(orders.find((order) => FINAL.includes(order.status)));" in resume
    assert "const active = orders.filter((order) => !FINAL.includes(order.status));" in resume
    assert "for (const order of active.reverse()) trackOrder(order.order_id);" in resume
    assert "addOrderCard" not in resume  # cards only come from trackOrder, for active orders


def test_an_order_that_finishes_leaves_the_chat_for_the_cart_panel():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    show = js_function(js, "showOrder")
    assert show.index("if (FINAL.includes(order.status))") < show.index("card.status.textContent")
    assert "card.item.remove();" in show and "showLastOrder(order);" in show


def test_the_last_order_line_is_text_in_the_cart_panel():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    cart = html[html.index('class="card cart"'):html.index("</section>", html.index('class="card cart"'))]
    assert '<p id="last-order" class="last-order" hidden></p>' in cart
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    line = js_function(js, "showLastOrder")
    assert "line.textContent = `Last order: ${order.order_id}, ${STATUS_NAMES[order.status]}, Rs ${order.total}`;" in line
    assert "line.hidden = !order;" in line


def test_new_chat_brings_back_only_active_orders():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '$("chat-log").replaceChildren();' in js_function(js, "startNewChat")
    new_chat = js[js.index('$("new-chat").addEventListener'):]
    assert "resumeTracking();" in new_chat[:new_chat.index("});")]


def test_the_order_card_says_it_is_a_simulation():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '"Demo simulation: each stage advances every minute"' in js
    assert "(quoted at checkout)" in js
