"""Guardrails. Plain functions with no database or LLM, so they are easy to test and explain."""
import math
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
# Other words for the allergens above, for what users say and what dishes list. A food made of
# an allergen counts as that allergen (butter is dairy). Anything else is refused (fail closed).
SYNONYMS = {
    "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"], "arachis": ["peanut"],
    "peanut butter": ["peanut"],
    "milk": ["dairy"], "lactose": ["dairy"], "butter": ["dairy"], "cheese": ["dairy"],
    "ghee": ["dairy"], "curd": ["dairy"], "dahi": ["dairy"], "paneer": ["dairy"], "cream": ["dairy"],
    "yogurt": ["dairy"], "yoghurt": ["dairy"], "khoa": ["dairy"], "khoya": ["dairy"],
    "malai": ["dairy"], "milk products": ["dairy"],
    "wheat": ["gluten"], "maida": ["gluten"], "atta": ["gluten"], "semolina": ["gluten"],
    "rava": ["gluten"], "sooji": ["gluten"], "suji": ["gluten"],
    "soya": ["soy"], "soybean": ["soy"], "soybeans": ["soy"], "soy sauce": ["soy"], "tofu": ["soy"],
    "eggs": ["egg"], "egg white": ["egg"], "egg yolk": ["egg"], "mayonnaise": ["egg"], "mayo": ["egg"],
    "prawn": ["shellfish"], "prawns": ["shellfish"], "shrimp": ["shellfish"], "shrimps": ["shellfish"],
    "crab": ["shellfish"], "crabs": ["shellfish"], "lobster": ["shellfish"], "lobsters": ["shellfish"],
    "seafood": ["shellfish"],
    "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"], "tree_nuts": ["tree_nut"],
    "almond": ["tree_nut"], "almonds": ["tree_nut"], "badam": ["tree_nut"], "cashew": ["tree_nut"],
    "cashews": ["tree_nut"], "kaju": ["tree_nut"], "walnut": ["tree_nut"], "walnuts": ["tree_nut"],
    "pistachio": ["tree_nut"], "pistachios": ["tree_nut"], "hazelnut": ["tree_nut"],
    "hazelnuts": ["tree_nut"],
    "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],  # the safer reading: both
    # Hindi words in English letters (Hinglish)
    "moongphali": ["peanut"], "moongfali": ["peanut"], "mungfali": ["peanut"],
    "doodh": ["dairy"], "makhan": ["dairy"], "makkhan": ["dairy"],
    "anda": ["egg"], "ande": ["egg"],
    "gehu": ["gluten"], "gehun": ["gluten"],
    "jhinga": ["shellfish"], "jheenga": ["shellfish"], "kekda": ["shellfish"],
    "akhrot": ["tree_nut"], "pista": ["tree_nut"],
}
DIETS = {"veg", "jain", "eggetarian", "nonveg"}
DIET_SYNONYMS = {"shakahari": "veg", "shakahaari": "veg"}  # Hinglish; anything else unknown is refused
# Spice words typed as search text. Names never contain them (checked in data/), and a search
# matches names, so they become a spice filter instead. Mild phrases are checked first:
# "not spicy" contains "spicy".
MILD_WORDS = re.compile(r"\b(?:not spicy|non-spicy|non spicy|mild)\b")
HOT_WORDS = re.compile(r"\b(?:very spicy|extra spicy|spicy|hot|fiery)\b")
HOT_MIN_SPICE, MILD_MAX_SPICE = 3, 2


def spice_from_query(query: str) -> tuple[str, int | None, int | None]:
    """("spicy paneer") -> ("paneer", 3, None); ("mild") -> ("", None, 2); other text unchanged."""
    text = query.lower()
    text, mild = MILD_WORDS.subn(" ", text)
    text, hot = HOT_WORDS.subn(" ", text)
    if not mild and not hot:
        return query, None, None
    rest = " ".join(text.split())
    if mild:
        return rest, None, MILD_MAX_SPICE
    return rest, HOT_MIN_SPICE, None


# Words a model may wrongly put in a search's cuisine. A diet is not a cuisine: the user's
# profile diet already filters every search.
DIET_WORDS = {"jain", "veg", "vegetarian", "non-veg", "nonveg", "non veg", "eggetarian", "shakahari",
              "shakahaari"}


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
    key = DIET_SYNONYMS.get(key, key)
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


# ---------- suggestions for the time of day and the weather ----------

# IST hour windows: [start, end). The rest of the day (23:00 to 06:00) is late night.
MEALS = [(6, 11, "breakfast"), (11, 16, "lunch"), (16, 19, "snacks"), (19, 23, "dinner")]
MEAL_LABELS = {"breakfast": "breakfast time", "lunch": "lunch time", "snacks": "snack time",
               "dinner": "dinner time", "late night": "late night"}
# Words matched against "<dish name> <restaurant cuisine>", taken from the names in data/.
MEAL_WORDS = {
    "breakfast": ["idli", "dosa", "vada", "upma", "paratha", "poha", "south indian"],
    "lunch": ["thali", "biryani", "rice", "dal", "khichdi", "bowl", "salad"],
    "snacks": ["chaat", "puri", "pav", "dabeli", "kathi roll", "manchurian", "chikki", "samosa", "street food"],
    "dinner": ["paneer", "chicken", "curry", "biryani", "rogan josh", "dal makhani", "noodles", "fried rice",
               "fish", "mutton", "bhature"],
    "late night": ["kathi roll", "noodles", "fried rice", "biryani", "brownie", "gulab jamun", "pav bhaji",
                   "manchurian", "desserts"],
}
# Rain or cold favours hot food; heat favours cold food. Weather only reorders, never filters.
WARM_WORDS = ["soup", "vada", "pav bhaji", "bhature", "dosa", "idli sambar", "khichdi", "kathi roll",
              "fish fry", "curry", "upma", "dabeli", "samosa", "chai"]
COOL_WORDS = ["salad", "custard", "rasmalai", "chaat", "pani puri", "bhel", "lassi", "kulfi", "juice"]
RAIN_CODES = set(range(51, 68)) | set(range(80, 83)) | set(range(95, 100))  # WMO weather codes
WEATHER_WORDS = {"rain": "it's raining", "cold": "it's cold", "hot": "it's hot"}


def meal_for(hour: int) -> str:
    for start, end, meal in MEALS:
        if start <= hour < end:
            return meal
    return "late night"


def weather_kind(temperature: float, precipitation: float, code: int) -> str | None:
    """"rain", "cold", "hot", or None for weather that changes nothing."""
    if precipitation > 0 or code in RAIN_CODES:
        return "rain"
    if temperature < 18:
        return "cold"
    if temperature >= 32:
        return "hot"
    return None


def moment_score(text: str, meal: str, weather: str | None, warm: bool = False) -> int:
    """How well a dish fits now: 2 for the meal, 1 for the weather (or for "kuch garam")."""
    text = text.lower()
    score = 2 if any(word in text for word in MEAL_WORDS[meal]) else 0
    wants_warm = warm or weather in ("rain", "cold")
    if (wants_warm and any(w in text for w in WARM_WORDS)) or (weather == "hot" and any(w in text for w in COOL_WORDS)):
        score += 1
    return score


def moment_reason(now: datetime, meal: str, weather: str | None) -> str:
    """ "It's 8 PM, dinner time, and it's raining." """
    hour = now.hour % 12 or 12
    text = f"It's {hour} {'AM' if now.hour < 12 else 'PM'}, {MEAL_LABELS[meal]}"
    return text + (f", and {WEATHER_WORDS[weather]}." if weather else ".")
