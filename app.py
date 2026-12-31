"""Start with: streamlit run app.py"""
from html import escape

import pandas as pd
import streamlit as st

import common
import config as c
import db
import loader


def home():
    plan, results, lines = common.load_plan(), db.results(), db.table("order_lines")
    today = common.today()
    common.heading("Sales in Indore", f"Apple Foods and Peanutji, {common.day(today)}")
    if plan["missing"]:
        st.info(plan["missing"])
    visits = common.with_status(plan["visits"], results)

    route = visits[visits["who"] == "Salesman"]
    dates = sorted(route["date"].unique())
    if dates:
        now = pd.Timestamp(today)
        show = next((d for d in dates if d >= now), None)
        if show is None:
            st.subheader("Today's visits")
            st.info(f"The January plan ended on {common.day(dates[-1])}. Upload the next plan in the sidebar.")
        else:
            if show == now:
                st.subheader("Today's visits")
            elif now < dates[0]:
                st.subheader(f"First day's plan, {common.day(show)}")
            else:
                st.subheader(f"No visits today. Next: {common.day(show)}")
            rows = route[route["date"] == show]
            common.table(pd.DataFrame({
                "Visit": rows["visit"], "Party": [common.name(r) for _, r in rows.iterrows()], "Type": rows["type"],
                "Area": rows["area"], "Show first": rows["show_first"], "Also offer": rows["also_offer"],
                "Status": rows["status_now"], "Map": rows["map"].where(rows["map"].str.startswith("http"), "")}),
                column_config={"Map": st.column_config.LinkColumn(display_text="Open map")})

    st.subheader("Both brands side by side")
    sides = {}
    for brand in c.BRANDS:
        df = common.filtered(common.brand_visits(plan["visits"], results, lines, brand))
        man = df[df["who"] == "Salesman"]
        sides[brand] = [len(man), int(man["met"].sum()), int(man["keen"].sum()), int(df["ordered"].sum()),
                        common.inr(df["order_value"].sum()), common.inr(df["amount_received"].sum())]
    labels = ["Visits planned", "Visits done", "Interested", "Orders", "Order value", "Money received"]
    st.html('<table class="sides"><tr><th></th>' + "".join(
        f'<th scope="col" style="border-top:4px solid {c.COLOR[b]};background:{c.TINT[b]}">{escape(b)}</th>' for b in c.BRANDS)
        + "</tr>" + "".join(f'<tr><th scope="row">{label}</th>' + "".join(f"<td>{sides[b][i]}</td>" for b in c.BRANDS) + "</tr>"
                            for i, label in enumerate(labels)) + "</table>")
    week = loader.week_of(today)
    done = common.orders_by_week(visits, results)
    st.caption("Sidebar filters change this table. Visits and interested count the salesman's list, with follow-ups. Orders and money also include Om's buyers. " + (
        f"Week {week}: {done[week]} of {c.WEEKS[week][3]} orders, both brands together." if week else
        f"January target: {sum(w[3] for w in c.WEEKS.values())} orders, both brands together."))

    st.subheader("What needs attention")
    todo = common.attention(plan["visits"], results, lines, db.table("brand_targets"), today)
    if todo.empty:
        st.info("Nothing needs attention today." if dates else "This list fills up once the plan is uploaded.")
    else:
        common.table(todo)

    if plan["problems"]:
        with st.expander(f"Things to check in the Excel file ({len(plan['problems'])})"):
            st.table(pd.DataFrame({"Check": plan["problems"]}))


st.set_page_config(page_title="Sales in Indore", layout="wide")
st.html(common.CSS)
page = st.navigation([
    st.Page(home, title="Home", default=True),
    st.Page("pages/1_Apple_Foods.py", title="Apple Foods"),
    st.Page("pages/2_Peanutji.py", title="Peanutji"),
    st.Page("pages/3_Update.py", title="Update"),
    st.Page("pages/4_Rates_and_margin.py", title="Rates and margin"),
    st.Page("pages/5_Market_and_contacts.py", title="Market and contacts"),
])
st.session_state["menu"] = True
common.sidebar(common.load_plan(), db.results())
page.run()
