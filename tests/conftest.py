"""A made-up workbook in a temporary folder. The tests never read or write the real data folder."""
from datetime import date, timedelta

import pandas as pd
import pytest

import config as c
import loader


def fake_frames():
    days = [d for start, end, *_ in c.WEEKS.values() for d in (start + timedelta(n) for n in range((end - start).days + 1))
            if d.weekday() != 6 and d not in c.HOLIDAYS]
    rows, new = [], 0
    for d in days:
        for visit in range(1, 5):
            row = dict.fromkeys(loader.COLUMNS["Salesman"][1])
            row |= {"Date": d, "Day": f"{d:%a}", "Visit": visit, "Status": "Not visited"}
            if d.day in (9, 16, 23, 30):
                row["New or follow-up"] = "Follow-up"
            else:
                new += 1
                apple_first = new <= 62
                row |= {"New or follow-up": "New", "Party": f"Test shop {new}", "Type": "Kirana" if apple_first else "Supermarket",
                        "Area": "Vijay Nagar", "Show first": "Apple Foods besan" if apple_first else "Peanutji 5 L",
                        "Also offer": ("Peanutji 5 L" if new <= 51 else None) if apple_first else "Apple Foods besan"}
            rows.append(row)
    om_types = ["Namkeen, sweets, kachori", "Namkeen factory", "Caterer", "School", "Hospital canteen", "Army canteen"]
    om = [dict.fromkeys(loader.COLUMNS["Om weekly"][1]) | {
        "Week": f"Week {w}", "Dates": "test", "Party": f"Test buyer {w}-{i}", "Type": kind, "Area": "Palasia",
        "What to do": "Test", "Status": "Not visited"} for w in c.WEEKS for i, kind in enumerate(om_types)]
    rate = dict.fromkeys(loader.COLUMNS["Rates"][1])
    rates = [rate | {"Brand": "Apple Foods", "Product": "Besan", "Pack": "10, 30, 50 kg"},
             rate | {"Brand": "Apple Foods", "Product": "Maida", "Pack": "50 kg", "Rate to shop (₹)": 2000},
             rate | {"Brand": "Peanutji", "Product": "Filtered groundnut oil", "Pack": "15 kg tin", "Rate to shop (₹)": 3500},
             rate | {"Brand": "Peanutji", "Product": "Peanut butter", "Pack": "1 kg", "Online price (₹)": 300}]
    shops = pd.DataFrame([(a, *n) for a, _, _, *n in c.PLACES], columns=["Area", *c.PLACE_TYPES])
    shops.loc[len(shops)] = ["Total", *shops[c.PLACE_TYPES].sum()]
    return {"Salesman": pd.DataFrame(rows), "Om weekly": pd.DataFrame(om), "Rates": pd.DataFrame(rates), "Shop count": shops}


def write(path, frames):
    with pd.ExcelWriter(path) as book:
        for sheet, df in frames.items():
            df.to_excel(book, sheet_name=sheet, index=False, startrow=loader.COLUMNS.get(sheet, (0,))[0])
    return path


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """An empty data folder: no plan, no results."""
    monkeypatch.setattr(c, "DATA", tmp_path)
    monkeypatch.setattr(c, "PLAN_FILE", tmp_path / "january_plan.xlsx")
    monkeypatch.setattr(c, "DB_FILE", tmp_path / "sales.db")
    return tmp_path


@pytest.fixture
def plan(folder):
    write(c.PLAN_FILE, fake_frames())
    return loader.read_plan(c.PLAN_FILE)
