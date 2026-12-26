"""Group orders from a shared link. Guests (no account) add dishes checked against their own
diet and allergies; only the host imports them into their cart, where every normal check runs
with the host's profile; preview, the yes and place_order are unchanged."""
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

import httpx
import pytest

from app import auth, main, rules, service
from app.db import Group, session

STATIC = Path(__file__).parent.parent / "app" / "static"


def new_user(**profile):
    fields = dict(diet="nonveg", allergens=[], city="Bengaluru", budget=5000) | profile
    token = auth.create_user(fields)
    return auth.user_id_for(f"Bearer {token}"), token


def a_restaurant(user_id, keep=lambda d: True):
    """An open restaurant near the user with at least one dish that passes `keep`."""
    for restaurant in service.search(user_id, limit=100):
        menu = service.menu(user_id, restaurant["id"])
        dishes = [d for d in menu["dishes"] if keep(d)]
        if dishes:
            return restaurant["id"], dishes
    raise AssertionError("no restaurant")


def started(keep=lambda d: True, **profile):
    host, token = new_user(**profile)
    restaurant_id, dishes = a_restaurant(host, keep)
    group = service.start_group(host, restaurant_id)
    return host, token, group, dishes


def guest(code, **profile):
    return service.join_group(code, profile.pop("name", "Asha"), **profile)["guest_token"]


def refused(call, *args, **kwargs):
    with pytest.raises(rules.Refused) as error:
        call(*args, **kwargs)
    return error.value


# ---------- starting ----------

def test_a_group_has_an_unguessable_code_a_link_and_two_hours():
    _, _, group, _ = started()
    assert len(group["code"]) >= 20 and group["link"] == f"/group/{group['code']}"
    assert 7100 < group["expires_in_seconds"] <= 7200
    assert group["items"] == [] and set(group["restaurant"]) == {"name", "open_now", "open_hours"}


def test_the_carts_restaurant_is_used_when_there_is_one():
    host, _ = new_user()
    restaurant_id, dishes = a_restaurant(host)
    service.add_to_cart(host, dishes[0]["id"])
    other_id, _ = a_restaurant(host, keep=lambda d: d["id"] not in {x["id"] for x in dishes})
    group = service.start_group(host, other_id)
    with session() as s:
        assert s.get(Group, group["code"]).restaurant_id == restaurant_id


def test_a_closed_restaurant_cannot_take_a_group_order(monkeypatch):
    host, _ = new_user()
    restaurant_id, _ = a_restaurant(host)
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: False)
    assert refused(service.start_group, host, restaurant_id).code == "RESTAURANT_CLOSED"


def test_a_restaurant_in_another_city_is_refused():
    host, _ = new_user()
    far, _ = new_user(city="Delhi")
    restaurant_id, _ = a_restaurant(far)
    assert refused(service.start_group, host, restaurant_id).code == "OUT_OF_AREA"


# ---------- guests ----------

def test_guests_join_with_a_name_and_fail_closed_on_unknown_words():
    _, _, group, _ = started()
    assert refused(service.join_group, group["code"], "  ").code == "BAD_NAME"
    assert refused(service.join_group, group["code"], "Ravi", allergens=["mirchi"]).code == "UNKNOWN_ALLERGEN"
    assert refused(service.join_group, group["code"], "Ravi", diet="fruit").code == "UNKNOWN_DIET"
    joined = service.join_group(group["code"], "Ravi", diet="shakahari", allergens=["moongphali"])
    assert joined["diet"] == "veg" and joined["allergens"] == ["peanut"]


def test_the_guest_menu_is_filtered_by_their_diet_and_allergies():
    _, _, group, _ = started()
    token = guest(group["code"], diet="veg", allergens=["dairy"])
    for dish in service.group_menu(group["code"], token)["dishes"]:
        assert dish["veg_type"] == "veg" and "dairy" not in dish["allergens"]


def test_a_guest_cannot_add_a_dish_against_their_allergy_or_diet():
    _, _, group, dishes = started(keep=lambda d: "dairy" in d["allergens"] and d["veg_type"] == "nonveg")
    allergic = guest(group["code"], name="Meera", allergens=["dairy"])
    vegetarian = guest(group["code"], name="Arjun", diet="veg")
    assert "contains dairy" in refused(service.add_group_item, group["code"], allergic, dishes[0]["id"]).message
    assert refused(service.add_group_item, group["code"], vegetarian, dishes[0]["id"]).code == "UNSAFE_DISH"
    assert service.group_view(group["code"])["items"] == []


def test_a_guest_adds_items_that_show_with_their_name():
    _, _, group, dishes = started()
    token = guest(group["code"], name="Asha")
    view = service.add_group_item(group["code"], token, dishes[0]["id"], 2)
    assert view["items"][0] | {"id": 0} == {"id": 0, "guest": "Asha", "mine": True, "dish_id": dishes[0]["id"],
                                           "name": dishes[0]["name"], "price": dishes[0]["price"], "quantity": 2,
                                           "line_total": 2 * dishes[0]["price"]}
    assert service.group_view(group["code"])["items"][0]["mine"] is False  # not mine without the token


def test_only_dishes_of_the_groups_restaurant_and_sane_quantities():
    host, _, group, dishes = started()
    token = guest(group["code"])
    other = next(d for r in service.search(host, limit=100) for d in r["dishes"]
                 if d["id"] not in {x["id"] for x in dishes})
    assert refused(service.add_group_item, group["code"], token, other["id"]).code == "NOT_FOUND"
    assert refused(service.add_group_item, group["code"], token, dishes[0]["id"], 0).code == "BAD_QUANTITY"
    assert refused(service.add_group_item, group["code"], token, dishes[0]["id"], 51).code == "BAD_QUANTITY"
    assert refused(service.add_group_item, group["code"], "made-up", dishes[0]["id"]).code == "NOT_A_GUEST"


def test_a_guest_token_only_works_in_its_own_group():
    _, _, first, dishes = started()
    _, _, second, _ = started()
    token = guest(first["code"])
    assert refused(service.add_group_item, second["code"], token, dishes[0]["id"]).code == "NOT_A_GUEST"


def test_the_restaurant_closing_stops_guests_and_the_import(monkeypatch):
    host, _, group, dishes = started()
    token = guest(group["code"])
    service.add_group_item(group["code"], token, dishes[0]["id"])
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: False)
    assert refused(service.add_group_item, group["code"], token, dishes[0]["id"]).code == "RESTAURANT_CLOSED"
    result = service.import_group(host, group["code"])
    assert result["added"] == [] and result["refused"][0]["code"] == "RESTAURANT_CLOSED"


def test_removing_the_host_any_item_a_guest_only_their_own():
    host, _, group, dishes = started()
    asha, ravi = guest(group["code"], name="Asha"), guest(group["code"], name="Ravi")
    first = service.add_group_item(group["code"], asha, dishes[0]["id"])["items"][0]["id"]
    second = service.add_group_item(group["code"], asha, dishes[0]["id"])["items"][1]["id"]
    assert refused(service.remove_group_item, group["code"], first, guest_token=ravi).code == "NOT_A_GUEST"
    service.remove_group_item(group["code"], first, guest_token=asha)
    other, _ = new_user()
    assert refused(service.remove_group_item, group["code"], second, host_id=other).code == "NOT_A_GUEST"
    assert service.remove_group_item(group["code"], second, host_id=host)["items"] == []


# ---------- expiry ----------

def test_an_expired_code_is_refused_everywhere():
    host, _, group, dishes = started()
    token = guest(group["code"])
    with session() as s:
        s.get(Group, group["code"]).expires_at = 0
    code = group["code"]
    for call, args in [(service.group_view, (code,)), (service.join_group, (code, "Late")),
                       (service.group_menu, (code, token)), (service.add_group_item, (code, token, dishes[0]["id"])),
                       (service.import_group, (host, code))]:
        assert refused(call, *args).code == "GROUP_EXPIRED"


def test_an_unknown_code_and_another_hosts_group_look_the_same():
    host, _, group, _ = started()
    other, _ = new_user()
    assert refused(service.group_view, "nope").code == "GROUP_NOT_FOUND"
    assert refused(service.import_group, other, group["code"]).code == "GROUP_NOT_FOUND"
    assert refused(service.group_view, group["code"], host_id=other).code == "GROUP_NOT_FOUND"


# ---------- import into the host's cart ----------

def test_items_import_into_the_hosts_cart_and_the_normal_order_flow_follows():
    host, _, group, dishes = started()
    asha, ravi = guest(group["code"], name="Asha"), guest(group["code"], name="Ravi")
    service.add_group_item(group["code"], asha, dishes[0]["id"], 2)
    service.add_group_item(group["code"], ravi, dishes[0]["id"], 1)
    result = service.import_group(host, group["code"])
    assert [a["guest"] for a in result["added"]] == ["Asha", "Ravi"] and result["refused"] == []
    assert result["cart"]["lines"][0]["quantity"] == 3
    assert service.group_view(group["code"])["items"] == []  # imported items leave the list
    assert service.import_group(host, group["code"])["added"] == []  # nothing is added twice
    preview = service.preview_order(host)
    assert {c["check"] for c in preview["safety_checks"]} >= {"allergens", "diet", "limit"}
    assert service.place_order(host, preview["confirmation_id"])["status"] == "placed"


def test_the_hosts_allergy_and_diet_apply_to_guest_items():
    host, _, group, dishes = started(keep=lambda d: "dairy" in d["allergens"])
    token = guest(group["code"])
    service.add_group_item(group["code"], token, dishes[0]["id"])
    p = service.get_profile(host)
    service.update_profile(host, p["diet"], ["dairy"], p["city"], p["budget"], p["address"])
    result = service.import_group(host, group["code"])
    assert result["added"] == [] and result["refused"][0]["code"] == "UNSAFE_DISH"
    assert len(service.group_view(group["code"])["items"]) == 1  # kept, so the host can remove it
    assert service.view_cart(host)["lines"] == []


def test_a_guests_allergy_is_applied_to_their_items_at_import():
    host, _, group, dishes = started(keep=lambda d: "dairy" in d["allergens"])
    token = guest(group["code"], name="Meera")
    service.add_group_item(group["code"], token, dishes[0]["id"])
    with session() as s:  # the guest's allergy recorded after the item was added
        from app.db import GroupGuest
        s.get(GroupGuest, token).allergens = ["dairy"]
    result = service.import_group(host, group["code"])
    assert result["added"] == [] and "for Meera" in result["refused"][0]["why"]


def test_a_stale_preview_cannot_be_placed_after_an_import():
    host, _, group, dishes = started()
    service.add_to_cart(host, dishes[0]["id"])
    old = service.preview_order(host)
    token = guest(group["code"])
    service.add_group_item(group["code"], token, dishes[0]["id"])
    service.import_group(host, group["code"])
    assert refused(service.place_order, host, old["confirmation_id"]).code == "CART_CHANGED"
    assert service.order_history(host) == []
    fresh = service.preview_order(host)
    assert fresh["lines"][0]["quantity"] == 2
    assert service.place_order(host, fresh["confirmation_id"])["status"] == "placed"


def test_the_stated_limit_and_the_second_yes_still_apply():
    host, _, group, dishes = started(keep=lambda d: d["price"] >= 150, budget=200)
    service._remember_limits(host, None, 1000)
    token = guest(group["code"])
    service.add_group_item(group["code"], token, dishes[0]["id"], 2)  # above the budget, under the limit
    service.import_group(host, group["code"])
    preview = service.preview_order(host)
    assert preview["needs_second_confirmation"]
    assert service.place_order(host, preview["confirmation_id"])["status"] == "confirm_again"
    service.add_group_item(group["code"], token, dishes[0]["id"], 10)
    assert service.import_group(host, group["code"])["refused"][0]["code"] == "OVER_LIMIT"


# ---------- over HTTP: guests reach only group routes ----------

PUBLIC = {"/", "/health", "/api/options", "/api/signup", "/api/login", "/api/eval/token", "/group/{code}"}


def test_a_guest_token_opens_no_route_outside_the_group_routes(base_url):
    _, _, group, _ = started()
    token = guest(group["code"])
    checked = 0
    for route in main.app.routes:
        path = getattr(route, "path", "")
        if (not hasattr(route, "methods") or path in PUBLIC or path.startswith("/api/groups")
                or path.startswith(("/static", "/docs", "/redoc", "/openapi"))):
            continue
        url = base_url + path.replace("{order_id}", "TW1").replace("{restaurant_id}", "R001") \
            .replace("{dish_id}", "D0001").replace("{name}", "dairy")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            for headers in ({"X-Guest-Token": token}, {"Authorization": f"Bearer {token}"}):
                response = httpx.request(method, url, headers=headers, json={})
                assert response.status_code == 401, (method, path, response.status_code)
                checked += 1
    response = httpx.post(f"{base_url}/mcp", headers={"Authorization": f"Bearer {token}"}, json={})
    assert response.status_code == 401
    assert checked > 30


def test_the_host_routes_need_the_host(base_url):
    _, _, group, _ = started()
    token = guest(group["code"])
    for method, path in [("POST", "/api/groups"), ("GET", f"/api/groups/{group['code']}/host"),
                         ("POST", f"/api/groups/{group['code']}/import")]:
        response = httpx.request(method, base_url + path, headers={"X-Guest-Token": token,
                                                                   "Authorization": f"Bearer {token}"}, json={})
        assert response.status_code == 401


def test_the_public_view_has_no_user_data(base_url):
    host, _, group, dishes = started()
    token = guest(group["code"], name="Asha")
    service.add_group_item(group["code"], token, dishes[0]["id"])
    body = httpx.get(f"{base_url}/api/groups/{group['code']}").json()
    assert set(body) == {"code", "link", "restaurant", "expires_in_seconds", "items", "total"}
    assert set(body["items"][0]) == {"id", "guest", "mine", "dish_id", "name", "price", "quantity", "line_total"}
    text = str(body)
    profile = service.get_profile(host)
    assert profile["address"] not in text and str(host) != body["code"]


def test_http_statuses(base_url):
    host, token, group, dishes = started()
    assert httpx.get(f"{base_url}/api/groups/not-a-code").status_code == 404
    joined = httpx.post(f"{base_url}/api/groups/{group['code']}/join", json={"name": "Asha"})
    guest_token = joined.json()["guest_token"]
    added = httpx.post(f"{base_url}/api/groups/{group['code']}/items", json={"dish_id": dishes[0]["id"]},
                       headers={"X-Guest-Token": guest_token})
    assert added.status_code == 200 and added.json()["items"][0]["mine"] is True
    assert httpx.post(f"{base_url}/api/groups/{group['code']}/items", json={"dish_id": dishes[0]["id"]}).status_code == 403
    imported = httpx.post(f"{base_url}/api/groups/{group['code']}/import", headers={"Authorization": f"Bearer {token}"})
    assert imported.status_code == 200 and imported.json()["added"]
    with session() as s:
        s.get(Group, group["code"]).expires_at = 0
    assert httpx.get(f"{base_url}/api/groups/{group['code']}").status_code == 410


def test_group_routes_are_rate_limited(base_url, monkeypatch):
    monkeypatch.setattr(main, "group_recent", defaultdict(main.deque))
    monkeypatch.setattr(main, "GROUP_LIMIT", 5)
    statuses = [httpx.get(f"{base_url}/api/groups/guessing-{i}").status_code for i in range(7)]
    assert statuses[:5] == [404] * 5 and statuses[5:] == [429, 429]


def test_there_is_no_group_route_to_preview_confirm_or_place():
    paths = {getattr(r, "path", "") for r in main.app.routes if getattr(r, "path", "").startswith("/api/groups")}
    assert paths == {"/api/groups", "/api/groups/{code}", "/api/groups/{code}/host", "/api/groups/{code}/import",
                     "/api/groups/{code}/join", "/api/groups/{code}/menu", "/api/groups/{code}/items",
                     "/api/groups/{code}/items/{item_id}"}


# ---------- the pages ----------

def test_the_guest_page_is_served_with_the_page_headers(base_url):
    response = httpx.get(f"{base_url}/group/anything")
    assert response.status_code == 200 and "group.js" in response.text
    assert response.headers["content-security-policy"].startswith("default-src 'self'")


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("name", ["group.js", "group-host.js"])
def test_the_group_scripts_parse_and_use_text_only(name):
    result = subprocess.run(["node", "--check", str(STATIC / name)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    script = (STATIC / name).read_text(encoding="utf-8")
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script


def test_the_guest_page_has_no_place_or_confirm_control():
    page = (STATIC / "group.html").read_text(encoding="utf-8") + (STATIC / "group.js").read_text(encoding="utf-8")
    for forbidden in ("/api/orders", "/api/genie", "/api/cart", "/import", "confirm-order", "Authorization"):
        assert forbidden not in page, forbidden


def test_group_pages_line_up_and_say_empty_states_plainly():
    guest = (STATIC / "group.js").read_text(encoding="utf-8")
    host = (STATIC / "group-host.js").read_text(encoding="utf-8")
    page = (STATIC / "group.html").read_text(encoding="utf-8")
    # allergy chips: the visible chip is a span next to the hidden checkbox, as on the main page
    assert "label.append(box, chip);" in guest
    # list rows: text on the left, Remove on the right; quantity and Add kept together
    assert 'row.className = "group-row";' in guest and 'row.className = "group-row";' in host
    assert 'controls.className = "group-add";' in guest
    # "Nothing added yet." is plain text, the total uses the cart's style
    assert '$("group-total").className = group.items.length ? "cart-total" : "muted";' in guest
    # an empty menu says so inside the menu card
    assert 'id="menu-empty"' in page and '$("menu-empty").hidden = menu.dishes.length > 0;' in guest
    assert "item(s)" not in guest + host
