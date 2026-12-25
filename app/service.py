"""All commerce logic. The REST API and the MCP tools both call these functions,
so no route can skip a rule."""
import os
import secrets
import time
from datetime import timedelta
from functools import wraps

from sqlalchemy import update

from . import auth, rules
from .db import Audit, Cart, Confirmation, Dish, Order, Restaurant, User, session
from .rules import Refused

HIGH_VALUE = 2000
HIGH_VALUE_WARNING = f"Orders above Rs {HIGH_VALUE} need a second confirmation"  # on the cart panel
CONFIRM_SECONDS = 600
MAX_QUANTITY = 50
STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = ("PLACED", "ACCEPTED")  # once the kitchen starts, it is too late
FINAL = ("DELIVERED", "CANCELLED")  # the status never changes again
STEP = int(os.getenv("SIM_STEP_SECONDS", "60"))


def audited(fn):
    """Record every refusal, outside the transaction that gets rolled back."""
    @wraps(fn)
    def wrapper(user_id, *args, **kwargs):
        try:
            return fn(user_id, *args, **kwargs)
        except Refused as e:
            with session() as s:
                s.add(Audit(user_id=user_id, code=e.code, message=e.message, at=time.time()))
            raise
    return wrapper


# ---------- helpers ----------

def _cart(s, user_id: int) -> Cart:
    """The user's cart, locked until the transaction ends (Postgres)."""
    return s.get(Cart, user_id, with_for_update=True)


def _excluded(user: User, *extra) -> list[str]:
    names = list(user.allergens)
    for group in extra:
        names += group or []
    return rules.normalise_allergens(names)


def _eta(user: User, restaurant: Restaurant, prep: int) -> int:
    km = rules.distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    return rules.eta_minutes(prep, km)


def _check_restaurant(user: User, restaurant: Restaurant):
    if restaurant.city != user.city:
        raise Refused("OUT_OF_AREA", f"{restaurant.name} is in {restaurant.city}, not {user.city}")
    if not rules.is_open(restaurant):
        raise Refused("RESTAURANT_CLOSED", f"{restaurant.name} is closed (hours {restaurant.open_hours} IST)")


def _check_dish(dish: Dish, user: User, excluded):
    if problems := rules.dish_problems(dish, user.diet, excluded):
        raise Refused("UNSAFE_DISH", f"{dish.name} ({dish.id}): {'; '.join(problems)}")


def _dish_dict(dish: Dish) -> dict:
    return {k: getattr(dish, k) for k in
            ("id", "name", "price", "veg_type", "jain_friendly", "spice_level", "allergens",
             "rating", "prep_minutes")}


def _view(s, cart: Cart, user: User) -> dict:
    lines = []
    for dish_id, quantity in cart.items.items():
        dish = s.get(Dish, dish_id)
        lines.append({"dish_id": dish_id, "name": dish.name, "unit_price": dish.price,
                      "quantity": quantity, "line_total": dish.price * quantity})
    total = sum(line["line_total"] for line in lines)
    restaurant = s.get(Restaurant, cart.restaurant_id) if lines else None
    warnings = []
    if total > user.budget:
        warnings.append(f"Rs {total} is above your usual budget of Rs {user.budget}")
    if total > HIGH_VALUE:
        warnings.append(HIGH_VALUE_WARNING)
    return {"restaurant_id": restaurant.id if restaurant else None,
            "restaurant_name": restaurant.name if restaurant else None,
            "lines": lines, "total": total, "max_total": cart.max_total,
            "excluded_allergens": _excluded(user, cart.extra_allergens), "warnings": warnings}


# ---------- discovery ----------

def search(user_id: int, query="", cuisine="", veg_only=False, max_price=None, min_rating=0.0,
           max_eta=None, min_spice=None, max_spice=None, exclude_allergens=None, limit=5) -> list[dict]:
    """Open restaurants in the user's city that have dishes this user can safely eat."""
    with session() as s:
        user, cart = s.get(User, user_id), s.get(Cart, user_id)
        excluded = _excluded(user, exclude_allergens, cart.extra_allergens if cart else [])
        q = s.query(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        q = q.filter(Restaurant.city == user.city, Restaurant.rating >= min_rating)
        if cuisine.strip().lower() in rules.DIET_WORDS:
            cuisine = ""  # a diet, not a cuisine: the profile diet already filters below
        # "spicy" typed as search text: never in a name, so it becomes a spice filter. A spice
        # filter the caller gave wins; the words are dropped from the text either way.
        query, wants_min, wants_max = rules.spice_from_query(query)
        if min_spice is None and max_spice is None:
            min_spice, max_spice = wants_min, wants_max
        if cuisine:
            q = q.filter(Restaurant.cuisine.ilike(f"%{cuisine}%"))
        words = query.lower().split()
        found = {}
        for dish, restaurant in q.all():
            eta = _eta(user, restaurant, dish.prep_minutes)
            if (not rules.is_open(restaurant)
                    or rules.dish_problems(dish, user.diet, excluded)
                    or (veg_only and dish.veg_type != "veg")
                    or (max_price is not None and dish.price > max_price)
                    or (max_eta is not None and eta > max_eta)
                    or (min_spice is not None and dish.spice_level < min_spice)
                    or (max_spice is not None and dish.spice_level > max_spice)
                    or not all(w in f"{dish.name} {restaurant.name}".lower() for w in words)):
                continue
            entry = found.setdefault(restaurant.id, {
                "id": restaurant.id, "name": restaurant.name, "cuisine": restaurant.cuisine,
                "rating": restaurant.rating, "dishes": []})
            entry["dishes"].append(_dish_dict(dish) | {"eta_minutes": eta})
        results = sorted(found.values(), key=lambda r: (-r["rating"], r["id"]))[:limit]
        for entry in results:
            entry["dishes"] = sorted(entry["dishes"], key=lambda d: (-d["rating"], d["price"]))[:5]
        return results


def city_closed(user_id: int) -> dict | None:
    """None if any restaurant in the user's city is open now. Otherwise, when the first one
    opens: {"city", "opens_at" (HH:MM, India time), "day" (today or tomorrow), "opens_in_minutes"}.
    Restaurants flagged as closed (not just outside their hours) never count."""
    now = rules.now_ist()
    with session() as s:
        city = s.get(User, user_id).city
        restaurants = s.query(Restaurant).filter(Restaurant.city == city, Restaurant.is_open).all()
        if not restaurants or any(rules.is_open(r, now) for r in restaurants):
            return None
        openings = []
        for restaurant in restaurants:
            hour, minute = map(int, restaurant.open_hours.split("-")[0].split(":"))
            opening = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if opening <= now:
                opening += timedelta(days=1)  # today's opening has passed: the next is tomorrow
            openings.append(opening)
        first = min(openings)
        return {"city": city, "opens_at": first.strftime("%H:%M"),
                "day": "today" if first.date() == now.date() else "tomorrow",
                "opens_in_minutes": int((first - now).total_seconds() // 60)}


def menu(user_id: int, restaurant_id: str) -> dict:
    with session() as s:
        user, cart = s.get(User, user_id), s.get(Cart, user_id)
        restaurant = s.get(Restaurant, restaurant_id)
        if not restaurant:
            raise Refused("NOT_FOUND", f"No restaurant {restaurant_id}")
        excluded = _excluded(user, cart.extra_allergens if cart else [])
        try:
            _check_restaurant(user, restaurant)  # the same open and city checks as add_to_cart
            restaurant_problems = []
        except Refused as e:
            restaurant_problems = [e.message]
        dishes = []
        for dish in s.query(Dish).filter(Dish.restaurant_id == restaurant_id).order_by(Dish.id):
            problems = restaurant_problems + rules.dish_problems(dish, user.diet, excluded)
            dishes.append(_dish_dict(dish) | {"orderable": not problems, "blocked_reasons": problems})
        return {"id": restaurant.id, "name": restaurant.name, "city": restaurant.city,
                "open_now": rules.is_open(restaurant), "open_hours": restaurant.open_hours,
                "dishes": dishes}


# ---------- cart ----------

def view_cart(user_id: int) -> dict:
    with session() as s:
        return _view(s, _cart(s, user_id), s.get(User, user_id))


def _remember_limits(user_id: int, exclude_allergens, max_total):
    """Saved in its own transaction, so a refused request cannot make us forget an allergy.
    Chat allergies only ever accumulate: clearing the cart or ordering keeps them."""
    with session() as s:
        cart = _cart(s, user_id)
        cart.extra_allergens = sorted(set(cart.extra_allergens)
                                      | set(rules.normalise_allergens(exclude_allergens)))
        if max_total is not None:
            cart.max_total = max_total


@audited
def add_to_cart(user_id: int, dish_id: str, quantity=1, exclude_allergens=None, max_total=None) -> dict:
    _remember_limits(user_id, exclude_allergens, max_total)
    with session() as s:
        user, cart = s.get(User, user_id), _cart(s, user_id)
        dish = s.get(Dish, dish_id)
        if not dish:
            raise Refused("NOT_FOUND", f"No dish {dish_id}")
        if quantity < 1 or cart.items.get(dish_id, 0) + quantity > MAX_QUANTITY:
            raise Refused("BAD_QUANTITY", f"Quantity must be between 1 and {MAX_QUANTITY}")
        restaurant = s.get(Restaurant, dish.restaurant_id)
        _check_restaurant(user, restaurant)
        _check_dish(dish, user, _excluded(user, cart.extra_allergens))
        if cart.items and cart.restaurant_id != restaurant.id:
            raise Refused("OTHER_RESTAURANT", "Cart has items from another restaurant. Clear it first.")
        if cart.max_total is not None and dish.price > cart.max_total:  # this dish alone is too much
            total = _view(s, cart, user)["total"] + dish.price * quantity
            raise Refused("OVER_LIMIT", f"{dish.name} costs Rs {dish.price}, above {_stated_words(cart)}",
                          **_limit_details(cart, total))
        cart.restaurant_id = restaurant.id
        cart.items = cart.items | {dish_id: cart.items.get(dish_id, 0) + quantity}
        cart.version += 1
        return _checked_view(s, cart, user)


def _stated_words(cart: Cart) -> str:
    return f"your limit (you said under Rs {cart.max_total})"


def _limit_words(user: User, cart: Cart) -> str:
    """The lower of the two limits, in words: the one the receipt says the total is within."""
    if cart.max_total is not None and cart.max_total <= user.budget:
        return _stated_words(cart)
    return f"your saved budget of Rs {user.budget}"


def _limit_details(cart: Cart, total: int) -> dict:
    """The numbers a client needs to explain an OVER_LIMIT refusal. Only a stated limit refuses."""
    return {"total": total, "limit": cart.max_total, "limit_text": _stated_words(cart),
            "limit_source": "stated"}


def _second_yes_reasons(user: User, total: int) -> list[str]:
    """Why this total needs a second yes: above the saved budget, above Rs 2000, or both."""
    reasons = []
    if total > user.budget:
        reasons.append(f"above your saved budget of Rs {user.budget}")
    if total > HIGH_VALUE:
        reasons.append(f"above Rs {HIGH_VALUE}")
    return reasons


def _checked_view(s, cart: Cart, user: User) -> dict:
    """Refuse a change that breaks a limit the user stated (the transaction is rolled back).
    The saved budget never refuses: above it, placing the order needs a second yes."""
    view = _view(s, cart, user)
    if cart.max_total is not None and view["total"] > cart.max_total:
        raise Refused("OVER_LIMIT", f"Total would be Rs {view['total']}, above {_stated_words(cart)}",
                      **_limit_details(cart, view["total"]))
    return view


@audited
def set_quantity(user_id: int, dish_id: str, quantity: int) -> dict:
    """Change a quantity. 0 removes the dish."""
    with session() as s:
        user, cart = s.get(User, user_id), _cart(s, user_id)
        if dish_id not in cart.items:
            raise Refused("NOT_IN_CART", f"{dish_id} is not in the cart")
        if not 0 <= quantity <= MAX_QUANTITY:
            raise Refused("BAD_QUANTITY", f"Quantity must be between 0 and {MAX_QUANTITY}")
        increased = quantity > cart.items[dish_id]
        items = cart.items | {dish_id: quantity}
        cart.items = {k: v for k, v in items.items() if v}
        cart.version += 1
        return _checked_view(s, cart, user) if increased else _view(s, cart, user)


def forget_limit(user_id: int) -> dict:
    """Forget the spending limit the user stated; items are kept. The page calls this when
    it starts a new chat: the cart outlives a chat, a limit said in the old chat does not."""
    with session() as s:
        cart = _cart(s, user_id)
        cart.max_total = None
        cart.version += 1  # a preview made under the old limit is no longer valid
        return _view(s, cart, s.get(User, user_id))


def clear_cart(user_id: int) -> dict:
    with session() as s:
        cart = _cart(s, user_id)
        # Keep cart.extra_allergens: a model must not be able to wipe an allergy the user stated.
        cart.items, cart.restaurant_id, cart.max_total = {}, None, None
        cart.version += 1
        return _view(s, cart, s.get(User, user_id))


# ---------- profile (REST only: no MCP tool reads or changes it) ----------

def _profile_dict(user: User, cart: Cart) -> dict:
    return {"email": user.email, "diet": user.diet, "allergens": user.allergens, "city": user.city,
            "budget": user.budget, "address": user.address, "chat_allergens": cart.extra_allergens}


def get_profile(user_id: int) -> dict:
    with session() as s:
        return _profile_dict(s.get(User, user_id), s.get(Cart, user_id))


@audited
def update_profile(user_id: int, diet: str, allergens: list, city: str, budget: int, address: str) -> dict:
    """Replace the whole profile, with the same checks as sign-up."""
    with session() as s:
        user, cart = s.get(User, user_id), _cart(s, user_id)
        for name, value in auth.profile_fields(s, diet, allergens, city, budget, address).items():
            setattr(user, name, value)
        cart.version += 1  # cancels a waiting preview: it showed the old address and checks
        return _profile_dict(user, cart)


@audited
def remove_chat_allergen(user_id: int, name: str) -> dict:
    """The user, and only the user, removes an allergy they gave in chat. "nuts" removes
    both peanut and tree_nut, the same way adding it added both."""
    with session() as s:
        cart = _cart(s, user_id)
        names = rules.normalise_allergens([name])
        if not set(names) & set(cart.extra_allergens):
            raise Refused("NOT_FOUND", f"'{name}' is not one of your chat allergies")
        cart.extra_allergens = [a for a in cart.extra_allergens if a not in names]
        cart.version += 1  # cancels a waiting preview: it showed the old allergy checks
        return _profile_dict(s.get(User, user_id), cart)


# ---------- ordering ----------

# The refusal each receipt check gives when it fails. Checks marked "info" never refuse.
REFUSAL_CODES = {"delivery_area": "OUT_OF_AREA", "restaurant_open": "RESTAURANT_CLOSED",
                 "allergens": "UNSAFE_DISH", "diet": "UNSAFE_DISH", "limit": "OVER_LIMIT"}


def _check(name: str, passed: bool, why: str) -> dict:
    return {"check": name, "status": "pass" if passed else "fail", "why": why}


def _info(name: str, why: str) -> dict:
    return {"check": name, "status": "info", "why": why}


def _safety_checks(s, user: User, cart: Cart) -> tuple[list[dict], dict, int]:
    """The safety receipt: every rule for the whole cart, one item each, with the reason.
    _validate enforces exactly this list, for both preview and place, so the receipt a
    preview shows can never disagree with what place_order allows."""
    restaurant = s.get(Restaurant, cart.restaurant_id)
    dishes = [s.get(Dish, dish_id) for dish_id in cart.items]
    view = _view(s, cart, user)
    eta = _eta(user, restaurant, max(d.prep_minutes for d in dishes))
    profile, said = set(_excluded(user)), set(rules.normalise_allergens(cart.extra_allergens))
    count = f"{len(dishes)} dish{'es' if len(dishes) > 1 else ''}"

    def source(allergen):
        return "profile" if allergen in profile else "said in chat"

    hits = [(d, rules.allergen_hits(d, profile | said)) for d in dishes]
    hits = [f"{d.name} contains {', '.join(f'{a} ({source(a)})' for a in found)}" for d, found in hits if found]
    named = [f"{a} ({source(a)})" for a in sorted(profile | said)]
    off_diet = [d.name for d in dishes if not rules.diet_allows(user.diet, d.veg_type, d.jain_friendly)]
    total, reasons = view["total"], _second_yes_reasons(user, view["total"])
    return [
        _check("delivery_area", restaurant.city == user.city,
               f"{restaurant.name} is in {restaurant.city}" + ("" if restaurant.city == user.city
                                                              else f", not {user.city}")),
        _check("restaurant_open", rules.is_open(restaurant),
               f"{restaurant.name} is open now, closes {rules.closing_time(restaurant)} IST"
               if rules.is_open(restaurant) else
               f"{restaurant.name} is closed now (hours {restaurant.open_hours} IST)"),
        _check("allergens", not hits,
               "; ".join(hits) if hits else
               f"Checked {', '.join(named)} against {count}: none found" if named else
               "No allergies registered"),
        _check("diet", not off_diet,
               f"{', '.join(off_diet)} not allowed on a {user.diet} diet" if off_diet else
               f"All {count} allowed on a {user.diet} diet"),
        _limit_check(user, cart, total),
        _info("eta", f"About {eta} minutes to {user.address}"),
        _info("second_yes", f"Rs {total} is {' and '.join(reasons)}: a second yes will be needed"
              if reasons else f"Rs {total}: one yes is enough"),
        _info("cross_contamination", "Kitchen cross-contamination can't be verified from ingredient data."),
    ], view, eta


def _limit_check(user: User, cart: Cart, total: int) -> dict:
    """A stated limit is hard (fail). Above the saved budget is only "info": a second yes."""
    if cart.max_total is not None and total > cart.max_total:
        return _check("limit", False, f"Rs {total} is above {_stated_words(cart)}")
    if total > user.budget:
        return _info("limit", f"Rs {total} is above your saved budget of Rs {user.budget}: "
                              "a second yes will be needed")
    return _check("limit", True, f"Rs {total} is within {_limit_words(user, cart)}")


def _validate(s, user: User, cart: Cart) -> tuple[dict, int, list[dict]]:
    """Run the safety receipt and refuse at its first failing check. Used by both preview
    and place. The refusal carries the whole receipt, so any client can show why."""
    if not cart.items:
        raise Refused("EMPTY_CART", "The cart is empty")
    checks, view, eta = _safety_checks(s, user, cart)
    for item in checks:
        if item["status"] == "fail":
            extra = _limit_details(cart, view["total"]) if item["check"] == "limit" else {}
            raise Refused(REFUSAL_CODES[item["check"]], item["why"], safety_checks=checks, **extra)
    return view, eta, checks


def _new_confirmation(s, user_id, cart, total, high_value_ok) -> str:
    confirmation = Confirmation(id="cnf_" + secrets.token_urlsafe(18), user_id=user_id,
                                cart_version=cart.version, total=total, high_value_ok=high_value_ok,
                                expires_at=time.time() + CONFIRM_SECONDS)
    s.add(confirmation)
    return confirmation.id


@audited
def preview_order(user_id: int, exclude_allergens=None, max_total=None) -> dict:
    _remember_limits(user_id, exclude_allergens, max_total)
    with session() as s:
        user, cart = s.get(User, user_id), _cart(s, user_id)
        view, eta, checks = _validate(s, user, cart)
        return view | {
            "confirmation_id": _new_confirmation(s, user_id, cart, view["total"], False),
            "expires_in_seconds": CONFIRM_SECONDS, "eta_minutes": eta, "safety_checks": checks,
            "needs_second_confirmation": bool(_second_yes_reasons(user, view["total"])),
            # The cart's two warnings (above the budget, above Rs 2000) are said by the receipt's
            # limit and second_yes items, so the preview does not repeat them.
            "warnings": [],
        }


@audited
def place_order(user_id: int, confirmation_id: str) -> dict:
    with session() as s:
        cart = _cart(s, user_id)  # lock first: simultaneous calls for one user queue up here
        user = s.get(User, user_id)
        confirmation = s.get(Confirmation, confirmation_id)
        if not confirmation or confirmation.user_id != user_id:
            raise Refused("BAD_CONFIRMATION", "This order preview is not known.")
        # A retry of a successful call gets the same order back, never a second one.
        if existing := s.query(Order).filter(Order.confirmation_id == confirmation_id).first():
            return _placed(existing)
        if confirmation.used:
            raise Refused("CONFIRMATION_USED", "This confirmation id was already used")
        if confirmation.expires_at < time.time():
            raise Refused("CONFIRMATION_EXPIRED", "This order preview has expired.")
        if confirmation.cart_version != cart.version:
            raise Refused("CART_CHANGED", "Your cart or profile changed since the preview.")
        view, eta, _ = _validate(s, user, cart)
        if view["total"] != confirmation.total:
            raise Refused("PRICE_CHANGED", "The total changed since the preview.")

        # Claim the id in one statement, so two simultaneous calls cannot both win.
        claimed = s.execute(update(Confirmation).where(
            Confirmation.id == confirmation_id, Confirmation.used.is_(False)).values(used=True))
        if claimed.rowcount != 1:
            if existing := s.query(Order).filter(Order.confirmation_id == confirmation_id).first():
                return _placed(existing)
            raise Refused("CONFIRMATION_USED", "This confirmation id was already used")

        # high_value_ok marks an id given for the second yes (above the budget or Rs 2000).
        reasons = " and ".join(_second_yes_reasons(user, view["total"]))
        if reasons and not confirmation.high_value_ok:
            return {"status": "confirm_again", "order_id": None, "total": view["total"], "why": reasons,
                    "confirmation_id": _new_confirmation(s, user_id, cart, view["total"], True),
                    "message": f"Order is Rs {view['total']}, {reasons}. Ask the user "
                               "again. Only after a new yes, call place_order with this new id."}

        order = Order(id="TW" + secrets.token_hex(5).upper(), user_id=user_id,
                      confirmation_id=confirmation_id, restaurant_id=cart.restaurant_id,
                      lines=view["lines"], total=view["total"], eta_minutes=eta, placed_at=time.time())
        s.add(order)
        cart.items, cart.restaurant_id, cart.max_total = {}, None, None  # allergies stay
        cart.version += 1
        return _placed(order)


def _placed(order: Order) -> dict:
    return {"status": "placed", "order_id": order.id, "total": order.total,
            "confirmation_id": order.confirmation_id, "eta_minutes": order.eta_minutes,
            "message": f"Order placed. About {order.eta_minutes} minutes."}


def _status(order: Order) -> str:
    """The simulator: status is worked out from the clock, so no background job can die."""
    if order.cancelled:
        return "CANCELLED"
    return STAGES[min(int((time.time() - order.placed_at) // STEP), len(STAGES) - 1)]


def _own_order(s, user_id: int, order_id: str) -> Order:
    order = s.get(Order, order_id, with_for_update=True)
    if not order or order.user_id != user_id:  # same answer for both: do not leak other ids
        raise Refused("NOT_FOUND", f"No order {order_id}")
    return order


def _order_dict(order: Order) -> dict:
    return {"order_id": order.id, "status": _status(order), "total": order.total,
            "eta_minutes": order.eta_minutes, "lines": order.lines}


def track_order(user_id: int, order_id: str) -> dict:
    with session() as s:
        return _order_dict(_own_order(s, user_id, order_id))


def order_history(user_id: int) -> list[dict]:
    with session() as s:
        orders = s.query(Order).filter(Order.user_id == user_id).order_by(Order.placed_at.desc())
        return [_order_dict(o) for o in orders.limit(20)]


@audited
def cancel_order(user_id: int, order_id: str) -> dict:
    with session() as s:
        order = _own_order(s, user_id, order_id)
        status = _status(order)
        if status not in CANCELLABLE + ("CANCELLED",):
            words = status.lower().replace("_", " ")  # "OUT_FOR_DELIVERY" -> "out for delivery"
            raise Refused("TOO_LATE", f"Too late to cancel: the order is already {words}.")
        order.cancelled = True
        return _order_dict(order)
