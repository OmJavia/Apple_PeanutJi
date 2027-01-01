"""The Orders part of the web app: its pages, its API, and the lock that keeps customers' details private."""
from decimal import Decimal
import hmac
import os
from pathlib import Path
from typing import Annotated, Literal, Optional
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field

import config as c
import downloads
import loader
import orders
import push

ROOT = Path(__file__).parent
templates = Jinja2Templates(directory=str(ROOT / "templates"))
templates.env.filters |= {"money": orders.money, "when": orders.when, "units": orders.units, "shortage": orders.shortage}
router = APIRouter()


# ---------- the lock ----------
COOKIE, DAYS, SHORTEST = "signed_in", 180, 12


def password():
    return os.environ.get("APP_PASSWORD", "")


def _ticket():
    return hmac.new(password().encode(), b"signed in", "sha256").hexdigest()  # a new password signs everyone out


def missing(request):
    """What must be set before customers' details can be kept here. Nothing is needed on Om's own computer."""
    cloud = bool(os.environ.get("VERCEL"))
    if not cloud and request.url.hostname in ("localhost", "127.0.0.1"):
        return []
    need = [("APP_PASSWORD", f"A password of at least {SHORTEST} letters or numbers. It locks the whole site.",
             len(password()) >= SHORTEST)]
    if cloud:
        need += [("DATABASE_URL", "The address of a Postgres database. Without it, Vercel deletes every order within hours.",
                  bool(orders.db.postgres_url())),
                 ("VAPID_PRIVATE_KEY", "The key for phone alerts. Run python push.py on your computer to make one.",
                  bool(push.private_key()))]
    return [(name, why) for name, why, ready in need if not ready]


async def lock(request: Request, call_next):
    path = request.url.path
    api, private = path.startswith("/api/"), path.startswith(("/orders", "/api/orders", "/api/backup"))
    if path in ("/login", "/sw.js") or path.startswith("/static/"):
        return await call_next(request)
    if password() and not hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), _ticket().encode()):
        if api:
            return JSONResponse({"error": "Sign in first."}, status_code=401)
        return RedirectResponse("/login?next=" + quote(path + (f"?{request.url.query}" if request.url.query else "")), 303)
    if private and (need := missing(request)):
        if api:
            return JSONResponse({"error": "Not set up yet. Open Orders to see what is missing."}, status_code=503)
        return templates.TemplateResponse(request, "orders/setup.html", {"need": need}, status_code=503)
    answer = await call_next(request)
    if private:
        answer.headers["Cache-Control"] = "private, no-store"
    return answer


def _safe(path):
    """Only a page of this site, never another address."""
    return path if path.startswith("/") and not path.startswith(("//", "/\\")) else "/orders"


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/orders"):
    return templates.TemplateResponse(request, "orders/login.html", {"next": _safe(next), "wrong": False})


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, secret: Annotated[str, Form()], next: Annotated[str, Form()] = "/orders"):
    # shortcut: no limit on tries, which is fine for a long password. Add one if the password must be short.
    if not password() or not hmac.compare_digest(secret.encode(), password().encode()):
        return templates.TemplateResponse(request, "orders/login.html", {"next": _safe(next), "wrong": True}, status_code=401)
    answer = RedirectResponse(_safe(next), 303)
    answer.set_cookie(COOKIE, _ticket(), max_age=DAYS * 86400, httponly=True, samesite="lax",
                      secure=request.url.hostname not in ("localhost", "127.0.0.1"))
    return answer


@router.post("/logout")
def logout():
    answer = RedirectResponse("/login", 303)
    answer.delete_cookie(COOKIE)
    return answer


# ---------- what the pages send ----------
Text = Annotated[str, Field(max_length=300)]
Rupees = Annotated[Decimal, Field(ge=0, le=10_000_000, decimal_places=2)]
Count = Annotated[int, Field(ge=0, le=1_000_000)]


class Sent(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class LineIn(Sent):
    product_id: int = Field(ge=1, lt=2**31)
    quantity: int = Field(ge=1, le=1_000_000)


class PreviewIn(Sent):
    items: list[LineIn] = Field(max_length=200)
    discount: Rupees = Decimal(0)
    shipping: Rupees = Decimal(0)


class OrderIn(PreviewIn):
    request_id: UUID
    place_id: Optional[Text] = None
    customer: str = Field(min_length=1, max_length=120)
    address: Text = ""
    city: Text = ""
    state: Text = ""
    pin: str = Field(default="", pattern=r"^(\d{6})?$")
    phone: str = Field(default="", pattern=r"^(\+?[\d\s()-]{7,20})?$")
    email: str = Field(default="", max_length=200, pattern=r"^([^@\s]+@[^@\s]+\.[^@\s]+)?$")
    gstin: str = Field(default="", pattern=r"^(\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d])?$")
    payment_status: Literal[*orders.PAYMENT_STATUSES] = "Unpaid"
    payment_method: Literal[*orders.PAYMENT_METHODS] = ""
    note: str = Field(default="", max_length=1000)


class PaymentIn(Sent):
    status: Literal[*orders.PAYMENT_STATUSES]
    method: Literal[*orders.PAYMENT_METHODS] = ""


class ActionIn(Sent):
    action: Literal["process", "send", "cancel"]


class ProductIn(Sent):
    id: Optional[int] = Field(default=None, ge=1, lt=2**31)
    brand: Literal[*c.BRANDS]
    product: str = Field(min_length=1, max_length=80)
    pack: str = Field(min_length=1, max_length=30)
    price: Optional[Annotated[Decimal, Field(gt=0, le=10_000_000, decimal_places=2)]] = None
    gst: Decimal = Field(default=Decimal(0), ge=0, le=100, decimal_places=2)
    image: str = Field(default="", max_length=80_000, pattern=r"^(data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+)?$")
    low_at: Count = 5


class StockIn(Sent):
    seen: Count
    kind: Literal[*orders.STOCK_KINDS]
    quantity: Count
    note: Text = ""


class DeviceIn(Sent):
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(default="", max_length=200, pattern=r"^[\w-]*=*$")
    auth: str = Field(default="", max_length=100, pattern=r"^[\w-]*=*$")
    name: str = Field(default="", max_length=60)


# ---------- pages ----------
def _page(request, name, **values):
    return templates.TemplateResponse(request, f"orders/{name}.html", {"unread": orders.unread(), "push_key": push.public_key(), **values})


def _not_found(request):
    answer = _page(request, "message", title="Not found", text="There is nothing here. It may have been typed wrong.")
    answer.status_code = 404
    return answer


@router.get("/sw.js")
def service_worker():  # from the top of the site, so that it covers every page
    return FileResponse(ROOT / "static" / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/orders", response_class=HTMLResponse)
def orders_page(request: Request, show: str = "All orders", before: Optional[int] = None):
    push.send_waiting(tries=1)  # a slow push service must not hold up the page
    show = show if show in orders.FILTERS else "All orders"
    found, older = orders.listing(show, before)
    return _page(request, "list", tab="Orders", show=show, orders=found, older=older, counts=orders.counts(), open=orders.OPEN)


@router.get("/orders/new", response_class=HTMLResponse)
def new_order_page(request: Request, shop: str = ""):
    shops, _ = loader.load_shops() if shop else (None, None)
    found = [] if shops is None else shops[shops["place_id"] == shop].astype(object).to_dict("records")
    start = {"place_id": shop, **{k: loader.text(found[0][f]) for k, f in
                                  (("customer", "name"), ("address", "address"), ("phone", "phone"))}} if found else {}
    return _page(request, "new", tab="New order", request_id=str(uuid4()), start=start, city=c.CITY, state=c.STATE,
                 customers=[] if found else orders.customers(), payment_statuses=orders.PAYMENT_STATUSES,
                 payment_methods=orders.PAYMENT_METHODS,
                 products=[{k: p[k] for k in ("id", "brand", "product", "pack", "price", "free")} for p in orders.products()])


@router.get("/orders/products", response_class=HTMLResponse)
def products_page(request: Request):
    return _page(request, "products", tab="Products", products=orders.products())


@router.get("/orders/products/new", response_class=HTMLResponse)
def new_product_page(request: Request):
    return _page(request, "product", tab="Products", p=None, brands=c.BRANDS, kinds=orders.STOCK_KINDS)


@router.get("/orders/products/{product_id}", response_class=HTMLResponse)
def product_page(request: Request, product_id: int):
    found = orders.product(product_id) if 0 < product_id < 2**31 else None
    return _page(request, "product", tab="Products", p=found, brands=c.BRANDS, kinds=orders.STOCK_KINDS) if found else _not_found(request)


@router.get("/orders/notifications", response_class=HTMLResponse)
def notifications_page(request: Request):
    push.send_waiting(tries=1)  # a slow push service must not hold up the page
    return _page(request, "notifications", tab="Alerts", notifications=orders.notifications())


@router.get("/orders/{number}", response_class=HTMLResponse)
def received_page(request: Request, number: str):
    order = orders.get(number)
    if not order:
        return _not_found(request)
    orders.mark_read(number)
    return _page(request, "received", tab="Orders", o=order)


@router.get("/orders/{number}/invoice", response_class=HTMLResponse)
def invoice_page(request: Request, number: str):
    order = orders.get(number)
    if not order:
        return _not_found(request)
    orders.mark_read(number)
    return _page(request, "invoice", tab="Orders", o=order, business=c.BUSINESS, statuses=orders.ORDER_STATUSES,
                 payment_statuses=orders.PAYMENT_STATUSES, payment_methods=orders.PAYMENT_METHODS)


# ---------- API ----------
def _wrong(error):
    return JSONResponse({"error": str(error)}, status_code=409)


@router.get("/api/orders/{number}/pdf")
def invoice_pdf(number: str):
    order = orders.get(number)
    if not order:
        return JSONResponse({"error": "This order does not exist."}, status_code=404)
    return Response(downloads.build_invoice(order), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{order["number"]}.pdf"'})


@router.post("/api/orders/preview")
def preview_order(payload: PreviewIn):
    """The totals and shortages, worked out by the same code that saves the order."""
    try:
        items, totals = orders.preview(payload.model_dump())
    except orders.OrderError as error:
        return _wrong(error)
    return {"items": [{"product_id": i["id"], "line": orders.money(i["line"]), "available": i["available"], "short": i["short"]} for i in items],
            "totals": {k: orders.money(v) for k, v in totals.items()}}


@router.post("/api/orders")
def create_order(payload: OrderIn):
    order = payload.model_dump() | {"request_id": str(payload.request_id), "place_id": payload.place_id or None}
    if order["place_id"]:
        shops, _ = loader.load_shops()
        if shops is None or order["place_id"] not in set(shops["place_id"]):
            return _wrong("This shop is not on the map any more. Open New order again without it.")
    try:
        number, new = orders.create(order)
    except orders.OrderError as error:
        return _wrong(error)
    push.send_waiting()  # only now: the order is saved, and a failed alert can't undo it
    return {"number": number, "new": new, "url": f"/orders/{number}"}


@router.post("/api/orders/{number}/status")
def change_status(number: str, payload: ActionIn):
    try:
        return {"status": orders.act(number, payload.action)}
    except orders.OrderError as error:
        return _wrong(error)


@router.post("/api/orders/{number}/payment")
def change_payment(number: str, payload: PaymentIn):
    try:
        orders.set_payment(number, payload.status, payload.method)
    except orders.OrderError as error:
        return _wrong(error)
    return {"ok": True}


@router.post("/api/orders/products/save")
def save_product(payload: ProductIn):
    try:
        return {"id": orders.save_product(payload.model_dump(), payload.id)}
    except orders.OrderError as error:
        return _wrong(error)


@router.post("/api/orders/products/from-rates")
def products_from_rates():
    return {"added": orders.products_from_rates()}


@router.post("/api/orders/products/{product_id}/stock")
def change_stock(product_id: int, payload: StockIn):
    try:
        orders.set_stock(product_id, payload.seen, payload.kind, payload.quantity, payload.note)
    except orders.OrderError as error:
        return _wrong(error)
    return {"ok": True}


@router.post("/api/orders/notifications/read")
def read_all():
    orders.mark_read()
    return {"ok": True}


@router.post("/api/orders/push/on")
def push_on(payload: DeviceIn):
    if not push.SERVICES.fullmatch(payload.endpoint) or not payload.p256dh or not payload.auth:
        return _wrong("This browser's alert service is not known. Use Chrome, Edge, Firefox or Safari.")
    push.add_device(payload.endpoint, payload.p256dh, payload.auth, payload.name)
    return {"ok": True}


@router.post("/api/orders/push/off")
def push_off(payload: DeviceIn):
    push.remove_device(payload.endpoint)
    return {"ok": True}


@router.post("/api/orders/push/test")
def push_test(payload: DeviceIn):
    status, error = push.send_test(payload.endpoint)
    return {"ok": True} if status == "sent" else _wrong(error)
