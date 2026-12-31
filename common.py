"""Shared by every page: formats, calculations, sidebar and the parts both brand pages have in common."""
from datetime import datetime, timedelta
from html import escape
from io import BytesIO

import pandas as pd
import streamlit as st

import charts
import config as c
import db
import loader

FILTERS = {"week": "Week", "area": "Area", "type": "Buyer type", "status_now": "Status"}


# ---------- formats ----------
def today():
    return datetime.now(c.TZ).date()


def inr(value):
    if value is None or pd.isna(value):
        return "—"
    if abs(value) < 1000 and abs(value - round(value)) >= 0.005:  # keep the paise on small rates
        return f"{'-' if value < 0 else ''}₹{abs(value):.2f}"
    digits = f"{abs(round(value)):d}"
    head, tail = digits[:-3], digits[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return ("-" if round(value) < 0 else "") + "₹" + (f"{head},{tail}" if head else tail)


def day(value):
    return "" if value is None or pd.isna(value) else f"{value.day} {value:%b %Y}"


def name(row):
    kind = "New visit" if row["is_new"] else "Follow-up"
    return row["party"] or f"{kind} on {day(row['date'])}, visit {row['visit']} (name not filled)"


# ---------- data ----------
@st.cache_data(show_spinner=False)
def _read(path, modified):
    return loader.read_plan(path)


def load_plan():
    if not c.PLAN_FILE.exists():
        return loader.empty_plan("The visit plan is not here yet. Upload january_plan.xlsx in the sidebar.")
    try:
        return _read(str(c.PLAN_FILE), c.PLAN_FILE.stat().st_mtime_ns)
    except loader.PlanError as error:
        return loader.empty_plan(str(error))


def with_status(visits, results):
    """All visits, with the furthest status reached for either brand and whether the party was met."""
    rank = {s: i for i, s in enumerate(
        [c.NOT_VISITED, c.CLOSED, c.NOT_INTERESTED, c.VISITED, c.INTERESTED, c.SAMPLE, c.ORDER])}
    saved = results.groupby("visit_id")["result"].agg(list)
    party = dict(zip(results["visit_id"], results["party"]))  # names given to follow-ups on the Update page
    df = visits.copy()
    df["status_now"] = [max([s, *(saved[i] if i in saved.index else [])], key=rank.get)
                        for i, s in zip(df["visit_id"], df["status"])]
    df["met"] = df["status_now"].isin(c.MET)
    df["party"] = [p or party.get(i, "") for i, p in zip(df["visit_id"], df["party"])]
    return df


def brand_visits(visits, results, lines, brand):
    """One row per visit where the brand is offered or has a saved result. Orders come only from saved results."""
    mine = results[results["brand"] == brand].drop(columns=["brand", "updated_at"]).rename(
        columns={"party": "saved_party", "next_date": "brand_next"})
    value = lines[lines["brand"] == brand].groupby("visit_id")["order_value"].sum()
    # outer: a saved sale stays in the totals even if a newer Excel file drops its visit
    df = visits.merge(mine, on="visit_id", how="outer")
    df["offered_here"] = df["offered"].map(lambda o: isinstance(o, list) and brand in o)
    df = df[df["offered_here"] | df["result"].notna()].copy()
    df["who"] = df["who"].fillna(df["visit_id"].str[0].map({"S": "Salesman", "O": "Om"}))
    df["party"] = df["party"].fillna("").where(df["party"].fillna("") != "", df["saved_party"].fillna(""))
    df["status_now"] = df["result"].fillna(df["status"])
    df["met"] = df["status_now"].isin(c.MET)
    df["keen"], df["ordered"] = df["result"].isin(c.KEEN), df["result"] == c.ORDER
    df["order_value"] = df["visit_id"].map(value).fillna(0.0).astype(float)
    df["amount_received"] = df["amount_received"].fillna(0.0).astype(float)
    df["party_key"] = df["party"].str.lower().where(df["party"] != "", df["visit_id"])
    return df.reset_index(drop=True)


def sold_lines(lines, brand, visit_ids):
    df = lines[(lines["brand"] == brand) & lines["visit_id"].isin(visit_ids)].copy()
    sizes = [loader.sold(brand, p, k, q) for p, k, q in zip(df["product"], df["pack"], df["quantity"])]
    df["amount"] = pd.Series([s[0] for s in sizes], index=df.index, dtype=float)
    df["unit"] = pd.Series([s[1] for s in sizes], index=df.index, dtype=object)
    return df


def progress(df):
    """Parties at each step, from the salesman's visits. Reordered means orders on two or more visits."""
    s = df[df["who"] == "Salesman"]
    orders = s[s["ordered"]].groupby("party_key").size()
    return {"Visited": s.loc[s["met"], "party_key"].nunique(), "Interested": s.loc[s["keen"], "party_key"].nunique(),
            "Ordered": len(orders), "Reordered": int((orders >= 2).sum())}


def weekly(df):
    s = df[df["who"] == "Salesman"]
    return pd.DataFrame({"planned": s.groupby("week").size(), "done": s[s["met"]].groupby("week").size()}
                        ).reindex(list(c.WEEKS)).fillna(0).astype(int)


def orders_by_week(visits, results):
    """Salesman visits with an order, counted once even when both brands were ordered or only Excel shows it."""
    s = results[(results["result"] == c.ORDER) & results["visit_id"].str.startswith("S-")]
    found = {v: loader.week_of(d) for v, d in zip(s["visit_id"], s["visited_on"])}
    excel = visits[(visits["who"] == "Salesman") & ((visits["status"] == c.ORDER) | (visits["excel_value"] > 0))]
    found = {**dict(zip(excel["visit_id"], excel["week"])), **found}
    return pd.Series(found, dtype=object).value_counts().reindex(list(c.WEEKS), fill_value=0)


def split_list(visits, lines):
    """Excel orders whose brand split is missing or doesn't add up to the Excel amount."""
    df = visits[visits["excel_value"] > 0].copy()
    df["split"] = df["visit_id"].map(lines.groupby("visit_id")["order_value"].sum()).fillna(0.0).astype(float)
    return df[(df["excel_value"] - df["split"]).abs() > 1]


def attention(visits, results, lines, targets, now):
    """(party, brand, what is wrong, what to do next) for everything that needs Om."""
    items, now = [], pd.Timestamp(now)
    every = with_status(visits, results)

    for _, r in split_list(every, lines).iterrows():
        wrong = (f"Order of {inr(r['excel_value'])} in Excel has no brand" if r["split"] == 0 else
                 f"Excel says {inr(r['excel_value'])}, the brands add up to {inr(r['split'])}")
        items.append((name(r), "Both", wrong, "Open Update and enter the order for each brand"))

    frames = {b: brand_visits(visits, results, lines, b) for b in c.BRANDS}
    for brand, df in frames.items():
        due = now - pd.to_datetime(df["visited_on"])
        unpaid = df["order_value"] - df["amount_received"]
        for i, r in df[df["ordered"] & (unpaid > 1) & (due > timedelta(days=c.PAY_WITHIN_DAYS))].iterrows():
            items.append((name(r), brand, f"{inr(unpaid[i])} not paid, {due[i].days} days after the order",
                          "Collect the payment, then update money received"))

    late = every[(every["status_now"] == c.NOT_VISITED) & (every["date"] < now)]
    for _, r in late.iterrows():
        when = f"Visit of {day(r['date'])}" if r["who"] == "Salesman" else f"Om's visit for week {r['week']}"
        items.append((name(r), "Both", f"{when} is still Not visited", "Visit now, or enter the result if it is done"))

    wait = {c.INTERESTED, c.SAMPLE, c.CLOSED}
    for brand, df in frames.items():
        for _, r in df[df["result"].isin(wait) & df["brand_next"].isna()].iterrows():
            later = df[(df["party_key"] == r["party_key"]) & (df["visited_on"] > r["visited_on"])]
            if later.empty:
                items.append((name(r), brand, f"{r['result']}, but no next date", "Fix a date and save it in Update"))
    only_excel = every[~every["visit_id"].isin(results["visit_id"]) & every["status"].isin(wait) & every["next_date"].isna()]
    for _, r in only_excel.iterrows():
        items.append((name(r), "Both", f"{r['status']} in Excel, but no next date", "Fix a date and save it in Update"))

    week = loader.week_of(now)
    if week and not visits.empty:
        start, end, _, goal = c.WEEKS[week]
        work = [d for d in pd.date_range(start, end) if d.weekday() != 6 and d.date() not in c.HOLIDAYS]
        share = sum(d < now for d in work) / len(work)
        goals = [("All parties", "Both", int(orders_by_week(visits, results)[week]), goal)]
        for _, t in targets[targets["week"] == week].iterrows():
            df = frames[t["brand"]]
            mine = df[df["ordered"] & (df["who"] == "Salesman")]
            goals.append(("All parties", t["brand"], int((mine["visited_on"].map(loader.week_of) == week).sum()), t["orders"]))
        for party, brand, got, want in goals:
            if got < int(want * share):
                items.append((party, brand, f"Week {week}: {got} of {want} orders, behind for this point in the week",
                              "Call the interested parties first"))

    plan_party = dict(zip(visits["visit_id"], visits["party"]))
    for _, r in results.iterrows():
        if visits.empty:
            break
        planned = plan_party.get(r["visit_id"])
        if planned is None:
            items.append((r["party"] or r["visit_id"], r["brand"], "Saved result has no visit in the current Excel file",
                          "Check the date and visit number in Excel. The result is kept"))
        elif planned and r["party"] and planned.lower() != r["party"].lower():
            items.append((planned, r["brand"], f"The saved result was for {r['party']}",
                          "Check the visit order in Excel, or save the result again"))
    return pd.DataFrame(items, columns=["Party", "Brand", "What is wrong", "What to do next"])


def followup_queue(visits, results, shop_visits_df, now):
    """All shops that did not order yet and have a scheduled follow-up (from Update or Salesman Sheet)."""
    now = pd.Timestamp(now)
    rows = []

    if not results.empty:
        party_map = dict(zip(visits["visit_id"], visits["party"])) if not visits.empty else {}
        for _, r in results[results["result"].isin(c.FOLLOWUP_STATUSES) & results["next_date"].notna()].iterrows():
            due = pd.Timestamp(r["next_date"])
            diff = (due - now).days
            when = "Overdue" if diff < 0 else ("Today" if diff == 0 else f"In {diff}d")
            rows.append({
                "Party": r["party"] or party_map.get(r["visit_id"], r["visit_id"]),
                "Brand / Category": r["brand"],
                "Status": r["result"],
                "Follow-up": due,
                "Due": f"{when} ({day(due)})",
                "Source": "Visit plan",
                "Note": r["note"] or "",
            })

    if shop_visits_df is not None and not shop_visits_df.empty:
        for _, r in shop_visits_df[shop_visits_df["result"].isin(c.FOLLOWUP_STATUSES) & shop_visits_df["next_date"].notna()].iterrows():
            due = pd.Timestamp(r["next_date"])
            diff = (due - now).days
            when = "Overdue" if diff < 0 else ("Today" if diff == 0 else f"In {diff}d")
            rows.append({
                "Party": r["shop_name"] or r["place_id"],
                "Brand / Category": r["category"] or r["brand_discussed"],
                "Status": r["result"],
                "Follow-up": due,
                "Due": f"{when} ({day(due)})",
                "Source": "Salesman sheet",
                "Note": r["note"] or "",
            })

    if not rows:
        return pd.DataFrame(columns=["Party", "Brand / Category", "Status", "Due", "Source", "Note"])
    df = pd.DataFrame(rows).sort_values("Follow-up").drop(columns=["Follow-up"])
    return df.reset_index(drop=True)


# ---------- page parts ----------
CSS = """<style>
@keyframes fadeSlideUp {
    from { opacity: 0; transform: translateY(8px); }
    to { opacity: 1; transform: translateY(0); }
}
.block-container {padding-top: 3rem; max-width: 1280px}
.accent {height: 4px; border-radius: 2px; margin: -.4rem 0 1rem; transition: width 0.35s ease}
.kpis {display: grid; grid-template-columns: repeat(auto-fit, minmax(118px, 1fr)); gap: 10px; margin-bottom: 1.25rem}
.kpi {border: 1px solid #e7e7e7; border-radius: 8px; padding: 12px 11px; background: #fff;
      animation: fadeSlideUp 0.35s cubic-bezier(0.22, 1, 0.36, 1) both;
      transition: transform 0.2s ease, box-shadow 0.2s ease, border-color 0.2s ease}
.kpi:hover {transform: translateY(-2px); box-shadow: 0 6px 16px rgba(0,0,0,0.06); border-color: #d0d0d0}
.kpi span, .kpi small {display: block; color: #666; font-size: .82rem; line-height: 1.3}
.kpi b {display: block; font-size: 1.35rem; font-weight: 600; white-space: nowrap; color: #191919}
[data-testid="stPlotlyChart"], [data-testid="stDataFrame"] {animation: fadeSlideUp 0.4s cubic-bezier(0.22, 1, 0.36, 1) both}
table.sides {width: 100%; border-collapse: collapse; margin-bottom: 1rem; animation: fadeSlideUp 0.38s ease both}
table.sides th, table.sides td {padding: 9px 14px; border: 0; border-bottom: 1px solid #e7e7e7; text-align: right}
table.sides th:first-child, table.sides td:first-child {text-align: left; color: #666; font-weight: 400}
table.sides td {font-variant-numeric: tabular-nums; font-size: 1.05rem}
</style>"""


def heading(title, note, color="#c2c2c2"):
    if "menu" not in st.session_state:  # page opened by its own address before app.py ran: start at Home
        st.switch_page("app.py")
    st.title(title)
    st.html(f'<div class="accent" style="background:{color}"></div>')
    st.caption(note)


def kpis(items):
    """items: (label, value, small note)"""
    st.html('<div class="kpis">' + "".join(
        f'<div class="kpi"><span>{escape(a)}</span><b>{escape(str(b))}</b><small>{escape(n)}</small></div>'
        for a, b, n in items) + "</div>")


def chart(fig, scroll_zoom=False):
    st.plotly_chart(fig, theme=None, config={"displayModeBar": scroll_zoom, "scrollZoom": scroll_zoom})


def table(df, **kwargs):
    st.dataframe(df, hide_index=True, **kwargs)


def sidebar(plan, results):
    """Upload box and filters. app.py draws it once, so the filters stay when Om changes page."""
    with st.sidebar:
        visits = with_status(plan["visits"], results) if not plan["visits"].empty else plan["visits"]
        st.subheader("Filters")
        for col, label in FILTERS.items():
            if col == "status_now":
                options = c.STATUSES
            else:
                options = sorted(v for v in visits[col].dropna().unique() if v != "")
            st.multiselect(label, options, key=f"filter_{col}", placeholder="All")
        st.divider()
        st.subheader("Update the plan")
        st.link_button("Open the Google Sheet", c.GOOGLE_SHEET, width="stretch")
        latest = st.button("Get latest from Google Sheet", width="stretch")
        file = st.file_uploader("Or upload an Excel copy", type="xlsx")
        if st.button("Check and use this file", disabled=file is None, width="stretch") or latest:
            try:
                loader.replace_plan(loader.google_sheet() if latest else file.getvalue())
                st.session_state["uploaded"] = True
                st.rerun()
            except loader.PlanError as error:
                st.error(str(error))
            except PermissionError:
                st.error("Close january_plan.xlsx in Excel, then try again.")
        if st.session_state.pop("uploaded", False):
            st.success("The new plan is in use. Your saved results were not touched.")
        if c.DB_FILE.exists():
            st.divider()
            st.download_button(
                "Download DB backup",
                c.DB_FILE.read_bytes(),
                f"sales_backup_{today()}.db",
                mime="application/x-sqlite3",
                width="stretch",
            )


def filtered(df):
    for col in FILTERS:
        chosen = st.session_state.get(f"filter_{col}")
        if chosen:
            df = df[df[col].isin(chosen)]
    return df


def places_note():
    return f"Google Maps search sample, {day(c.PLACES_DATE)}. Not a full count."


def brand_page(brand, unit, note):
    """Title, top numbers and shared loads for a brand page. Returns (visits, order lines sold)."""
    plan, results, lines = load_plan(), db.results(), db.table("order_lines")
    heading(brand, note, c.COLOR[brand])
    if plan["missing"]:
        st.info(plan["missing"])
    df = filtered(brand_visits(plan["visits"], results, lines, brand))
    sales = sold_lines(lines, brand, df["visit_id"])
    new = df[(df["who"] == "Salesman") & df["is_new"].eq(True) & df["offered_here"]]
    steps, om = progress(df), int((df["ordered"] & (df["who"] == "Om")).sum())
    unsized = int(sales["amount"].isna().sum())
    amount = sales.loc[sales["unit"] == unit, "amount"].sum()
    kpis([("Parties offered", len(new), "new parties"),
          ("Lead brand", int((new["lead"] == brand).sum()), "shown first"),
          ("Visited", steps["Visited"], "parties met"),
          ("Interested", steps["Interested"], "with samples and orders"),
          ("Orders", int(df["ordered"].sum()), f"{om} from Om's buyers" if om else "both lists"),
          ("Order value", inr(df["order_value"].sum()), f"{inr(df['amount_received'].sum())} received"),
          ("Kg sold" if unit == "kg" else "Litres sold", f"{amount:,.0f}" if amount == round(amount) else f"{amount:,.1f}",
           f"{unsized} lines without a size" if unsized else ("all products" if unit == "kg" else "groundnut oil"))])
    return df, sales


def area_map(brand, title):
    places = loader.load_places()
    places = places.assign(size=places[c.SUITS[brand]].sum(axis=1))
    st.subheader(title)
    chart(charts.area_map(places, c.COLOR[brand]))
    st.caption(f"{places_note()} Dots are approximate area centres. Map data © OpenStreetMap contributors.")


def shop_list(key, kinds, chosen):
    """Shops to pick new parties from, with a download. Shows nothing until a Google Maps search has been saved."""
    shops, when = loader.load_shops()
    if shops is None:
        st.info("No shop list yet. README.md explains how to run the Google Maps search.")
        return
    left, right = st.columns(2)
    areas = left.multiselect("Area", sorted(shops["area"].unique()), placeholder="All areas", key=f"shops|area|{key}")
    picked = right.multiselect("Buyer type", kinds, chosen, key=f"shops|type|{key}")
    left, right = st.columns(2)
    phone = left.checkbox("Only shops with a phone number", key=f"shops|phone|{key}")
    sure = right.checkbox("Hide numbers marked check first", key=f"shops|sure|{key}")
    check = shops["phone_from"].str.contains("check first")
    df = shops[shops["type"].isin(picked) & (shops["area"].isin(areas) if areas else True)
               & (shops["phone"].notna() | (not phone)) & ~(check & sure)]
    df = df.sort_values("reviews", ascending=False, na_position="last")
    df = pd.DataFrame({"Shop": df["name"], "Type": df["type"], "Area": df["area"], "Phone": df["phone"].fillna(""),
                       "Number from": df["phone_from"], "Rating": df["rating"], "Reviews": df["reviews"],
                       "Address": df["address"].fillna(""), "Map": df["map"]})
    table(df, column_config={"Map": st.column_config.LinkColumn(display_text="Open map"),
                             "Rating": st.column_config.NumberColumn(format="%.1f")})
    file = BytesIO()
    df.to_excel(file, index=False, sheet_name="Contacts")
    st.download_button("Download this list as Excel", file.getvalue(), f"indore_contacts_{when}.xlsx", key=f"shops|file|{key}")
    st.caption(f"{len(df)} shops, most reviewed first. Google Maps search through Apify, {day(when)}, plus shops from Overture Maps "
               "open data. Numbers marked check first are not confirmed by Google, and some will be old. The area is the nearest of your 13.")


def visits_and_progress(brand, df):
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Planned and done visits by week")
        weeks = weekly(df)
        if weeks["planned"].sum():
            chart(charts.weekly(weeks, c.COLOR[brand]))
            goals = db.table("brand_targets").query("brand == @brand").set_index("week")["orders"]
            mine = df[df["ordered"] & (df["who"] == "Salesman")]["visited_on"].map(loader.week_of)
            st.caption("Salesman's visits, with follow-ups. " + (
                "Orders against your target: " + ", ".join(f"week {w}: {(mine == w).sum()} of {goals[w]}" for w in goals.index)
                if len(goals) else f"No order target for {brand} yet. Add it on the Update page."))
        else:
            st.info("No visits match. Change the filters, or upload the plan.")
    with right:
        st.subheader("Parties from visit to reorder")
        steps = progress(df)
        if steps["Visited"]:
            chart(charts.bars(list(steps), list(steps.values()), c.COLOR[brand]))
            st.caption("Salesman's parties. Reordered means orders on two or more visits.")
        else:
            st.info("No visits done yet. Enter the first result on the Update page.")
