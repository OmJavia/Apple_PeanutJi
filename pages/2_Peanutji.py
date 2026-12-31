import pandas as pd
import streamlit as st

import charts
import common
import config as c

BRAND, BROWN = c.PEANUTJI, c.COLOR[c.PEANUTJI]
df, sales = common.brand_page(BRAND, "L", "Filtered groundnut oil, peanut butter and peanuts")

left, right = st.columns(2, gap="large")
with left:
    common.area_map(BRAND, "Departmental and organic stores, by area")
with right:
    st.subheader("Online price of oil per litre, by pack")
    common.chart(charts.bars(list(c.OIL_PRICES), list(c.OIL_PRICES.values()), BROWN, common.inr,
                             highlight=[c.SHOW_FIRST_PACK]))
    st.caption(f"Online price, not company rate. Brown is the 5 L can, the pack we show first. "
               f"One 15 kg pack is {c.LITRES_PER_15KG} L.")

common.visits_and_progress(BRAND, df)

left, right = st.columns(2, gap="large")
with left:
    st.subheader("Litres of oil sold by pack")
    oil = sales[sales["unit"] == "L"].groupby("pack")["amount"].sum().sort_values(ascending=False)
    if oil.empty:
        st.info("No oil orders yet. Save an order on the Update page and it will show here.")
    else:
        common.chart(charts.bars(list(oil.index), list(oil), BROWN, lambda v: f"{v:,.4g} L"))
    st.subheader("Peanut butter and peanuts sold by pack")
    other = sales[sales["unit"] != "L"].groupby(["product", "pack"])["amount"].sum().sort_values(ascending=False)
    if other.empty:
        st.info("No peanut butter or peanut orders yet.")
    else:
        common.chart(charts.bars([f"{p}, {k}" for p, k in other.index], list(other), BROWN, lambda v: f"{v:,g} kg"))
with right:
    st.subheader("Why shops said no")
    no = df.loc[df["result"] == c.NOT_INTERESTED, "reason_if_no"].value_counts()
    if no.empty:
        st.info("Nobody has said no yet. Reasons come from the Update page.")
    else:
        common.chart(charts.bars(list(no.index), list(no), BROWN))
        st.caption(f"Price was the reason {no.get(c.REASONS[0], 0)} of {no.sum()} times.")

st.subheader(f"Shops that suit {BRAND}")
common.shop_list(BRAND, c.SUITS[BRAND] + c.ASK_FIRST, c.SUITS[BRAND])
