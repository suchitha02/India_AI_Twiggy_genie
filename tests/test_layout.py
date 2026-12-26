"""The signed-in screen: chat on the left; cart, browse, profile on the right; options as
rows with food marks; the tool trace as "What Genie did"; a big Confirm button."""
import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from app import auth, genie
from tests.test_genie import Script, calls, says

STATIC = Path(__file__).parent.parent / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")


def js_function(name):
    start = JS.index(f"function {name}(")
    return JS[start:JS.index("\n}\n", start)]


def test_profile_on_the_left_browse_chat_cart_on_the_right():
    home = HTML[HTML.index('<section id="home"'):]
    left, right = home.split('<div class="column main-column">')
    assert left.index('id="profile-form"') < left.index('id="chat-allergens"')
    assert 'class="card chat"' not in left and 'id="browse"' not in left and 'class="card cart"' not in left
    assert right.index('id="browse"') < right.index('class="card chat"') < right.index('class="card cart"')
    assert ".home { grid-template-columns: minmax(0, 5fr) minmax(0, 7fr);" in CSS
    assert ".home > .main-column { order: -1; }" in CSS  # on phones Browse, chat and cart come first


def test_the_profile_card_is_always_open():
    form = HTML[HTML.index('<form id="profile-form"'):HTML.index("</form>", HTML.index('<form id="profile-form"'))]
    assert "<details" not in form  # no collapsible profile panel (Browse restaurants is its own card)
    assert "profile-panel" not in JS and "profile-panel" not in CSS


def test_options_are_rows_with_food_mark_spice_price_rating_and_eta():
    rows = js_function("optionList")
    for part in ("food-dot ${option.veg_type}", "option.spice_level", "Rs ${option.price}",
                 "★ ${option.rating}", "${option.eta_minutes} min", "option.restaurant_name"):
        assert part in rows
    assert ".food-dot.veg" in CSS and ".food-dot.nonveg" in CSS and ".food-dot.egg" in CSS


def test_the_trace_is_what_genie_did_closed_under_the_message():
    turn = js_function("addGenieTurn")
    assert 'summary.textContent = "What Genie did";' in turn
    assert "trace.open = true" not in JS
    assert "item.append(bubble, trace);" in turn
    assert "What Genie did (${count} tool" in js_function("finishTrace")


def test_confirm_is_the_big_main_action():
    assert ".confirm-row .confirm-order { flex: 1 1 14rem; min-height: 52px;" in CSS


def test_text_only_and_nothing_loaded_from_elsewhere():
    assert "innerHTML" not in JS and "insertAdjacentHTML" not in JS
    assert "http" not in CSS.replace("/static/", "")
    assert "<img" not in HTML


@pytest.fixture
def genie_on_test_server(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()


def test_the_reply_carries_option_details_from_the_search(genie_on_test_server):
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=500))
    user_id = auth.user_id_for(f"Bearer {token}")
    first = asyncio.run(genie.chat(user_id, token, "c1", "food", Script(
        calls(("search_restaurants", {})), says("..."))))
    found = genie.conversations[(user_id, "c1")].found
    ids = list(found)[:2]
    answer = asyncio.run(genie.chat(user_id, token, "c1", "show me", Script(
        calls(("show_options", {"dish_ids": ids})), says("Here."))))
    details = answer["option_details"]
    assert [d["number"] for d in details] == [1, 2]
    for detail, dish_id in zip(details, ids):
        dish = found[dish_id]
        assert detail == {"number": detail["number"], "name": dish["name"],
                          "restaurant_name": dish["restaurant_name"], "price": dish["price"],
                          "veg_type": dish["veg_type"], "spice_level": dish["spice_level"],
                          "rating": dish["rating"], "eta_minutes": dish["eta_minutes"]}
    assert first["option_details"] is None


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_page_script_parses():
    """A syntax error stops the whole script: every button and form would then do nothing."""
    result = subprocess.run(["node", "--check", str(STATIC / "app.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
