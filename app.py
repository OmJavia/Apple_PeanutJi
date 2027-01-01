"""FastAPI entrypoint for Indore Sales Dashboard (Vercel-ready)."""
from datetime import date, timedelta
from pathlib import Path
import re
from typing import Optional

from fastapi import FastAPI, File, Query, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import pandas as pd
from pydantic import BaseModel, Field

import analytics
import config as c
import db
import downloads
import loader
import orders_web
import sales_sheet

app = FastAPI(title="Sales in Indore — Apple Foods & Peanutji")
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.middleware("http")(orders_web.lock)
app.include_router(orders_web.router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


class ShopVisitPayload(BaseModel):
    place_id: str
    shop_name: str = ""
    category: str = ""
    area: str = ""
    result: str = c.VISITED
    visited_on: Optional[date] = None
    next_date: Optional[date] = None
    order_value: float = Field(default=0.0, ge=0)
    reason_if_no: Optional[str] = None
    brand_discussed: str = ""
    salesman: str = ""
    note: str = ""


class CategoriesPayload(BaseModel):
    types: list[str]


class GooglePayload(BaseModel):
    url: str


def _merged_shops():
    shops, when = loader.load_shops()
    if shops is None:
        return pd.DataFrame(), None
    saved = db.shop_visits()
    df = shops.copy()
    if not saved.empty:
        keep = saved[["place_id", "result", "visited_on", "next_date", "salesman", "note", "order_value"]]
        df = df.merge(keep, on="place_id", how="left")
    else:
        for col in ("result", "visited_on", "next_date", "salesman", "note", "order_value"):
            df[col] = None
    df["visit_status"] = df["result"].astype("object").fillna(c.NOT_VISITED)
    return df, when


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {
        "place_types": c.PLACE_TYPES,
        "place_colors": c.PLACE_COLORS,
        "statuses": c.STATUSES,
        "reasons": c.REASONS,
        "followup_days": c.FOLLOWUP_DAYS,
        "google_ready": bool(downloads.google_script()),
        "google_script": downloads.GOOGLE_SCRIPT,
    })


@app.get("/api/shops")
def get_shops():
    df, when = _merged_shops()
    if df.empty:
        return {"shops": [], "updated": None, "colors": c.PLACE_COLORS, "areas": []}

    for col in ("visited_on", "next_date"):
        df[col] = [d.strftime("%Y-%m-%d") if pd.notna(d) else "" for d in df[col]]
    for col in ("phone", "address", "map", "salesman", "note"):
        df[col] = df[col].astype(object).fillna("")
    df = df[["place_id", "name", "type", "area", "lat", "lon", "phone", "address", "map", "rating", "reviews",
             "visit_status", "visited_on", "next_date", "salesman", "note"]].astype(object)
    records = df.where(df.notna(), None).to_dict("records")

    areas = [{"name": a, "lat": la, "lon": lo} for a, la, lo, *_ in c.PLACES]
    return JSONResponse({  # sent as it is: FastAPI's own check of 1,500 shops takes longer than building them
        "shops": records,
        "updated": when.isoformat() if when else None,
        "colors": c.PLACE_COLORS,
        "areas": areas,
    })


@app.post("/api/shop-visit")
def save_shop_visit(payload: ShopVisitPayload):
    if payload.result not in c.STATUSES:
        return JSONResponse({"error": "Invalid status"}, status_code=400)
    old = db.shop_visit(payload.place_id)  # the map sends only the status: keep everything else that was saved
    same = old if old.get("result") == payload.result else {}
    visited_on = payload.visited_on or same.get("visited_on") or analytics.today()
    next_date = payload.next_date or same.get("next_date")
    if payload.result not in c.FOLLOWUP_STATUSES:
        next_date = None
    elif not next_date:
        next_date = date.fromisoformat(str(visited_on)) + timedelta(days=c.FOLLOWUP_DAYS)
    next_date = next_date and str(next_date)

    row = {**old, **payload.model_dump(exclude_unset=True)}
    db.save_shop_visits([row | {
        "visited": "Yes" if payload.result in c.MET else (c.CLOSED if payload.result == c.CLOSED else c.NOT_VISITED),
        "visited_on": str(visited_on) if payload.result != c.NOT_VISITED else None,
        "result": payload.result,
        "reason_if_no": row.get("reason_if_no") if payload.result == c.NOT_INTERESTED else None,
        "next_date": next_date,
    }])
    return {"ok": True, "result": payload.result, "next_date": next_date}


def _chosen(types, area=None, only_phone=False):
    """The shops to download, and a name for the file. types is None for every category."""
    shops, _ = loader.load_shops()
    if shops is None:
        return pd.DataFrame(), ""
    kinds = [t for t in c.PLACE_TYPES if types is None or t in types]
    df = shops[shops["type"].isin(kinds)]
    if area and area != "All Indore":
        df = df[df["area"] == area]
    if only_phone:
        df = df[df["phone"].notna()]
    return df, downloads.title(kinds)


def _file(content, name, kind):
    media = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[kind]
    name = re.sub(r"[^a-z]+", "_", name.lower()).strip("_")
    return Response(content=content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="indore_{name}_{analytics.today()}.{kind}"'})


NO_SHOPS = {"error": "No shops to download. Choose at least one category."}


@app.get("/api/sheet/download")
def download_sheet(
    types: Optional[str] = Query(default=None),
    area: Optional[str] = Query(default=None),
    only_phone: bool = Query(default=False),
):
    df, name = _chosen(types if types is None else types.split(","), area, only_phone)
    if df.empty:
        return JSONResponse(NO_SHOPS, status_code=404)
    return _file(sales_sheet.build_workbook(df, db.shop_visits()), name, "xlsx")


@app.get("/api/pdf")
def download_pdf(types: str):
    df, name = _chosen(types.split(","))
    if df.empty:
        return JSONResponse(NO_SHOPS, status_code=404)
    shops, _ = _merged_shops()  # with the saved status and follow-up date
    df = shops[shops["place_id"].isin(df["place_id"])]
    return _file(downloads.build_pdf(df, analytics.today()), name, "pdf")


@app.post("/api/google-sheet")
def make_google_sheet(payload: CategoriesPayload):
    if not downloads.google_script():
        return JSONResponse({"error": "Connect Google first.", "connect": True}, status_code=409)
    df, name = _chosen(payload.types)
    if df.empty:
        return JSONResponse(NO_SHOPS, status_code=404)
    try:
        url = downloads.google_sheet(sales_sheet.build_workbook(df, db.shop_visits()),
                                     f"Indore shops: {name}, {analytics.day(analytics.today())}")
    except downloads.GoogleError as error:
        return JSONResponse({"error": str(error)}, status_code=502)
    return {"url": url}


@app.post("/api/google-connect")
def connect_google(payload: GooglePayload):
    try:
        downloads.connect_google(payload.url.strip())
    except downloads.GoogleError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return {"ok": True}


@app.post("/api/sheet/upload")
async def upload_sheet(file: UploadFile = File(...)):
    try:
        raw = await file.read()
        saved_cnt, fup_cnt, notes = sales_sheet.import_workbook(raw)
        return {"ok": True, "saved": saved_cnt, "followups": fup_cnt, "notes": notes}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/api/route")
def get_route(area: str, max_stops: int = Query(default=10, ge=1, le=20), unvisited_only: bool = True):
    df, _ = _merged_shops()
    if df.empty:
        return {"stops": [], "url": ""}
    pool = df[df["visit_status"] == c.NOT_VISITED] if unvisited_only else df
    route_df, url = sales_sheet.nearest_route(pool, area, max_stops=max_stops)
    stops = []
    for idx, (_, r) in enumerate(route_df.iterrows(), start=1):
        stops.append({
            "stop": idx,
            "name": r["name"],
            "type": r["type"],
            "phone": "" if pd.isna(r["phone"]) else str(r["phone"]),
            "status": r["visit_status"],
            "map": "" if pd.isna(r["map"]) else str(r["map"]),
        })
    return {"stops": stops, "url": url}


@app.get("/api/overview")
def get_overview():
    plan = analytics.load_plan()
    results = db.results()
    lines = db.table("order_lines")
    targets = db.table("brand_targets")
    shop_visits = db.shop_visits()
    today = analytics.today()

    brands_summary = {}
    for brand in c.BRANDS:
        df = analytics.brand_visits(plan["visits"], results, lines, brand)
        man = df[df["who"] == "Salesman"]
        brands_summary[brand] = {
            "color": c.COLOR[brand],
            "planned": int(len(man)),
            "done": int(man["met"].sum()),
            "interested": int(man["keen"].sum()),
            "orders": int(df["ordered"].sum()),
            "order_value": analytics.inr(df["order_value"].sum()),
            "received": analytics.inr(df["amount_received"].sum()),
            "funnel": analytics.progress(df),
            "weekly": analytics.weekly(df).reset_index().to_dict("records"),
        }

    shop_orders = shop_visits[shop_visits["result"] == c.ORDER]
    shops_summary = {
        "visited": int(shop_visits["result"].isin(c.MET).sum()),
        "interested": int(shop_visits["result"].isin(c.KEEN).sum()),
        "orders": len(shop_orders),
        "order_value": analytics.inr(shop_orders["order_value"].sum()),
    }

    fups = analytics.followup_queue(plan["visits"], results, shop_visits, today)
    todo = analytics.attention(plan["visits"], results, lines, targets, today).to_dict("records")
    plan_wrong = [plan["missing"]] if plan["missing"] else plan["problems"]
    todo = [{"Party": "Visit plan", "Brand": "Both", "What is wrong": text, "What to do next": "Check data/january_plan.xlsx"}
            for text in plan_wrong] + todo
    market = [{"category": cat, "count": cnt, "what": what, "source": src, "link": lnk}
              for cat, cnt, what, src, lnk in c.MARKET]

    places_totals = loader.load_places()[c.PLACE_TYPES].sum().to_dict()
    return {
        "today": analytics.day(today),
        "brands": brands_summary,
        "shops": shops_summary,
        "followups": fups.to_dict("records"),
        "attention": todo,
        "market": market,
        "places_totals": places_totals,
    }


@app.get("/api/backup")
def download_backup():
    return Response(
        content=db.backup(),
        media_type="application/x-sqlite3",
        headers={"Content-Disposition": f'attachment; filename="sales_backup_{analytics.today()}.db"'},
    )
