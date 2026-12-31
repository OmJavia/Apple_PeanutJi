"""Everything Om types into the dashboard. The Excel plan is never stored here."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3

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
"""


def _db_path():
    if os.environ.get("VERCEL") or not os.access(c.DB_FILE.parent, os.W_OK):
        tmp_db = Path("/tmp/sales.db")
        if not tmp_db.exists() and c.DB_FILE.exists():
            shutil.copyfile(c.DB_FILE, tmp_db)  # not copy2: a copy of a read-only file must still be writable
        return tmp_db
    return c.DB_FILE


def connect():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return closing(con)


def now():
    return datetime.now(c.TZ).isoformat(timespec="seconds")


def table(name):
    with connect() as con:
        return pd.read_sql_query(f"SELECT * FROM {name}", con)  # name comes from this code, never from the user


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
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM shop_visits WHERE place_id=?", (place_id,)).fetchone()
    return dict(row) if row else {}


def shop_state(r):
    """What a sheet row says about a shop, as text that can be compared."""
    return json.dumps([float(r.get("order_value") or 0), *(r.get(k) or "" for k in (
        "result", "visited_on", "next_date", "reason_if_no", "brand_discussed", "salesman", "note"))], ensure_ascii=False)


def shop_rows_seen():
    with connect() as con:
        return set(con.execute("SELECT place_id, row FROM shop_rows_seen"))


def save_shop_visits(rows):
    """Upsert shop-level visit tracking rows from the salesman sheet or map.

    Every state is remembered, so an old sheet that repeats it later can't undo a newer update.
    """
    if not rows:
        return 0
    stamp = now()
    with connect() as con, con:
        for r in rows:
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
            con.executemany("INSERT OR IGNORE INTO shop_rows_seen VALUES (?,?)",
                            {(r["place_id"], shop_state(r)), (r["place_id"], r.get("sheet_row") or shop_state(r))})
    return len(rows)
