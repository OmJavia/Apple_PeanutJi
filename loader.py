"""Reads the Excel plan. It only reads: saved results live in SQLite (db.py)."""
import os
import re
import shutil
from datetime import datetime
from io import BytesIO

import pandas as pd
import requests

import config as c

COLUMNS = {  # sheet: (header row counted from 0, needed columns)
    "Salesman": (0, ["Date", "Day", "Visit", "New or follow-up", "Party", "Type", "Area", "Show first", "Also offer",
                     "Map", "Status", "Order value (₹)", "Next visit date", "Update from the shop"]),
    "Om weekly": (0, ["Week", "Dates", "Party", "Type", "Area", "What to do", "Map", "Status", "Order value (₹)",
                      "Next step date", "Update"]),
    "Rates": (3, ["Brand", "Product", "Pack", "Quantity", "Unit", "Online price (₹)", "Per kg or litre (₹)", "Where",
                  "Rate to shop (₹)", "Note"]),
    "Shop count": (3, ["Area"]),
}
VISIT_COLUMNS = ["visit_id", "who", "date", "week", "visit", "is_new", "party", "type", "area", "show_first",
                 "also_offer", "map", "status", "excel_value", "next_date", "update", "lead", "offered"]
RATE_COLUMNS = ["brand", "product", "pack", "online_price", "online_per_unit", "where", "shop_rate", "note"]


class PlanError(ValueError):
    """The file cannot be used. The message is written for Om."""


def text(value):
    return "" if pd.isna(value) else re.sub(r"\s+", " ", str(value)).strip()


def texts(series):
    return pd.Series([text(v) for v in series], index=series.index, dtype=object)  # stays text when all cells are blank


def number(value):
    """A number from a cell such as 1200, '₹1,200' or 'ask'. None when there isn't one."""
    if pd.isna(value):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    found = re.search(r"-?\d+(\.\d+)?", str(value).replace(",", ""))
    return float(found.group()) if found else None


def dates(series):
    return pd.to_datetime(series, dayfirst=True, format="mixed", errors="coerce").dt.normalize()


def brands_in(value):
    """Brands named in a text, in the order they are named."""
    found = {b: re.search(p, text(value), re.I) for b, p in c.BRAND_PATTERN.items()}
    return sorted((b for b in found if found[b]), key=lambda b: found[b].start())


def week_of(day):
    """A Sunday after a week still belongs to that week."""
    if pd.isna(day):
        return None
    day = pd.Timestamp(day).date()
    past = [w for w, (start, *_) in c.WEEKS.items() if start <= day]
    return past[-1] if past and day.month == 1 and day.year == 2027 else None


def statuses(series, sheet, problems):
    known = {s.lower().replace(" ", ""): s for s in c.STATUSES}
    found = series.map(lambda v: known.get(text(v).lower().replace("–", "-").replace(" ", ""), text(v)))
    odd = sorted(set(found) - set(c.STATUSES) - {""})
    if odd:
        problems.append(f"{sheet}: status not recognised, treated as Not visited: {', '.join(odd)}")
    return found.where(found.isin(c.STATUSES), c.NOT_VISITED)


def read_salesman(raw, problems):
    raw = raw[texts(raw["Date"]) != ""].reset_index(drop=True)
    day = dates(raw["Date"])
    if day.isna().any():
        rows = ", ".join(str(i + 2) for i in raw.index[day.isna()][:5])
        raise PlanError(f"Salesman sheet: I can't read the date in row {rows}.")
    visit = raw["Visit"].map(lambda v: f"{v:g}" if isinstance(v, (int, float)) and pd.notna(v) else text(v))
    ids = "S-" + day.dt.strftime("%Y-%m-%d") + "-" + visit
    if ids.duplicated().any():
        raise PlanError(f"Salesman sheet: the same date and visit number appears twice ({ids[ids.duplicated()].iloc[0]}).")
    is_new = ~texts(raw["New or follow-up"]).str.contains("follow", case=False)
    first, also = raw["Show first"].map(brands_in), raw["Also offer"].map(brands_in)
    # A follow-up can be about either brand until its row names one.
    offered = [list(dict.fromkeys(f + a)) or ([] if new else list(c.BRANDS)) for f, a, new in zip(first, also, is_new)]
    df = pd.DataFrame({
        "visit_id": ids, "who": "Salesman", "date": day, "week": day.map(week_of), "visit": visit, "is_new": is_new,
        "party": texts(raw["Party"]), "type": texts(raw["Type"]), "area": texts(raw["Area"]),
        "show_first": texts(raw["Show first"]), "also_offer": texts(raw["Also offer"]), "map": texts(raw["Map"]),
        "status": statuses(raw["Status"], "Salesman", problems), "excel_value": raw["Order value (₹)"].map(number),
        "next_date": dates(raw["Next visit date"]), "update": texts(raw["Update from the shop"]),
        "lead": [f[0] if f else None for f in first], "offered": offered})
    unnamed = int((df["is_new"] & df["lead"].isna()).sum())
    if unnamed:
        problems.append(f"Salesman: {unnamed} new visits name no brand in Show first, so they have no lead brand.")
    return df


def read_om(raw, problems):
    raw = raw[raw["Week"].map(number).notna() & (texts(raw["Party"]) != "")].reset_index(drop=True)
    week, party = raw["Week"].map(number).astype(int), texts(raw["Party"])
    slug = party.str.lower().str.replace(r"[^\w]+", "-", regex=True).str.strip("-")
    ids = "O-" + week.astype(str) + "-" + slug.where(slug != "", "row")
    again = ids.groupby(ids).cumcount()
    ids = ids.where(again == 0, ids + "-" + (again + 1).astype(str))
    kinds = texts(raw["Type"])
    offered = [next((b for p, b in c.OM_TYPES if re.search(p, k, re.I)), None) for k in kinds]
    unknown = sorted({k or "(blank)" for k, b in zip(kinds, offered) if b is None})
    if unknown:
        problems.append(f"Om weekly: no brand rule for type {', '.join(unknown)}. Add it to OM_TYPES in config.py.")
    return pd.DataFrame({
        "visit_id": ids, "who": "Om", "date": pd.to_datetime([c.WEEKS[w][1] if w in c.WEEKS else None for w in week]),
        "week": week, "visit": texts(raw["Dates"]), "is_new": True, "party": party, "type": kinds,
        "area": texts(raw["Area"]), "show_first": texts(raw["What to do"]), "also_offer": "",
        "map": texts(raw["Map"]), "status": statuses(raw["Status"], "Om weekly", problems),
        "excel_value": raw["Order value (₹)"].map(number), "next_date": dates(raw["Next step date"]),
        "update": texts(raw["Update"]), "lead": None, "offered": [list(b or []) for b in offered]})


def split_pack(pack):
    """'10, 30, 50 kg' becomes ['10 kg', '30 kg', '50 kg']. Any other pack stays as it is."""
    found = re.fullmatch(r"([\d.]+(?:\s*(?:,|/|&|and)\s*[\d.]+)+)\s*([a-zA-Z].*)", pack)
    return [f"{n} {found[2]}" for n in re.findall(r"[\d.]+", found[1])] if found else [pack]


def pack_size(pack):
    """(amount, 'kg' or 'L') in one pack, or (None, None) when the text doesn't say."""
    found = re.search(r"(?:(\d+)\s*[x×]\s*)?(\d+(?:\.\d+)?)\s*(kg|kilo|gm?|grams?|ml|l|ltr|lit(?:re|er)s?)\b", pack, re.I)
    if not found:
        return None, None
    amount, unit = int(found[1] or 1) * float(found[2]), found[3].lower()
    if unit[0] == "g" or unit == "ml":
        amount /= 1000
    return amount, "kg" if unit[0] in "kg" else "L"


def sold(brand, product, pack, quantity):
    """(amount, unit) sold. Peanutji oil is always in litres; everything else keeps its own unit."""
    amount, unit = pack_size(pack)
    if amount is None:
        return None, None
    if brand == c.PEANUTJI and unit == "kg" and re.search(r"\boil\b", product, re.I):
        amount, unit = amount * c.LITRES_PER_15KG / 15, "L"
    return amount * quantity, unit


def read_rates(raw, problems):
    raw = raw.assign(Brand=texts(raw["Brand"]).replace("", None).ffill())
    rows, other, no_pack = [], set(), []
    for _, r in raw[texts(raw["Product"]) != ""].iterrows():
        brand = next(iter(brands_in(r["Brand"])), None)
        if not brand:
            other.add(text(r["Brand"]) or "(blank)")
            continue
        product, pack = text(r["Product"]), text(r["Pack"])
        if pack_size(pack)[0] is None and number(r["Quantity"]) is not None:
            pack = f"{pack} {number(r['Quantity']):g} {text(r['Unit'])}".strip()
        if not pack:
            no_pack.append(product)
            continue
        packs = split_pack(pack)
        price, rate = number(r["Online price (₹)"]), number(r["Rate to shop (₹)"])
        if len(packs) > 1 and (price or rate):
            # One amount cannot belong to three pack sizes, so it is not guessed.
            problems.append(f"Rates: {product} has one price for {len(packs)} packs ({pack}). Give each pack its own row.")
            price = rate = None
        rows += [[brand, product, p, price, number(r["Per kg or litre (₹)"]), text(r["Where"]), rate, text(r["Note"])]
                 for p in packs]
    if other:
        problems.append(f"Rates: left out rows for {', '.join(sorted(other))}.")
    if no_pack:
        problems.append(f"Rates: no pack size yet for {', '.join(no_pack)}. They cannot be ordered until it is filled.")
    df = pd.DataFrame(rows, columns=RATE_COLUMNS)
    twice = df.duplicated(["brand", "product", "pack"])
    if twice.any():
        names = ", ".join((df["product"] + " " + df["pack"])[twice].unique())
        problems.append(f"Rates: listed more than once, first row used: {names}.")
    return df[~twice].reset_index(drop=True)


def read_shops(raw, problems):
    """Places by area and type, without the sheet's own totals."""
    raw = raw[~texts(raw["Area"]).str.contains(r"^$|total", case=False)]
    out = pd.DataFrame({"area": texts(raw["Area"])})
    for kind, pattern in c.PLACE_PATTERN.items():
        cols = [col for col in raw.columns if re.search(pattern, col, re.I) and "total" not in col.lower()]
        out[kind] = sum((raw[col].map(number).fillna(0) for col in cols), start=pd.Series(0.0, raw.index)).astype(int)
        if not cols:
            problems.append(f"Shop count: no column found for {kind}.")
    return out.reset_index(drop=True)


def empty_plan(message):
    return {"visits": pd.DataFrame(columns=VISIT_COLUMNS), "rates": pd.DataFrame(columns=RATE_COLUMNS),
            "shops": None, "problems": [], "missing": message}


def read_plan(source):
    """Check the columns, then read all four sheets. Raises PlanError when the file cannot be used."""
    try:
        book = pd.ExcelFile(source, engine="openpyxl")
    except Exception as error:
        raise PlanError("This is not an Excel file I can open. Save it as .xlsx and try again.") from error
    raw, wrong = {}, []
    with book:
        for sheet, (header, needed) in COLUMNS.items():
            if sheet not in book.sheet_names:
                wrong.append(f'sheet "{sheet}" is missing')
                continue
            df = pd.read_excel(book, sheet_name=sheet, header=header)
            df.columns = [text(col) for col in df.columns]
            missing = [col for col in needed if col not in df.columns]
            if missing:
                wrong.append(f'"{sheet}" (header in row {header + 1}) has no column {", ".join(missing)}')
            raw[sheet] = df
    if wrong:
        raise PlanError("The file was not used: " + "; ".join(wrong) + ".")
    problems = []
    visits = pd.concat([read_salesman(raw["Salesman"], problems).astype(object),
                        read_om(raw["Om weekly"], problems).astype(object)], ignore_index=True)
    for col in ("date", "next_date"):
        visits[col] = pd.to_datetime(visits[col])
    visits["excel_value"] = pd.to_numeric(visits["excel_value"])
    plan = {"visits": visits, "rates": read_rates(raw["Rates"], problems),
            "shops": read_shops(raw["Shop count"], problems), "missing": None}
    plan["problems"] = problems + differences(plan)
    return plan


def differences(plan):
    """Where the file differs from the agreed January plan. Reported, never corrected."""
    visits = plan["visits"]
    s = visits[visits["who"] == "Salesman"]
    new = s[s["is_new"].astype(bool)]
    checks = [("new visits", len(new), 84), ("follow-ups", len(s) - len(new), 16),
              ("visits on Om's list", int((visits["who"] == "Om").sum()), 24)]
    for brand, lead, offered in ((c.APPLE, 62, 84), (c.PEANUTJI, 22, 73)):
        checks += [(f"parties led by {brand}", int((new["lead"] == brand).sum()), lead),
                   (f"parties offered {brand}", int(new["offered"].map(lambda o: brand in o).sum()), offered)]
    checks += [(f"visits in week {w}", int((s["week"] == w).sum()), c.WEEKS[w][2]) for w in c.WEEKS]
    if plan["shops"] is not None:
        sample = pd.DataFrame(c.PLACES).iloc[:, 3:].sum()
        checks += [(f"places in Shop count, {k}", int(plan["shops"][k].sum()), int(n)) for k, n in zip(c.PLACE_TYPES, sample)]
    return [f"{name}: the file has {got}, the plan said {want}." for name, got, want in checks if got != want]


def replace_plan(content):
    """Check an uploaded copy, back up the old file, then swap. Never touches SQLite."""
    plan = read_plan(BytesIO(content))
    c.PLAN_FILE.parent.mkdir(parents=True, exist_ok=True)
    if c.PLAN_FILE.exists() and c.PLAN_FILE.read_bytes() != content:
        backups = c.PLAN_FILE.parent / "backups"
        backups.mkdir(exist_ok=True)
        shutil.copy2(c.PLAN_FILE, backups / f"january_plan_{datetime.now(c.TZ):%Y%m%d_%H%M%S_%f}.xlsx")
    part = c.PLAN_FILE.with_suffix(".part")
    part.write_bytes(content)
    os.replace(part, c.PLAN_FILE)
    return plan


def google_sheet():
    """Download the shared Google Sheet as an Excel file, ready for replace_plan."""
    sheet_id = re.search(r"/d/([\w-]+)", c.GOOGLE_SHEET)[1]
    try:
        answer = requests.get(f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx", timeout=30)
    except requests.RequestException as error:
        raise PlanError("Google Sheets did not answer. Check the internet and try again.") from error
    if not answer.ok or not answer.content.startswith(b"PK"):  # a private sheet answers with a sign-in page
        raise PlanError("The app can't open the Google Sheet. In the Sheet choose Share, General access, "
                        "Anyone with the link, Viewer. To keep it private, use File, Download, Excel and upload that file here.")
    return answer.content


def load_places():
    """Places by area and type from the 29 December sample. The Apify list is not counted here: its searches stop at a
    fixed number of shops before they cover every area, so its counts per area or type would mislead."""
    return pd.DataFrame(c.PLACES, columns=["area", "lat", "lon", *c.PLACE_TYPES])


def load_shops():
    """(shops, date) from the newest Apify file plus data/more_contacts.csv, or (None, None). Google's own number always wins."""
    files = sorted(c.DATA.glob("places_????-??-??.csv"))
    if not files:
        return None, None
    as_text = {"phone": str, "address": str}
    shops = pd.read_csv(files[-1], dtype=as_text)
    shops["phone_from"] = shops["phone"].map(lambda p: "Google Maps" if isinstance(p, str) else "")
    more = c.DATA / "more_contacts.csv"
    if more.exists():
        more = pd.read_csv(more, dtype=as_text)
        found = more.set_index("place_id")
        empty = shops["phone"].isna() & shops["place_id"].isin(found.index)
        for column in ("phone", "phone_from"):
            shops.loc[empty, column] = shops.loc[empty, "place_id"].map(found[column])
        shops = pd.concat([shops, more[~more["place_id"].isin(shops["place_id"])]], ignore_index=True)
    return shops, datetime.strptime(files[-1].stem[7:], "%Y-%m-%d").date()
