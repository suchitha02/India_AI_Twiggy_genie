"""The rate limit must not be reset by a client that makes up its own X-Forwarded-For."""
from collections import defaultdict
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from app import main


def request(forwarded=None, host="203.0.113.9"):
    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return NS(headers=headers, client=NS(host=host))


@pytest.fixture(autouse=True)
def fresh_counts(monkeypatch):
    monkeypatch.setattr(main, "recent", defaultdict(main.deque))


def hit_limit_with(make_request):
    """Make 60 allowed requests, then check the 61st is refused."""
    for i in range(60):
        main.rate_limit(make_request(i))
    with pytest.raises(HTTPException) as e:
        main.rate_limit(make_request(60))
    assert e.value.status_code == 429


def test_without_proxy_a_fake_header_is_ignored(monkeypatch):
    monkeypatch.setattr(main, "TRUST_PROXY", False)
    assert main.client_ip(request("1.1.1.1")) == "203.0.113.9"
    hit_limit_with(lambda i: request(f"10.0.0.{i}"))  # a new fake address every time


def test_behind_proxy_the_last_entry_is_used(monkeypatch):
    monkeypatch.setattr(main, "TRUST_PROXY", True)
    # The client wrote "fake-N"; our proxy appended the real address at the end.
    assert main.client_ip(request("1.1.1.1, 198.51.100.7")) == "198.51.100.7"
    hit_limit_with(lambda i: request(f"fake-{i}, 198.51.100.7", host="10.0.0.1"))
    main.rate_limit(request("198.51.100.8", host="10.0.0.1"))  # another real client is not blocked


def test_behind_proxy_without_header_uses_the_connection(monkeypatch):
    monkeypatch.setattr(main, "TRUST_PROXY", True)
    assert main.client_ip(request()) == "203.0.113.9"


def test_missing_client_does_not_crash(monkeypatch):
    monkeypatch.setattr(main, "TRUST_PROXY", False)
    assert main.client_ip(NS(headers={}, client=None)) == "unknown"
