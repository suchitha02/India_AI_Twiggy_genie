"""The web page is served, and adding it did not break /api, /mcp or /health."""
import asyncio
from pathlib import Path

import httpx

from app import auth, genie, rules

STATIC = Path(__file__).parent.parent / "app" / "static"


def new_token():
    return auth.create_user(dict(diet="veg", allergens=[], city="Pune", budget=400))


def test_root_serves_the_page(base_url):
    response = httpx.get(f"{base_url}/")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert '<script src="/static/app.js"' in response.text
    # Only our own files may run or load on the page.
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_static_files_are_served(base_url):
    js = httpx.get(f"{base_url}/static/app.js")
    css = httpx.get(f"{base_url}/static/style.css")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert css.status_code == 200 and "css" in css.headers["content-type"]


def test_page_never_writes_html_from_data():
    """All server data goes on the page with textContent, so a dish name cannot inject HTML."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe not in js


def test_options_come_from_the_server_rules(base_url):
    body = httpx.get(f"{base_url}/api/options").json()
    assert body["diets"] == ["veg", "jain", "eggetarian", "nonveg"]
    assert set(body["diets"]) == rules.DIETS and set(body["allergens"]) == rules.ALLERGENS
    assert "Bengaluru" in body["cities"] and body["cities"] == sorted(body["cities"])


def test_logout_ends_the_token(base_url):
    headers = {"Authorization": f"Bearer {new_token()}"}
    assert httpx.get(f"{base_url}/api/profile", headers=headers).status_code == 200
    assert httpx.post(f"{base_url}/api/logout", headers=headers).status_code == 200
    assert httpx.get(f"{base_url}/api/profile", headers=headers).status_code == 401


def test_logout_needs_a_token(base_url):
    assert httpx.post(f"{base_url}/api/logout").status_code == 401


def test_api_and_health_still_work(base_url):
    headers = {"Authorization": f"Bearer {new_token()}"}
    assert httpx.get(f"{base_url}/health").json() == {"ok": True, "database": "ok"}
    assert httpx.get(f"{base_url}/api/cart", headers=headers).status_code == 200
    assert httpx.get(f"{base_url}/api/profile", headers=headers).json()["city"] == "Pune"


def test_mcp_still_works(base_url, monkeypatch):
    assert httpx.post(f"{base_url}/mcp", json={}).status_code == 401
    monkeypatch.setattr(genie, "MCP_URL", f"{base_url}/mcp")
    token = new_token()

    async def tool_names():
        async with genie.mcp_client(token) as client:
            return {t.name for t in (await client.list_tools()).tools}
    assert "search_restaurants" in asyncio.run(tool_names())


def test_fonts_and_their_licences_are_our_own_files(base_url):
    """The CSP allows only our own files, so the fonts must be served by us, with their licence."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for name in ("Anton-Regular", "Barlow-Regular", "Barlow-SemiBold", "Barlow-Bold"):
        assert f"/static/fonts/{name}.ttf" in css
        assert httpx.get(f"{base_url}/static/fonts/{name}.ttf").status_code == 200
    for licence in ("OFL-anton.txt", "OFL-barlow.txt"):
        assert "SIL Open Font License" in (STATIC / "fonts" / licence).read_text(encoding="utf-8")
    assert "https://" not in css and "http://" not in css  # nothing loaded from elsewhere
