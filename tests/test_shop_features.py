"""Tests for the FastAPI Vercel app, color-coded shop map API, salesman sheet, 7-day follow-up, and route planner."""
from datetime import date
from io import BytesIO

from fastapi.testclient import TestClient
import openpyxl
import pandas as pd
import pytest

import app as web_app
import common
import config as c
import db
import downloads
import sales_sheet


def _sample_shops():
    return pd.DataFrame([
        {
            "place_id": "p1", "name": "Indore Public School", "type": "Schools",
            "area": "Vijay Nagar", "lat": 22.760, "lon": 75.891, "category": "School",
            "address": "Vijay Nagar, Indore", "phone": "+91 98260 11111", "rating": 4.5,
            "reviews": 20, "map": "https://maps.google.com/?q=p1", "phone_from": "Google",
        },
        {
            "place_id": "p2", "name": "Sharma Kirana Store", "type": "Kirana and wholesale",
            "area": "Vijay Nagar", "lat": 22.762, "lon": 75.893, "category": "Grocery store",
            "address": "Scheme 54, Indore", "phone": "+91 98260 22222", "rating": 4.2,
            "reviews": 15, "map": "https://maps.google.com/?q=p2", "phone_from": "Google",
        },
        {
            "place_id": "p3", "name": "Apna Sweets & Namkeen", "type": "Namkeen and sweets",
            "area": "Vijay Nagar", "lat": 22.765, "lon": 75.895, "category": "Sweet shop",
            "address": "AB Road, Indore", "phone": None, "rating": 4.7,
            "reviews": 50, "map": "https://maps.google.com/?q=p3", "phone_from": "",
        },
    ])


def test_vercel_entrypoint_exports_fastapi_app():
    assert hasattr(web_app, "app")
    client = TestClient(web_app.app)
    res = client.get("/")
    assert res.status_code == 200
    assert "Sales in Indore" in res.text


def test_api_shops_and_quick_visit_auto_followup(folder):
    (folder / "places_2026-12-31.csv").write_text(
        "place_id,name,type,area,lat,lon,category,address,phone,rating,reviews,map\n"
        "p1,Indore Public School,Schools,Vijay Nagar,22.76,75.891,School,Vijay Nagar,+91 98260 11111,4.5,20,https://maps.google.com/?q=p1\n"
        "p2,Sharma Kirana Store,Kirana and wholesale,Vijay Nagar,22.762,75.893,Grocery,Scheme 54,+91 98260 22222,4.2,15,https://maps.google.com/?q=p2\n"
    )
    client = TestClient(web_app.app)
    res = client.get("/api/shops")
    assert res.status_code == 200
    payload = res.json()
    assert len(payload["shops"]) == 2
    assert payload["colors"]["Schools"] != payload["colors"]["Kirana and wholesale"]

    # Mark School as Visited (no order) -> should auto-schedule +7 days follow-up
    save_res = client.post("/api/shop-visit", json={
        "place_id": "p1",
        "shop_name": "Indore Public School",
        "category": "Schools",
        "area": "Vijay Nagar",
        "result": c.VISITED,
        "visited_on": "2027-01-05",
    })
    assert save_res.status_code == 200
    assert save_res.json()["next_date"] == "2027-01-12"


def test_salesman_sheet_export_and_import_auto_followup(folder):
    shops = _sample_shops()
    raw_bytes = sales_sheet.build_workbook(shops)
    wb = openpyxl.load_workbook(BytesIO(raw_bytes))
    assert wb.sheetnames == ["_Lists", "Kirana and wholesale", "Namkeen and sweets", "Schools"]
    assert wb["_Lists"].sheet_state == "hidden"

    ws, kirana = wb["Schools"], wb["Kirana and wholesale"]
    assert f"+{c.FOLLOWUP_DAYS}" in str(ws.cell(row=2, column=16).value)

    ws.cell(row=2, column=10, value="Yes")
    ws.cell(row=2, column=11, value=date(2027, 1, 5))
    ws.cell(row=2, column=12, value=c.INTERESTED)
    ws.cell(row=2, column=17, value="Asked to call next week")

    kirana.cell(row=2, column=10, value="Yes")
    kirana.cell(row=2, column=11, value=date(2027, 1, 5))
    kirana.cell(row=2, column=12, value=c.ORDER)
    kirana.cell(row=2, column=14, value=4500)

    edited = BytesIO()
    wb.save(edited)

    saved_cnt, fup_cnt, _ = sales_sheet.import_workbook(edited.getvalue())
    assert saved_cnt == 2
    assert fup_cnt == 1

    visits = db.shop_visits().set_index("place_id")
    assert visits.loc["p1", "result"] == c.INTERESTED
    assert visits.loc["p1", "next_date"].date() == date(2027, 1, 12)
    assert visits.loc["p2", "result"] == c.ORDER
    assert pd.isna(visits.loc["p2", "next_date"])

    queue = common.followup_queue(pd.DataFrame(), db.results(), db.shop_visits(), date(2027, 1, 10))
    assert len(queue) == 1
    assert queue.iloc[0]["Party"] == "Indore Public School"
    assert "In 2d" in queue.iloc[0]["Due"]


def test_nearest_route_orders_stops_and_builds_url():
    shops = _sample_shops()
    route_df, url = sales_sheet.nearest_route(shops, "Vijay Nagar", max_stops=3)
    assert len(route_df) == 3
    assert url.startswith("https://www.google.com/maps/dir/?api=1")
    assert "waypoints=" in url


# ---------- filled sheets ----------
def _sheet(**cells):
    """A downloaded sheet as bytes, with the school's row filled in. Keys are column letters."""
    wb = openpyxl.load_workbook(BytesIO(sales_sheet.build_workbook(_sample_shops(), db.shop_visits())))
    for column, value in cells.items():
        wb["Schools"][f"{column}2"] = value
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _save_on_map(result, **more):
    answer = TestClient(web_app.app).post("/api/shop-visit", json={"place_id": "p1", "result": result, **more})
    assert answer.status_code == 200
    return db.shop_visit("p1")


def test_an_old_sheet_does_not_undo_a_newer_update(folder):
    sheet = _sheet(J="Yes", L=c.INTERESTED)
    assert sales_sheet.import_workbook(sheet)[0] == 1
    second_salesman = _sheet()  # downloaded now, shows Interested, never touched
    _save_on_map(c.ORDER)
    for old in (sheet, second_salesman):
        saved, _, notes = sales_sheet.import_workbook(old)
        assert saved == 0 and "1 shops had nothing new" in notes[0]
        assert db.shop_visit("p1")["result"] == c.ORDER
    # new work in the same old sheet still counts, even with the date left as it was
    assert sales_sheet.import_workbook(_sheet(J="Yes", L=c.NOT_INTERESTED, O="Price too high"))[0] == 1
    assert db.shop_visit("p1")["result"] == c.NOT_INTERESTED


def test_older_sheets_with_an_all_shops_tab_keep_the_filled_copy(folder):
    wb = openpyxl.load_workbook(BytesIO(_sheet(J="Yes", K=date(2027, 1, 5), L=c.ORDER, N=9000)))
    everything = wb.copy_worksheet(wb["Schools"])
    everything.title = "All Shops"
    for column in "JKLN":
        everything[f"{column}2"] = None
    everything["I2"] = "Ravi"
    out = BytesIO()
    wb.save(out)
    assert sales_sheet.import_workbook(out.getvalue())[0] == 1
    assert (db.shop_visit("p1")["result"], db.shop_visit("p1")["order_value"]) == (c.ORDER, 9000)


def test_cleared_cells_are_not_a_visit(folder):
    assert sales_sheet.import_workbook(_sheet(J=None, L=None)) == (0, 0, [])


@pytest.mark.parametrize("typed, saved, notes", [("₹4,500", 4500, 0), ("ask", 0, 1), (-5, 0, 1)])
def test_order_value_typed_as_text(folder, typed, saved, notes):
    result = sales_sheet.import_workbook(_sheet(J="Yes", L=c.ORDER, N=typed))
    assert result[0] == 1 and len(result[2]) == notes
    assert db.shop_visit("p1")["order_value"] == saved


def test_typed_dates_are_day_first_and_a_second_visit_moves_the_follow_up(folder):
    sales_sheet.import_workbook(_sheet(J="Yes", K="05/01/2027", L=c.INTERESTED))
    assert (db.shop_visit("p1")["visited_on"], db.shop_visit("p1")["next_date"]) == ("2027-01-05", "2027-01-12")
    sales_sheet.import_workbook(_sheet(K=date(2027, 1, 12)))
    assert db.shop_visit("p1")["next_date"] == "2027-01-19"


# ---------- map ----------
def test_map_save_keeps_the_details_from_the_sheet(folder):
    sales_sheet.import_workbook(_sheet(I="Ravi", J="Yes", K=date(2027, 1, 5), L=c.ORDER, M="Both", N=9000, Q="Pays Friday"))
    before = db.shop_visit("p1")
    after = _save_on_map(c.ORDER)
    assert {**after, "updated_at": ""} == {**before, "updated_at": ""}
    changed = _save_on_map(c.INTERESTED, visited_on="2027-01-08")
    assert (changed["salesman"], changed["note"], changed["next_date"]) == ("Ravi", "Pays Friday", "2027-01-15")
    assert _save_on_map(c.NOT_VISITED)["visited_on"] is None


@pytest.mark.parametrize("wrong", [{"visited_on": "5/1/2027"}, {"order_value": -5}])
def test_wrong_input_is_refused(folder, wrong):
    client = TestClient(web_app.app)
    assert client.post("/api/shop-visit", json={"place_id": "p1", "result": c.VISITED, **wrong}).status_code == 422
    assert client.get("/api/route", params={"area": "Vijay Nagar", "max_stops": 0}).status_code == 422
    assert db.shop_visits().empty


# ---------- Download Data ----------
@pytest.fixture
def client(folder, monkeypatch):
    _sample_shops().assign(name=["Indore Public School", "खुशी किराना स्टोर्स", "Apna <Sweets> & Namkeen"]).to_csv(
        folder / "places_2026-12-31.csv", index=False)
    monkeypatch.setattr(downloads, "GOOGLE_FILE", folder / "google")
    monkeypatch.delenv("GOOGLE_SCRIPT_URL", raising=False)
    return TestClient(web_app.app)


@pytest.mark.parametrize("types, tabs", [
    (["Schools"], ["Schools"]), (["Schools", "Namkeen and sweets"], ["Namkeen and sweets", "Schools"])])
def test_download_one_category_or_several_together(client, types, tabs):
    excel = client.get("/api/sheet/download", params={"types": ",".join(types)})
    assert openpyxl.load_workbook(BytesIO(excel.content)).sheetnames == ["_Lists", *tabs]
    pdf = client.get("/api/pdf", params={"types": ",".join(types)})
    assert pdf.content.startswith(b"%PDF") and pdf.content.count(b"/Type /Page\n") == len(types)
    assert pdf.headers["content-disposition"].startswith('attachment; filename="indore_') and "schools" in pdf.headers["content-disposition"]


def test_pdf_with_hindi_names_and_saved_visits(client):
    _save_on_map(c.INTERESTED)
    assert client.get("/api/pdf", params={"types": ",".join(c.PLACE_TYPES)}).status_code == 200


@pytest.mark.parametrize("path", ["/api/pdf", "/api/sheet/download"])
def test_nothing_chosen_downloads_nothing(client, path):
    assert client.get(path, params={"types": ""}).status_code == 404


class Answer:
    def __init__(self, text):
        self.text = text

    def json(self):
        try:
            return downloads.requests.models.complexjson.loads(self.text)
        except ValueError as error:
            raise downloads.requests.exceptions.JSONDecodeError(str(error), self.text, 0)


def test_google_sheet_link(client, monkeypatch):
    link, sent = "https://script.google.com/macros/s/AKfy-1_x/exec", []
    ask = {"types": ["Schools"]}
    assert client.post("/api/google-sheet", json=ask).json()["connect"]
    assert client.post("/api/google-connect", json={"url": "https://example.com/exec"}).status_code == 400
    monkeypatch.setattr(downloads.requests, "get", lambda url, **k: Answer("<html>Sign in</html>"))
    assert "Anyone" in client.post("/api/google-connect", json={"url": link}).json()["error"]
    monkeypatch.setattr(downloads.requests, "get", lambda url, **k: Answer("ready"))
    assert client.post("/api/google-connect", json={"url": link}).status_code == 200

    sheet = "https://docs.google.com/spreadsheets/d/abc/edit"
    monkeypatch.setattr(downloads.requests, "post", lambda url, json, **k: sent.append((url, json)) or Answer(f'{{"url": "{sheet}"}}'))
    assert client.post("/api/google-sheet", json=ask).json() == {"url": sheet}
    url, body = sent[0]
    assert url == link and "Schools" in body["title"]
    assert openpyxl.load_workbook(BytesIO(downloads.base64.b64decode(body["file"]))).sheetnames == ["_Lists", "Schools"]
    for bad in ("<html>Error</html>", '{"url": "https://example.com"}'):
        monkeypatch.setattr(downloads.requests, "post", lambda url, json, **k: Answer(bad))
        assert client.post("/api/google-sheet", json=ask).status_code == 502
