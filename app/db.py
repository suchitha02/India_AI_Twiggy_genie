"""Database tables and session."""
import os
from contextlib import contextmanager

from sqlalchemy import JSON, ForeignKey, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def database_url(url: str) -> str:
    """Hosts give Postgres as postgres:// or postgresql://; SQLAlchemy needs the driver named."""
    if url.startswith(("postgres://", "postgresql://")):
        return "postgresql+psycopg://" + url.split("://", 1)[1]
    return url


# The one setting for the database. Unset: a local SQLite file (fine for trying it out).
engine = create_engine(database_url(os.getenv("DATABASE_URL", "sqlite:///twiggy.db")), pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    # The description is deliberately not stored: it is untrusted and nothing needs it.


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list] = mapped_column(JSON)
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]
    address: Mapped[str]
    city: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    diet: Mapped[str]
    allergens: Mapped[list] = mapped_column(JSON)
    budget: Mapped[int]


class Token(Base):
    __tablename__ = "tokens"
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[float]


class Cart(Base):
    __tablename__ = "carts"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    restaurant_id: Mapped[str | None]
    items: Mapped[dict] = mapped_column(JSON, default=dict)  # dish_id -> quantity
    extra_allergens: Mapped[list] = mapped_column(JSON, default=list)  # said in chat; never cleared
    max_total: Mapped[int | None]  # spending limit the user stated for this order
    version: Mapped[int] = mapped_column(default=0)


class Confirmation(Base):
    __tablename__ = "confirmations"
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    cart_version: Mapped[int]
    total: Mapped[int]
    high_value_ok: Mapped[bool]  # True once the second "yes" above Rs 2000 is asked for
    expires_at: Mapped[float]
    used: Mapped[bool] = mapped_column(default=False)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    confirmation_id: Mapped[str] = mapped_column(unique=True)  # one order per confirmation
    restaurant_id: Mapped[str]
    lines: Mapped[list] = mapped_column(JSON)
    total: Mapped[int]
    eta_minutes: Mapped[int]
    placed_at: Mapped[float]
    cancelled: Mapped[bool] = mapped_column(default=False)


class Group(Base):
    """A group order: friends with the link add dishes; only the host can import and order them."""
    __tablename__ = "group_orders"
    code: Mapped[str] = mapped_column(primary_key=True)  # unguessable; the link is /group/<code>
    host_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    restaurant_id: Mapped[str]
    expires_at: Mapped[float]


class GroupGuest(Base):
    """Someone who joined with the link. Not a user: the token only works on group routes."""
    __tablename__ = "group_guests"
    token: Mapped[str] = mapped_column(primary_key=True)
    group_code: Mapped[str] = mapped_column(ForeignKey("group_orders.code"), index=True)
    name: Mapped[str]
    diet: Mapped[str]
    allergens: Mapped[list] = mapped_column(JSON, default=list)


class GroupItem(Base):
    __tablename__ = "group_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    group_code: Mapped[str] = mapped_column(ForeignKey("group_orders.code"), index=True)
    guest_token: Mapped[str] = mapped_column(ForeignKey("group_guests.token"))
    dish_id: Mapped[str]
    quantity: Mapped[int]


class Audit(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int]
    code: Mapped[str]
    message: Mapped[str]
    at: Mapped[float]


@contextmanager
def session():
    with Session() as s, s.begin():
        yield s
