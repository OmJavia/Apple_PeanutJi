"""Orders, stock, alerts and the lock. Set TEST_DATABASE_URL to run the same tests on Postgres, in a schema of their own."""
from concurrent.futures import ThreadPoolExecutor
import os
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

import app as web_app
import config as c
import db
import orders
import push

PHONE = {"endpoint": "https://fcm.googleapis.com/fcm/send/phone-1", "p256dh": "BPk", "auth": "aa", "name": "Android phone"}


@pytest.fixture(params=["sqlite", "postgres"])
def client(request, folder, monkeypatch):
    for name in ("DATABASE_URL", "POSTGRES_URL", "APP_PASSWORD", "VERCEL", "VAPID_PRIVATE_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(push, "KEY_FILE", folder / "push_key")
    monkeypatch.setattr(push, "WAITS", (0, 0, 0))
    (folder / "places_2026-12-31.csv").write_text(
        "place_id,name,type,area,lat,lon,category,address,phone,rating,reviews,map\n"
        'p1,Sharma Kirana,Kirana and wholesale,Vijay Nagar,22.76,75.891,Grocery,"Scheme 54, Indore",+91 98260 11111,4.5,20,https://maps.google.com/?q=p1\n')
    with TestClient(web_app.app, base_url="http://localhost") as browser:
        if request.param == "sqlite":
            yield browser
            return
        url = os.environ.get("TEST_DATABASE_URL")
        if not url:
            pytest.skip("TEST_DATABASE_URL is not set")
        import psycopg
        schema = f"test_{uuid4().hex}"
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(f"CREATE SCHEMA {schema}")
            monkeypatch.setenv("DATABASE_URL", f"{url}{'&' if '?' in url else '?'}options=-csearch_path%3D{schema}")
            yield browser
            admin.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def sent(monkeypatch):
    """What was sent to phones. Put an answer in sent.fail to make the push service refuse."""
    class Box(list):
        fail = []

    box = Box()

    def fake(subscription, data, **how):
        if box.fail:
            code = box.fail.pop(0)
            raise push.WebPushException("no", response=type("R", (), {"status_code": code})())
        box.append((subscription["endpoint"], push.json.loads(data), how))
    monkeypatch.setattr(push, "webpush", fake)
    return box


def add(client, name, price, stock, gst=0):
    body = {"brand": c.APPLE, "product": name, "pack": "5 kg", "price": str(price), "gst": gst}
    answer = client.post("/api/orders/products/save", json=body)
    assert answer.status_code == 200, answer.text
    if stock:
        assert count(client, answer.json()["id"], stock).status_code == 200
    return answer.json()["id"]


def count(client, product_id, now):
    seen = orders.product(product_id)["on_hand"]
    return client.post(f"/api/orders/products/{product_id}/stock", json={"seen": seen, "kind": "Count corrected", "quantity": now})


def body(*lines, **more):
    return {"request_id": str(uuid4()), "customer": "Rajesh Sharma", "items": [{"product_id": p, "quantity": q} for p, q in lines], **more}


def order(client, *lines, **more):
    answer = client.post("/api/orders", json=body(*lines, **more))
    assert answer.status_code == 200, answer.text
    return answer.json()["number"]


def act(client, number, action):
    return client.post(f"/api/orders/{number}/status", json={"action": action})


def stock_adds_up():
    """The history explains the stock, and what is kept is exactly what open orders hold."""
    with db.connect() as con:
        for p in db.rows(con, "SELECT * FROM products"):
            moves = db.rows(con, "SELECT COALESCE(SUM(on_hand_change), 0) AS h, COALESCE(SUM(reserved_change), 0) AS r "
                                 "FROM stock_moves WHERE product_id=?", (p["id"],))[0]
            held = db.rows(con, "SELECT COALESCE(SUM(reserved), 0) AS r FROM order_items WHERE product_id=?", (p["id"],))[0]["r"]
            assert (p["on_hand"], p["reserved"]) == (moves["h"], moves["r"]) and p["reserved"] == held <= p["on_hand"]


# ---------- 1: a normal order ----------
def test_normal_order_total_invoice_and_alert(client, sent):
    a, b = add(client, "Product A", 1000, 10), add(client, "Product B", 500, 10)
    assert client.post("/api/orders/push/on", json=PHONE).status_code == 200
    number = order(client, (a, 2), (b, 3))
    o = orders.get(number)
    assert o["total"] == 350000 and not o["short_items"] and o["status"] == orders.RECEIVED
    page = client.get(f"/orders/{number}/invoice").text
    for text in ("Product A", "Product B", "₹3,500", "Rajesh Sharma", "Stock available"):
        assert text in page
    assert "NOT ENOUGH STOCK" not in page
    (endpoint, message, how), = sent
    assert endpoint == PHONE["endpoint"] and message["url"] == f"/orders/{number}" and how["headers"]["Urgency"] == "high"
    assert message["body"].splitlines()[:2] == [f"#{number} · Total ₹3,500", "Product A 5 kg × 2 — ₹1,000 each"]
    assert "₹3,500" in client.get(message["url"]).text
    assert client.get(f"/api/orders/{number}/pdf").content.startswith(b"%PDF")


def test_money_is_exact(client, sent):
    a, b = add(client, "A", "1000.50", 9, gst=5), add(client, "B", 350, 9, gst=18)
    o = orders.get(order(client, (a, 2), (b, 3), discount="100", shipping="40.25"))
    # 3051 goods, less 100. GST: 2001 and 1050, each less its share of the discount
    tax = round((200100 * .05 + 105000 * .18) * (305100 - 10000) / 305100)
    assert (o["subtotal"], o["discount"], o["tax"], o["shipping"]) == (305100, 10000, tax, 4025)
    assert o["total"] == 305100 - 10000 + tax + 4025
    assert orders.money(430050) == "₹4,300.50" and orders.money(12345600) == "₹1,23,456" and orders.money(5) == "₹0.05"


def test_old_invoices_keep_their_price(client, sent):
    a = add(client, "A", 1000, 5)
    number = order(client, (a, 1))
    client.post("/api/orders/products/save", json={"id": a, "brand": c.APPLE, "product": "New name", "pack": "9 kg", "price": "9999"})
    o = orders.get(number)
    assert (o["total"], o["items"][0]["price"], o["items"][0]["product"]) == (100000, 100000, "A")


# ---------- 2 and 3: not enough stock ----------
def test_one_short_item(client, sent):
    number = order(client, (add(client, "Product A", 100, 2), 3))
    item = orders.get(number)["items"][0]
    assert (item["quantity"], item["available"], item["short"]) == (3, 2, 1)
    page = client.get(f"/orders/{number}/invoice").text
    for text in ("SHORT BY 1 UNIT<", "NOT ENOUGH STOCK!", "Product A 5 kg: 3 ordered, 2 available. 1 additional unit required."):
        assert text in page
    assert "1 ITEM HAS INSUFFICIENT STOCK" in client.get(f"/orders/{number}").text
    assert act(client, number, "send").json()["status"] == orders.PARTLY  # never fulfilled while a unit is missing
    assert client.get(f"/api/orders/{number}/pdf").status_code == 200


def test_several_short_items_are_told_apart(client, sent):
    ids = [add(client, n, 100, s) for n, s in (("A", 3), ("B", 1), ("C", 10))]
    client.post("/api/orders/push/on", json=PHONE)
    number = order(client, *zip(ids, (5, 4, 2)))
    assert [i["short"] for i in orders.get(number)["items"]] == [2, 3, 0]
    page = client.get(f"/orders/{number}/invoice").text
    assert "SHORT BY 2 UNITS" in page and "SHORT BY 3 UNITS" in page and page.count("● AVAILABLE") == 1
    assert "⚠ 2 items have insufficient stock" in sent[0][1]["body"]
    assert number in client.get("/orders", params={"show": "Insufficient stock"}).text


# ---------- 4: alerts ----------
def test_alerts_are_sent_once_and_a_failure_never_loses_the_order(client, sent):
    a = add(client, "A", 100, 50)
    client.post("/api/orders/push/on", json=PHONE)
    sent.fail = [500, 503, 429]
    first = order(client, (a, 1))
    assert not sent and orders.get(first)
    assert "1 not sent: The push service answered 429" in client.get("/orders/notifications").text or sent  # opening it tries again
    client.get("/orders")
    assert [m["tag"] for _, m, _ in sent] == [first]
    more = [order(client, (a, 1)) for _ in range(3)]
    assert [m["tag"] for _, m, _ in sent] == [first, *more]
    assert sent[-1][1]["unread"] == 4


def test_a_phone_that_turned_alerts_off_is_forgotten(client, sent):
    a = add(client, "A", 100, 5)
    client.post("/api/orders/push/on", json=PHONE)
    sent.fail = [410]
    order(client, (a, 1))
    assert db.table("push_devices").empty and db.table("push_deliveries")["status"].tolist() == ["failed"]
    assert "Alerts were turned off on this device" in client.get("/orders/notifications").text


def test_alert_list_read_and_unread(client, sent):
    a = add(client, "A", 100, 5)
    one, two = order(client, (a, 1)), order(client, (a, 1))
    assert orders.unread() == 2
    client.get(f"/orders/{one}")
    assert orders.unread() == 1 and [bool(n["read_at"]) for n in orders.notifications()] == [False, True]
    client.post("/api/orders/notifications/read")
    assert orders.unread() == 0 and two in client.get("/orders/notifications").text


def test_alerts_go_only_to_real_push_services(client):
    for bad in ("http://fcm.googleapis.com/x", "https://evil.example/fcm.googleapis.com/x", "https://fcm.googleapis.com.evil.example/x",
                "http://169.254.169.254/latest"):
        assert client.post("/api/orders/push/on", json=PHONE | {"endpoint": bad}).status_code == 409
    assert db.table("push_devices").empty
    for good in ("https://web.push.apple.com/Q1", "https://updates.push.services.mozilla.com/wpush/v2/x"):
        assert client.post("/api/orders/push/on", json=PHONE | {"endpoint": good}).status_code == 200


def test_the_real_library_signs_and_encrypts(client, monkeypatch):
    """Only the network is fake here: the key, the signature and the encryption are real."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    import pywebpush
    posts, phone = [], ec.generate_private_key(ec.SECP256R1())
    p256dh = push._b64(phone.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))
    monkeypatch.setattr(pywebpush.requests, "post", lambda url, **k: posts.append((url, k)) or type("R", (), {"status_code": 201})())
    client.post("/api/orders/push/on", json=PHONE | {"p256dh": p256dh, "auth": push._b64(b"0" * 16)})
    order(client, (add(client, "A", 100, 5), 1))
    url, how = posts[0]
    headers = {k.lower(): v for k, v in how["headers"].items()}
    assert url == PHONE["endpoint"] and headers["authorization"].startswith("vapid t=") and push.public_key() in headers["authorization"]
    import http_ece
    assert b"New Order Received!" in http_ece.decrypt(how["data"], private_key=phone, auth_secret=b"0" * 16)


# ---------- 5: stock stays right ----------
def test_orders_at_the_same_time_never_share_a_unit(client, sent):
    a = add(client, "A", 100, 10)
    with ThreadPoolExecutor(8) as pool:
        numbers = list(pool.map(lambda _: order(client, (a, 3)), range(8)))
    assert len(set(numbers)) == 8
    assert sorted((orders.get(n)["ready"] for n in numbers), reverse=True) == [3, 3, 3, 1, 0, 0, 0, 0]
    stock_adds_up()
    with ThreadPoolExecutor(8) as pool:  # every order sent twice, all together
        list(pool.map(lambda n: act(client, n, "send"), numbers * 2))
    assert orders.product(a)["on_hand"] == 0 and sum(orders.get(n)["sent"] for n in numbers) == 10
    stock_adds_up()


def test_the_same_order_sent_again_is_one_order(client, sent):
    a = add(client, "A", 100, 10)
    client.post("/api/orders/push/on", json=PHONE)
    same = body((a, 2))
    with ThreadPoolExecutor(5) as pool:
        answers = [r.json() for r in pool.map(lambda _: client.post("/api/orders", json=same), range(5))]
    assert len({x["number"] for x in answers}) == 1 and sum(x["new"] for x in answers) == 1
    assert len(sent) == 1 and orders.product(a)["reserved"] == 2


def test_cancel_frees_stock_for_the_next_order(client, sent):
    a = add(client, "A", 100, 5)
    one, two = order(client, (a, 5)), order(client, (a, 4))
    assert orders.get(two)["items"][0]["short"] == 4
    assert act(client, one, "cancel").status_code == 200 and act(client, one, "cancel").status_code == 409
    assert orders.get(two)["short_items"] == [] and orders.product(a)["on_hand"] == 5
    stock_adds_up()


def test_part_sent_then_new_stock_then_fulfilled(client, sent):
    a = add(client, "A", 100, 2)
    number = order(client, (a, 3))
    assert act(client, number, "process").json()["status"] == orders.PROCESSING
    assert act(client, number, "send").json()["status"] == orders.PARTLY
    assert act(client, number, "send").status_code == 409  # a second press
    assert "1 left to send, 0 available" in client.get(f"/orders/{number}/invoice").text
    assert count(client, a, 10).status_code == 200
    assert act(client, number, "send").json()["status"] == orders.FULFILLED
    assert orders.product(a)["on_hand"] == 9 and act(client, number, "cancel").status_code == 409
    stock_adds_up()


def test_cancel_after_part_sent_puts_the_units_back(client, sent):
    a = add(client, "A", 100, 2)
    number = order(client, (a, 3))
    act(client, number, "send")
    assert act(client, number, "cancel").json()["status"] == orders.CANCELLED
    assert (orders.product(a)["on_hand"], orders.product(a)["reserved"]) == (2, 0)
    stock_adds_up()


def test_stock_changes(client, sent):
    a = add(client, "A", 100, 6)
    old, new = order(client, (a, 4)), order(client, (a, 2))
    url = f"/api/orders/products/{a}/stock"
    lost = {"seen": 6, "kind": "Damaged or lost", "quantity": 1}
    assert client.post(url, json=lost).status_code == 200
    assert client.post(url, json=lost).status_code == 409  # pressed twice: the page is out of date
    assert [orders.get(n)["short_items"] == [] for n in (old, new)] == [True, False]  # the newest order waits
    assert client.post(url, json=lost | {"seen": 5, "quantity": 9}).status_code == 409
    assert orders.product(a)["on_hand"] == 5
    stock_adds_up()


# ---------- what is refused ----------
@pytest.mark.parametrize("wrong", [{"customer": " "}, {"pin": "4520"}, {"gstin": "abc"}, {"discount": "-1"}, {"discount": "1.005"},
                                   {"items": [{"product_id": 1, "quantity": 0}]}, {"items": [{"product_id": 1, "quantity": 1.5}]},
                                   {"payment_status": "Free"}])
def test_wrong_orders_are_refused(client, sent, wrong):
    add(client, "A", 100, 5)
    assert client.post("/api/orders", json=body((1, 1)) | wrong).status_code == 422
    assert db.table("orders").empty and db.table("notifications").empty


def test_orders_that_make_no_sense_save_nothing(client, sent):
    a = add(client, "A", 100, 5)
    free = client.post("/api/orders/products/save", json={"brand": c.APPLE, "product": "No price", "pack": "1 kg"}).json()["id"]
    for lines, more in (((), {}), (((a, 1), (a, 2)), {}), (((99, 1),), {}), (((free, 1),), {}), (((a, 1),), {"discount": "101"}),
                        (((a, 1),), {"place_id": "nowhere"})):
        answer = client.post("/api/orders", json=body(*lines, **more))
        assert answer.status_code == 409 and answer.json()["error"]
    assert db.table("orders").empty and orders.product(a)["reserved"] == 0
    bad = client.post("/api/orders", json=body((a, 1), customer="<script>alert(1)</script>"))
    assert "<script>alert(1)" not in client.get(bad.json()["url"]).text + client.get("/orders").text + client.get("/orders/new").text


# ---------- the rest of the app ----------
def test_an_order_shows_on_the_map_and_cancelling_sets_a_follow_up(client, sent):
    a = add(client, "A", 100, 9)
    assert "Scheme 54, Indore" in client.get("/orders/new", params={"shop": "p1"}).text
    one, two = order(client, (a, 1), place_id="p1"), order(client, (a, 2), place_id="p1")
    shop = db.shop_visit("p1")
    assert (shop["result"], shop["order_value"], shop["shop_name"], shop["next_date"]) == (c.ORDER, 300, "Sharma Kirana", None)
    act(client, one, "cancel")
    assert db.shop_visit("p1")["order_value"] == 200
    act(client, two, "cancel")
    assert db.shop_visit("p1")["result"] == c.VISITED and db.shop_visit("p1")["next_date"]


def test_lists_pages_and_backup(client, sent, tmp_path):
    a = add(client, "A", 100, 500)
    numbers = [order(client, (a, 1)) for _ in range(orders.PAGE + 2)]
    first = client.get("/orders").text
    assert numbers[-1] in first and numbers[0] not in first and "Older orders" in first
    assert numbers[0] in client.get("/orders", params={"before": 3}).text
    act(client, numbers[0], "process")
    act(client, numbers[1], "cancel")
    act(client, numbers[2], "send")
    assert orders.counts() == {"All orders": 52, "New": 49, "Pending": 50, "Insufficient stock": 0, "Processing": 1, "Completed": 1, "Cancelled": 1}
    assert client.post(f"/api/orders/{numbers[0]}/payment", json={"status": "Paid", "method": "UPI"}).status_code == 200
    assert orders.get(numbers[0])["payment_method"] == "UPI"
    for path in ("/orders/new", "/orders/products", "/orders/products/new", f"/orders/products/{a}", "/orders?show=nonsense", "/"):
        assert client.get(path).status_code == 200
    for path in ("/orders/ORD-1", "/orders/ORD-1/invoice", "/orders/products/999", "/api/orders/ORD-1/pdf"):
        assert client.get(path).status_code == 404
    copy = tmp_path / "copy.db"
    copy.write_bytes(client.get("/api/backup").content)
    with db.closing(db.sqlite3.connect(copy)) as con:
        assert con.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == len(numbers)


def test_postgres_tables_are_closed_to_the_public_key(client):
    if not db.postgres_url():
        pytest.skip("Only Postgres has this")
    with db.connect() as con:
        found = con.execute("SELECT relname FROM pg_class WHERE relkind = 'r' AND relrowsecurity AND pg_table_is_visible(oid)").fetchall()
    assert {name for name, in found} == set(db.TABLES)


def test_postgres_connections_are_used_again_until_the_server_closes_them(client):
    if not db.postgres_url():
        pytest.skip("Only Postgres has this")
    client.get("/orders")
    with db.connect() as con:
        first = con.execute("SELECT pg_backend_pid()").fetchone()
    with db.connect() as con:
        assert con.execute("SELECT pg_backend_pid()").fetchone() == first
        import psycopg
        with psycopg.connect(os.environ["TEST_DATABASE_URL"], autocommit=True) as admin:
            for _, idle, _ in db._idle:
                admin.execute("SELECT pg_terminate_backend(%s)", (idle.info.backend_pid,))
            admin.execute("SELECT pg_terminate_backend(%s)", first)
    assert client.get("/orders").status_code == 200


def test_a_page_tries_a_waiting_alert_only_once(client, sent):
    client.post("/api/orders/push/on", json=PHONE)
    sent.fail = [503] * 5
    order(client, (add(client, "A", 100, 5), 1))
    assert len(sent.fail) == 2  # three tries with the order
    client.get("/orders")
    assert len(sent.fail) == 1 and not sent


def test_products_come_from_the_rates_sheet_once(client, plan):
    added = client.post("/api/orders/products/from-rates").json()["added"]
    assert added == len(plan["rates"]) and client.post("/api/orders/products/from-rates").json()["added"] == 0
    assert {p["product"]: p["price"] for p in orders.products()}["Maida"] == 200000


def test_saved_visits_still_work_here(client):
    db.save_result("S-1", c.APPLE, c.ORDER, [("Besan", "5 kg", 2.5, 300.1, 750.25)], party="Test", visited_on="2027-01-05")
    assert db.table("order_lines").loc[0, ["quantity", "rate", "order_value"]].tolist() == [2.5, 300.1, 750.25]
    assert client.post("/api/shop-visit", json={"place_id": "p1", "result": c.VISITED}).status_code == 200
    assert len(db.shop_rows_seen()) == 1 and client.get("/api/overview").status_code == 200


# ---------- the lock ----------
def test_the_password_locks_everything(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "a long password")
    assert client.get("/orders", follow_redirects=False).headers["location"] == "/login?next=/orders"
    for path in ("/api/backup", "/api/shops", "/api/orders/ORD-1/pdf", "/docs"):
        assert client.get(path, follow_redirects=False).status_code in (401, 303)
    assert client.post("/api/orders", json={}).status_code == 401
    assert client.get("/sw.js").status_code == client.get("/static/manifest.webmanifest").status_code == 200
    assert client.post("/login", data={"secret": "wrong"}).status_code == 401
    answer = client.post("/login", data={"secret": "a long password", "next": "//evil.example"}, follow_redirects=False)
    assert answer.headers["location"] == "/orders" and "HttpOnly" in answer.headers["set-cookie"]
    assert client.get("/orders").status_code == 200
    monkeypatch.setenv("APP_PASSWORD", "another password")
    assert client.get("/orders", follow_redirects=False).status_code == 303


def test_on_the_internet_orders_stay_closed_until_set_up(client, monkeypatch):
    outside = TestClient(web_app.app, base_url="https://applepeanutji.vercel.app")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    page = outside.get("/orders")
    assert page.status_code == 503 and all(n in page.text for n in ("APP_PASSWORD", "DATABASE_URL", "VAPID_PRIVATE_KEY"))
    assert outside.get("/api/backup").status_code == 503 and outside.post("/api/orders", json={}).status_code == 503
    assert outside.get("/").status_code == 200  # the dashboard is as it was


def test_on_the_internet_with_everything_set(client, sent, monkeypatch):
    if not db.postgres_url():
        pytest.skip("Vercel needs Postgres")
    for name, value in (("VERCEL", "1"), ("APP_PASSWORD", "a long password"), ("VAPID_PRIVATE_KEY", push.new_key())):
        monkeypatch.setenv(name, value)
    outside = TestClient(web_app.app, base_url="https://applepeanutji.vercel.app")
    answer = outside.post("/login", data={"secret": "a long password", "next": "/orders"}, follow_redirects=False)
    assert "Secure" in answer.headers["set-cookie"] and outside.get("/orders").status_code == 200
    assert outside.post("/api/orders/push/on", json=PHONE).status_code == 200
    number = order(outside, (add(outside, "A", 100, 2), 3))
    assert sent[0][1]["tag"] == number and "SHORT BY 1 UNIT" in outside.get(f"/orders/{number}/invoice").text
    assert outside.get("/api/backup").content.startswith(b"SQLite format 3")
