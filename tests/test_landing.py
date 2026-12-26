"""The landing page for signed-out visitors, the signed-in home layout, the language picker and
Browse restaurants. The page text may only claim checks that exist in the code."""
import asyncio
from pathlib import Path

import httpx
import pytest

from app import auth, genie
from tests.test_genie import Script, says

STATIC = Path(__file__).parent.parent / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")
LANDING = HTML[HTML.index('<section id="auth"'):HTML.index('<section id="home"')]
HOME = HTML[HTML.index('<section id="home"'):]


# ---------- landing page ----------

def test_hero_and_two_buttons():
    assert "Order food from any AI assistant. <span class=\"highlight\">Safely.</span>" in LANDING
    assert '<button type="button" id="try-genie" class="primary">Try Genie</button>' in LANDING
    assert '<a href="#connect" class="button secondary">Connect your AI</a>' in LANDING
    assert 'id="connect"' in LANDING and 'id="login-form"' in LANDING and 'id="signup-form"' in LANDING


def test_how_it_works_has_three_steps():
    steps = LANDING[LANDING.index('<ol class="steps">'):LANDING.index("</ol>")]
    assert [part.split("</h3>")[0] for part in steps.split("<h3>")[1:]] == ["Tell Genie", "See the preview", "Say yes"]


def test_why_its_safe_lists_only_checks_in_the_code():
    safe = LANDING[LANDING.index('<ul class="safe-list">'):LANDING.index("</ul>", LANDING.index('<ul class="safe-list">'))]
    titles = [part.split("</h3>")[0] for part in safe.split("<h3>")[1:]]
    assert titles == ["Allergens", "Diet", "Closed restaurants", "Preview and confirmation id", "A second yes"]
    # the numbers it states are the ones the code uses
    assert "Rs 2,000" in safe and "10 minutes" in safe and "single use" in safe
    from app import rules, service
    assert service.HIGH_VALUE == 2000 and service.CONFIRM_SECONDS == 10 * 60
    for diet in ("veg", "jain", "eggetarian"):  # real diets in the rules
        assert diet in rules.DIETS


def test_the_connect_box_shows_this_servers_real_address():
    assert '<code id="mcp-url">' in LANDING and '<code id="token-example">' in LANDING
    box = JS[JS.index("function showConnectBox()"):JS.index("\n}\n", JS.index("function showConnectBox()"))]
    assert "window.location.origin" in box and "${origin}/mcp" in box and "${origin}/api/eval/token" in box
    assert ".textContent" in box and "innerHTML" not in JS
    for tool in ("search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                 "place_order", "track_order", "cancel_order"):
        assert tool in LANDING


def test_the_token_example_works(base_url):
    body = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    assert set(httpx.post(f"{base_url}/api/eval/token", json=body).json()) == {"token"}
    assert '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' in JS


def test_try_genie_opens_the_sign_up_form():
    handler = JS[JS.index('$("try-genie").addEventListener'):]
    handler = handler[:handler.index("\n});")]
    assert 'showTab("signup")' in handler and "focus" in handler


# ---------- home ----------

def test_group_block_is_called_group_order():
    assert '<h3 class="group-title">Group order</h3>' in HOME and "With friends" not in HTML


def test_browse_restaurants_is_closed_and_text_only():
    browse = HOME[HOME.index('<details id="browse"'):HOME.index("</details>", HOME.index('<details id="browse"'))]
    assert " open" not in browse.split(">")[0] and "<h2>Browse restaurants</h2>" in browse
    row = JS[JS.index("function browseRow("):JS.index("\n}\n", JS.index("function browseRow("))]
    assert "textContent" in row and 'api("GET", "/api/restaurants")' in JS


def test_the_chat_input_stays_on_screen():
    assert "max-height: max(14rem, calc(100vh - 19rem));" in CSS  # the log scrolls, the input stays


# ---------- language picker ----------

def test_the_picker_has_three_choices_and_english_first():
    picker = HOME[HOME.index('<select id="language-pick">'):HOME.index("</select>", HOME.index('<select id="language-pick">'))]
    assert picker.index('value="english" selected') < picker.index('value="hinglish"') < picker.index('value="hindi"')


def test_chips_change_with_the_picker_and_still_hit_code_paths():
    assert '"Kuch teekha 300 ke andar", "Halka lunch, 30 minute mein", "Aaj kya khaun?"' in JS
    assert genie.stated_limit("Kuch teekha 300 ke andar") == 300  # the stated limit still works
    assert genie.asks_for_suggestions("Aaj kya khaun?")  # code answers it, like the English chip
    assert genie.stated_limit("Halka lunch, 30 minute mein") is None  # 30 minutes is not a limit
    for chip in ("Kuch teekha 300 ke andar", "Halka lunch, 30 minute mein", "Aaj kya khaun?"):
        assert genie.reply_language(chip) == "hinglish"


def test_the_page_sends_the_reply_preference():
    assert "language: replyLanguage()" in JS
    assert 'return language() === "english" ? "english" : "hinglish";' in JS  # Hindi replies are Hinglish


@pytest.fixture
def who(base_url, monkeypatch):
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    genie.conversations.clear()
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000))
    return auth.user_id_for(f"Bearer {token}"), token


def note(who, text, language=None):
    seen = []

    async def model(system, messages, tools):
        seen.append(messages[-1]["text"])
        return {"text": "OK.", "tool_calls": [], "raw": None, "usage": {}, "provider": "test"}
    asyncio.run(genie.chat(who[0], who[1], "c1", text, model, language=language))
    return seen[-1].rsplit(" [", 1)[1]


def test_the_picker_decides_while_nothing_clear_was_said(who):
    assert note(who, "yes", "hinglish").startswith("Reply in Hinglish")


def test_a_clear_message_beats_the_picker(who):
    assert note(who, "something spicy under 300", "hinglish") == "Reply in English.]"
    assert note(who, "kuch teekha", "english").startswith("Reply in Hinglish")


def test_after_a_clear_message_yes_keeps_the_chats_language(who):
    note(who, "kuch teekha 250 ke andar", "english")
    assert note(who, "yes", "english").startswith("Reply in Hinglish")


def test_the_chat_route_accepts_only_known_languages(base_url, who):
    headers = {"Authorization": f"Bearer {who[1]}"}
    bad = httpx.post(f"{base_url}/api/genie/chat", headers=headers,
                     json={"conversation_id": "x", "message": "hi", "language": "klingon"})
    assert bad.status_code == 422
    old_client = httpx.post(f"{base_url}/api/genie/chat", headers=headers, json={"conversation_id": "x"})
    assert old_client.status_code == 422  # message is still required; language stays optional


def test_browse_list_reloads_after_a_profile_change():
    # Changing the city (or diet, allergies) while Browse is open must not leave the old list.
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    show = app[app.index("function showProfile(profile) {"):]
    assert show.index("loadBrowse();") < show.index("\n}")
    assert '$("browse").addEventListener("toggle", loadBrowse);' in app
    load = app[app.index("async function loadBrowse() {"):]
    assert load.index('if (!$("browse").open) return;') < load.index('api("GET", "/api/restaurants")')
