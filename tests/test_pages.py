"""Opens every page the way the browser does."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

import app as web_app
import common
import config as c
import db

SHOP = "S-2027-01-01-1"
PAGES = [f"pages/{p}.py" for p in ("1_Apple_Foods", "2_Peanutji", "3_Update", "4_Rates_and_margin")]


def open_page(page):
    app = AppTest.from_file(str(c.ROOT / page), default_timeout=30)
    app.session_state["menu"] = True  # set by app.py in the real app
    app.run()
    assert not app.exception, app.exception
    return app


def html(app):
    return " ".join(h.proto.body for h in app.get("html"))


@pytest.mark.parametrize("page", PAGES)
def test_opens_without_a_plan(folder, page):
    assert "Upload january_plan.xlsx" in " ".join(i.value for i in open_page(page).info)


@pytest.mark.parametrize("page", PAGES)
def test_opens_with_no_results_saved(plan, page):
    open_page(page)


def test_before_january_home_shows_the_first_day(plan, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: date(2026, 12, 31))
    app = open_page("app.py")
    assert "First day's plan, 1 Jan 2027" in [s.value for s in app.subheader]
    assert app.dataframe[0].value["Party"].tolist() == [f"Test shop {n}" for n in range(1, 5)]


def test_each_dashboard_shows_its_own_value(plan):
    db.save_result(SHOP, c.APPLE, c.ORDER, [("Besan", "30 kg", 2, 2500, 5000)], party="Test shop 1", visited_on=date(2027, 1, 1))
    db.save_result(SHOP, c.PEANUTJI, c.ORDER, [("Filtered groundnut oil", "15 kg tin", 2, 3500, 7000)], party="Test shop 1",
                   visited_on=date(2027, 1, 1))
    apple, peanut = html(open_page(PAGES[0])), html(open_page(PAGES[1]))
    assert "₹5,000" in apple and "₹7,000" not in apple and "<b>60</b>" in apple
    assert "₹7,000" in peanut and "₹5,000" not in peanut and "<b>33.0</b>" in peanut
    home = TestClient(web_app.app).get("/api/overview").json()["brands"]
    assert {b: (home[b]["orders"], home[b]["order_value"]) for b in c.BRANDS} == {c.APPLE: (1, "₹5,000"), c.PEANUTJI: (1, "₹7,000")}


def test_overview_without_a_plan_still_counts_shop_orders(folder):
    client = TestClient(web_app.app)
    assert client.get("/api/overview").json()["shops"]["orders"] == 0
    client.post("/api/shop-visit", json={"place_id": "p1", "result": c.ORDER, "order_value": 4500})
    assert client.get("/api/overview").json()["shops"] == {"visited": 1, "interested": 1, "orders": 1, "order_value": "₹4,500"}


def field(widgets, key):
    return next(w for w in widgets if w.key and w.key.startswith(key))


def test_update_page_saves_a_result_for_one_brand(plan, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: date(2027, 1, 1))
    app = open_page("pages/3_Update.py")
    field(app.selectbox, f"result|{SHOP}|{c.APPLE}").select(c.INTERESTED)
    field(app.button, f"save|{SHOP}|{c.APPLE}").click().run()
    assert not app.exception
    assert db.results()[["visit_id", "brand", "result", "party"]].values.tolist() == [[SHOP, c.APPLE, c.INTERESTED, "Test shop 1"]]
    assert "Saved Apple Foods for Test shop 1" in app.success[0].value


def test_update_page_saves_an_order(plan, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: date(2027, 1, 1))
    key = f"{SHOP}|{c.APPLE}"
    app = open_page("pages/3_Update.py")
    field(app.selectbox, f"result|{key}").select(c.ORDER).run()
    field(app.multiselect, f"products|{key}").select("Besan, 30 kg").select("Maida, 50 kg").run()
    field(app.number_input, f"packs|{key}|Maida").set_value(2)
    field(app.button, f"save|{key}").click().run()
    assert app.error[0].value == "Fill in packs and rate for every product." and db.results().empty  # nothing half saved
    field(app.number_input, f"packs|{key}|Besan").set_value(1)
    field(app.number_input, f"rate|{key}|Besan").set_value(2500.5)
    field(app.number_input, f"received|{key}").set_value(500)
    field(app.button, f"save|{key}").click().run()
    assert not app.exception and not app.error
    lines = db.table("order_lines")[["product", "pack", "quantity", "rate", "order_value"]].values.tolist()
    # Maida's ₹2,000 came from the Rates sheet
    assert sorted(lines) == [["Besan", "30 kg", 1, 2500.5, 2500.5], ["Maida", "50 kg", 2, 2000, 4000]]
    assert db.results()["amount_received"].tolist() == [500]


def test_follow_up_needs_a_party_name(plan, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: date(2027, 1, 9))
    app = open_page("pages/3_Update.py")
    visit = "S-2027-01-09-1"
    app.selectbox[0].select(visit).run()
    field(app.selectbox, f"result|{visit}|{c.APPLE}").select(c.VISITED)
    field(app.button, f"save|{visit}|{c.APPLE}").click().run()
    assert "party name" in app.error[0].value
    field(app.selectbox, f"party|{visit}").select("Test shop 1")
    field(app.button, f"save|{visit}|{c.APPLE}").click().run()
    assert not app.exception and db.results()["party"].tolist() == ["Test shop 1"]


def test_google_shops_are_listed_for_the_right_brand_and_leave_the_counts_alone(plan, folder):
    (folder / "places_2026-12-31.csv").write_text(
        "place_id,name,type,area,lat,lon,category,address,phone,rating,reviews,map\n"
        "p1,Test Namkeen,Namkeen and sweets,Vijay Nagar,22.76,75.89,Store,,0731 1,4.5,10,https://example.com\n"
        "p2,Test Mart,Departmental,Vijay Nagar,22.76,75.89,Store,,,,,https://example.com\n")
    (folder / "more_contacts.csv").write_text(
        "place_id,name,type,area,lat,lon,category,address,phone,rating,reviews,map,phone_from\n"
        "p1,Test Namkeen,Namkeen and sweets,Vijay Nagar,22.76,75.89,Store,,999,,,https://example.com,Web directory\n"
        "p2,Test Mart,Departmental,Vijay Nagar,22.76,75.89,Store,,0731 2,,,https://example.com,Shop's own website\n"
        "p3,Test School,Schools,Vijay Nagar,22.76,75.89,School,,0731 3,,,https://example.com,\"Open map data, check first\"\n")
    shops = [open_page(p).dataframe[-1].value["Shop"].tolist() for p in PAGES[:2]]
    assert shops == [["Test Namkeen"], ["Test Mart"]]
    page = open_page("pages/5_Market_and_contacts.py")
    assert dict(zip(page.dataframe[-1].value["Shop"], page.dataframe[-1].value["Phone"])) == {
        "Test Namkeen": "0731 1", "Test Mart": "0731 2", "Test School": "0731 3"}  # Google's own number wins
    assert "3,113" in page.dataframe[0].value["Count"].tolist()
    page.checkbox(key="shops|sure|all").check().run()
    assert page.dataframe[-1].value["Shop"].tolist() == ["Test Namkeen", "Test Mart"]
    assert common.loader.load_places()[c.PLACE_TYPES].to_numpy().sum() == 243


def test_market_page_opens_with_nothing_loaded(folder):
    assert "No shop list yet" in " ".join(i.value for i in open_page("pages/5_Market_and_contacts.py").info)
