"""Shareable salesman field sheet (.xlsx) export/import and nearest-neighbor area route builder."""
from datetime import date, datetime, timedelta
from io import BytesIO
import math
from urllib.parse import quote_plus

import openpyxl
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
import pandas as pd

import config as c
import db
import loader

HEADERS = [
    "Shop ID", "Shop Name", "Category", "Area", "Phone", "Address", "Google Maps",
    "Best Brand", "Assigned To", "Visited?", "Visit Date", "Result",
    "Brand Discussed", "Order Value (INR)", "Reason if No", "Follow-up Date", "Salesman Notes",
]
VISITED_OPTIONS = ["Not visited", "Yes", "Closed - go again"]
BRAND_OPTIONS = [*c.BRANDS, "Both"]

HEADER_FILL = PatternFill("solid", fgColor="1F2937")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
GREEN_FILL = PatternFill("solid", fgColor="DCFCE7")
AMBER_FILL = PatternFill("solid", fgColor="FEF3C7")
RED_FILL = PatternFill("solid", fgColor="FEE2E2")


def best_brand(category):
    brands = [b for b, types in c.SUITS.items() if category in types]
    if category in c.ASK_FIRST:
        return "Both"
    return " / ".join(brands) if brands else "Both"


def _as_date(val):
    if val is None or (isinstance(val, float) and math.isnan(val)) or pd.isna(val):
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    try:
        return pd.to_datetime(val, dayfirst=True).date()  # typed dates are DD/MM/YYYY
    except Exception:
        return None


def _write_sheet(ws, df, lists_sheet_name="_Lists"):
    ws.append(HEADERS)
    for col_idx in range(1, len(HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 28

    for row_idx, (_, r) in enumerate(df.iterrows(), start=2):
        visited_on = _as_date(r.get("visited_on"))
        result_val = r.get("result") or c.NOT_VISITED
        visited_val = r.get("visited") or ("Yes" if result_val in c.MET else c.NOT_VISITED)
        next_val = _as_date(r.get("next_date"))
        # Use automatic +7 day Excel formula unless an explicit custom follow-up date was already saved
        followup_cell = (
            next_val if next_val is not None
            else f'=IF(AND(K{row_idx}<>"",L{row_idx}<>"Order taken",L{row_idx}<>"Not interested",L{row_idx}<>"Not visited"),K{row_idx}+{c.FOLLOWUP_DAYS},"")'
        )
        ws.append([
            r.get("place_id", ""),
            r.get("name", ""),
            r.get("type", ""),
            r.get("area", ""),
            r.get("phone") or "",
            r.get("address") or "",
            r.get("map") or "",
            best_brand(r.get("type", "")),
            r.get("salesman") or "",
            visited_val,
            visited_on,
            result_val,
            r.get("brand_discussed") or "",
            float(r.get("order_value") or 0) or None,
            r.get("reason_if_no") or "",
            followup_cell,
            r.get("note") or "",
        ])
        ws.cell(row=row_idx, column=11).number_format = "DD/MM/YYYY"
        ws.cell(row=row_idx, column=16).number_format = "DD/MM/YYYY"
        ws.cell(row=row_idx, column=14).number_format = "#,##0"

    max_row = max(len(df) + 1, 2)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{max_row}"

    widths = [18, 30, 22, 24, 16, 36, 26, 16, 15, 16, 14, 18, 16, 16, 22, 16, 30]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.column_dimensions["A"].hidden = True

    # Data validations referencing _Lists
    validations = [
        (f"J2:J{max_row}", f"={lists_sheet_name}!$A$1:$A${len(VISITED_OPTIONS)}"),
        (f"L2:L{max_row}", f"={lists_sheet_name}!$B$1:$B${len(c.STATUSES)}"),
        (f"M2:M{max_row}", f"={lists_sheet_name}!$C$1:$C${len(BRAND_OPTIONS)}"),
        (f"O2:O{max_row}", f"={lists_sheet_name}!$D$1:$D${len(c.REASONS)}"),
    ]
    for sqref, formula in validations:
        dv = DataValidation(type="list", formula1=formula, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(sqref)

    # Conditional formatting on Result column (L)
    l_range = f"L2:L{max_row}"
    ws.conditional_formatting.add(l_range, CellIsRule(operator="equal", formula=[f'"{c.ORDER}"'], fill=GREEN_FILL))
    ws.conditional_formatting.add(l_range, CellIsRule(operator="equal", formula=[f'"{c.NOT_INTERESTED}"'], fill=RED_FILL))
    for status in c.FOLLOWUP_STATUSES:
        ws.conditional_formatting.add(l_range, CellIsRule(operator="equal", formula=[f'"{status}"'], fill=AMBER_FILL))


def build_workbook(shops_df, saved_visits=None):
    """Build a multi-tab Excel workbook with dropdowns and automatic +7 day follow-up formulas."""
    df = shops_df.copy()
    if saved_visits is not None and not saved_visits.empty:
        keep = saved_visits[["place_id", "visited", "visited_on", "result", "brand_discussed",
                             "order_value", "reason_if_no", "next_date", "salesman", "note"]]
        df = df.merge(keep, on="place_id", how="left")
    else:
        for col in ("visited", "visited_on", "result", "brand_discussed", "order_value",
                    "reason_if_no", "next_date", "salesman", "note"):
            df[col] = None

    wb = openpyxl.Workbook()
    lists_ws = wb.active
    lists_ws.title = "_Lists"
    for col_idx, items in enumerate([VISITED_OPTIONS, c.STATUSES, BRAND_OPTIONS, c.REASONS], start=1):
        for row_idx, val in enumerate(items, start=1):
            lists_ws.cell(row=row_idx, column=col_idx, value=val)

    # Each shop is on one tab only, so a filled row can't be hidden by an empty copy of it
    for kind in c.PLACE_TYPES:
        sub = df[df["type"] == kind]
        if not sub.empty:
            _write_sheet(wb.create_sheet(kind.replace("/", ", ")), sub)  # Excel does not allow / in a tab name
    if len(wb.sheetnames) > 1:
        lists_ws.sheet_state = "hidden"
        wb.active = 1

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_workbook(file_bytes):
    """Save what the salesman filled in. Returns shops saved, follow-ups set, and notes for Om."""
    xl = pd.ExcelFile(BytesIO(file_bytes), engine="openpyxl")
    frames = [pd.read_excel(xl, sheet_name=s) for s in xl.sheet_names if not s.startswith("_")]
    frames = [f for f in frames if "Shop ID" in f.columns]
    if not frames:
        raise ValueError("Could not find 'Shop ID' column. Please upload a sheet downloaded from this dashboard.")

    seen = db.shop_rows_seen()
    rows, notes, old = {}, [], set()
    for _, r in pd.concat(frames, ignore_index=True).iterrows():
        cell = {h: loader.text(r.get(h)) for h in HEADERS}
        place_id = cell["Shop ID"]
        visited = cell["Visited?"] or c.NOT_VISITED
        result = cell["Result"] or c.NOT_VISITED
        visited_on = _as_date(r.get("Visit Date"))
        # Skip completely untouched rows
        if not place_id or (visited == c.NOT_VISITED and result == c.NOT_VISITED and visited_on is None
                            and not cell["Salesman Notes"] and not cell["Assigned To"]):
            continue

        if visited == "Yes" and result == c.NOT_VISITED:
            result = c.VISITED
        elif visited == c.CLOSED and result == c.NOT_VISITED:
            result = c.CLOSED
        elif result not in c.STATUSES:
            result = c.VISITED

        order_value = loader.number(r.get("Order Value (INR)"))
        if cell["Order Value (INR)"] and (order_value is None or order_value < 0):
            notes.append(f"{cell['Shop Name']}: order value \"{cell['Order Value (INR)']}\" is not an amount, so it was saved as 0.")
            order_value = 0

        next_date = _as_date(r.get("Follow-up Date"))
        if result not in c.FOLLOWUP_STATUSES:
            next_date = None
        elif visited_on and (next_date is None or next_date <= visited_on):  # a second visit needs a new date
            next_date = visited_on + timedelta(days=c.FOLLOWUP_DAYS)

        row = {
            "place_id": place_id,
            "shop_name": cell["Shop Name"],
            "category": cell["Category"],
            "area": cell["Area"],
            "visited": visited,
            "visited_on": visited_on.isoformat() if visited_on else None,
            "result": result,
            "brand_discussed": cell["Brand Discussed"],
            "order_value": order_value or 0.0,
            "reason_if_no": cell["Reason if No"] or None,
            "next_date": next_date.isoformat() if next_date else None,
            "salesman": cell["Assigned To"],
            "note": cell["Salesman Notes"],
        }
        row["sheet_row"] = db.shop_state(row)
        if (place_id, row["sheet_row"]) in seen:
            old.add(place_id)
            continue
        if result in c.FOLLOWUP_STATUSES and next_date is None:
            row["next_date"] = (datetime.now(c.TZ).date() + timedelta(days=c.FOLLOWUP_DAYS)).isoformat()
        # Older sheets list a shop on two tabs: keep the copy that was filled in
        if place_id not in rows or _further(row) >= _further(rows[place_id]):
            rows[place_id] = row

    if old - rows.keys():
        notes.append(f"{len(old - rows.keys())} shops had nothing new in this sheet, so they were left as they are.")
    saved = db.save_shop_visits(list(rows.values()))
    return saved, sum(r["result"] in c.FOLLOWUP_STATUSES for r in rows.values()), notes


def _further(row):
    return row["visited_on"] or "", row["result"] != c.NOT_VISITED


def nearest_route(shops_df, area, max_stops=10):
    """Order shops in an area by nearest-neighbor GPS distance and build a Google Maps multi-stop URL."""
    sub = shops_df[shops_df["area"] == area].copy()
    if sub.empty:
        return sub, ""

    centre = next(((la, lo) for a, la, lo, *_ in c.PLACES if a == area), (sub["lat"].mean(), sub["lon"].mean()))
    remaining = sub.to_dict("records")
    ordered = []
    cur_lat, cur_lon = centre

    while remaining and len(ordered) < max_stops:
        nxt = min(
            remaining,
            key=lambda s: math.hypot((s["lat"] - cur_lat) * 110.6, (s["lon"] - cur_lon) * 111.3 * math.cos(math.radians(cur_lat))),
        )
        ordered.append(nxt)
        remaining.remove(nxt)
        cur_lat, cur_lon = nxt["lat"], nxt["lon"]

    route_df = pd.DataFrame(ordered)
    if len(route_df) == 1:
        r0 = route_df.iloc[0]
        url = f"https://www.google.com/maps/search/?api=1&query={r0['lat']},{r0['lon']}"
    else:
        origin = f"{route_df.iloc[0]['lat']},{route_df.iloc[0]['lon']}"
        dest = f"{route_df.iloc[-1]['lat']},{route_df.iloc[-1]['lon']}"
        waypoints = "|".join(f"{r['lat']},{r['lon']}" for _, r in route_df.iloc[1:-1].iterrows())
        url = f"https://www.google.com/maps/dir/?api=1&origin={quote_plus(origin)}&destination={quote_plus(dest)}"
        if waypoints:
            url += f"&waypoints={quote_plus(waypoints)}"
    return route_df, url
