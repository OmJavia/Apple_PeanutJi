"""Everything Om types into the dashboard. The Excel plan is never stored here.

Saved in data/sales.db, or in Postgres when DATABASE_URL is set. Vercel needs Postgres: its own disk is wiped.
"""
from contextlib import closing, contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time

import pandas as pd

import config as c

SCHEMA = """
CREATE TABLE IF NOT EXISTS brand_results (
    visit_id TEXT NOT NULL, brand TEXT NOT NULL, party TEXT NOT NULL DEFAULT '', result TEXT NOT NULL,
    visited_on TEXT, amount_received REAL NOT NULL DEFAULT 0 CHECK (amount_received >= 0),
    reason_if_no TEXT, next_date TEXT, note TEXT, updated_at TEXT NOT NULL,
    PRIMARY KEY (visit_id, brand));
CREATE TABLE IF NOT EXISTS order_lines (
    id INTEGER PRIMARY KEY, visit_id TEXT NOT NULL, brand TEXT NOT NULL, product TEXT NOT NULL, pack TEXT NOT NULL,
    quantity REAL NOT NULL CHECK (quantity > 0), rate REAL CHECK (rate >= 0),
    order_value REAL NOT NULL CHECK (order_value > 0),
    FOREIGN KEY (visit_id, brand) REFERENCES brand_results (visit_id, brand));
CREATE TABLE IF NOT EXISTS product_costs (
    brand TEXT NOT NULL, product TEXT NOT NULL, pack TEXT NOT NULL,
    company_cost REAL NOT NULL CHECK (company_cost >= 0), updated_at TEXT NOT NULL,
    PRIMARY KEY (brand, product, pack));
CREATE TABLE IF NOT EXISTS brand_targets (
    week INTEGER NOT NULL, brand TEXT NOT NULL, orders INTEGER NOT NULL CHECK (orders >= 0), PRIMARY KEY (week, brand));
CREATE TABLE IF NOT EXISTS shop_visits (
    place_id TEXT PRIMARY KEY, shop_name TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '', visited TEXT NOT NULL DEFAULT 'Not visited',
    visited_on TEXT, result TEXT NOT NULL DEFAULT 'Not visited',
    brand_discussed TEXT NOT NULL DEFAULT '', order_value REAL NOT NULL DEFAULT 0 CHECK (order_value >= 0),
    reason_if_no TEXT, next_date TEXT, salesman TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shop_rows_seen (place_id TEXT NOT NULL, row TEXT NOT NULL, PRIMARY KEY (place_id, row));
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY, brand TEXT NOT NULL, product TEXT NOT NULL, pack TEXT NOT NULL,
    price BIGINT CHECK (price > 0), gst REAL NOT NULL DEFAULT 0 CHECK (gst >= 0 AND gst <= 100),
    image TEXT NOT NULL DEFAULT '', low_at INTEGER NOT NULL DEFAULT 5 CHECK (low_at >= 0),
    on_hand INTEGER NOT NULL DEFAULT 0, reserved INTEGER NOT NULL DEFAULT 0,
    CHECK (reserved >= 0 AND reserved <= on_hand), UNIQUE (brand, product, pack));
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE, request_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
    place_id TEXT, customer TEXT NOT NULL, address TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '', pin TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '', gstin TEXT NOT NULL DEFAULT '',
    subtotal BIGINT NOT NULL, discount BIGINT NOT NULL CHECK (discount >= 0 AND discount <= subtotal),
    tax BIGINT NOT NULL CHECK (tax >= 0), shipping BIGINT NOT NULL CHECK (shipping >= 0),
    total BIGINT NOT NULL CHECK (total = subtotal - discount + tax + shipping),
    payment_status TEXT NOT NULL, payment_method TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders (id),
    product_id INTEGER NOT NULL REFERENCES products (id), brand TEXT NOT NULL, product TEXT NOT NULL,
    pack TEXT NOT NULL, price BIGINT NOT NULL CHECK (price > 0), gst REAL NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0), reserved INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    sent INTEGER NOT NULL DEFAULT 0 CHECK (sent >= 0),
    CHECK (reserved + sent <= quantity), UNIQUE (order_id, product_id));
CREATE INDEX IF NOT EXISTS order_items_product ON order_items (product_id);
CREATE TABLE IF NOT EXISTS stock_moves (
    id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products (id), order_id INTEGER REFERENCES orders (id),
    kind TEXT NOT NULL, on_hand_change INTEGER NOT NULL DEFAULT 0, reserved_change INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL UNIQUE REFERENCES orders (id), title TEXT NOT NULL,
    body TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT);
CREATE TABLE IF NOT EXISTS push_devices (
    endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS push_deliveries (
    notification_id INTEGER NOT NULL REFERENCES notifications (id), endpoint TEXT NOT NULL,
    status TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
    PRIMARY KEY (notification_id, endpoint));
"""
# Money in the orders tables is whole paise, so totals are exact.
# The same tables in Postgres, where REAL would keep only 7 digits and ids need to be told to count up.
PG_SCHEMA = SCHEMA.replace(" REAL ", " DOUBLE PRECISION ").replace(
    " id INTEGER PRIMARY KEY", " id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
TABLES = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA)
_ready = set()  # Postgres databases whose tables were checked by this process
_idle = []  # Postgres connections kept open between requests, because opening one takes many round trips


def _db_path():
    if os.environ.get("VERCEL") or not os.access(c.DB_FILE.parent, os.W_OK):
        tmp_db = Path("/tmp/sales.db")
        if not tmp_db.exists() and c.DB_FILE.exists():
            shutil.copyfile(c.DB_FILE, tmp_db)  # not copy2: a copy of a read-only file must still be writable
        return tmp_db
    return c.DB_FILE


def postgres_url():
    url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or ""
    return re.sub(r"&supa=[^&]*", "", url)  # Supabase adds this for Vercel, and Postgres refuses it


def _reuse(url):
    """A connection that an earlier request left open, or None."""
    import psycopg
    while True:
        try:
            its_url, con, since = _idle.pop()
        except IndexError:
            return None
        try:
            if its_url == url and time.time() - since < 60:
                con.execute("SELECT 1")  # the server may have closed it since
                return con
        except psycopg.Error:
            pass
        con.close()


class _Postgres:
    """A Postgres connection that is used like a sqlite3 one."""

    def __init__(self, url):
        import psycopg
        self.url = url
        self.con = _reuse(url) or psycopg.connect(  # poolers can't keep prepared queries
            url, autocommit=True, prepare_threshold=None, connect_timeout=10)
        if url not in _ready:
            closed = "SELECT relname FROM pg_class WHERE relkind = 'r' AND relrowsecurity AND pg_table_is_visible(oid)"
            with self as con:
                if set(TABLES) - {name for name, in con.execute(closed).fetchall()}:
                    con.execute("SELECT pg_advisory_xact_lock(2027)")
                    con.con.execute(PG_SCHEMA)
                    done = {name for name, in con.execute(closed).fetchall()}
                    for name in set(TABLES) - done:  # Supabase shows tables to anyone with the public key unless this is on
                        con.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            _ready.add(url)

    def execute(self, sql, values=()):
        return self.con.execute(sql.replace("?", "%s"), values)

    def executemany(self, sql, many):
        self.con.cursor().executemany(sql.replace("?", "%s"), list(many))

    def __enter__(self):
        self.con.execute("BEGIN")  # only a change needs a transaction, a read is quicker without
        return self

    def __exit__(self, kind, *_):
        self.con.rollback() if kind else self.con.commit()

    def close(self):
        if self.con.closed or self.con.info.transaction_status or len(_idle) >= 5:  # 0 is idle: nothing half done
            self.con.close()
        else:
            _idle.append((self.url, self.con, time.time()))


def connect():
    if postgres_url():
        return closing(_Postgres(postgres_url()))
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return closing(con)


@contextmanager
def writing():
    """One change at a time, and all of it or none of it. Two orders can never claim the same stock.

    shortcut: one lock for every order, fine for a few orders a second. Lock each product if it ever gets busier.
    """
    with connect() as con, con:
        con.execute("SELECT pg_advisory_xact_lock(2027)" if postgres_url() else "BEGIN IMMEDIATE")
        yield con


def rows(con, sql, values=()):
    found = con.execute(sql, values)
    names = [d[0] for d in found.description]
    return [dict(zip(names, row)) for row in found.fetchall()]


def now():
    return datetime.now(c.TZ).isoformat(timespec="seconds")


def table(name):
    with connect() as con:
        found = con.execute(f"SELECT * FROM {name}")  # name comes from this code, never from the user
        return pd.DataFrame.from_records(found.fetchall(), columns=[d[0] for d in found.description], coerce_float=True)


def backup():
    """Everything saved, as one SQLite file."""
    with tempfile.TemporaryDirectory() as folder, connect() as con:
        path = Path(folder) / "sales.db"
        with closing(sqlite3.connect(path)) as copy, copy:
            if isinstance(con, sqlite3.Connection):
                con.backup(copy)
            else:
                copy.executescript(SCHEMA)
                for name in TABLES:
                    for row in rows(con, f"SELECT * FROM {name}"):
                        copy.execute(f"INSERT INTO {name} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        return path.read_bytes()


def results():
    df = table("brand_results")
    for col in ("visited_on", "next_date"):
        df[col] = pd.to_datetime(df[col])
    return df


def save_result(visit_id, brand, result, lines=(), *, party="", visited_on=None, amount_received=0,
                reason_if_no=None, next_date=None, note=""):
    """Save one brand's result for one visit. Saving again updates it, so an order is never counted twice.

    lines: (product, pack, quantity, rate, order_value) for each product ordered.
    """
    lines = list(lines)
    if brand not in c.BRANDS or result not in c.STATUSES:
        raise ValueError("Unknown brand or result.")
    if (result == c.ORDER) != bool(lines):
        raise ValueError("Add at least one product to the order." if not lines else
                         "There are products in the order. Choose Order taken, or remove them.")
    if result == c.NOT_INTERESTED and not reason_if_no:
        raise ValueError("Choose the reason for no.")
    total = sum(line[4] for line in lines)
    if amount_received > total + 0.01:
        raise ValueError("Money received is more than the order value.")
    with connect() as con, con:  # one transaction: all of it is saved, or none of it
        con.execute(
            """INSERT INTO brand_results VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (visit_id, brand) DO UPDATE SET party=excluded.party, result=excluded.result,
               visited_on=excluded.visited_on, amount_received=excluded.amount_received,
               reason_if_no=excluded.reason_if_no, next_date=excluded.next_date, note=excluded.note,
               updated_at=excluded.updated_at""",
            (visit_id, brand, party, result, visited_on and str(visited_on), amount_received,
             reason_if_no if result == c.NOT_INTERESTED else None, next_date and str(next_date), note, now()))
        con.execute("DELETE FROM order_lines WHERE visit_id=? AND brand=?", (visit_id, brand))
        con.executemany("INSERT INTO order_lines (visit_id, brand, product, pack, quantity, rate, order_value) "
                        "VALUES (?,?,?,?,?,?,?)", [(visit_id, brand, *line) for line in lines])


def save_costs(brand, costs):
    """costs: {(product, pack): cost, or None to clear it}."""
    with connect() as con, con:
        for (product, pack), cost in costs.items():
            con.execute("DELETE FROM product_costs WHERE brand=? AND product=? AND pack=?", (brand, product, pack))
            if cost is not None:
                con.execute("INSERT INTO product_costs VALUES (?,?,?,?,?)", (brand, product, pack, cost, now()))


def save_targets(targets):
    """targets: {(week, brand): orders, or None to clear it}."""
    with connect() as con, con:
        for (week, brand), orders in targets.items():
            con.execute("DELETE FROM brand_targets WHERE week=? AND brand=?", (week, brand))
            if orders is not None:
                con.execute("INSERT INTO brand_targets VALUES (?,?,?)", (week, brand, orders))


def shop_visits():
    df = table("shop_visits")
    for col in ("visited_on", "next_date"):
        df[col] = pd.to_datetime(df[col])
    return df


def shop_visit(place_id):
    """The saved row of one shop, or {}."""
    with connect() as con:
        return next(iter(rows(con, "SELECT * FROM shop_visits WHERE place_id=?", (place_id,))), {})


def shop_state(r):
    """What a sheet row says about a shop, as text that can be compared."""
    return json.dumps([float(r.get("order_value") or 0), *(r.get(k) or "" for k in (
        "result", "visited_on", "next_date", "reason_if_no", "brand_discussed", "salesman", "note"))], ensure_ascii=False)


def shop_rows_seen():
    with connect() as con:
        return set(con.execute("SELECT place_id, row FROM shop_rows_seen").fetchall())


def save_shop_visits(visits):
    """Upsert shop-level visit tracking rows from the salesman sheet or map."""
    if visits:
        with connect() as con, con:
            write_shop_visits(con, visits)
    return len(visits)


def write_shop_visits(con, visits):
    """Every state is remembered, so an old sheet that repeats it later can't undo a newer update."""
    stamp = now()
    for r in visits:
        con.execute(
            """INSERT INTO shop_visits
               (place_id, shop_name, category, area, visited, visited_on, result, brand_discussed,
                order_value, reason_if_no, next_date, salesman, note, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (place_id) DO UPDATE SET
               shop_name=excluded.shop_name, category=excluded.category, area=excluded.area,
               visited=excluded.visited, visited_on=excluded.visited_on, result=excluded.result,
               brand_discussed=excluded.brand_discussed, order_value=excluded.order_value,
               reason_if_no=excluded.reason_if_no, next_date=excluded.next_date,
               salesman=excluded.salesman, note=excluded.note, updated_at=excluded.updated_at""",
            (r["place_id"], r.get("shop_name", ""), r.get("category", ""), r.get("area", ""),
             r.get("visited", "Not visited"), r.get("visited_on"), r.get("result", "Not visited"),
             r.get("brand_discussed", ""), float(r.get("order_value") or 0), r.get("reason_if_no"),
             r.get("next_date"), r.get("salesman", ""), r.get("note", ""), stamp))
        con.executemany("INSERT INTO shop_rows_seen VALUES (?,?) ON CONFLICT DO NOTHING",
                        {(r["place_id"], shop_state(r)), (r["place_id"], r.get("sheet_row") or shop_state(r))})
