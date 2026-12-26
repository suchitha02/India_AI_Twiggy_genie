"""Users and bearer tokens. Only a hash of each token is stored."""
import hashlib
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from . import rules
from .db import Cart, Restaurant, Token, User, session

hasher = PasswordHasher()
TOKEN_DAYS = 60
CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}


def _city(s, name: str):
    """Return the city's proper name and a central point, used as the default address."""
    name = CITY_ALIASES.get(name.strip().lower(), name.strip().title())
    rows = s.query(Restaurant.lat, Restaurant.lng).filter(Restaurant.city == name).all()
    if not rows:
        raise rules.Refused("UNKNOWN_CITY", f"Twiggy does not deliver in '{name}'")
    return name, sum(r.lat for r in rows) / len(rows), sum(r.lng for r in rows) / len(rows)


def city_centre(s, name: str) -> tuple[float, float]:
    """The city's central point: the default delivery spot."""
    return _city(s, name)[1:]


def profile_fields(s, diet, allergens, city, budget, address="", lat=None, lng=None, area=None) -> dict:
    city, default_lat, default_lng = _city(s, city)
    if (lat is None) != (lng is None):
        raise rules.Refused("BAD_LOCATION", "Send both lat and lng, or neither")
    if area is not None:
        if lat is not None:
            raise rules.Refused("BAD_LOCATION", "Send an area or a location, not both")
        if area not in rules.AREAS.get(city, {}):
            raise rules.Refused("UNKNOWN_AREA", f"Twiggy does not know an area '{area}' in {city}")
        lat, lng = rules.AREAS[city][area]
    if lat is not None and (km := rules.distance_km(lat, lng, default_lat, default_lng)) > rules.CITY_RADIUS_KM:
        raise rules.Refused("LOCATION_OUTSIDE_CITY",
                            f"Your location is about {round(km)} km from the centre of {city}. "
                            f"Twiggy delivers within {rules.CITY_RADIUS_KM} km of a city.")
    return dict(diet=rules.normalise_diet(diet), allergens=rules.normalise_allergens(allergens),
                city=city, budget=budget, address=address or f"Central {city}",
                lat=default_lat if lat is None else lat, lng=default_lng if lng is None else lng)


def _issue_token(s, user_id: int) -> str:
    token = "tw_" + secrets.token_urlsafe(32)
    s.add(Token(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user_id,
                expires_at=time.time() + TOKEN_DAYS * 86400))
    return token


def create_user(profile: dict, email=None, password=None) -> str:
    """Create a user and return a bearer token."""
    with session() as s:
        if email and s.query(User).filter(User.email == email.lower()).first():
            raise rules.Refused("EMAIL_TAKEN", "That email is already registered")
        user = User(email=email.lower() if email else None,
                    password_hash=hasher.hash(password) if password else None,
                    **profile_fields(s, **profile))
        s.add(user)
        s.flush()
        s.add(Cart(user_id=user.id, items={}, extra_allergens=[], version=0))
        return _issue_token(s, user.id)


def login(email: str, password: str) -> str:
    with session() as s:
        user = s.query(User).filter(User.email == email.lower()).first()
        try:
            if not user:
                raise VerificationError()
            hasher.verify(user.password_hash, password)
        except VerificationError:
            raise rules.Refused("BAD_LOGIN", "Wrong email or password") from None
        return _issue_token(s, user.id)


def user_id_for(authorization: str | None) -> int | None:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    with session() as s:
        row = s.get(Token, hashlib.sha256(token.strip().encode()).hexdigest())
        return row.user_id if row and row.expires_at > time.time() else None


def logout(authorization: str) -> None:
    """Delete this token, so it stops working everywhere (REST and /mcp)."""
    token = authorization.partition(" ")[2].strip()
    with session() as s:
        s.query(Token).filter(Token.token_hash == hashlib.sha256(token.encode()).hexdigest()).delete()
