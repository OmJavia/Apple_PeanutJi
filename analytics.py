"""Pure-Python calculations and formatting shared by the FastAPI web app and tests."""
from datetime import datetime, timedelta
from functools import lru_cache

import pandas as pd

import config as c
import db
import loader


def today():
    return datetime.now(c.TZ).date()


def inr(value):
    if value is None or pd.isna(value):
        return "—"
    if abs(value) < 1000 and abs(value - round(value)) >= 0.005:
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


@lru_cache(maxsize=1)
def _read(path, modified):
    return loader.read_plan(path)


def load_plan():
    if not c.PLAN_FILE.exists():
        return loader.empty_plan("The visit plan is not here yet. Upload january_plan.xlsx.")
    try:
        return _read(str(c.PLAN_FILE), c.PLAN_FILE.stat().st_mtime_ns)
    except loader.PlanError as error:
        return loader.empty_plan(str(error))


def with_status(visits, results):
    rank = {s: i for i, s in enumerate(
        [c.NOT_VISITED, c.CLOSED, c.NOT_INTERESTED, c.VISITED, c.INTERESTED, c.SAMPLE, c.ORDER])}
    saved = results.groupby("visit_id")["result"].agg(list)
    party = dict(zip(results["visit_id"], results["party"]))
    df = visits.copy()
    df["status_now"] = [max([s, *(saved[i] if i in saved.index else [])], key=rank.get)
                        for i, s in zip(df["visit_id"], df["status"])]
    df["met"] = df["status_now"].isin(c.MET)
    df["party"] = [p or party.get(i, "") for i, p in zip(df["visit_id"], df["party"])]
    return df


def brand_visits(visits, results, lines, brand):
    mine = results[results["brand"] == brand].drop(columns=["brand", "updated_at"]).rename(
        columns={"party": "saved_party", "next_date": "brand_next"})
    value = lines[lines["brand"] == brand].groupby("visit_id")["order_value"].sum()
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
    s = df[df["who"] == "Salesman"]
    orders = s[s["ordered"]].groupby("party_key").size()
    return {"Visited": int(s.loc[s["met"], "party_key"].nunique()),
            "Interested": int(s.loc[s["keen"], "party_key"].nunique()),
            "Ordered": int(len(orders)),
            "Reordered": int((orders >= 2).sum())}


def weekly(df):
    s = df[df["who"] == "Salesman"]
    return pd.DataFrame({"planned": s.groupby("week").size(), "done": s[s["met"]].groupby("week").size()}
                        ).reindex(list(c.WEEKS)).fillna(0).astype(int)


def orders_by_week(visits, results):
    s = results[(results["result"] == c.ORDER) & results["visit_id"].str.startswith("S-")]
    found = {v: loader.week_of(d) for v, d in zip(s["visit_id"], s["visited_on"])}
    excel = visits[(visits["who"] == "Salesman") & ((visits["status"] == c.ORDER) | (visits["excel_value"] > 0))]
    found = {**dict(zip(excel["visit_id"], excel["week"])), **found}
    return pd.Series(found, dtype=object).value_counts().reindex(list(c.WEEKS), fill_value=0)


def split_list(visits, lines):
    df = visits[visits["excel_value"] > 0].copy()
    df["split"] = df["visit_id"].map(lines.groupby("visit_id")["order_value"].sum()).fillna(0.0).astype(float)
    return df[(df["excel_value"] - df["split"]).abs() > 1]


def attention(visits, results, lines, targets, now):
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
