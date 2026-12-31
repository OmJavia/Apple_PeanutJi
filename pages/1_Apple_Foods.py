import pandas as pd
import streamlit as st

import charts
import common
import config as c
import loader

BRAND, GOLD = c.APPLE, c.COLOR[c.APPLE]
df, sales = common.brand_page(BRAND, "kg", "Besan, maida, suji, rawa and atta")

left, right = st.columns(2, gap="large")
with left:
    common.area_map(BRAND, "Places that suit Apple Foods, by area")
with right:
    st.subheader("Places by buyer type")
    totals = loader.load_places()[c.PLACE_TYPES].sum().sort_values(ascending=False)
    common.chart(charts.bars(list(totals.index), list(totals), GOLD, highlight=c.SUITS[BRAND]))
    st.caption("Gold types suit Apple Foods first. " + common.places_note())

common.visits_and_progress(BRAND, df)

left, right = st.columns(2, gap="large")
with left:
    st.subheader("Kg sold by product and pack")
    if sales.empty:
        st.info("No Apple Foods orders yet. Save an order on the Update page and it will show here.")
    else:
        kg = sales.groupby(["product", "pack"])["amount"].sum().sort_values(ascending=False)
        common.chart(charts.bars([f"{p}, {k}" for p, k in kg.index], list(kg), GOLD, lambda v: f"{v:,g} kg"))
with right:
    st.subheader("Which product for which dish")
    common.table(pd.DataFrame(c.PRODUCT_MATCH, columns=["Product", "Best for"]))

st.subheader("Om's bulk buyers and their status")
bulk = df[df["who"] == "Om"]
if bulk.empty:
    st.info("No bulk buyers to show. Upload the plan, or change the filters.")
else:
    common.table(pd.DataFrame({
        "Week": bulk["week"], "Party": bulk["party"], "Type": bulk["type"], "Area": bulk["area"],
        "What to do": bulk["show_first"], "Status": bulk["status_now"],
        "Order value": [common.inr(v) if v else "" for v in bulk["order_value"]],
        "Next date": bulk["brand_next"].fillna(bulk["next_date"]).map(common.day)}))

st.subheader(f"Shops that suit {BRAND}")
common.shop_list(BRAND, c.SUITS[BRAND] + c.ASK_FIRST, c.SUITS[BRAND])
