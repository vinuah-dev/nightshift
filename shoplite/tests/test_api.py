def _order(client, **kw):
    body = {"customer_email": "t@example.com", "region": "MH",
            "items": [{"product_id": 1, "qty": 2}]}
    body.update(kw)
    return client.post("/orders", json=body)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_list_products(client):
    r = client.get("/products?limit=3")
    assert r.status_code == 200 and len(r.json()) == 3


def test_get_product(client):
    r = client.get("/products/2")
    assert r.status_code == 200 and r.json()["price"] == 200.0


def test_missing_product_does_not_break_later_requests(client):
    for _ in range(12):
        assert client.get("/products/999").status_code == 404
    assert client.get("/products/1").status_code == 200


def test_order_without_coupon(client):
    r = _order(client)
    assert r.status_code == 201
    assert r.json()["total"] == 236.0


def test_order_with_coupon(client):
    r = _order(client, coupon=" welcome10 ")
    assert r.status_code == 201
    d = r.json()
    assert d["discount"] == 20.0 and d["total"] == 212.4


def test_get_new_and_old_orders(client):
    oid = _order(client).json()["id"]
    assert client.get(f"/orders/{oid}").status_code == 200
    assert client.get("/orders/1").status_code == 200


def test_pay_success_and_declined(client):
    oid = _order(client).json()["id"]
    r = client.post(f"/orders/{oid}/pay", json={"card": "4242424242424242"})
    assert r.status_code == 200 and r.json()["status"] in ("paid",)
    oid2 = _order(client).json()["id"]
    r2 = client.post(f"/orders/{oid2}/pay", json={"card": "4000000000000002"})
    assert r2.status_code == 200 and r2.json()["status"] == "declined"


def test_customer_orders(client):
    r = client.get("/customers/old@example.com/orders")
    assert r.status_code == 200 and r.json()[0]["id"] == 1
