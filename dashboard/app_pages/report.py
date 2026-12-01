import math

import altair as alt
import pandas as pd
import streamlit as st

import actions
import api

PAGE_SIZE = 20

try:
    reports = api.risk()
except api.ApiError as exc:
    st.error(str(exc), title="No data")
    st.stop()
if not reports:
    st.warning("No report has been analysed yet.", title="No reports")
    st.stop()

# A bound select box puts the option's displayed text in the URL, so the options are report
# names: ?report=Wipro FY2024 (from the Overview page, or a shared link) selects that report.
# Do not seed st.session_state["report"]: on first load that would win over the URL. With no
# ?report= the first (riskiest) report is shown.
ids = {api.report_name(r): r["reportId"] for r in reports}

# The bound select box silently drops a name it does not know and shows the first report instead.
# For a removed (or not yet analysed) report that would show, and let Manage act on, the wrong one.
requested = st.query_params.get("report")
if requested is not None and requested not in ids:
    st.warning(f"There is no analysed report called **{requested}**. It may have been removed, or it is "
               "still in the pipeline.", title="Report not found", icon=":material/search_off:")
    with st.container(horizontal=True):
        st.page_link("app_pages/overview.py", label="All reports", icon=":material/leaderboard:")
        st.page_link("app_pages/upload.py", label="Pipeline status", icon=":material/upload_file:")
    st.stop()

with st.container(horizontal=True, vertical_alignment="bottom"):
    report_name = st.selectbox("Report", list(ids), key="report", bind="query-params")
    report_id = ids[report_name]
    action = st.menu_button("Manage", ["Re-run analysis", "Remove report"], icon=":material/more_vert:",
                            key="manage", help="Send this report through the pipeline again, or delete it.")
if action == "Remove report":
    actions.confirm_remove(report_id, report_name, then="app_pages/overview.py")
elif action == "Re-run analysis":
    actions.rerun_pipeline(report_id, report_name)

data = api.report_claims(report_id)
risk = data.get("risk") or {}
claims = data["claims"]

with st.container(horizontal=True):
    st.metric("Risk score", f"{risk.get('riskScore', 0):.1f}", border=True,
              help="Prominence-weighted share of claims that are vague or unsupported (0-100).")
    st.metric("Claims", len(claims), border=True)
    for key, meta in api.VERDICTS.items():
        st.metric(meta["label"], risk.get(key, 0), border=True)

with st.expander("Claims by topic", icon=":material/category:"):
    rows = []
    for key, meta in api.TOPICS.items():
        tagged = [c for c in claims if key in (c.get("topics") or [])]
        counts = {v: sum((c["verdict"] or {}).get("label") == v for c in tagged) for v in api.VERDICTS}
        rows.append({"Topic": meta["label"], "BRSR Core attribute": meta["brsr_core"] or "",
                     "Claims": len(tagged), **{api.VERDICTS[v]["label"]: n for v, n in counts.items()},
                     "Vague or unsupported": (counts["vague"] + counts["unsupported"]) / len(tagged) if tagged else None})
    st.dataframe(rows, hide_index=True, alt="Claims per BRSR topic, with counts by verdict",
                 column_config={"Vague or unsupported": st.column_config.ProgressColumn(
                     "Vague or unsupported", min_value=0, max_value=1, format="percent")})
    st.caption("Topics are tagged by keyword and can overlap. GHG, water, energy and waste are SEBI BRSR Core "
               "attributes, which listed companies must have independently assured.")



def part(claim: dict) -> str:
    """Where in the BRSR a claim sits: a principle for Section C, else the section."""
    loc = claim["location"]
    return f"Principle {loc['principle']}" if loc.get("principle") else f"Section {loc.get('section') or '-'}"


PARTS = ["Section A", "Section B", *(f"Principle {i}" for i in range(1, 10)), "Section C", "Section -"]
parts = [p for p in PARTS if any(part(c) == p for c in claims)]


def chart_clicked() -> None:
    """A click on the 'where' chart sets the section filter; a click on empty space clears it."""
    points = st.session_state["where_chart"]["selection"].get("pick") or []
    st.session_state["section"] = points[0]["part"] if points else None


# Every filter is bound to the URL, so a filtered view can be shared; the Overview links here with ?verdict=.
with st.container(horizontal=True, vertical_alignment="bottom"):
    chosen = st.pills("Verdict", list(api.VERDICTS), selection_mode="multi", default=list(api.VERDICTS),
                      format_func=lambda v: api.VERDICTS[v]["label"], key="verdict", bind="query-params")
    topic = st.selectbox("Topic", [None, *api.TOPICS], format_func=lambda t: "All topics" if t is None
                         else api.TOPICS[t]["label"], key="topic", bind="query-params")
    section = st.selectbox("Part of the report", [None, *parts], key="section", bind="query-params",
                           format_func=lambda p: "Whole report" if p is None else p)
    query = st.text_input("Search claims", placeholder="e.g. water, renewable, 2030", key="q",
                          bind="query-params", icon=":material/search:")


def matches(c: dict, use_section: bool = True) -> bool:
    return ((c["verdict"] or {}).get("label") in chosen
            and (topic is None or topic in (c.get("topics") or []))
            and (not use_section or section is None or part(c) == section)
            and (not query or query.lower() in c["sentence"].lower()))


# Where the (otherwise filtered) claims sit in the report, by verdict. Clicking a bar narrows the list.
where = pd.DataFrame([{"part": part(c), "verdict": api.VERDICTS[c["verdict"]["label"]]["label"],
                       "rank": list(api.VERDICTS).index(c["verdict"]["label"])}
                      for c in claims if c.get("verdict") and matches(c, use_section=False)])
if not where.empty:
    with st.container(border=True):
        st.markdown("**Where the claims are** · click a bar to show only that part of the report")
        pick = alt.selection_point(name="pick", fields=["part"], on="click")
        st.altair_chart(
            alt.Chart(where)
            .mark_bar(cursor="pointer", stroke="white", strokeWidth=2)
            .encode(
                x=alt.X("part:N", sort=parts, title=None, axis=alt.Axis(labelAngle=0, labelExpr="replace(datum.label, 'Principle ', 'P')")),
                y=alt.Y("count():Q", title="Claims"),
                color=alt.Color("verdict:N", title=None, legend=alt.Legend(orient="bottom"),
                                scale=alt.Scale(domain=[v["label"] for v in api.VERDICTS.values()],
                                                range=[v["hex"] for v in api.VERDICTS.values()])),
                order=alt.Order("rank:Q"),
                opacity=(alt.condition(alt.datum.part == section, alt.value(1.0), alt.value(0.35))
                         if section else alt.value(1.0)),
                tooltip=[alt.Tooltip("part:N", title="Part"), alt.Tooltip("verdict:N", title="Verdict"),
                         alt.Tooltip("count():Q", title="Claims")],
            )
            .add_params(pick)
            .properties(height=220),
            on_select=chart_clicked, selection_mode="pick", key="where_chart",
        )
        st.caption("Sections A and B are company details and management statements; Principles 1-9 make up "
                   "Section C. Principle 6 is the environment.")

SORTS = {
    "Reading order": None,
    "Most specific first": lambda c: -(c.get("specificityScore") or 0),
    "Least specific first": lambda c: c.get("specificityScore") or 0,
    "Most confident claims first": lambda c: -c["claimScore"],
}
shown = [c for c in claims if matches(c)]
with st.container(horizontal=True, vertical_alignment="bottom"):
    sort = st.selectbox("Sort by", list(SORTS), key="sort")
    if SORTS[sort]:
        shown = sorted(shown, key=SORTS[sort])
    export = pd.DataFrame([{
        "page": c["location"]["page"], "part": part(c), "claim": c["sentence"],
        "verdict": (c["verdict"] or {}).get("label"), "reason": (c["verdict"] or {}).get("reason"),
        "topics": ", ".join(c.get("topics") or []), "claim_score": c["claimScore"],
        "specificity": c.get("specificityScore"), "prominence": c.get("prominence"),
        "cited_evidence": "; ".join(api.where(e["location"]) for e in c["evidence"] if e["cited"]),
    } for c in shown])
    st.download_button("Download CSV", export.to_csv(index=False), file_name=f"{report_name} claims.csv",
                       mime="text/csv", icon=":material/download:", on_click="ignore", disabled=not shown)

pages = max(1, math.ceil(len(shown) / PAGE_SIZE))
page = st.number_input("Page", min_value=1, max_value=pages, value=1, step=1, key=f"page_{report_id}") if pages > 1 else 1
st.caption(f"{len(shown)} of {len(claims)} claims" + (f" · page {page} of {pages}" if pages > 1 else ""))

for claim in shown[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]:
    verdict = claim["verdict"] or {}
    meta = api.VERDICTS.get(verdict.get("label"), {"label": "No verdict", "color": "gray", "icon": None})
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.badge(meta["label"], icon=meta["icon"], color=meta["color"])
            for t in claim.get("topics") or []:
                core = api.TOPICS[t]["brsr_core"]
                st.badge(api.TOPICS[t]["label"], color="blue" if core else "gray",
                         help=f"SEBI BRSR Core attribute: {core}" if core else None)
            st.caption(api.where(claim["location"]))
        st.markdown(f"**{claim['sentence']}**")
        if verdict.get("reason"):
            st.caption(verdict["reason"])
        spec = claim.get("specificityScore")
        st.caption(f"Claim confidence {claim['claimScore']:.2f} · specificity "
                   f"{'-' if spec is None else f'{spec:.2f}'} · prominence {claim.get('prominence') or 1:g}")
        if claim["evidence"]:
            with st.expander(f"Evidence ({len(claim['evidence'])} passages)", icon=":material/plagiarism:"):
                for ev in claim["evidence"]:
                    cited = " · :green-badge[:material/check: cited]" if ev["cited"] else ""
                    score = "" if ev["rerankScore"] is None else f" · relevance {ev['rerankScore']:.1f}"
                    own = " · rest of the claim's own passage" if ev.get("ownPassage") else ""
                    st.markdown(f"**#{ev['rank']}** {api.where(ev['location'])}{own}{score}{cited}")
                    # The models judged the claim's own passage without the claim in it; show it that way.
                    text = ev["text"].replace(claim["sentence"], "[…claim…]") if ev.get("ownPassage") else ev["text"]
                    if ev["location"]["kind"] == "table":
                        st.code(text, language=None, wrap_lines=True)
                    else:
                        st.text(text)
