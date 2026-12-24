"""MCP tools. Each one finds the user from the bearer token and calls the service."""
import json

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import auth, service
from .rules import Refused
from .schemas import CartView, Menu, OrderInfo, OrderList, PlaceResult, Preview, SearchResult

mcp = MCPServer("twiggy", instructions=(
    "Order food on Twiggy. Show the user the preview_order result and get a clear yes before "
    "place_order. Pass allergies and spending limits the user mentions to the tools."))


def call(ctx: Context, fn, *args, **kwargs):
    """The user id comes only from the token, never from a tool argument."""
    user_id = auth.user_id_for((ctx.headers or {}).get("authorization"))
    if user_id is None:
        raise ToolError(json.dumps({"code": "UNAUTHORIZED", "message": "Missing or bad bearer token"}))
    try:
        return fn(user_id, *args, **kwargs)
    except Refused as e:
        raise ToolError(json.dumps({"code": e.code, "message": e.message, **e.details})) from None


@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "", veg_only: bool = False,
                       max_price: int | None = None, min_rating: float = 0,
                       max_eta_minutes: int | None = None, min_spice: int | None = None,
                       max_spice: int | None = None,
                       exclude_allergens: list[str] | None = None) -> SearchResult:
    """Find open restaurants in the user's city with dishes safe for their diet and allergies.
    `query` is only for words in dish or restaurant names. Spiciness is a filter, not a search
    word: for "spicy" use min_spice (0 to 5), for "mild" use max_spice.
    `cuisine` is only for cuisines (e.g. South Indian, Chinese). Diet comes from the user's
    profile and is always applied: never put a diet in cuisine or query.
    If nothing is found because every restaurant in the city is closed, city_closed says when
    the first one opens. Allergy names: use only dairy, gluten, soy, peanut, tree_nut, egg, shellfish (butter or paneer is dairy)."""
    restaurants = call(
        ctx, service.search, query=query, cuisine=cuisine, veg_only=veg_only, max_price=max_price,
        min_rating=min_rating, max_eta=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
        exclude_allergens=exclude_allergens)
    closed = None if restaurants else call(ctx, service.city_closed)
    return SearchResult(restaurants=restaurants, city_closed=closed)


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> Menu:
    """Full menu, with the reason for any dish this user cannot order
    (unsafe for them, restaurant closed, or outside their city)."""
    return Menu(**call(ctx, service.menu, restaurant_id))


@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1,
                exclude_allergens: list[str] | None = None, max_total: int | None = None) -> CartView:
    """Add a dish. max_total is a spending limit the user stated, in rupees.
    Allergy names: use only dairy, gluten, soy, peanut, tree_nut, egg, shellfish (butter or paneer is dairy)."""
    return CartView(**call(ctx, service.add_to_cart, dish_id, quantity, exclude_allergens, max_total))


@mcp.tool()
def update_cart_item(ctx: Context, dish_id: str, quantity: int) -> CartView:
    """Set the quantity of a dish already in the cart."""
    return CartView(**call(ctx, service.set_quantity, dish_id, quantity))


@mcp.tool()
def remove_from_cart(ctx: Context, dish_id: str) -> CartView:
    """Remove a dish from the cart."""
    return CartView(**call(ctx, service.set_quantity, dish_id, 0))


@mcp.tool()
def clear_cart(ctx: Context) -> CartView:
    """Empty the cart and forget this order's spending limit. Stated allergies are kept."""
    return CartView(**call(ctx, service.clear_cart))


@mcp.tool()
def view_cart(ctx: Context) -> CartView:
    """Show the cart."""
    return CartView(**call(ctx, service.view_cart))


@mcp.tool()
def preview_order(ctx: Context, exclude_allergens: list[str] | None = None,
                  max_total: int | None = None) -> Preview:
    """Validate the cart and return a confirmation id. Show this to the user and wait for a yes.
    Allergy names: use only dairy, gluten, soy, peanut, tree_nut, egg, shellfish (butter or paneer is dairy)."""
    return Preview(**call(ctx, service.preview_order, exclude_allergens, max_total))


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str) -> PlaceResult:
    """Place the previewed order. Only call after the user has said yes."""
    return PlaceResult(**call(ctx, service.place_order, confirmation_id))


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> OrderInfo:
    """Current status of one of the user's orders."""
    return OrderInfo(**call(ctx, service.track_order, order_id))


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> OrderInfo:
    """Cancel an order that is not yet being prepared."""
    return OrderInfo(**call(ctx, service.cancel_order, order_id))


@mcp.tool()
def order_history(ctx: Context) -> OrderList:
    """The user's recent orders, newest first."""
    return OrderList(orders=call(ctx, service.order_history))
