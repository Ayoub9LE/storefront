import os
import pathlib
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Cookie, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import obs

HERE = pathlib.Path(__file__).parent
CATALOG = os.getenv("CATALOG_URL", "http://localhost:8001")
CART = os.getenv("CART_URL", "http://localhost:8002")
ORDER = os.getenv("ORDER_URL", "http://localhost:8003")
# Local : /static. Sur AWS : l'adresse CloudFront.
STATIC_URL = os.getenv("STATIC_URL", "/static").rstrip("/")

client = httpx.Client(timeout=3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    client.close()


# La readiness ne teste pas les API : si catalog tombe, retirer aussi
# tous les storefronts du load balancer aggraverait la panne.
app = FastAPI(title="storefront", lifespan=lifespan)
obs.setup(app, "storefront", lambda: None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["euros"] = lambda cents: f"{cents / 100:.2f} €".replace(".", ",")

CartId = Annotated[str | None, Cookie(alias="cart_id")]


def call(method: str, url: str, **kwargs):
    try:
        response = client.request(method, url, **kwargs)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Un service interne ne répond pas") from exc
    return response.json() if response.content else None


def page(request: Request, name: str, **context) -> HTMLResponse:
    context |= {"static_url": STATIC_URL, "version": obs.VERSION, "platform": obs.PLATFORM}
    return templates.TemplateResponse(request, name, context)


def cart_lines(cart_id: str | None) -> list[dict]:
    if not cart_id:
        return []
    items = call("GET", f"{CART}/carts/{cart_id}")["items"]
    products = {p["id"]: p for p in call("GET", f"{CATALOG}/products")} if items else {}
    return [products[int(pid)] | {"quantity": qty} for pid, qty in items.items() if int(pid) in products]


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return page(request, "home.html", products=call("GET", f"{CATALOG}/products"))


@app.get("/cart", response_class=HTMLResponse)
def show_cart(request: Request, cart_id: CartId = None):
    lines = cart_lines(cart_id)
    total = sum(line["price_cents"] * line["quantity"] for line in lines)
    return page(request, "cart.html", lines=lines, total=total)


@app.post("/cart/add/{product_id}")
def add(product_id: int, cart_id: CartId = None):
    cart_id = cart_id or uuid.uuid4().hex
    call("POST", f"{CART}/carts/{cart_id}/items", json={"product_id": product_id})
    response = RedirectResponse("/cart", status_code=303)
    response.set_cookie("cart_id", cart_id, httponly=True, samesite="lax", max_age=7 * 24 * 3600)
    return response


@app.post("/checkout", response_class=HTMLResponse)
def checkout(request: Request, cart_id: CartId = None):
    lines = cart_lines(cart_id)
    if not lines:
        return RedirectResponse("/cart", status_code=303)
    items = [
        {"product_id": line["id"], "quantity": line["quantity"], "price_cents": line["price_cents"]}
        for line in lines
    ]
    order = call("POST", f"{ORDER}/checkout", json={"cart_id": cart_id, "items": items})
    call("DELETE", f"{CART}/carts/{cart_id}")
    return page(request, "done.html", order=order)
