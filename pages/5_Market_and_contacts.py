import pandas as pd
import streamlit as st

import common
import config as c
import loader

common.heading("Market and contacts", "How big the Indore market is, and whom to call")

shops, _ = loader.load_shops()
if shops is not None:
    phone, check = shops["phone"].notna(), shops["phone_from"].str.contains("check first")
    common.kpis([("Shops in your list", len(shops), "All 7 buyer types"), ("With a phone number", int(phone.sum()), f"{int((~phone).sum())} have none"),
                 ("Best numbers", int((phone & ~check).sum()), "From Google, the shop or its office"),
                 ("Check first", int(check.sum()), "From open map data or a directory")])

st.subheader("Market size in Indore")
market = pd.DataFrame(c.MARKET, columns=["Category", "Count", "What it counts", "Source", "Link"])
market["Count"] = market["Count"].map(lambda n: common.inr(n).lstrip("₹"))
common.table(market, column_config={"Link": st.column_config.LinkColumn(display_text="Open source")})
st.caption("From your market report of 31 Dec 2026. Do not add these rows together: the same shop can be in several. "
           "Schools are for the whole district, the rest for Indore city and area. These are listings, not a checked count of open shops.")

if shops is not None:
    st.subheader("Your list by buyer type")
    count = lambda rows: shops[rows]["type"].value_counts().reindex(c.PLACE_TYPES, fill_value=0)
    common.table(pd.DataFrame({"Buyer type": c.PLACE_TYPES, "Shops": count(phone | ~phone).values, "With a phone number": count(phone).values,
                               "Of these, to check first": count(check).values}))
    st.caption("Buyer types here are wider than the report's. Departmental, for example, includes supermarkets and organic shops.")

st.subheader("Contact list")
common.shop_list("all", c.PLACE_TYPES, c.PLACE_TYPES)
