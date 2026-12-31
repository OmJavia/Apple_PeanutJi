from datetime import date

import pandas as pd
import pytest
from conftest import fake_frames, write

import common
import config as c
import db
import loader
import places

SHOP = "S-2027-01-01-1"


def both(visits, brand):
    return common.brand_visits(visits, db.results(), db.table("order_lines"), brand)


def todo(plan, day):
    return common.attention(plan["visits"], db.results(), db.table("order_lines"), db.table("brand_targets"), day)


def test_sample_places_split():
    df = pd.DataFrame(c.PLACES, columns=["area", "lat", "lon", *c.PLACE_TYPES])
    assert df[c.PLACE_TYPES].to_numpy().sum() == 243
    assert [int(df[k].to_numpy().sum()) for k in (c.SUITS[c.APPLE], c.SUITS[c.PEANUTJI], c.ASK_FIRST)] == [180, 42, 21]


def test_fake_plan_reads_clean(plan):
    assert plan["problems"] == []
    assert (plan["visits"]["party"] == "").sum() == 16
    assert plan["rates"].query("product == 'Besan'")["pack"].tolist() == ["10 kg", "30 kg", "50 kg"]
    assert plan["shops"][c.PLACE_TYPES].to_numpy().sum() == 243  # the sheet's Total row is left out


def test_changed_file_is_reported_not_corrected(folder):
    frames = fake_frames()
    frames["Salesman"] = frames["Salesman"].iloc[1:]
    problems = loader.read_plan(write(c.PLAN_FILE, frames))["problems"]
    assert "new visits: the file has 83, the plan said 84." in problems


def test_one_rate_for_three_packs_is_not_guessed(folder):
    frames = fake_frames()
    frames["Rates"].loc[0, "Rate to shop (₹)"] = 900
    plan = loader.read_plan(write(c.PLAN_FILE, frames))
    assert plan["rates"].query("product == 'Besan'")["shop_rate"].isna().all()
    assert any("one price for 3 packs" in p for p in plan["problems"])


def test_missing_column_is_refused_and_old_file_stays(plan, folder):
    before = c.PLAN_FILE.read_bytes()
    frames = fake_frames()
    frames["Salesman"] = frames["Salesman"].drop(columns="Party")
    with pytest.raises(loader.PlanError, match="Party"):
        loader.replace_plan(write(folder / "new.xlsx", frames).read_bytes())
    with pytest.raises(loader.PlanError):
        loader.replace_plan(b"not excel")
    assert c.PLAN_FILE.read_bytes() == before


def test_uploading_twice_makes_no_duplicates_and_keeps_results(plan, folder):
    db.save_result(SHOP, c.APPLE, c.ORDER, [("Maida", "50 kg", 2, 2000, 4000)], party="Test shop 1", visited_on=date(2027, 1, 1))
    content = write(folder / "new.xlsx", fake_frames()).read_bytes()
    loader.replace_plan(content)
    again = loader.replace_plan(content)
    assert len(again["visits"]) == 124 and again["visits"]["visit_id"].is_unique
    assert len(db.results()) == 1 and both(again["visits"], c.APPLE)["order_value"].sum() == 4000


def test_one_visit_with_orders_for_both_brands(plan):
    db.save_result(SHOP, c.APPLE, c.ORDER, [("Besan", "30 kg", 2, 2500, 5000), ("Maida", "50 kg", 1, 2000, 2000)],
                   party="Test shop 1", visited_on=date(2027, 1, 1), amount_received=1000)
    db.save_result(SHOP, c.PEANUTJI, c.ORDER, [("Filtered groundnut oil", "15 kg tin", 2, 3500, 7000)],
                   party="Test shop 1", visited_on=date(2027, 1, 1))
    lines = db.table("order_lines")
    apple, peanut = both(plan["visits"], c.APPLE), both(plan["visits"], c.PEANUTJI)
    assert (apple["order_value"].sum(), peanut["order_value"].sum()) == (7000, 7000)
    assert apple["amount_received"].sum() == 1000  # two products, one payment
    assert (apple["ordered"].sum(), peanut["ordered"].sum()) == (1, 1)
    assert common.sold_lines(lines, c.APPLE, [SHOP])["amount"].sum() == 110
    assert common.sold_lines(lines, c.PEANUTJI, [SHOP])["amount"].sum() == pytest.approx(2 * 16.48)
    assert common.orders_by_week(plan["visits"], db.results())[1] == 1  # one shop, one order towards the 21


def test_saving_again_updates_the_same_order(plan):
    for quantity in (1, 3):
        db.save_result(SHOP, c.APPLE, c.ORDER, [("Maida", "50 kg", quantity, 2000, 2000 * quantity)], visited_on=date(2027, 1, 1))
    assert both(plan["visits"], c.APPLE)["order_value"].sum() == 6000 and len(db.table("order_lines")) == 1


def test_a_bad_save_changes_nothing(plan):
    db.save_result(SHOP, c.APPLE, c.ORDER, [("Maida", "50 kg", 1, 2000, 2000)], visited_on=date(2027, 1, 1))
    for args in [(c.ORDER, []), (c.INTERESTED, [("Maida", "50 kg", 1, 2000, 2000)]), (c.NOT_INTERESTED, [])]:
        with pytest.raises(ValueError):
            db.save_result(SHOP, c.APPLE, *args)
    with pytest.raises(ValueError):
        db.save_result(SHOP, c.APPLE, c.ORDER, [("Maida", "50 kg", 1, 2000, 2000)], amount_received=2500)
    assert db.results()["result"].tolist() == [c.ORDER] and len(db.table("order_lines")) == 1


def test_excel_order_is_listed_until_the_brands_add_up(folder):
    frames = fake_frames()
    frames["Salesman"].loc[0, ["Status", "Order value (₹)"]] = [c.ORDER, 9000]
    plan = loader.read_plan(write(c.PLAN_FILE, frames))
    day = date(2027, 1, 1)
    assert "no brand" in todo(plan, day)["What is wrong"].iloc[0]
    assert both(plan["visits"], c.APPLE)["order_value"].sum() == 0  # never guessed
    db.save_result(SHOP, c.APPLE, c.ORDER, [("Maida", "50 kg", 1, 2000, 2000)], party="Test shop 1", visited_on=day)
    assert "add up to ₹2,000" in todo(plan, day)["What is wrong"].iloc[0]
    db.save_result(SHOP, c.PEANUTJI, c.ORDER, [("Filtered groundnut oil", "15 kg tin", 2, 3500, 7000)],
                   party="Test shop 1", visited_on=day)
    assert todo(plan, day).empty


def test_attention_rules(plan):
    day = date(2027, 1, 1)
    db.save_result(SHOP, c.APPLE, c.ORDER, [("Maida", "50 kg", 1, 2000, 2000)], party="Test shop 1", visited_on=day,
                   amount_received=500)
    db.save_result("S-2027-01-01-2", c.PEANUTJI, c.SAMPLE, party="Test shop 2", visited_on=day)
    first = todo(plan, day)
    assert first["What is wrong"].tolist() == ["Sample given, but no next date"]
    wrong = lambda d: todo(plan, d)["What is wrong"]  # noqa: E731
    assert (wrong(date(2027, 1, 2)) == "Visit of 1 Jan 2027 is still Not visited").sum() == 2
    assert not wrong(date(2027, 1, 8)).str.contains("not paid").any()  # 7 days are allowed
    assert wrong(date(2027, 1, 9)).str.contains("₹1,500 not paid, 8 days").any()
    assert wrong(date(2027, 1, 9)).str.contains("1 of 4 orders, behind").any()
    db.save_result("S-2027-01-01-2", c.PEANUTJI, c.SAMPLE, party="Test shop 2", visited_on=day, next_date=date(2027, 1, 9))
    assert not wrong(day).str.contains("no next date").any()


def test_reorder_needs_two_visits_and_follow_up_gets_its_name(plan):
    line = [("Maida", "50 kg", 1, 2000, 2000)]
    db.save_result(SHOP, c.APPLE, c.ORDER, line, party="Test shop 1", visited_on=date(2027, 1, 1))
    db.save_result("S-2027-01-09-1", c.APPLE, c.ORDER, line, party="test shop 1", visited_on=date(2027, 1, 9))
    df = both(plan["visits"], c.APPLE)
    assert common.progress(df) == {"Visited": 1, "Interested": 1, "Ordered": 1, "Reordered": 1}


def test_results_are_kept_and_flagged_when_the_visit_leaves_the_file(plan):
    db.save_result("S-2027-02-01-1", c.APPLE, c.ORDER, [("Maida", "50 kg", 1, 2000, 2000)], party="Old shop",
                   visited_on=date(2027, 1, 1))
    assert both(plan["visits"], c.APPLE)["order_value"].sum() == 2000
    assert "Saved result has no visit" in todo(plan, date(2027, 1, 1))["What is wrong"].iloc[0]


class Answer:
    def __init__(self, content, ok=True):
        self.content, self.ok = content, ok


def test_google_sheet_updates_the_plan_and_a_private_one_is_explained(plan, folder, monkeypatch):
    before = c.PLAN_FILE.read_bytes()
    db.save_result(SHOP, c.APPLE, c.VISITED, party="Test shop 1", visited_on=date(2027, 1, 1))
    monkeypatch.setattr(loader.requests, "get", lambda *a, **k: Answer(b"<html>Sign in</html>"))
    with pytest.raises(loader.PlanError, match="Anyone with the link"):
        loader.google_sheet()
    assert c.PLAN_FILE.read_bytes() == before
    frames = fake_frames()
    frames["Salesman"].loc[0, "Status"] = c.INTERESTED
    content = write(folder / "sheet.xlsx", frames).read_bytes()
    monkeypatch.setattr(loader.requests, "get", lambda *a, **k: Answer(content))
    new = loader.replace_plan(loader.google_sheet())
    assert new["visits"]["status"].iloc[0] == c.INTERESTED and len(db.results()) == 1


def test_a_plan_with_no_names_yet_still_works(folder):
    frames = fake_frames()
    frames["Salesman"][["Party", "Show first", "Also offer"]] = None
    frames["Om weekly"]["Party"] = None
    frames["Rates"]["Pack"] = None
    plan = loader.read_plan(write(c.PLAN_FILE, frames))
    assert len(plan["visits"]) == 100 and plan["rates"].empty
    assert common.name(plan["visits"].iloc[0]) == "New visit on 1 Jan 2027, visit 1 (name not filled)"
    assert any("no pack size yet" in p for p in plan["problems"])


def test_formats():
    assert [common.inr(v) for v in (0, 999, 125000, 12345678, None)] == ["₹0", "₹999", "₹1,25,000", "₹1,23,45,678", "—"]
    assert common.inr(45.5) == "₹45.50"
    assert common.day(date(2027, 1, 1)) == "1 Jan 2027"


def test_google_places_are_cleaned():
    def item(number, title, category, search="kirana store", **more):
        return {"placeId": f"p{number}", "title": title, "categoryName": category, "searchString": search,
                "location": {"lat": 22.76, "lng": 75.891}} | more
    kept, out = places.clean([
        item(1, "Test Kirana", "Store"), item(1, "Test Kirana", "Store"), item(2, "Shut Kirana", "Store", permanentlyClosed=True),
        item(3, "Test Bank", "Bank"), item(4, "Far Kirana", "Store", location={"lat": 23.5, "lng": 75.9}),
        item(5, "Test Sweets & Namkeen", "Candy store", "sweet shop"), item(6, "Test Namkeen", "FMCG goods wholesaler"),
        item(7, "61 Station CSD Canteen", "Cafeteria", "canteen"), item(8, "Canteen", "Building", "canteen"),
        item(9, "Test Hospital Canteen", "Cafe", "canteen"), item(10, "Test Driving School", "Driving school", "school")])
    assert dict(zip(kept["name"], kept["type"])) == {
        "Test Kirana": "Kirana and wholesale", "Test Sweets & Namkeen": "Namkeen and sweets", "Test Namkeen": "Namkeen and sweets",
        "Test Hospital Canteen": "Canteens"}
    assert set(kept["area"]) == {"Vijay Nagar"} and set(out.values()) == {1}


def test_numbers_with_a_missing_digit_are_left_out():
    assert places.whole("+91 98263 77901") and places.whole("9109193397") and places.whole("+91 1800 833 7005")
    assert places.whole("+91 982637790") is None and places.whole(None) is None
