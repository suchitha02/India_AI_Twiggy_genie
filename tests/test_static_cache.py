"""After a deploy the browser must not keep an old style.css or app.js: the live page once showed
the new HTML with an old stylesheet (a blank mic button). Static files and pages say no-cache,
and an unchanged file is answered with a short 304."""
import httpx
import pytest


@pytest.mark.parametrize("path", ["/static/style.css", "/static/app.js", "/static/voice.js",
                                  "/static/group.js", "/", "/group/abc"])
def test_pages_and_static_files_say_no_cache(base_url, path):
    response = httpx.get(f"{base_url}{path}")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"


def test_an_unchanged_file_gets_a_304(base_url):
    first = httpx.get(f"{base_url}/static/style.css")
    again = httpx.get(f"{base_url}/static/style.css", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_api_answers_are_not_changed(base_url):
    assert "cache-control" not in httpx.post(f"{base_url}/api/eval/token", json={}).headers
