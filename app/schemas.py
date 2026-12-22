"""Typed outputs for the MCP tools."""
from pydantic import BaseModel


class DishInfo(BaseModel):
    id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    prep_minutes: int


class SearchDish(DishInfo):
    eta_minutes: int


class RestaurantMatch(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    dishes: list[SearchDish]


class CityClosed(BaseModel):
    city: str
    opens_at: str  # HH:MM, India time
    day: str  # "today" or "tomorrow"
    opens_in_minutes: int


class SearchResult(BaseModel):
    restaurants: list[RestaurantMatch]
    city_closed: CityClosed | None = None  # set only when nothing was found because all are closed


class MenuDish(DishInfo):
    orderable: bool
    blocked_reasons: list[str]


class Menu(BaseModel):
    id: str
    name: str
    city: str
    open_now: bool
    open_hours: str
    dishes: list[MenuDish]


class CartLine(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int


class CartView(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    lines: list[CartLine]
    total: int
    max_total: int | None
    excluded_allergens: list[str]
    warnings: list[str]


class Preview(CartView):
    confirmation_id: str
    expires_in_seconds: int
    eta_minutes: int
    checks: list[str]
    needs_second_confirmation: bool
    notice: str


class PlaceResult(BaseModel):
    status: str  # "placed" or "confirm_again"
    order_id: str | None
    total: int
    confirmation_id: str
    eta_minutes: int | None = None  # set once placed
    message: str


class OrderInfo(BaseModel):
    order_id: str
    status: str
    total: int
    eta_minutes: int
    lines: list[CartLine]


class OrderList(BaseModel):
    orders: list[OrderInfo]
