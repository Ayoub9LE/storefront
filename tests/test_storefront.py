import pytest
from fastapi.testclient import TestClient

from app import main

PRODUCTS = [{"id": 1, "name": "Casque", "price_cents": 7900, "stock": 4}]


@pytest.fixture
def client(monkeypatch):
    def fake_call(method, url, **kwargs):
        if url.endswith("/products"):
            return PRODUCTS
        if url.endswith("/checkout"):
            assert kwargs["json"]["items"] == [{"product_id": 1, "quantity": 2, "price_cents": 7900}]
            return {"id": 7, "total_cents": 15800}
        return {"items": {"1": 2}}

    monkeypatch.setattr(main, "call", fake_call)
    return TestClient(main.app)


def test_home_lists_products(client):
    page = client.get("/").text
    assert "Casque" in page and "79,00 €" in page


def test_checkout(client):
    client.cookies.set("cart_id", "abc")
    page = client.post("/checkout").text
    assert "Commande n° 7" in page and "158,00 €" in page
