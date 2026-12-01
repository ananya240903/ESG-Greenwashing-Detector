import altair as alt
import pandas as pd
import streamlit as st

import api

st.caption("How much of each BRSR's environmental messaging is vague or unsupported by its own report. "
           "Click a bar to open that report.")
st.info(
    "Verdicts come from an NLI model and explicit rules that score a macro F1 of about 0.5 on a "
    "hand-labelled gold set, and they lean towards *substantiated*. Use the scores to compare "
    "reports and to find claims worth reading, not as findings about a company.",
    title="Read these scores with care", icon=":material/info:",
)

try:
    rows = api.risk()
except api.ApiError as exc:
    st.error(str(exc), title="No data")
    st.stop()
if not rows:
    st.warning("No report has been analysed yet.", title="No reports")
    st.page_link("app_pages/upload.py", label="Upload a BRSR PDF", icon=":material/upload_file:")
    st.stop()

df = pd.DataFrame(rows)
df["report"] = df.apply(api.report_name, axis=1)

# Filters, in one row above everything they affect. Both live in the URL, so a filtered view can be shared.
years = sorted(df["fiscalYear"].unique(), reverse=True)
with st.container(horizontal=True, vertical_alignment="bottom"):
    query = st.text_input("Find a company", placeholder="e.g. Wipro", key="q", bind="query-params",
                          icon=":material/search:")
    chosen_years = st.pills("Financial year ending", years, selection_mode="multi", default=years,
                            format_func=lambda y: f"FY{y}", key="fy", bind="query-params")
df = df[df["fiscalYear"].isin(chosen_years or years)]
if query:
    df = df[df["company"].str.contains(query, case=False, regex=False)]
if df.empty:
    st.info("No report matches these filters.", icon=":material/filter_alt_off:")
    st.stop()

total = int(df["claims"].sum())
flagged = int((df["vague"] + df["unsupported"]).sum())
with st.container(horizontal=True):
    st.metric("Reports", len(df), border=True)
    st.metric("Environmental claims", f"{total:,}", border=True)
    st.metric("Vague or unsupported", f"{flagged / total:.0%}" if total else "-", border=True,
              help="Unweighted share across the reports shown; the risk score weights Section B claims 1.5x.")
    riskiest = df.loc[df["riskScore"].idxmax()]
    st.metric("Highest risk", riskiest["report"], border=True, help=f"Risk score {riskiest['riskScore']:.1f}")


def picked(event, name: str) -> dict | None:
    """The clicked mark's fields from a chart selection event, or None."""
    points = (event or {}).get("selection", {}).get(name) or []
    return points[0] if points else None


order = df.sort_values("riskScore", ascending=False)["report"].tolist()
LABEL_PX = 280  # room for long names such as "THE FERTILISERS AND CHEMICALS TRAVANCORE LIMITED FY2026"
left, right = st.columns(2)

with left, st.container(border=True):
    st.markdown("**Risk score by report**")
    pick = alt.selection_point(name="pick", fields=["report"], on="click")
    risk_chart = (
        alt.Chart(df)
        .mark_bar(cornerRadiusEnd=4, cursor="pointer")
        .encode(
            y=alt.Y("report:N", sort=order, title=None, axis=alt.Axis(labelLimit=LABEL_PX)),
            x=alt.X("riskScore:Q", title="Risk score (0-100)", scale=alt.Scale(domain=[0, 100])),
            color=alt.value("#2a78d6"),
            opacity=alt.condition(pick, alt.value(1.0), alt.value(0.45)),
            tooltip=[alt.Tooltip("report:N", title="Report"),
                     alt.Tooltip("riskScore:Q", title="Risk score", format=".1f"),
                     alt.Tooltip("claims:Q", title="Claims"),
                     alt.Tooltip("vague:Q", title="Vague"),
                     alt.Tooltip("unsupported:Q", title="Unsupported")],
        )
        .add_params(pick)
        .properties(height=max(160, 44 * len(df)))
    )
    event = st.altair_chart(risk_chart, on_select="rerun", selection_mode="pick", key="risk_chart")
    if point := picked(event, "pick"):
        st.switch_page("app_pages/report.py", query_params={"report": point["report"]})

with right, st.container(border=True):
    st.markdown("**Verdict mix** · click a segment to open those claims")
    labels = {k: v["label"] for k, v in api.VERDICTS.items()}
    mix = df.melt(id_vars=["report"], value_vars=list(labels), var_name="key", value_name="count")
    mix["verdict"] = mix["key"].map(labels)
    mix["rank"] = mix["key"].map({k: i for i, k in enumerate(labels)})
    mix["share"] = mix["count"] / mix.groupby("report")["count"].transform("sum")
    seg = alt.selection_point(name="seg", fields=["report", "verdict"], on="click")
    mix_chart = (
        alt.Chart(mix)
        .mark_bar(cursor="pointer", stroke="white", strokeWidth=2)
        .encode(
            y=alt.Y("report:N", sort=order, title=None, axis=alt.Axis(labelLimit=LABEL_PX)),
            x=alt.X("sum(count):Q", stack="normalize", title="Share of claims", axis=alt.Axis(format="%")),
            color=alt.Color("verdict:N", title=None, legend=alt.Legend(orient="bottom"),
                            scale=alt.Scale(domain=list(labels.values()),
                                            range=[v["hex"] for v in api.VERDICTS.values()])),
            order=alt.Order("rank:Q"),
            opacity=alt.condition(seg, alt.value(1.0), alt.value(0.45)),
            tooltip=[alt.Tooltip("report:N", title="Report"), alt.Tooltip("verdict:N", title="Verdict"),
                     alt.Tooltip("count:Q", title="Claims"), alt.Tooltip("share:Q", title="Share", format=".0%")],
        )
        .add_params(seg)
        .properties(height=max(160, 44 * len(df)))
    )
    event = st.altair_chart(mix_chart, on_select="rerun", selection_mode="seg", key="mix_chart")
    if point := picked(event, "seg"):
        st.switch_page("app_pages/report.py", query_params={"report": point["report"], "verdict": point["verdict"]})

with st.container(border=True):
    st.markdown("**Claims by verdict** · select a row to open the report")
    event = st.dataframe(
        df[["report", "riskScore", "claims", "substantiated", "vague", "unsupported"]],
        hide_index=True, on_select="rerun", selection_mode="single-row", key="risk_table",
        column_config={
            "report": st.column_config.TextColumn("Report"),
            "riskScore": st.column_config.ProgressColumn("Risk score", min_value=0, max_value=100, format="%.1f"),
            "claims": st.column_config.NumberColumn("Claims"),
            "substantiated": st.column_config.NumberColumn("Substantiated"),
            "vague": st.column_config.NumberColumn("Vague"),
            "unsupported": st.column_config.NumberColumn("Unsupported"),
        },
        alt="Table of reports with risk score and claim counts by verdict",
    )
    if event.selection.rows:
        chosen = df.iloc[event.selection.rows[0]]["report"]
        st.switch_page("app_pages/report.py", query_params={"report": chosen})

st.caption("Risk score = 100 × (prominence of vague + unsupported claims) / (prominence of all claims). "
           "Claims in Section B, where the director's statement and headline commitments sit, count 1.5×.")
