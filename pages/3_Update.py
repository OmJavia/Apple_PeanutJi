from datetime import timedelta

import pandas as pd
import streamlit as st

import common
import config as c
import db

plan, results, lines = common.load_plan(), db.results(), db.table("order_lines")
common.heading("Update", "Enter what happened at a visit, once for each brand.")
if message := st.session_state.pop("saved", None):
    st.success(message)

today = common.today()
visits = common.with_status(plan["visits"], results)
to_split = common.split_list(visits, lines)


def brand_form(visit, brand, party):
    key = f"{visit['visit_id']}|{brand}"
    old = results[(results["visit_id"] == visit["visit_id"]) & (results["brand"] == brand)]
    old = old.iloc[0].to_dict() if len(old) else {}
    mine = lines[(lines["visit_id"] == visit["visit_id"]) & (lines["brand"] == brand)]
    rates = plan["rates"][plan["rates"]["brand"] == brand]
    # product label: (product, pack, packs, rate). The saved order wins over the Rates sheet.
    products = {f"{p}, {k}": (p, k, None, r) for p, k, r in zip(rates["product"], rates["pack"], rates["shop_rate"])}
    saved_lines = {f"{p}, {k}": (p, k, q, r) for p, k, q, r in zip(mine["product"], mine["pack"], mine["quantity"], mine["rate"])}
    products |= saved_lines

    st.html(f'<div class="accent" style="background:{c.COLOR[brand]};margin:0"></div>')
    st.subheader(brand)
    if brand not in visit["offered"]:
        st.caption("Not planned for this shop. Fill it in only if you spoke about it.")
    result = st.selectbox("Result", c.STATUSES, c.STATUSES.index(old.get("result", c.NOT_VISITED)), key=f"result|{key}")
    a, b = st.columns(2)
    planned = min(visit["date"].date(), today) if visit["who"] == "Salesman" else today
    visited_on = a.date_input("Date of visit", old["visited_on"].date() if pd.notna(old.get("visited_on")) else planned,
                              max_value=max(today, planned), format="DD/MM/YYYY", key=f"visited|{key}")
    saved_next = old["next_date"].date() if pd.notna(old.get("next_date")) else None
    auto_next = (visited_on + timedelta(days=c.FOLLOWUP_DAYS)) if result in c.FOLLOWUP_STATUSES else None
    next_date = b.date_input("Next date", saved_next or auto_next, format="DD/MM/YYYY", key=f"next|{key}")
    if result in c.FOLLOWUP_STATUSES and saved_next is None:
        st.caption(f"Auto-scheduled {c.FOLLOWUP_DAYS} days after visit (no order yet). You can change the date above.")
    reason, order, received = None, [], 0.0
    if result == c.NOT_INTERESTED:
        reason = st.selectbox("Reason for no", c.REASONS, placeholder="Choose a reason", key=f"reason|{key}",
                              index=c.REASONS.index(old["reason_if_no"]) if old.get("reason_if_no") in c.REASONS else None)
    elif result == c.ORDER:
        if not products:
            st.warning(f"The Rates sheet has no {brand} products, so an order cannot be entered yet.")
        for label in st.multiselect("Products ordered", list(products), list(saved_lines), key=f"products|{key}",
                                    placeholder="Choose one or more"):
            product, pack, packs, rate = products[label]
            x, y = st.columns(2)
            packs = x.number_input(f"{label}: packs", min_value=0.0, value=packs, step=1.0, format="%g",
                                   placeholder="How many", key=f"packs|{key}|{label}")
            rate = y.number_input("Rate for one pack (₹)", min_value=0.0, value=float(rate) if pd.notna(rate) else None,
                                  step=1.0, format="%.2f", placeholder="Add rate", key=f"rate|{key}|{label}")
            order.append((product, pack, packs, rate, (packs or 0) * (rate or 0)))
        st.markdown(f"Order value: **{common.inr(sum(line[4] for line in order))}**")
        received = st.number_input("Money received so far (₹)", min_value=0.0, value=float(old.get("amount_received") or 0),
                                   step=100.0, format="%.2f", key=f"received|{key}")
    if saved_lines and result != c.ORDER:
        st.warning(f"Saving this removes the saved order of {common.inr(mine['order_value'].sum())}.")
    note = st.text_input("Note", old.get("note") or "", key=f"note|{key}")
    if not st.button(f"Save {brand}", type="primary", key=f"save|{key}"):
        return
    if result == c.NOT_VISITED and not old:
        st.error("Choose a result first.")
    elif not party:
        st.error("Fill in the party name first. It is needed to count reorders.")
    elif any(not line[4] for line in order):
        st.error("Fill in packs and rate for every product.")
    else:
        try:
            db.save_result(visit["visit_id"], brand, result, order, party=party, visited_on=visited_on,
                           amount_received=received, reason_if_no=reason, next_date=next_date, note=note.strip())
        except ValueError as error:
            st.error(str(error))
            return
        st.session_state["saved"] = f"Saved {brand} for {party}: {result}."
        st.rerun()


if plan["missing"]:
    st.info(plan["missing"])
else:
    shown = common.filtered(visits)
    groups = {
        "Due, no result yet": shown[(shown["status_now"] == c.NOT_VISITED) & (shown["date"] <= pd.Timestamp(today))],
        "Orders to split by brand": common.filtered(to_split), "Salesman": shown[shown["who"] == "Salesman"],
        "Om's buyers": shown[shown["who"] == "Om"]}
    group = st.radio("Show", list(groups), index=0 if len(groups["Due, no result yet"]) else 2, horizontal=True,
                     format_func=lambda g: f"{g} ({len(groups[g])})")
    rows = groups[group].set_index("visit_id", drop=False)
    if rows.empty:
        st.info("Nothing here. Choose another list above.")
    else:
        chosen = st.selectbox("Visit", list(rows.index), format_func=lambda i: " · ".join(filter(None, [
            common.day(rows.loc[i, "date"]) if rows.loc[i, "who"] == "Salesman" else f"Week {rows.loc[i, 'week']}",
            common.name(rows.loc[i]), rows.loc[i, "area"], rows.loc[i, "status_now"]])))
        visit = rows.loc[chosen]
        about = {"Type": visit["type"], "Show first" if visit["who"] == "Salesman" else "What to do": visit["show_first"],
                 "Also offer": visit["also_offer"], "Excel status": visit["status"], "Note in Excel": visit["update"]}
        st.table(pd.DataFrame([(k, v) for k, v in about.items() if v], columns=["Detail", "From the plan"]).set_index("Detail"))
        if visit["map"].startswith("http"):
            st.link_button("Open map", visit["map"])
        if chosen in set(to_split["visit_id"]):
            amount = to_split.set_index("visit_id").loc[chosen]
            st.warning(f"Excel has one order of {common.inr(amount['excel_value'])} here. Enter each brand's part below. "
                       f"Entered so far: {common.inr(amount['split'])}.")
        if visit["who"] == "Om" and not visit["offered"]:
            st.info("Information only. There is no selling at this place.")
        else:
            party = visit["party"]
            if not plan["visits"].set_index("visit_id").loc[chosen, "party"]:
                known = sorted({p for p in visits["party"] if p})
                party = (st.selectbox("Party for this follow-up", known, key=f"party|{chosen}", accept_new_options=True,
                                      index=known.index(party) if party in known else None,
                                      placeholder="Choose the shop, or type its name") or "").strip()
            for column, brand in zip(st.columns(2, gap="medium"), c.BRANDS):
                with column.container(border=True):
                    brand_form(visit, brand, party)

st.subheader("Order targets for each brand")
st.caption("The total for both brands is your estimate from the plan. Leave a week empty if you have no target for it.")
saved = db.table("brand_targets").pivot(index="week", columns="brand", values="orders")
goals = pd.DataFrame({"Week": [f"Week {w}" for w in c.WEEKS], "Both brands": [w[3] for w in c.WEEKS.values()],
                      **{b: (saved[b] if b in saved else pd.Series(dtype=float)).reindex(list(c.WEEKS)).astype(float).tolist()
                         for b in c.BRANDS}})
with st.form("targets"):
    typed = st.data_editor(goals, hide_index=True, disabled=["Week", "Both brands"], placeholder="Not set", column_config={
        b: st.column_config.NumberColumn(min_value=0, step=1) for b in c.BRANDS})
    if st.form_submit_button("Save targets"):
        db.save_targets({(w, b): int(v) if pd.notna(v) else None for b in c.BRANDS for w, v in zip(c.WEEKS, typed[b])})
        st.session_state["saved"] = "Targets saved."
        st.rerun()
