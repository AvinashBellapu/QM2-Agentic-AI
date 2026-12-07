"""Streamlit decision support for e-commerce contribution profit."""

from io import TextIOWrapper

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from profitability import (
    DELIVERY, GROSS, LEVERS, REQUIRED, SEGMENTS, DataError, Levers, Portfolio,
    read_orders, seek_goal,
)

st.set_page_config(page_title="Commerce Profitability", page_icon="📊", layout="wide")

TEAL = "#087D72"
INK = "#152D3B"
RED = "#B64445"


def money(value):
    sign = "−" if value < 0 else ""
    return f"{sign}₹{abs(value):,.2f}"


def compact_money(value):
    for scale, suffix in ((10_000_000, "cr"), (100_000, "L"), (1_000, "k")):
        if abs(value) >= scale:
            sign = "−" if value < 0 else ""
            return f"{sign}₹{abs(value) / scale:,.2f} {suffix}"
    return money(value)


def percent(value):
    return "—" if value is None else f"{value:.2%}"


def reset_upload_state():
    for key in list(st.session_state):
        if key.startswith(("filter_", "plan_", "goal_")):
            del st.session_state[key]


def filters(orders):
    with st.sidebar:
        st.header("Filter orders")
        st.caption("Filters apply to all three views. Leave selections empty to include all values.")
        selected = {}
        for name, label in SEGMENTS.items():
            if name in orders:
                choices = sorted(orders[name].unique())
                selected[name] = st.multiselect(label, choices, key=f"filter_{name}")
        dates = ()
        if "Order_Date" in orders and orders["Order_Date"].notna().any():
            first = orders["Order_Date"].min().date()
            last = orders["Order_Date"].max().date()
            if st.checkbox("Restrict order dates", key="filter_dates_active"):
                dates = st.date_input("Order dates", (first, last), min_value=first,
                                      max_value=last, key="filter_dates")
        outcome = st.selectbox("Return status", ("All orders", "Kept orders", "Returned orders"),
                               key="filter_returns")
        st.button("Reset filters and scenarios", on_click=reset_upload_state, key="reset_controls")

    result = orders
    for name, values in selected.items():
        if values:
            result = result.loc[result[name].isin(values)]
    if len(dates) == 2:
        result = result.loc[result["Order_Date"].dt.normalize().between(*map(pd.Timestamp, dates))]
    if outcome != "All orders":
        result = result.loc[result["Returned"].eq(outcome == "Returned orders")]
    return result


def segment_summary(orders, field):
    table = orders.groupby(field, observed=True).agg(
        Orders=("Returned", "size"), Returns=("Returned", "sum"),
        Gross=(GROSS, "sum"), Discounts=("Discount", "sum"),
        Refunds=("Refund", "sum"), Revenue=("Revenue", "sum"),
        Delivery=(DELIVERY, "sum"), Profit=("Profit", "sum"),
    )
    table["Return rate"] = table["Returns"] / table["Orders"]
    table["Margin"] = table["Profit"] / table["Revenue"].where(table["Revenue"].gt(0))
    return table


def kpis(orders, actual):
    row = st.columns(4)
    row[0].metric("Gross sales", compact_money(actual.gross), help="Recorded sales before discounts and refunds.")
    row[1].metric("Recognized revenue", compact_money(actual.revenue), help="Sales after discounts and refunds.")
    row[2].metric("Contribution profit", compact_money(actual.profit), help="Recognized revenue less product, delivery and return handling costs.")
    row[3].metric("Contribution margin", percent(actual.margin), help="Contribution profit divided by recognized revenue.")

    row = st.columns(4)
    row[0].metric("Return rate", percent(actual.return_rate), help=f"{actual.returned_orders:,.0f} returned orders out of {actual.orders:,}.")
    ratings = orders["Customer_Rating"].dropna() if "Customer_Rating" in orders else pd.Series(dtype=float)
    on_time = orders["On time"].dropna() if "On time" in orders else pd.Series(dtype=float)
    actual_hours = orders["Actual_Delivery_Hours"].dropna() if "Actual_Delivery_Hours" in orders else pd.Series(dtype=float)
    row[1].metric("Customer rating", f"{ratings.mean():.2f} / 5" if len(ratings) else "—", help=f"Based on {len(ratings):,} usable ratings.")
    row[2].metric("On-time delivery", percent(on_time.mean()) if len(on_time) else "—", help=f"Actual ≤ promised, based on {len(on_time):,} paired delivery times.")
    row[3].metric("Median delivery time", f"{actual_hours.median():.1f} h" if len(actual_hours) else "—", help=f"Based on {len(actual_hours):,} actual delivery times.")


def management_insights(orders, actual, summaries):
    st.subheader("Management Insights")
    totals = {
        "Product cost": actual.product,
        "Discounts": actual.discounts,
        "Refunds": actual.refunds,
        "Delivery": actual.delivery,
        "Return handling": actual.handling,
    }
    largest = max(totals, key=totals.get)
    if totals[largest] > 0:
        st.write(f"**{largest}** is the largest deduction from gross sales at **{compact_money(totals[largest])}**. Use the scenario lab to estimate how much of it management could realistically influence.")
    returned = orders.loc[orders["Returned"]]
    if not returned.empty:
        drag = -returned["Profit"].sum()
        st.write(f"**{len(returned):,} returned orders** accounted for **{compact_money(actual.refunds)}** in refunds and **{compact_money(drag)}** in negative contribution. Review return reasons and prevention costs before changing policy.")
        if "Return_Reason" in returned:
            reasons = returned["Return_Reason"].value_counts()
            if not reasons.empty:
                st.text(f"Most recorded return reason · {reasons.index[0]} · {reasons.iloc[0]:,} of {reasons.sum():,} with a reason")

    losses = []
    for field, table in summaries.items():
        worst = table.loc[table["Profit"].lt(0)].nsmallest(1, "Profit")
        if not worst.empty:
            name = str(worst.index[0])
            row = worst.iloc[0]
            losses.append((row["Profit"], SEGMENTS[field], name, int(row["Orders"])))
    if losses:
        loss, dimension, name, count = min(losses)
        st.write("**Largest loss within a single segment**")
        st.text(f"{dimension} · {name} · {compact_money(loss)} across {count:,} orders")
        st.caption("Orders can appear in several dimensions. Segment losses across dimensions overlap.")
    else:
        st.write("The available segment totals show no negative contribution in this selection. Use margin and volume to decide where to investigate further.")

    if "On time" in orders:
        delivery = orders.dropna(subset=["On time"])
        on_time = delivery.loc[delivery["On time"].eq(1), "Returned"]
        late = delivery.loc[delivery["On time"].eq(0), "Returned"]
        if len(on_time) and len(late):
            st.write(f"Returns were **{late.mean():.1%}** for late orders ({len(late):,}) and **{on_time.mean():.1%}** for on-time orders ({len(on_time):,}). This comparison is observational. Check the mix of products, cities and campaigns before attributing the difference to delivery.")


def accounting_chart(actual):
    amounts = [actual.gross, -actual.discounts, -actual.refunds, actual.revenue,
               -actual.product, -actual.delivery, -actual.handling, actual.profit]
    names = ["Gross sales", "Discounts", "Refunds", "Revenue", "Product", "Delivery", "Handling", "Contribution"]
    figure = go.Figure(go.Waterfall(
        x=names, y=amounts, measure=["absolute", "relative", "relative", "total",
                                    "relative", "relative", "relative", "total"],
        customdata=[money(value) for value in amounts],
        hovertemplate="%{x}<br>%{customdata}<extra></extra>",
        decreasing={"marker": {"color": RED}}, totals={"marker": {"color": TEAL}},
        connector={"line": {"color": "#A6B8BD"}},
    ))
    figure.update_layout(height=355, margin=dict(l=0, r=5, b=5, t=10), showlegend=False,
                         yaxis_title="INR", font_color=INK)
    st.plotly_chart(figure, width="stretch")
    st.caption(f"Sales after discounts: {money(actual.booked)}. Revenue after refunds: {money(actual.revenue)}. Contribution after direct costs: {money(actual.profit)}.")


def segment_view(orders, summaries):
    if not summaries:
        st.info("Add a supported segment column to compare groups.")
        return
    field = st.selectbox("Compare by", list(summaries), format_func=SEGMENTS.get, key="filter_segment_view")
    table = summaries[field].sort_values("Profit")
    left, right = st.columns([1, 1])
    with left:
        st.subheader("Where contribution is lowest")
        visible = table.head(12).reset_index()
        visible["Result"] = visible["Profit"].lt(0).map({True: "Loss", False: "Profit"})
        chart = px.bar(visible, x="Profit", y=field, orientation="h", color="Result",
                       color_discrete_map={"Loss": RED, "Profit": TEAL},
                       hover_data={"Orders": True, "Revenue": ":,.2f", "Margin": ":.2%"},
                       labels={"Profit": "Contribution (₹)", field: SEGMENTS[field]})
        chart.update_layout(height=385, margin=dict(l=0, r=0, t=10, b=0),
                            yaxis={"autorange": "reversed"}, showlegend=False)
        st.plotly_chart(chart, width="stretch")
    with right:
        st.subheader("Returns and margin")
        points = table.dropna(subset=["Margin"]).reset_index()
        if points.empty:
            st.info("Margin needs positive recognized revenue.")
        else:
            chart = px.scatter(points, x="Return rate", y="Margin", size="Orders", size_max=32,
                               hover_name=field, hover_data={"Profit": ":,.2f", "Orders": True},
                               color_discrete_sequence=[TEAL], labels={"Margin": "Contribution margin"})
            chart.update_xaxes(tickformat=".0%")
            chart.update_yaxes(tickformat=".0%")
            chart.add_hline(y=0, line_dash="dot", line_color="#9DAEB4")
            chart.update_layout(height=385, margin=dict(l=0, r=0, t=10, b=0))
            st.plotly_chart(chart, width="stretch")
    st.dataframe(table.reset_index(), hide_index=True, width="stretch", height=300, column_config={
        field: SEGMENTS[field],
        **{name: st.column_config.NumberColumn(format="₹ %.2f") for name in
           ("Gross", "Discounts", "Refunds", "Revenue", "Delivery", "Profit")},
        "Margin": st.column_config.NumberColumn(format="percent"),
        "Return rate": st.column_config.NumberColumn(format="percent"),
    })
    if "Order_Date" in orders and orders["Order_Date"].notna().any():
        st.subheader("Monthly performance")
        dated = orders.dropna(subset=["Order_Date"]).assign(Month=lambda d: d["Order_Date"].dt.to_period("M").dt.to_timestamp())
        monthly = dated.groupby("Month", as_index=False)[["Revenue", "Profit"]].sum()
        if len(monthly) > 1:
            chart = px.line(monthly, x="Month", y=["Revenue", "Profit"], markers=True,
                            color_discrete_sequence=[INK, TEAL],
                            labels={"value": "INR", "variable": "Measure"})
            chart.update_layout(height=300, margin=dict(l=0, r=0, t=10, b=0))
            st.plotly_chart(chart, width="stretch")
        else:
            st.caption("This selection contains one month with valid dates.")


def comparisons(actual, scenario):
    def change(now, before):
        return "—" if now is None or before is None else f"{(now - before) * 100:+.2f} pp"

    def delta(value):
        return f"+{money(value)}" if value > 0 else money(value)

    return pd.DataFrame([
        ("Gross sales", money(actual.gross), money(scenario.gross), delta(scenario.gross - actual.gross)),
        ("Discounts", money(actual.discounts), money(scenario.discounts), delta(scenario.discounts - actual.discounts)),
        ("Refunds", money(actual.refunds), money(scenario.refunds), delta(scenario.refunds - actual.refunds)),
        ("Recognized revenue", money(actual.revenue), money(scenario.revenue), delta(scenario.revenue - actual.revenue)),
        ("Product cost", money(actual.product), money(scenario.product), delta(scenario.product - actual.product)),
        ("Delivery cost", money(actual.delivery), money(scenario.delivery), delta(scenario.delivery - actual.delivery)),
        ("Return handling", money(actual.handling), money(scenario.handling), delta(scenario.handling - actual.handling)),
        ("Contribution profit", money(actual.profit), money(scenario.profit), delta(scenario.profit - actual.profit)),
        ("Contribution margin", percent(actual.margin), percent(scenario.margin), change(scenario.margin, actual.margin)),
        ("Return rate", percent(actual.return_rate), percent(scenario.return_rate), change(scenario.return_rate, actual.return_rate)),
    ], columns=["Measure", "Historical", "Scenario", "Change"])


def scenario_lab(portfolio, actual):
    st.subheader("Scenario Lab")
    st.caption("Interventions apply to the filtered orders. Percentages are relative changes to existing discounts, returns or costs.")
    cases = st.columns(4)
    values = {}
    for column, (field, label) in zip(cases, LEVERS.items()):
        values[field] = column.slider(label, 0, 100, 0, format="%d%%", key=f"plan_{field}") / 100
    scenario = portfolio.evaluate(Levers(**values))
    a, b, c = st.columns(3)
    a.metric("Scenario contribution", compact_money(scenario.profit),
             f"{(scenario.profit - actual.profit):+,.2f} INR")
    b.metric("Scenario margin", percent(scenario.margin))
    c.metric("Scenario return rate", percent(scenario.return_rate))
    st.dataframe(comparisons(actual, scenario), hide_index=True, width="stretch")

    impacts = []
    for field, label in LEVERS.items():
        trial = portfolio.evaluate(Levers(**{field: 0.10}))
        impacts.append({"Intervention at 10%": label, "Contribution uplift (₹)": trial.profit - actual.profit})
    sensitivity = pd.DataFrame(impacts).sort_values("Contribution uplift (₹)", ascending=False)
    st.subheader("Which lever has the most room?")
    st.caption("Each 10% change is tested on its own at the historical baseline. Use this ranking to shortlist ideas, then consider feasibility and implementation costs.")
    chart = px.bar(sensitivity, x="Contribution uplift (₹)", y="Intervention at 10%", orientation="h",
                   color_discrete_sequence=[TEAL])
    chart.update_layout(height=240, margin=dict(l=0, r=0, t=5, b=5), yaxis={"autorange": "reversed"})
    st.plotly_chart(chart, width="stretch")
    show_assumptions()


def show_assumptions():
    with st.expander("Scenario assumptions"):
        st.markdown(
            "- Order volume, order mix and gross prices stay fixed. Discount recovery closes a share "
            "of the recorded gross-to-net gap. Demand may fall when discounts shrink.\n"
            "- Prevented returns are spread proportionally across observed returns. They retain their "
            "discounted revenue and avoid return handling. Product and outbound delivery costs remain. "
            "Orders still returned are refunded at the revised discounted price.\n"
            "- Cost reductions apply proportionately to their recorded cost bases. There is no added "
            "program expense or modeled change to ratings or delivery times. Estimates are conditional "
            "and require validation before rollout."
        )


def goal_view(portfolio, actual):
    st.subheader("Goal Seek")
    st.caption("Set a contribution target and the maximum change you consider plausible for each lever.")
    kind = st.radio("Target metric", ("Contribution profit", "Contribution margin"), horizontal=True,
                    key="goal_kind")
    margin = kind == "Contribution margin"
    if margin:
        target = st.number_input("Target margin (%)", max_value=100.0,
                                 value=min(100.0, round(100 * (actual.margin or 0), 2)), step=0.5,
                                 key="goal_margin_target") / 100
    else:
        target = st.number_input("Target contribution profit (₹)", value=float(round(actual.profit, 2)),
                                 step=10000.0, key="goal_profit_target")
    bounds = {}
    for column, (field, label), default in zip(st.columns(4), LEVERS.items(), (20, 25, 15, 10)):
        bounds[field] = column.slider(f"{label} limit", 0, 100, default, format="%d%%", key=f"goal_{field}") / 100

    try:
        plan, best = seek_goal(portfolio, Levers(**bounds), target, margin=margin)
    except ValueError as error:
        st.error(str(error))
        return
    format_target = percent if margin else money
    if best == float("-inf"):
        st.warning("Contribution margin is undefined throughout these limits because recognized revenue is zero.")
    elif plan is None:
        st.warning(f"Target is unattainable within these limits under the model. Best achievable {kind.lower()} is {format_target(best)}.")
    else:
        result = portfolio.evaluate(plan)
        value = result.margin if margin else result.profit
        if plan == Levers():
            st.success(f"The historical selection already meets the target at {format_target(value)}.")
        else:
            st.success(f"Feasible plan under the model. Estimated {kind.lower()} is {format_target(value)}.")
        st.dataframe(pd.DataFrame({
            "Intervention": list(LEVERS.values()),
            "Suggested change": [f"{getattr(plan, key):.3%}" for key in LEVERS],
            "Allowed limit": [f"{bounds[key]:.1%}" for key in LEVERS],
        }), hide_index=True, width="stretch")
        st.dataframe(comparisons(actual, result), hide_index=True, width="stretch")
        st.caption("Suggested percentages are rounded for display. Results use full precision.")
    with st.expander("How feasibility is checked"):
        st.write("The model checks every combination of zero and the stated limits. Profit and the margin target equation are affine in each lever with the others fixed. This certifies the attainable ceiling within the specified model and limits. For feasible targets, the app scales feasible corner plans toward baseline and selects the smallest sum of changes from the plans it examines. It does not optimize real implementation cost.")
    show_assumptions()


st.title("Commerce Profitability")
st.caption("Track contribution, investigate weak segments and evaluate management actions.")
st.info("Public classroom application. Upload only data you are permitted to share. Keep confidential and personal data out of the file.")
uploaded = st.file_uploader("Upload an orders CSV", type=["csv"], key="orders_upload",
                            on_change=reset_upload_state, max_upload_size=25)
if uploaded is None:
    st.markdown("Upload a compatible CSV to open the dashboard.")
    with st.expander("Required CSV columns"):
        st.code(", ".join(REQUIRED), language=None)
        st.caption("Use one row per order and UTF-8 encoding. Optional dates, segments, ratings and delivery times enable additional analysis.")
    st.stop()

try:
    uploaded.seek(0)
    reader = TextIOWrapper(uploaded, encoding="utf-8-sig", newline="")
    try:
        orders, notes = read_orders(reader)
    finally:
        reader.detach()
except DataError as error:
    st.error(str(error))
    st.stop()

filtered = filters(orders)
st.caption(f"{len(filtered):,} of {len(orders):,} orders in scope")
if filtered.empty:
    st.warning("No orders match these filters. Change a selection or reset the controls.")
    st.stop()

portfolio = Portfolio.from_orders(filtered)
actual = portfolio.evaluate()
summaries = {field: segment_summary(filtered, field) for field in SEGMENTS if field in filtered}
overview, segments, scenarios, goal = st.tabs(["Overview", "Segments", "Scenario Lab", "Goal Seek"])
with overview:
    kpis(filtered, actual)
    st.divider()
    management_insights(filtered, actual, summaries)
    st.subheader("From gross sales to contribution")
    accounting_chart(actual)
    with st.expander("Financial definitions and data checks"):
        st.markdown(
            "- Discounts = recorded gross sales − recorded net sales before refunds.\n"
            "- Refunds = net sales for returned orders, assuming a full refund. Recognized revenue = net sales − refunds.\n"
            "- Product cost = units × unit cost on every order. Contribution = recognized revenue − "
            "product cost − outbound delivery − return handling. The model assumes no inventory recovery and excludes fixed overhead and tax.\n"
            "- Contribution margin = contribution ÷ recognized revenue. Margin is undefined when revenue is zero. Return rate = returned orders ÷ all orders in scope."
        )
        st.caption("Validation messages refer to the full upload.")
        for note in notes:
            st.write(note)
with segments:
    segment_view(filtered, summaries)
with scenarios:
    scenario_lab(portfolio, actual)
with goal:
    goal_view(portfolio, actual)
