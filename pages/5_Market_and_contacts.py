import pandas as pd
import streamlit as st

import charts
import common
import config as c
import db
import loader
import sales_sheet

STATUS_COLORS = {
    c.NOT_VISITED: "#64748B",
    c.VISITED: "#F59E0B",
    c.INTERESTED: "#F59E0B",
    c.SAMPLE: "#D97706",
    c.CLOSED: "#F97316",
    c.ORDER: "#16A34A",
    c.NOT_INTERESTED: "#DC2626",
}

common.heading("Market and contacts", "Locate Schools, Kirana & all categories on the map, and share tracking sheets with your sales team")

shops, when = loader.load_shops()
saved_visits = db.shop_visits()

if shops is not None:
    visit_map = dict(zip(saved_visits["place_id"], saved_visits["result"])) if not saved_visits.empty else {}
    shops = shops.copy()
    shops["visit_status"] = shops["place_id"].map(visit_map).astype("object").fillna(c.NOT_VISITED)

    phone, check = shops["phone"].notna(), shops["phone_from"].str.contains("check first")
    visited_cnt = int((shops["visit_status"] != c.NOT_VISITED).sum())
    common.kpis([
        ("Shops in your list", len(shops), "All 7 buyer types"),
        ("Visited / updated", visited_cnt, f"{len(shops) - visited_cnt} not visited yet"),
        ("With a phone number", int(phone.sum()), f"{int((~phone).sum())} have none"),
        ("Best numbers", int((phone & ~check).sum()), "From Google, the shop or its office"),
    ])

    st.subheader("Interactive shop locator map")
    f1, f2, f3 = st.columns([2, 1.4, 1.2])
    picked_types = f1.multiselect("Categories to show", c.PLACE_TYPES, c.PLACE_TYPES, key="map|types")
    area_options = ["All Indore", *sorted(shops["area"].unique())]
    focus_area = f2.selectbox("Zoom to area", area_options, key="map|area")
    color_mode = f3.radio("Colour by", ["Category", "Visit status"], horizontal=True, key="map|color")
    only_phone = st.checkbox("Show only shops with a phone number on map", key="map|phone")

    map_df = shops[shops["type"].isin(picked_types)].copy()
    if focus_area != "All Indore":
        map_df = map_df[map_df["area"] == focus_area]
    if only_phone:
        map_df = map_df[map_df["phone"].notna()]

    center, zoom = None, 10.8
    if focus_area != "All Indore":
        match = next(((la, lo) for a, la, lo, *_ in c.PLACES if a == focus_area), None)
        if match:
            center, zoom = dict(lat=match[0], lon=match[1]), 13.0

    if color_mode == "Category":
        fig = charts.shop_map(map_df, c.PLACE_COLORS, group_col="type", center=center, zoom=zoom)
    else:
        fig = charts.shop_map(map_df, STATUS_COLORS, group_col="visit_status", center=center, zoom=zoom)
    common.chart(fig, scroll_zoom=True)
    st.caption(
        "Schools (blue), Kirana & wholesale (green), and each category have their own colour. "
        "Click any category in the legend to hide/show it, or scroll to zoom smoothly."
    )

    st.subheader("Shareable sales team sheet (Visited & 7-day follow-up)")
    left, right = st.columns(2, gap="large")
    with left:
        with st.container(border=True):
            st.markdown("**1. Download sheet for your sales team**")
            st.caption(
                "Has one tab for each category, "
                "dropdowns for *Visited?* and *Result*, and an automatic **+7 day Follow-up Date** formula when no order is taken."
            )
            export_scope = st.radio(
                "Include in sheet",
                ["All 1,547 shops", "Current map filter only"],
                horizontal=True,
                key="sheet|scope",
            )
            export_df = shops if export_scope == "All 1,547 shops" else map_df
            wb_bytes = sales_sheet.build_workbook(export_df, saved_visits)
            st.download_button(
                f"Download Salesman Sheet ({len(export_df)} shops)",
                wb_bytes,
                f"indore_sales_tracker_{when}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                use_container_width=True,
            )
    with right:
        with st.container(border=True):
            st.markdown("**2. Upload filled sheet from sales team**")
            st.caption(
                "Syncs *Visited?*, *Result*, *Order Value*, and *Notes* back into the dashboard. "
                "Any shop visited without an order is automatically scheduled for a **7-day follow-up**."
            )
            uploaded_sheet = st.file_uploader("Choose filled .xlsx file", type="xlsx", key="sheet|upload")
            if st.button("Sync salesman updates", disabled=uploaded_sheet is None, use_container_width=True):
                try:
                    saved_cnt, fup_cnt, _ = sales_sheet.import_workbook(uploaded_sheet.getvalue())
                    st.success(f"Synced {saved_cnt} shop updates ({fup_cnt} scheduled for 7-day follow-up).")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not read sheet: {exc}")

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

    with st.expander("Daily Beat / Route Planner (nearest-neighbor order)"):
        r1, r2, r3 = st.columns([2, 1, 1])
        route_area = r1.selectbox("Area for today's beat", sorted(shops["area"].unique()), key="route|area")
        max_stops = r2.number_input("Max stops", min_value=2, max_value=20, value=10, step=1, key="route|stops")
        unvisited_only = r3.checkbox("Only unvisited", value=True, key="route|unvisited")
        pool = shops[shops["visit_status"] == c.NOT_VISITED] if unvisited_only else shops
        route_df, route_url = sales_sheet.nearest_route(pool, route_area, int(max_stops))
        if route_df.empty:
            st.info("No matching shops in this area.")
        else:
            if route_url:
                st.link_button(f"Open {len(route_df)}-stop route in Google Maps", route_url, type="primary")
            common.table(pd.DataFrame({
                "Stop": range(1, len(route_df) + 1),
                "Shop": route_df["name"],
                "Category": route_df["type"],
                "Phone": route_df["phone"].fillna(""),
                "Status": route_df["visit_status"],
                "Map": route_df["map"],
            }), column_config={"Map": st.column_config.LinkColumn(display_text="Open map")})

st.subheader("Contact list")
common.shop_list("all", c.PLACE_TYPES, c.PLACE_TYPES)
