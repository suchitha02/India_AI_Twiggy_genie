"""Guardrails. Plain functions with no database or LLM, so they are easy to test and explain."""
import math
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
SYNONYMS = {
    "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"], "arachis": ["peanut"],
    "milk": ["dairy"], "lactose": ["dairy"], "wheat": ["gluten"], "soya": ["soy"],
    "eggs": ["egg"], "prawn": ["shellfish"], "crab": ["shellfish"], "seafood": ["shellfish"],
    "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"], "tree_nuts": ["tree_nut"],
    "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],
}
DIETS = {"veg", "jain", "eggetarian", "nonveg"}


class Refused(Exception):
    """An operation the rules do not allow. `code` is machine readable."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code, self.message = code, message
        self.details = details  # numbers a caller may need, e.g. the total and limit for OVER_LIMIT


def canonical(name: str) -> list[str]:
    """The standard allergen names for one spelling: "Groundnut" -> ["peanut"]. Used for both
    what users say and what dishes list, so the two always compare in the same words."""
    key = name.strip().lower()
    return SYNONYMS.get(key, [key])


def normalise_allergens(names) -> list[str]:
    """A user's allergies in standard names."""
    result = set()
    for name in names or []:
        if not name.strip():
            continue
        found = canonical(name)
        if not set(found) <= ALLERGENS:
            # Fail closed: silently ignoring an allergy would be dangerous.
            raise Refused("UNKNOWN_ALLERGEN", f"Cannot screen for '{name}'. Known: {sorted(ALLERGENS)}")
        result.update(found)
    return sorted(result)


def normalise_diet(diet: str) -> str:
    key = diet.strip().lower().replace("-", "").replace("_", "")
    if key not in DIETS:
        raise Refused("UNKNOWN_DIET", f"Diet must be one of {sorted(DIETS)}")
    return key


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "jain":
        return veg_type == "veg" and jain_friendly
    return veg_type == "veg"


def allergen_hits(dish, allergens) -> list[str]:
    """Which of these allergens the dish contains. An egg dish contains egg even if its
    allergen list does not say so."""
    found = {standard for name in dish.allergens for standard in canonical(name)}
    found |= {"egg"} if dish.veg_type == "egg" else set()
    return sorted(found & set(allergens))


def dish_problems(dish, diet: str, allergens) -> list[str]:
    """Why this user must not be served this dish. Empty list means it is fine."""
    problems = []
    if hit := allergen_hits(dish, allergens):
        problems.append(f"contains {', '.join(hit)}")
    if not diet_allows(diet, dish.veg_type, dish.jain_friendly):
        problems.append(f"not allowed on a {diet} diet")
    return problems


def now_ist() -> datetime:
    """The current time in India. Tests replace this to choose the time of day."""
    return datetime.now(IST)


def is_open(restaurant, now: datetime | None = None) -> bool:
    """Open flag AND within opening hours in IST. Handles hours that cross midnight."""
    if not restaurant.is_open:
        return False
    time = (now or now_ist()).astimezone(IST).strftime("%H:%M")
    start, end = restaurant.open_hours.split("-")
    if start <= end:
        return start <= time < end
    return time >= start or time < end


def closing_time(restaurant) -> str:
    """HH:MM in IST, from opening hours like "10:00-23:00"."""
    return restaurant.open_hours.split("-")[1]


def distance_km(lat1, lng1, lat2, lng2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(a))


def eta_minutes(prep_minutes: int, km: float) -> int:
    return math.ceil(prep_minutes + km * 3)  # 3 minutes per km = 20 km/h city traffic
