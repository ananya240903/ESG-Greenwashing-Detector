import datetime

import pandas as pd
import streamlit as st

import actions
import api

STEPS = ["UPLOADED", "PARSING", "PARSED", "ANALYZING", "ANALYZED"]
STEP_TEXT = {
    "UPLOADED": "Queued for the parser",
    "PARSING": "Parsing the PDF and embedding its sections",
    "PARSED": "Queued for the analyzer",
    "ANALYZING": "Finding claims and checking them against the report",
    "ANALYZED": "Done",
    "FAILED": "Failed",
}
MAX_MB = 50  # the API's spring.servlet.multipart.max-file-size


def latest_finished_fy(today: datetime.date) -> int:
    """The year in which the most recent Indian financial year (April to March) ended."""
    return today.year if today.month >= 4 else today.year - 1


st.caption("Add a BRSR report. It goes through the same pipeline as the others and appears on the "
           "overview once it is analysed, usually within a few minutes.")

with st.form("upload", clear_on_submit=True, border=True):
    pdf = st.file_uploader("BRSR report (PDF)", type="pdf", max_upload_size=MAX_MB)
    with st.container(horizontal=True):
        company = st.text_input("Company", max_chars=200, placeholder="e.g. Infosys")
        fiscal_year = st.number_input("Financial year ends in", min_value=2000, max_value=2100,
                                      value=latest_finished_fy(datetime.date.today()),
                                      step=1, help="FY2024-25 is 2025.")
    submitted = st.form_submit_button("Upload and analyse", icon=":material/upload:", type="primary")

if submitted:
    if pdf is None or not company.strip():
        st.warning("Choose a PDF and enter the company name.", title="Missing details")
    else:
        try:
            with st.spinner("Uploading..."):
                report, created = api.upload(pdf.name, pdf.getvalue(), company.strip(), int(fiscal_year))
        except api.ApiError as exc:
            st.error(str(exc), title="Upload failed")
        else:
            st.session_state.tracked = report["id"]
            if created:
                st.success(f"{api.report_name(report)} is queued.", title="Uploaded", icon=":material/check:")
            else:
                st.info(f"This file was uploaded before, as {api.report_name(report)}. Showing that report.",
                        title="Already uploaded")


def in_progress(r: dict) -> bool:
    return r["status"] not in ("ANALYZED", "FAILED")


try:
    initial = api.reports()
except api.ApiError as exc:
    st.error(str(exc), title="Could not load reports")
    st.stop()


# Poll only while something is still moving through the pipeline.
@st.fragment(run_every=5 if any(map(in_progress, initial)) else None)
def progress():
    rows = api.reports()
    tracked = next((r for r in rows if r["id"] == st.session_state.get("tracked")), None)

    if tracked:
        with st.container(border=True):
            name, status = api.report_name(tracked), tracked["status"]
            if status == "FAILED":
                st.error(tracked.get("error") or "The pipeline stopped on this report.",
                         title=f"{name} failed")
            else:
                step = STEPS.index(status)
                st.progress(step / (len(STEPS) - 1), text=f"**{name}**: {STEP_TEXT[status]}")
            if status == "ANALYZED":
                api.clear_cache()
                if st.button("Open report", icon=":material/arrow_forward:"):
                    st.switch_page("app_pages/report.py", query_params={"report": name})

    st.markdown("**All reports**")
    df = pd.DataFrame(rows)
    if df.empty:
        st.caption("Nothing uploaded yet.")
    else:
        df["report"] = df.apply(api.report_name, axis=1)
        df["stage"] = df["status"].map(STEP_TEXT)
        st.dataframe(
            df[["report", "originalFilename", "pageCount", "stage", "createdAt"]],
            hide_index=True,
            column_config={
                "report": st.column_config.TextColumn("Report"),
                "originalFilename": st.column_config.TextColumn("File"),
                "pageCount": st.column_config.NumberColumn("Pages"),
                "stage": st.column_config.TextColumn("Status"),
                "createdAt": st.column_config.DatetimeColumn("Uploaded", format="D MMM YYYY, HH:mm"),
            },
            alt="Table of uploaded reports, newest first, with their pipeline status",
        )

    # When the last job finishes, rerun the whole page so polling stops and the overview data refreshes.
    if any(map(in_progress, initial)) and not any(map(in_progress, rows)):
        api.clear_cache()
        st.rerun()


progress()

# Outside the polling fragment: a dialog cannot open inside one, and choices here should not reset every 5 s.
if initial:
    with st.container(border=True):
        st.markdown("**Manage a report**")
        by_id = {r["id"]: r for r in initial}
        with st.container(horizontal=True, vertical_alignment="bottom"):
            chosen_id = st.selectbox("Report", list(by_id), key="manage_report",
                                     format_func=lambda i: f"{api.report_name(by_id[i])} · "
                                                           f"{STEP_TEXT[by_id[i]['status']].lower()}")
            chosen = by_id[chosen_id]
            busy = chosen["status"] in ("PARSING", "ANALYZING")
            if st.button("Re-run", icon=":material/refresh:", disabled=busy, key="rerun_report",
                         help="Send the report through the pipeline again, e.g. after a failure."):
                actions.rerun_pipeline(chosen_id, api.report_name(chosen))
            if st.button("Remove", icon=":material/delete:", disabled=busy, key="remove_report",
                         help="Delete the report, its claims and verdicts, and its PDF."):
                actions.confirm_remove(chosen_id, api.report_name(chosen))
        if busy:
            st.caption("A worker is processing this report right now; it can be re-run or removed once it finishes.")
