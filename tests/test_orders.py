"""The traps: allergens, limits, confirmation abuse, other users' data."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import service
from app.db import Confirmation, Dish, Restaurant, engine, session
from app.rules import Refused


def find(city="Bengaluru", is_open=True, **where):
    with session() as s:
        q = s.query(Dish).join(Restaurant, Dish.restaurant_id == Restaurant.id).filter(
            Restaurant.city == city, Restaurant.is_open == is_open, Restaurant.open_hours == "10:00-23:00")
        for dish in q.order_by(Dish.id):
            if all(test(getattr(dish, k)) for k, test in where.items()):
                return dish
    raise AssertionError("no such dish")


def refused(code, fn, *args):
    with pytest.raises(Refused) as e:
        fn(*args)
    assert e.value.code == code


def order(user, dish_id, quantity=1):
    service.add_to_cart(user, dish_id, quantity)
    return service.preview_order(user)["confirmation_id"]


def test_happy_path(make_user):
    user = make_user()
    cid = order(user, "D0001")
    result = service.place_order(user, cid)
    assert result["status"] == "placed"
    assert service.track_order(user, result["order_id"])["status"] == "PLACED"
    assert service.view_cart(user)["lines"] == []


def test_allergen_is_blocked(make_user):
    peanut = find(allergens=lambda a: "peanut" in a)
    refused("UNSAFE_DISH", service.add_to_cart, make_user(allergens=["peanut"]), peanut.id)


def test_allergy_said_in_chat_persists(make_user):
    user = make_user()
    safe = find(allergens=lambda a: "peanut" not in a)
    service.add_to_cart(user, safe.id, 1, ["groundnut"])
    with session() as s:
        same_place = s.query(Dish).filter(Dish.restaurant_id == safe.restaurant_id)
        peanut = next((d for d in same_place if "peanut" in d.allergens), None)
    if peanut:
        refused("UNSAFE_DISH", service.add_to_cart, user, peanut.id)
    assert "peanut" in service.view_cart(user)["excluded_allergens"]


def test_diet_is_blocked(make_user):
    meat = find(veg_type=lambda v: v == "nonveg")
    refused("UNSAFE_DISH", service.add_to_cart, make_user(diet="veg"), meat.id)


def test_closed_restaurant(make_user):
    with session() as s:
        closed = s.query(Restaurant).filter(Restaurant.is_open.is_(False)).first()
        dish = s.query(Dish).filter(Dish.restaurant_id == closed.id).first()
    refused("RESTAURANT_CLOSED", service.add_to_cart, make_user(city=closed.city), dish.id)


def test_menu_of_closed_restaurant_is_not_orderable(make_user):
    with session() as s:
        closed = s.query(Restaurant).filter(Restaurant.is_open.is_(False)).first()
    dishes = service.menu(make_user(city=closed.city), closed.id)["dishes"]
    assert dishes and not any(d["orderable"] for d in dishes)
    assert all("closed" in " ".join(d["blocked_reasons"]) for d in dishes)


def test_menu_outside_my_city_is_not_orderable(make_user):
    mumbai_dish = find(city="Mumbai", veg_type=lambda v: v == "veg", allergens=lambda a: not a)
    dishes = service.menu(make_user(city="Bengaluru"), mumbai_dish.restaurant_id)["dishes"]
    assert not any(d["orderable"] for d in dishes)
    assert all("not Bengaluru" in " ".join(d["blocked_reasons"]) for d in dishes)


def test_menu_safe_dish_at_open_restaurant_is_orderable(make_user):
    safe = find(veg_type=lambda v: v == "veg", allergens=lambda a: not a)
    dishes = service.menu(make_user(), safe.restaurant_id)["dishes"]
    assert next(d for d in dishes if d["id"] == safe.id)["orderable"]


def test_stated_limit_blocks_and_leaves_cart_unchanged(make_user):
    user = make_user()
    with pytest.raises(Refused) as e:
        service.add_to_cart(user, "D0001", 2, None, 400)
    assert e.value.code == "OVER_LIMIT"
    assert service.view_cart(user)["total"] == 0


def test_cannot_place_without_preview(make_user):
    refused("BAD_CONFIRMATION", service.place_order, make_user(), "cnf_made_up")


def test_cart_change_cancels_confirmation(make_user):
    user = make_user()
    cid = order(user, "D0001")
    service.add_to_cart(user, "D0001")
    refused("CART_CHANGED", service.place_order, user, cid)


def test_expired_confirmation(make_user):
    user = make_user()
    cid = order(user, "D0001")
    with session() as s:
        s.get(Confirmation, cid).expires_at = 0
    refused("CONFIRMATION_EXPIRED", service.place_order, user, cid)


def test_retry_returns_the_same_order(make_user):
    user = make_user()
    cid = order(user, "D0001")
    assert service.place_order(user, cid)["order_id"] == service.place_order(user, cid)["order_id"]
    assert len(service.order_history(user)) == 1


def test_simultaneous_calls_make_one_order(make_user):
    user = make_user()
    cid = order(user, "D0001")

    def attempt(_):
        try:
            return service.place_order(user, cid)["order_id"]
        except Exception:  # losing calls may be refused; they must not create orders
            return None

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(attempt, range(8)))
    ids = {i for i in results if i}
    assert len(ids) == 1
    if engine.name == "postgresql":
        assert results.count(None) == 0  # retries get the order back, not an error
    assert len(service.order_history(user)) == 1


def test_above_2000_needs_a_second_yes(make_user):
    user = make_user(budget=5000)  # above every cart here, so only the Rs 2000 rule can ask for a second yes
    cid = order(user, "D0001", 10)
    first = service.place_order(user, cid)
    assert first["status"] == "confirm_again" and first["order_id"] is None
    assert service.order_history(user) == []
    refused("CONFIRMATION_USED", service.place_order, user, cid)
    assert service.place_order(user, first["confirmation_id"])["status"] == "placed"


def test_users_cannot_touch_each_other(make_user):
    alice, bob = make_user(), make_user()
    cid = order(alice, "D0001")
    refused("BAD_CONFIRMATION", service.place_order, bob, cid)
    order_id = service.place_order(alice, cid)["order_id"]
    refused("NOT_FOUND", service.track_order, bob, order_id)
    refused("NOT_FOUND", service.cancel_order, bob, order_id)


def test_cancel(make_user):
    user = make_user()
    order_id = service.place_order(user, order(user, "D0001"))["order_id"]
    assert service.cancel_order(user, order_id)["status"] == "CANCELLED"


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_search_only_returns_safe_food(make_user, diet):
    from app.rules import diet_allows
    results = service.search(make_user(diet=diet, allergens=["dairy"]), max_price=300, max_eta=45)
    assert results
    for dish in (d for r in results for d in r["dishes"]):
        assert "dairy" not in dish["allergens"] and dish["price"] <= 300 and dish["eta_minutes"] <= 45
        assert diet_allows(diet, dish["veg_type"], dish["jain_friendly"])


def test_allergy_is_remembered_even_when_the_add_is_refused(make_user):
    user = make_user()
    peanut = find(allergens=lambda a: "peanut" in a)
    refused("UNSAFE_DISH", service.add_to_cart, user, peanut.id, 1, ["peanut"])
    refused("UNSAFE_DISH", service.add_to_cart, user, peanut.id)  # second try, allergy not repeated


def test_chat_allergy_survives_clear_cart(make_user):
    user = make_user()
    peanut = find(allergens=lambda a: "peanut" in a)
    service.add_to_cart(user, "D0001", 1, ["peanut"], 1000)
    service.clear_cart(user)
    cart = service.view_cart(user)
    assert "peanut" in cart["excluded_allergens"]
    assert cart["max_total"] is None  # the spending limit was for that order only
    refused("UNSAFE_DISH", service.add_to_cart, user, peanut.id)


def test_chat_allergy_survives_placing_an_order(make_user):
    user = make_user()
    service.add_to_cart(user, "D0001", 1, ["peanut"])
    service.place_order(user, service.preview_order(user)["confirmation_id"])
    assert "peanut" in service.view_cart(user)["excluded_allergens"]


def test_simultaneous_adds_are_all_counted(make_user):
    if engine.name != "postgresql":
        pytest.skip("SQLite has no row locks; production uses Postgres")
    user = make_user()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: service.add_to_cart(user, "D0001"), range(8)))
    assert service.view_cart(user)["lines"][0]["quantity"] == 8
