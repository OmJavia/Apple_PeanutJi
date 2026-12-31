"""Plotly charts. Each takes ready numbers and returns a figure; titles are written on the page."""
import plotly.graph_objects as go

INK, SOFT, GRID, MUTED = "#191919", "#666666", "#e7e7e7", "#c9c6c0"


def _style(fig, height):
    fig.update_layout(
        height=height, margin=dict(l=0, r=0, t=8, b=0), paper_bgcolor="#ffffff", plot_bgcolor="#ffffff",
        font=dict(family="Source Sans Pro, Segoe UI, Arial, sans-serif", size=14, color=INK),
        hoverlabel=dict(bgcolor="#ffffff", font_color=INK, bordercolor=GRID),
        transition=dict(duration=450, easing="cubic-in-out"),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title=None))
    return fig


def bars(labels, values, color, show=lambda v: f"{v:,g}", highlight=None):
    """Horizontal bars, first label on top. highlight: labels that keep the colour; the rest turn grey."""
    colors = [color if highlight is None or x in highlight else MUTED for x in labels]
    fig = go.Figure(go.Bar(
        y=labels, x=values, orientation="h", marker=dict(color=colors, cornerradius=4), text=[show(v) for v in values],
        textposition="outside", textfont_color=INK, cliponaxis=False, hovertemplate="%{y}: %{text}<extra></extra>"))
    top = max([*values, 0]) or 1
    room = 1.1 + 0.035 * max((len(show(v)) for v in values), default=0)  # space for the longest value label
    fig.update_xaxes(visible=False, range=[0, top * room], fixedrange=True)
    fig.update_yaxes(autorange="reversed", type="category", ticksuffix="  ", fixedrange=True, automargin=True)
    fig.update_layout(bargap=0.42)
    return _style(fig, 46 * len(labels) + 24)


def weekly(df, color):
    weeks = [f"Week {w}" for w in df.index]
    fig = go.Figure([
        go.Bar(name=label, x=weeks, y=df[col], text=df[col], textposition="outside", textfont_color=INK, cliponaxis=False,
               marker=dict(color=fill, cornerradius=4), hovertemplate=f"%{{x}}, {label.lower()}: %{{y}}<extra></extra>")
        for col, label, fill in (("planned", "Planned", MUTED), ("done", "Done", color))])
    fig.update_yaxes(visible=False, range=[0, max(df["planned"].max(), df["done"].max(), 1) * 1.15], fixedrange=True)
    fig.update_xaxes(linecolor=MUTED, fixedrange=True, automargin=True)
    fig.update_layout(bargap=0.45, bargroupgap=0.08)
    return _style(fig, 280)


def area_map(places, color):
    """Bubble area is in proportion to the number of places. OpenStreetMap's credit line stays on the map."""
    shown = places[places["size"] > 0].sort_values("size", ascending=False)
    top = max(shown["size"].max(), 1) if len(shown) else 1
    fig = go.Figure(go.Scattermap(
        lat=shown["lat"], lon=shown["lon"], text=shown["area"], customdata=shown["size"], mode="markers",
        marker=dict(size=shown["size"], sizemode="area", sizeref=2 * top / 46**2, sizemin=6, color=color, opacity=0.75),
        hovertemplate="%{text}<br>%{customdata} places<extra></extra>"))
    fig.update_layout(map=dict(style="open-street-map", center=dict(lat=22.685, lon=75.822), zoom=9.7))
    return _style(fig, 430)


def shop_map(shops, colors, group_col="type", center=None, zoom=10.8):
    """Interactive color-coded map of individual shops. Each category/status gets its own trace & legend toggle."""
    fig = go.Figure()
    if not shops.empty:
        for group, color in colors.items():
            sub = shops[shops[group_col] == group]
            if sub.empty:
                continue
            custom = list(zip(
                sub["name"],
                sub["type"],
                sub["area"],
                sub["phone"].fillna("No phone"),
                sub["visit_status"] if "visit_status" in sub else ["Not visited"] * len(sub),
                sub["address"].fillna(""),
            ))
            fig.add_trace(go.Scattermap(
                name=f"{group} ({len(sub)})",
                lat=sub["lat"],
                lon=sub["lon"],
                customdata=custom,
                mode="markers",
                marker=dict(size=10, color=color, opacity=0.88),
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "Category: %{customdata[1]}<br>"
                    "Area: %{customdata[2]}<br>"
                    "Phone: %{customdata[3]}<br>"
                    "Status: %{customdata[4]}<br>"
                    "<span style='color:#666'>%{customdata[5]}</span>"
                    "<extra></extra>"
                ),
            ))
    if center is None:
        center = dict(
            lat=float(shops["lat"].mean()) if len(shops) else 22.7196,
            lon=float(shops["lon"].mean()) if len(shops) else 75.8577,
        )
    fig.update_layout(
        map=dict(style="open-street-map", center=center, zoom=zoom),
        hovermode="closest",
        uirevision=f"{group_col}-{center['lat']:.3f}-{center['lon']:.3f}-{zoom}",
    )
    return _style(fig, 540)
