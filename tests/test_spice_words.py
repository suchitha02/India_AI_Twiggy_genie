"""24 Dec: "Something spicy under Rs 300" found nothing, though Bengaluru had 51 spicy veg dishes
under Rs 300. The search text matches names only, and no name says "spicy". Now spice words in
the text become a spice filter, in the shared search behind REST, MCP and Genie."""
import asyncio

import httpx
import pytest

from app import auth, genie, mcp_server, rules, service


@pytest.fixture
def user_id():
    token = auth.create_user(dict(diet="veg", allergens=["shellfish"], city="Bengaluru", budget=10000))
    return auth.user_id_for(f"Bearer {token}")


def dishes(results):
    return [d for r in results for d in r["dishes"]]


def ids(results):
    return [(r["id"], [d["id"] for d in r["dishes"]]) for r in results]


# ---------- the parser ----------

@pytest.mark.parametrize("query,expected", [
    ("spicy", ("", 3, None)),
    ("Spicy", ("", 3, None)),
    ("spicy paneer", ("paneer", 3, None)),
    ("something spicy", ("something", 3, None)),
    ("very spicy biryani", ("biryani", 3, None)),
    ("extra spicy", ("", 3, None)),
    ("hot", ("", 3, None)),
    ("fiery noodles", ("noodles", 3, None)),
    ("mild", ("", None, 2)),
    ("mild curry", ("curry", None, 2)),
    ("not spicy", ("", None, 2)),
    ("non-spicy dosa", ("dosa", None, 2)),
    ("paneer tikka", ("paneer tikka", None, None)),
    ("", ("", None, None)),
    ("hotel special", ("hotel special", None, None)),  # whole words only
])
def test_spice_words_are_read_from_the_text(query, expected):
    assert rules.spice_from_query(query) == expected


# ---------- the search ----------

def test_spicy_alone_is_a_spice_filter_not_a_word(user_id):
    assert service.search(user_id, query="spicy") == service.search(user_id, min_spice=3)
    found = dishes(service.search(user_id, query="spicy", max_price=300, limit=100))
    assert found and all(d["spice_level"] >= 3 and d["price"] <= 300 for d in found)


def test_spicy_paneer_keeps_paneer_as_the_text(user_id):
    assert service.search(user_id, query="spicy paneer") == service.search(user_id, query="paneer", min_spice=3)
    found = dishes(service.search(user_id, query="spicy paneer", limit=100))
    assert found and all(d["spice_level"] >= 3 and "paneer" in d["name"].lower() for d in found)


def test_mild_is_a_max_spice_filter(user_id):
    assert service.search(user_id, query="mild") == service.search(user_id, max_spice=2)
    found = dishes(service.search(user_id, query="mild", limit=100))
    assert found and all(d["spice_level"] <= 2 for d in found)


def test_a_spice_filter_from_the_caller_wins_and_the_words_still_go(user_id):
    assert service.search(user_id, query="spicy", min_spice=5) == service.search(user_id, min_spice=5)
    assert service.search(user_id, query="mild paneer", min_spice=1) == \
        service.search(user_id, query="paneer", min_spice=1)
    assert service.search(user_id, query="spicy", max_spice=1) == service.search(user_id, max_spice=1)


@pytest.mark.parametrize("query", ["paneer", "dosa masala", "biryani", "no such dish", ""])
def test_a_query_without_spice_words_is_unchanged(user_id, monkeypatch, query):
    """Same results as the old matching, which used the text as it was."""
    before = ids(service.search(user_id, query=query, limit=100))
    monkeypatch.setattr(rules, "spice_from_query", lambda q: (q, None, None))  # the old behaviour
    assert ids(service.search(user_id, query=query, limit=100)) == before


def test_rest_and_mcp_use_the_same_search(base_url):
    token = auth.create_user(dict(diet="veg", allergens=["shellfish"], city="Bengaluru", budget=10000))
    user = auth.user_id_for(f"Bearer {token}")
    rest = httpx.get(f"{base_url}/api/restaurants", params={"query": "spicy"},
                     headers={"Authorization": f"Bearer {token}"}).json()
    assert rest == service.search(user, min_spice=3) and rest


# ---------- what the model is told ----------

def test_the_tool_and_prompt_say_spice_is_a_filter():
    tools = {t.name: t for t in asyncio.run(mcp_server.mcp.list_tools())}
    description = tools["search_restaurants"].description
    assert "`query` is only for words in dish or restaurant names" in description
    assert 'Spiciness is a filter, not a search word: for "spicy" use min_spice' in " ".join(description.split())
    assert "The query is only for dish or restaurant names. Spiciness is a filter, not a search word" in genie.SYSTEM
    assert 'for "spicy" pass min_spice 3, for "mild" pass max_spice 2.' in genie.SYSTEM
