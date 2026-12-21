from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from app import rules


def dish(veg_type="veg", jain=False, allergens=()):
    return NS(veg_type=veg_type, jain_friendly=jain, allergens=list(allergens))


@pytest.mark.parametrize("diet,veg_type,jain,ok", [
    ("veg", "veg", False, True), ("veg", "egg", False, False), ("veg", "nonveg", False, False),
    ("jain", "veg", True, True), ("jain", "veg", False, False),
    ("eggetarian", "egg", False, True), ("eggetarian", "nonveg", False, False),
    ("nonveg", "nonveg", False, True),
])
def test_diet(diet, veg_type, jain, ok):
    assert rules.diet_allows(diet, veg_type, jain) is ok


def test_allergen_synonyms():
    assert rules.normalise_allergens(["Groundnut", "milk", "nuts"]) == ["dairy", "peanut", "tree_nut"]


def test_unknown_allergen_is_refused():
    with pytest.raises(rules.Refused):
        rules.normalise_allergens(["kiwi"])


def test_egg_dish_counts_as_egg_even_if_not_listed():
    assert rules.dish_problems(dish("egg"), "nonveg", ["egg"])


@pytest.mark.parametrize("hour,open_", [(19, True), (1, True), (3, False), (12, False)])
def test_overnight_hours(hour, open_):
    restaurant = NS(is_open=True, open_hours="18:00-02:00")
    when = datetime(2026, 12, 21, hour, 0, tzinfo=rules.IST)
    # call the real function, not the test clock
    assert rules.is_open.__call__(restaurant, when) is open_
