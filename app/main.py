"""Web app: REST commerce API plus the MCP endpoint at /mcp."""
import asyncio
import json
import logging
import os
import time
from pathlib import Path
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import auth, genie, rules, service, weather
from .db import Restaurant, session
from .mcp_server import mcp
from .rules import Refused
from .seed import seed

# Host checking is off because every request needs a bearer token and no cookies are used.
mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp", stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


@asynccontextmanager
async def lifespan(_app):
    seed()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)

STATUS = {"NOT_FOUND": 404, "BAD_LOGIN": 401, "EMAIL_TAKEN": 409,
          "GROUP_NOT_FOUND": 404, "GROUP_EXPIRED": 410, "NOT_A_GUEST": 403, "GROUP_FULL": 409}
TRACK_TICK = 1.0  # seconds between reads of a tracked order's status
KEEP_ALIVE = 15.0  # seconds of quiet before the tracking stream sends a comment line


@app.exception_handler(Refused)
def refused(_request, e: Refused):
    return JSONResponse({"code": e.code, "message": e.message, **e.details}, STATUS.get(e.code, 422))


@app.exception_handler(genie.Busy)
def busy(_request, e: genie.Busy):
    return JSONResponse({"code": "BUSY", "message": str(e)}, 409)


@app.exception_handler(genie.StalePreview)
def stale_preview(_request, e: genie.StalePreview):
    return JSONResponse({"code": "STALE_PREVIEW", "message": str(e)}, 409)


@app.middleware("http")
async def require_token_for_mcp(request: Request, call_next):
    if request.url.path.rstrip("/") == "/mcp":
        # The lookup reads the database, which blocks; run it in a worker thread so a slow
        # database does not stop the server answering everyone else meanwhile.
        user_id = await run_in_threadpool(auth.user_id_for, request.headers.get("authorization"))
        if user_id is None:
            return JSONResponse({"code": "UNAUTHORIZED", "message": "Send Authorization: Bearer <token>"},
                                401, headers={"WWW-Authenticate": "Bearer"})
    return await call_next(request)


# Simple per-address limit on the open endpoints (resets on restart).
recent: dict[str, deque] = defaultdict(deque)
# Set TRUST_PROXY=1 only when the app runs behind exactly one reverse proxy.
TRUST_PROXY = os.getenv("TRUST_PROXY") == "1"


def client_ip(request: Request) -> str:
    """The caller's address. A client can write any X-Forwarded-For it likes, so the header
    is used only behind our proxy, and then only its LAST entry: the one the proxy added."""
    if TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(request: Request):
    hits = recent[client_ip(request)]
    while hits and hits[0] < time.time() - 60:
        hits.popleft()
    if len(hits) >= 60:
        raise HTTPException(429, "Too many requests, wait a minute")
    hits.append(time.time())


# Group routes reachable without an account have their own, larger per-address limit (guests
# poll the shared list), so guessing codes is slow and the sign-up limit is not used up.
group_recent: dict[str, deque] = defaultdict(deque)
GROUP_LIMIT = 120  # requests a minute per address


def group_rate_limit(request: Request):
    hits = group_recent[client_ip(request)]
    while hits and hits[0] < time.time() - 60:
        hits.popleft()
    if len(hits) >= GROUP_LIMIT:
        raise HTTPException(429, "Too many requests, wait a minute")
    hits.append(time.time())


def current_user(authorization: str | None = Header(None)) -> int:
    user_id = auth.user_id_for(authorization)
    if user_id is None:
        raise HTTPException(401, "Missing or bad bearer token")
    return user_id


class Profile(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = Field(500, gt=0)
    address: str = ""


class ProfileEdit(BaseModel):
    """Every field is required: with defaults, a partial body would quietly reset the rest."""
    diet: str
    allergens: list[str]
    city: str
    budget: int = Field(gt=0)
    address: str
    # Optional: the spot from "Use my location". Left out, the saved spot is kept.
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    area: str | None = None  # or one of the city's areas from /api/options
    use_city_centre: bool = False


class Signup(Profile):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8)


class Login(BaseModel):
    email: str
    password: str


class Item(BaseModel):
    dish_id: str
    quantity: int = 1
    exclude_allergens: list[str] = []
    max_total: int | None = None


class Quantity(BaseModel):
    quantity: int


class Place(BaseModel):
    confirmation_id: str


class ChatMessage(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=2000)
    # The page's language picker. Optional; Genie uses it only until a message has a clear language.
    language: Literal["english", "hinglish"] | None = None


class ReviewPreview(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)


class ConfirmPreview(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    preview_number: int


@app.get("/health")
def health():
    """For the host's health check: the app is up and the database answers. A plain def, so
    FastAPI runs it in a worker thread and a slow database does not block other requests."""
    try:
        with session() as s:
            s.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logging.getLogger("health").exception("Database check failed")  # details only in the log
        return JSONResponse({"ok": False, "database": "unreachable"}, 503)
    return {"ok": True, "database": "ok"}


# ---------- the web page ----------

STATIC = Path(__file__).parent / "static"
# Only our own script and style files may run or load on the page: no inline scripts.
# no-cache: the browser may keep a copy but asks us first, so a deploy shows at once.
PAGE_HEADERS = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
                "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"}


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(STATIC / "index.html", headers=PAGE_HEADERS)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def fresh_static_files(request: Request, call_next):
    """Without this, a browser may keep an old style.css or app.js after a deploy and show the new
    page with old styles. no-cache makes it check first; an unchanged file costs a short 304 reply."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/group/{code}", include_in_schema=False)
def group_page(code: str):
    """The guest page. It reads the code from the address; the API checks it."""
    return FileResponse(STATIC / "group.html", headers=PAGE_HEADERS)


@app.get("/api/options")
def options():
    """The choices for the sign-up and profile forms, from the same lists the server checks."""
    with session() as s:
        cities = sorted({row.city for row in s.query(Restaurant.city)})
    diets = [d for d in ("veg", "jain", "eggetarian", "nonveg") if d in rules.DIETS]
    areas = {city: list(rules.AREAS.get(city, {})) for city in cities}
    return {"diets": diets, "allergens": sorted(rules.ALLERGENS), "cities": cities, "areas": areas}


@app.post("/api/eval/token", dependencies=[Depends(rate_limit)])
def eval_token(profile: Profile):
    """Test hook from the brief: a fresh user with this profile."""
    return {"token": auth.create_user(profile.model_dump())}


@app.post("/api/signup", dependencies=[Depends(rate_limit)])
def signup(body: Signup):
    profile = body.model_dump(exclude={"email", "password"})
    return {"token": auth.create_user(profile, body.email, body.password)}


@app.post("/api/login", dependencies=[Depends(rate_limit)])
def log_in(body: Login):
    return {"token": auth.login(body.email, body.password)}


@app.post("/api/logout")
def log_out(user=Depends(current_user), authorization: str = Header()):
    auth.logout(authorization)
    return {"ok": True}


@app.get("/api/suggestions")
async def suggestions(max_price: int | None = None, warm: bool = False, user=Depends(current_user)):
    """Up to three dishes for the time of day and, if Open-Meteo answers, the weather. Only from
    open restaurants, filtered like search (diet, allergies, the stated limit). Not an MCP tool."""
    city = (await run_in_threadpool(service.get_profile, user))["city"]
    now = await weather.condition(city)  # None if unknown: the weather is skipped
    return await run_in_threadpool(service.suggest, user, now, max_price, warm)


@app.get("/api/usual")
def usual_dish(max_price: int | None = None, user=Depends(current_user)):
    """The user's usual dish from past orders, if it passes today's checks. Not an MCP tool."""
    return service.usual(user, max_price)


# ---------- group orders ----------
# Guests send X-Guest-Token, which no other route accepts. They can never preview or place.

class GroupStart(BaseModel):
    restaurant_id: str | None = None


class GroupJoin(BaseModel):
    name: str
    diet: str = "nonveg"
    allergens: list[str] = []


class GroupItemIn(BaseModel):
    dish_id: str
    quantity: int = 1


@app.post("/api/groups")
def start_group(body: GroupStart, user=Depends(current_user)):
    return service.start_group(user, body.restaurant_id)


@app.get("/api/groups/{code}/host")
def group_for_host(code: str, user=Depends(current_user)):
    return service.group_view(code, host_id=user)


@app.post("/api/groups/{code}/import")
def import_group(code: str, user=Depends(current_user)):
    return service.import_group(user, code)


@app.get("/api/groups/{code}", dependencies=[Depends(group_rate_limit)])
def group(code: str, x_guest_token: str | None = Header(None)):
    return service.group_view(code, x_guest_token)


@app.post("/api/groups/{code}/join", dependencies=[Depends(group_rate_limit)])
def join_group(code: str, body: GroupJoin):
    return service.join_group(code, body.name, body.diet, body.allergens)


@app.get("/api/groups/{code}/menu", dependencies=[Depends(group_rate_limit)])
def group_menu(code: str, x_guest_token: str | None = Header(None)):
    return service.group_menu(code, x_guest_token)


@app.post("/api/groups/{code}/items", dependencies=[Depends(group_rate_limit)])
def add_group_item(code: str, body: GroupItemIn, x_guest_token: str | None = Header(None)):
    return service.add_group_item(code, x_guest_token, body.dish_id, body.quantity)


@app.delete("/api/groups/{code}/items/{item_id}", dependencies=[Depends(group_rate_limit)])
def remove_group_item(code: str, item_id: int, x_guest_token: str | None = Header(None),
                      authorization: str | None = Header(None)):
    host = auth.user_id_for(authorization) if authorization else None  # the host, if signed in
    return service.remove_group_item(code, item_id, host, x_guest_token)


@app.get("/api/profile")
def profile(user=Depends(current_user)):
    return service.get_profile(user)


@app.put("/api/profile")
def edit_profile(body: ProfileEdit, user=Depends(current_user)):
    return service.update_profile(user, **body.model_dump())


@app.delete("/api/profile/chat-allergens/{name}")
def remove_chat_allergen(name: str, user=Depends(current_user)):
    return service.remove_chat_allergen(user, name)


@app.get("/api/restaurants")
def restaurants(query: str = "", cuisine: str = "", veg_only: bool = False, max_price: int | None = None,
                min_rating: float = 0, max_eta: int | None = None, user=Depends(current_user)):
    return service.search(user, query=query, cuisine=cuisine, veg_only=veg_only, max_price=max_price,
                          min_rating=min_rating, max_eta=max_eta)


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user=Depends(current_user)):
    return service.menu(user, restaurant_id)


@app.get("/api/cart")
def cart(user=Depends(current_user)):
    return service.view_cart(user)


@app.post("/api/cart/items")
def add_item(item: Item, user=Depends(current_user)):
    return service.add_to_cart(user, item.dish_id, item.quantity, item.exclude_allergens, item.max_total)


@app.patch("/api/cart/items/{dish_id}")
def change_item(dish_id: str, body: Quantity, user=Depends(current_user)):
    return service.set_quantity(user, dish_id, body.quantity)


@app.delete("/api/cart")
def empty_cart(user=Depends(current_user)):
    return service.clear_cart(user)


@app.delete("/api/cart/limit")
def forget_limit(user=Depends(current_user)):
    return service.forget_limit(user)


@app.post("/api/orders/preview")
def preview(user=Depends(current_user)):
    return service.preview_order(user)


@app.post("/api/orders")
def place(body: Place, user=Depends(current_user)):
    return service.place_order(user, body.confirmation_id)


@app.get("/api/orders")
def orders(user=Depends(current_user)):
    return service.order_history(user)


@app.get("/api/orders/{order_id}")
def track(order_id: str, user=Depends(current_user)):
    return service.track_order(user, order_id)


@app.get("/api/orders/{order_id}/stream")
async def track_stream(order_id: str, user=Depends(current_user)):
    """Live tracking: one server-sent event per status change, closed at DELIVERED or
    CANCELLED. Status is still worked out from the clock when read; this only reads it again
    every TRACK_TICK seconds and sends it when it changed."""
    # Another user's order: 404 here, before any event. The database is read in a worker thread.
    first = await run_in_threadpool(service.track_order, user, order_id)

    async def stream():
        order, sent, quiet = first, None, 0.0
        while True:
            if order["status"] != sent:
                sent, quiet = order["status"], 0.0
                yield sse("status", order | {"can_cancel": sent in service.CANCELLABLE})
                if sent in service.FINAL:
                    return
            elif quiet >= KEEP_ALIVE:  # a comment line, so proxies do not close a quiet stream
                quiet = 0.0
                yield ": still here\n\n"
            await asyncio.sleep(TRACK_TICK)
            quiet += TRACK_TICK
            order = await run_in_threadpool(service.track_order, user, order_id)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, user=Depends(current_user)):
    return service.cancel_order(user, order_id)


@app.post("/api/genie/chat")
async def genie_chat(body: ChatMessage, user=Depends(current_user), authorization: str = Header()):
    """Talk to Genie. Async, because Genie calls this same server's /mcp while it waits."""
    token = authorization.partition(" ")[2].strip()
    genie.claim_turn(user, body.conversation_id)  # a second message meanwhile gets a 409
    try:
        return await genie.chat(user, token, body.conversation_id, body.message, language=body.language)
    finally:
        genie.release_turn(user, body.conversation_id)


@app.post("/api/genie/confirm")
async def genie_confirm(body: ConfirmPreview, user=Depends(current_user), authorization: str = Header()):
    """The Confirm button under a preview. Our code places the order, by the same path as
    typing yes; the model is not asked. Tool calls come back in the same form as the stream."""
    token = authorization.partition(" ")[2].strip()
    genie.claim_turn(user, body.conversation_id)
    try:
        answer = await genie.confirm(user, token, body.conversation_id, body.preview_number)
    finally:
        genie.release_turn(user, body.conversation_id)
    return answer | {"tool_calls": [genie.public_tool(entry) for entry in answer["tool_calls"]]}


turn_tasks: set[asyncio.Task] = set()  # asyncio keeps only weak references to running tasks


@app.post("/api/genie/review")
async def genie_review(body: ReviewPreview, user=Depends(current_user), authorization: str = Header()):
    """The "Review updated order" button: our code previews the current cart; the model is
    not asked. Tool calls come back in the same form as the stream."""
    token = authorization.partition(" ")[2].strip()
    genie.claim_turn(user, body.conversation_id)
    try:
        answer = await genie.review(user, token, body.conversation_id)
    finally:
        genie.release_turn(user, body.conversation_id)
    return answer | {"tool_calls": [genie.public_tool(entry) for entry in answer["tool_calls"]]}


@app.post("/api/genie/chat/stream")
async def genie_chat_stream(body: ChatMessage, user=Depends(current_user), authorization: str = Header()):
    """Talk to Genie, with server-sent events: one `tool` event per tool call as it happens,
    then one `reply` event (the same as /api/genie/chat gives, without tool_calls).

    The turn runs as its own task, which releases the conversation when it ends. So the
    turn finishes, and the conversation is free again, even if the page stops reading."""
    token = authorization.partition(" ")[2].strip()
    genie.claim_turn(user, body.conversation_id)  # before streaming, so "busy" is a plain 409
    events: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(genie.chat(user, token, body.conversation_id, body.message,
                                          on_tool=events.put_nowait, language=body.language))
    turn_tasks.add(task)

    def turn_done(_task):
        turn_tasks.discard(task)
        genie.release_turn(user, body.conversation_id)
        events.put_nowait(None)  # tells the stream below that the turn is over

    task.add_done_callback(turn_done)

    async def stream():
        while (entry := await events.get()) is not None:
            yield sse("tool", genie.public_tool(entry))
        try:
            answer = task.result()
        except Exception:  # genie.chat catches errors itself; this is only a last resort
            answer = {"reply": "Sorry, something went wrong on my side. Please try again.",
                      "options": None, "preview": None, "awaiting_yes": False}
        answer.pop("tool_calls", None)  # already sent, one event each
        yield sse("reply", answer)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


app.mount("/", mcp_app)
