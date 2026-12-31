import pandas as pd
import streamlit as st

import common
import config as c
import db

plan = common.load_plan()
common.heading("Rates and margin", "Type your company cost. Margin is the rate to shop minus company cost, as ₹ and as % of the rate.")
if message := st.session_state.pop("saved", None):
    st.success(message)
if plan["missing"]:
    st.info(plan["missing"])

costs = db.table("product_costs")
for brand in c.BRANDS:
    st.html(f'<div class="accent" style="background:{c.COLOR[brand]};margin:1rem 0 0"></div>')
    st.subheader(brand)
    rates = plan["rates"][plan["rates"]["brand"] == brand]
    if rates.empty:
        st.info(f"No {brand} products in the Rates sheet yet.")
        continue
    df = rates.merge(costs, on=["brand", "product", "pack"], how="left")
    rate, cost = df["shop_rate"].astype(float), df["company_cost"].astype(float)
    margin = rate - cost
    shown = pd.DataFrame({
        "Product": df["product"], "Pack": df["pack"], "Company cost (₹)": cost, "Rate to shop (₹)": [common.inr(r) if pd.notna(r) else None for r in rate],
        "Margin (₹)": [common.inr(m) if pd.notna(m) else None for m in margin],
        "Margin (%)": [f"{m / r:.1%}" if pd.notna(m) and r else None for m, r in zip(margin, rate)],
        "Online price (₹)": [common.inr(p) for p in df["online_price"]],
        "Online per kg or litre (₹)": [common.inr(p) for p in df["online_per_unit"]], "Where": df["where"], "Note": df["note"]})
    with st.form(f"costs|{brand}"):
        typed = st.data_editor(
            shown, hide_index=True, placeholder="Add rate", disabled=[x for x in shown if x != "Company cost (₹)"],
            column_config={
                "Company cost (₹)": st.column_config.NumberColumn(min_value=0, format="localized"),
                "Online price (₹)": st.column_config.TextColumn(help="Online price, not company rate"),
                "Online per kg or litre (₹)": st.column_config.TextColumn(help="Online price, not company rate")})
        st.caption("Online columns: Online price, not company rate. Rate to shop comes from the Rates sheet in Excel.")
        if st.form_submit_button(f"Save {brand} costs", type="primary"):
            db.save_costs(brand, {(p, k): float(v) if pd.notna(v) else None
                                  for p, k, v in zip(typed["Product"], typed["Pack"], typed["Company cost (₹)"])})
            st.session_state["saved"] = f"{brand} costs saved."
            st.rerun()
