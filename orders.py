"""Orders, stock and order alerts. Money is in whole paise, stock is in whole packs.

on_hand is what is in the shop. reserved is the part of it kept for open orders. An order is short when less is kept
for it than it still needs. Stock leaves on_hand only when the order is sent.
"""
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import analytics
import config as c
import db
import loader

RECEIVED, PROCESSING, PARTLY, FULFILLED, CANCELLED = ORDER_STATUSES = [
    "Order received", "Processing", "Partially fulfilled", "Fulfilled", "Cancelled"]
OPEN = (RECEIVED, PROCESSING, PARTLY)
PAYMENT_STATUSES = ["Unpaid", "Part paid", "Paid"]
PAYMENT_METHODS = ["", "Cash", "UPI", "Bank transfer", "Cheque", "Credit"]
STOCK_KINDS = {"Received": 1, "Damaged or lost": -1, "Count corrected": 0}

_OPEN = "o.status IN ('" + "','".join(OPEN) + "')"
_SHORT = ("(SELECT COUNT(*) FROM order_items i WHERE i.order_id = o.id AND i.quantity - i.sent > i.reserved "
          f"AND {_OPEN})")
FILTERS = {
    "All orders": "1=1", "New": f"o.status = '{RECEIVED}'", "Pending": _OPEN, "Insufficient stock": f"{_SHORT} > 0",
    "Processing": f"o.status = '{PROCESSING}'", "Completed": f"o.status = '{FULFILLED}'",
    "Cancelled": f"o.status = '{CANCELLED}'"}
PAGE = 50


class OrderError(ValueError):
    """The order or the stock can't be saved. The message is written for Om."""


def money(paise):
    """₹4,300 or ₹4,300.50: the paise are never rounded away."""
    return analytics.inr(paise // 100) + (f".{paise % 100:02d}" if paise % 100 else "")


def paise(rupees):
    return int((Decimal(str(rupees)) * 100).to_integral_value(ROUND_HALF_UP))


def units(count):
    return f"{count} unit" + ("" if count == 1 else "s")


def shortage(item):
    """'Besan 5 L: 3 ordered, 2 available. 1 additional unit required.' On a part-sent order it counts what is left to send."""
    wanted = f"{item['need']} left to send" if item["sent"] else f"{item['quantity']} ordered"
    return f"{item['product']} {item['pack']}: {wanted}, {item['available']} available. {item['short']} additional " + (
        "unit required." if item["short"] == 1 else "units required.")


# ---------- stock ----------
def _log(con, product_id, kind, on_hand=0, reserved=0, order_id=None, note=""):
    con.execute("INSERT INTO stock_moves (product_id, order_id, kind, on_hand_change, reserved_change, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)", (product_id, order_id, kind, on_hand, reserved, note, db.now()))


def _share(con, product_id, change=0, kind="", note="", order_id=None):
    """Change one product's stock, then keep it for the open orders again, oldest first."""
    product = db.rows(con, "SELECT * FROM products WHERE id=?", (product_id,))[0]
    left = on_hand = product["on_hand"] + change
    if on_hand < 0:
        raise OrderError(f"Only {product['on_hand']} in stock, so {-change} can't be taken out.")
    for item in db.rows(con, f"""SELECT i.*, o.status FROM order_items i JOIN orders o ON o.id = i.order_id
                                 WHERE i.product_id=? AND ({_OPEN} OR i.reserved > 0) ORDER BY o.id""", (product_id,)):
        keep = min(left, item["quantity"] - item["sent"]) if item["status"] in OPEN else 0
        left -= keep
        if keep != item["reserved"]:
            con.execute("UPDATE order_items SET reserved=? WHERE id=?", (keep, item["id"]))
            _log(con, product_id, "Kept for order" if keep > item["reserved"] else "Released from order",
                 reserved=keep - item["reserved"], order_id=item["order_id"])
    con.execute("UPDATE products SET on_hand=?, reserved=? WHERE id=?", (on_hand, on_hand - left, product_id))
    if change:
        _log(con, product_id, kind, on_hand=change, order_id=order_id, note=note)


def products():
    with db.connect() as con:
        return db.rows(con, "SELECT *, on_hand - reserved AS free FROM products ORDER BY brand, product, id")


def product(product_id):
    """One product with its stock history, or None."""
    with db.connect() as con:
        found = db.rows(con, "SELECT *, on_hand - reserved AS free FROM products WHERE id=?", (product_id,))
        if not found:
            return None
        return found[0] | {"moves": db.rows(con, """
            SELECT m.*, o.number FROM stock_moves m LEFT JOIN orders o ON o.id = m.order_id
            WHERE m.product_id=? ORDER BY m.id DESC LIMIT 200""", (product_id,))}


def save_product(p, product_id=None):
    """Add or change a product. Its stock is never changed here. Old orders keep the price they were made at."""
    values = (p["brand"], p["product"], p["pack"], paise(p["price"]) if p["price"] else None, float(p["gst"]), p["image"], p["low_at"])
    with db.writing() as con:
        twin = db.rows(con, "SELECT id FROM products WHERE brand=? AND product=? AND pack=?", values[:3])
        if twin and twin[0]["id"] != product_id:
            raise OrderError("This product and pack is already in the list.")
        if product_id is None:
            return con.execute("INSERT INTO products (brand, product, pack, price, gst, image, low_at) "
                               "VALUES (?,?,?,?,?,?,?) RETURNING id", values).fetchone()[0]
        if not db.rows(con, "SELECT id FROM products WHERE id=?", (product_id,)):
            raise OrderError("This product does not exist.")
        con.execute("UPDATE products SET brand=?, product=?, pack=?, price=?, gst=?, image=?, low_at=? WHERE id=?",
                    (*values, product_id))
        return product_id


def products_from_rates():
    """Add what the Rates sheet has and this list does not. Nothing already here is changed."""
    rates = analytics.load_plan()["rates"]
    with db.writing() as con:
        have = {(r["brand"], r["product"], r["pack"]) for r in db.rows(con, "SELECT brand, product, pack FROM products")}
        new = [r for r in rates.to_dict("records") if (r["brand"], r["product"], r["pack"]) not in have]
        con.executemany("INSERT INTO products (brand, product, pack, price) VALUES (?,?,?,?)",
                        [(r["brand"], r["product"], r["pack"], paise(r["shop_rate"]) if (r["shop_rate"] or 0) > 0 else None) for r in new])
    return len(new)


def set_stock(product_id, seen, kind, quantity, note=""):
    """seen is the stock the page showed. A second press, or a count made on an old page, is refused."""
    with db.writing() as con:
        found = db.rows(con, "SELECT on_hand FROM products WHERE id=?", (product_id,))
        if not found:
            raise OrderError("This product does not exist.")
        if found[0]["on_hand"] != seen:
            raise OrderError(f"The stock is now {found[0]['on_hand']}, not {seen}. Check it and try again.")
        change = quantity * STOCK_KINDS[kind] if STOCK_KINDS[kind] else quantity - seen
        if not change:
            raise OrderError("That does not change the stock.")
        _share(con, product_id, change, kind, note)


# ---------- making an order ----------
def _price(con, order):
    """Items with today's prices, and the totals. The prices come from the product list, never from the phone."""
    ids = [line["product_id"] for line in order["items"]]
    if not ids:
        raise OrderError("Add at least one product.")
    if len(set(ids)) != len(ids):
        raise OrderError("The same product is there twice. Put the whole quantity on one line.")
    known = {p["id"]: p for p in db.rows(con, f"SELECT * FROM products WHERE id IN ({','.join('?' * len(ids))})", ids)}
    items = []
    for line in order["items"]:
        p = known.get(line["product_id"])
        if not p:
            raise OrderError("A product in this order does not exist any more.")
        if not p["price"]:
            raise OrderError(f"{p['product']} {p['pack']} has no price yet. Add it in Products.")
        items.append(p | {"quantity": line["quantity"], "line": p["price"] * line["quantity"],
                          "short": max(line["quantity"] - (p["on_hand"] - p["reserved"]), 0), "available": p["on_hand"] - p["reserved"]})
    subtotal, discount, shipping = sum(i["line"] for i in items), paise(order["discount"]), paise(order["shipping"])
    if discount > subtotal:
        raise OrderError("The discount is more than the products cost.")
    # GST is on what the shop pays for the goods, so the discount is shared over the lines first
    tax = sum(Decimal(i["line"]) * (subtotal - discount) / subtotal * Decimal(str(i["gst"])) / 100 for i in items)
    tax = int(Decimal(tax).to_integral_value(ROUND_HALF_UP))
    return items, {"subtotal": subtotal, "discount": discount, "tax": tax, "shipping": shipping,
                   "total": subtotal - discount + tax + shipping}


def preview(order):
    with db.connect() as con:
        return _price(con, order)


def _mark_shop(con, order, change):
    """Show the order on the map, in the overview and in the salesman's sheet, which all read shop_visits."""
    old = next(iter(db.rows(con, "SELECT * FROM shop_visits WHERE place_id=?", (order["place_id"],))), {})
    ordered = old.get("result") == c.ORDER
    if change < 0 and not ordered:
        return  # someone has saved a newer result since
    value = max((old["order_value"] if ordered else 0) + change / 100, 0)
    today, done = analytics.today(), change > 0 or value > 0
    shops, _ = loader.load_shops()
    shop = {} if shops is None else next(iter(shops[shops["place_id"] == order["place_id"]].to_dict("records")), {})
    db.write_shop_visits(con, [{"shop_name": shop.get("name", order["customer"]), "category": shop.get("type", ""),
                                "area": shop.get("area", ""), **old, "place_id": order["place_id"], "visited": "Yes",
                                "visited_on": str(today) if change > 0 else old["visited_on"],
                                "result": c.ORDER if done else c.VISITED,
                                "order_value": value, "reason_if_no": None,
                                "next_date": None if done else str(today + timedelta(days=c.FOLLOWUP_DAYS))}])


def create(order):
    """Save an order and its alert together. Returns (number, True), or (number, False) when it was already saved."""
    with db.writing() as con:
        again = db.rows(con, "SELECT number FROM orders WHERE request_id=?", (order["request_id"],))
        if again:
            return again[0]["number"], False
        items, totals = _price(con, order)
        stamp = db.now()
        year = f"ORD-{stamp[:4]}-"
        last = max((int(r["number"][len(year):]) for r in db.rows(
            con, "SELECT number FROM orders WHERE number LIKE ? ORDER BY id DESC LIMIT 1", (year + "%",))), default=0)
        row = {k: order[k] for k in ("request_id", "place_id", "customer", "address", "city", "state", "pin", "phone", "email",
                                     "gstin", "payment_status", "payment_method", "note")}
        row |= totals | {"number": f"{year}{last + 1:03d}", "status": RECEIVED, "created_at": stamp, "updated_at": stamp}
        order_id = con.execute(f"INSERT INTO orders ({','.join(row)}) VALUES ({','.join('?' * len(row))}) RETURNING id",
                               list(row.values())).fetchone()[0]
        con.executemany("INSERT INTO order_items (order_id, product_id, brand, product, pack, price, gst, quantity) "
                        "VALUES (?,?,?,?,?,?,?,?)", [(order_id, i["id"], i["brand"], i["product"], i["pack"], i["price"],
                                                      i["gst"], i["quantity"]) for i in items])
        for item in items:
            _share(con, item["id"])
        if row["place_id"]:
            _mark_shop(con, row, totals["total"])
        _alert(con, order_id, row, items)
        return row["number"], True


def _alert(con, order_id, order, items):
    """Saved in the same transaction as the order: no order, no alert. push.py sends it afterwards."""
    short, more = sum(i["short"] > 0 for i in items), len(items) - 6
    body = [f"#{order['number']} · Total {money(order['total'])}",  # first, so it also shows when the alert is folded
            *(f"{i['product'][:60]} {i['pack'][:20]} × {i['quantity']} — {money(i['price'])} each" for i in items[:6])]
    if more > 0:
        body.append(f"and {more} more")
    if short:
        body.append(f"⚠ {short} {'item has' if short == 1 else 'items have'} insufficient stock")
    body.append("Tap to view the complete invoice.")
    stamp = db.now()
    alert = con.execute("INSERT INTO notifications (order_id, title, body, created_at) VALUES (?,?,?,?) RETURNING id",
                        (order_id, "New Order Received!", "\n".join(body), stamp)).fetchone()[0]
    con.execute("INSERT INTO push_deliveries (notification_id, endpoint, status, updated_at) "
                "SELECT CAST(? AS INTEGER), endpoint, 'waiting', ? FROM push_devices", (alert, stamp))


# ---------- an order after it is made ----------
def get(number):
    """The order with its items as they stand now, or None."""
    with db.connect() as con:
        found = db.rows(con, "SELECT * FROM orders WHERE number=?", (number,))
        if not found:
            return None
        order = found[0]
        items = db.rows(con, """SELECT i.*, p.image, p.on_hand - p.reserved AS free FROM order_items i
                                JOIN products p ON p.id = i.product_id WHERE i.order_id=? ORDER BY i.id""", (order["id"],))
    order["open"] = order["status"] in OPEN
    for i in items:
        i["line"] = i["price"] * i["quantity"]
        i["need"] = i["quantity"] - i["sent"]
        i["available"] = i["reserved"] + i["free"]  # stock kept for older orders is not available to this one
        i["short"] = i["need"] - i["reserved"] if order["open"] else 0
    order["items"], order["short_items"] = items, [i for i in items if i["short"]]
    order["ready"] = sum(i["reserved"] for i in items)
    order["sent"] = sum(i["sent"] for i in items)
    return order


def listing(show, before=None):
    """One page of orders, newest first, and the id to continue from (None on the last page)."""
    with db.connect() as con:
        found = db.rows(con, f"""SELECT o.*, {_SHORT} AS short, (SELECT COUNT(*) FROM order_items i WHERE i.order_id = o.id) AS lines
                                 FROM orders o WHERE {FILTERS[show]} AND o.id < ? ORDER BY o.id DESC LIMIT {PAGE + 1}""",
                        (before or 2**31 - 1,))
    return found[:PAGE], found[PAGE - 1]["id"] if len(found) > PAGE else None


def counts():
    with db.connect() as con:
        return db.rows(con, "SELECT " + ", ".join(f'COALESCE(SUM(CASE WHEN {where} THEN 1 ELSE 0 END), 0) AS "{name}"'
                                                  for name, where in FILTERS.items()) + " FROM orders o")[0]


def customers():
    """Everyone who has ordered, with the details of their newest order."""
    with db.connect() as con:
        return db.rows(con, """SELECT customer, address, city, state, pin, phone, email, gstin, place_id FROM orders
                               WHERE id IN (SELECT MAX(id) FROM orders GROUP BY customer, phone) ORDER BY customer LIMIT 500""")


def act(number, action):
    """process, send or cancel. Checks the stock again each time, and a second press never moves stock twice."""
    with db.writing() as con:
        found = db.rows(con, "SELECT * FROM orders WHERE number=?", (number,))
        if not found:
            raise OrderError("This order does not exist.")
        order = found[0]
        status, items = order["status"], db.rows(con, "SELECT * FROM order_items WHERE order_id=? ORDER BY id", (order["id"],))
        if status not in OPEN:
            raise OrderError(f"This order is already {status.lower()}.")
        if action == "process":
            if status != RECEIVED:
                raise OrderError(f"This order is already {status.lower()}.")
            status = PROCESSING
        elif action == "send":
            if not any(i["reserved"] for i in items):
                raise OrderError("Nothing for this order is in stock, so nothing was sent.")
            for i in (i for i in items if i["reserved"]):
                con.execute("UPDATE order_items SET sent = sent + reserved, reserved = 0 WHERE id=?", (i["id"],))
                con.execute("UPDATE products SET on_hand = on_hand - ?, reserved = reserved - ? WHERE id=?",
                            (i["reserved"], i["reserved"], i["product_id"]))
                _log(con, i["product_id"], "Sent", -i["reserved"], -i["reserved"], order["id"])
            status = FULFILLED if all(i["sent"] + i["reserved"] == i["quantity"] for i in items) else PARTLY
        elif action == "cancel":
            status = CANCELLED
        else:
            raise OrderError("Unknown action.")
        con.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (status, db.now(), order["id"]))
        if action == "cancel":
            for i in items:
                con.execute("UPDATE order_items SET sent=0 WHERE id=?", (i["id"],))  # the page asks first if they came back
                _share(con, i["product_id"], i["sent"], "Came back", order_id=order["id"])
            if order["place_id"]:
                _mark_shop(con, order, -order["total"])
    return status


def set_payment(number, status, method):
    with db.writing() as con:
        if not con.execute("UPDATE orders SET payment_status=?, payment_method=?, updated_at=? WHERE number=?",
                           (status, method, db.now(), number)).rowcount:
            raise OrderError("This order does not exist.")


# ---------- the list of alerts ----------
def notifications():
    with db.connect() as con:
        return db.rows(con, """
            SELECT n.*, o.number,
                   (SELECT COUNT(*) FROM push_deliveries d WHERE d.notification_id = n.id AND d.status = 'sent') AS sent,
                   (SELECT COUNT(*) FROM push_deliveries d WHERE d.notification_id = n.id AND d.status <> 'sent') AS not_sent,
                   (SELECT MAX(d.error) FROM push_deliveries d WHERE d.notification_id = n.id) AS error
            FROM notifications n JOIN orders o ON o.id = n.order_id ORDER BY n.id DESC LIMIT 100""")


def unread():
    with db.connect() as con:
        return con.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]


def mark_read(number=None):
    """One order's alert, or all of them."""
    with db.connect() as con, con:
        con.execute("UPDATE notifications SET read_at=? WHERE read_at IS NULL" + (
            " AND order_id = (SELECT id FROM orders WHERE number=?)" if number else ""), (db.now(), *([number] if number else [])))


def when(stamp):
    """'1 Jan 2027, 3:24 PM' from a saved time."""
    day, clock = stamp[:10], stamp[11:16]
    hour = int(clock[:2])
    return f"{analytics.day(date.fromisoformat(day))}, {hour % 12 or 12}{clock[2:]} {'PM' if hour >= 12 else 'AM'}"
