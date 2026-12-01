"""Actions that change data (remove, re-run), shared by the pages. Each confirms or reports back."""

from __future__ import annotations

import streamlit as st

import api


def flash(message: str, icon: str = ":material/check_circle:") -> None:
    """Show a toast on the next run, which survives a page switch (a toast shown now would not)."""
    st.session_state["flash"] = (message, icon)


def go(page: str) -> None:
    """Switch page with an empty URL. Plain st.switch_page(page) tries to clear the query string and
    raises if a widget on the current page is bound to it (the Report page's ?report=); passing an
    empty mapping replaces the query string instead, which is allowed."""
    st.switch_page(page, query_params={})


def show_flash() -> None:
    if item := st.session_state.pop("flash", None):
        st.toast(item[0], icon=item[1])


@st.dialog("Remove report", icon=":material/delete:")
def confirm_remove(report_id: int, name: str, then: str | None = None) -> None:
    """Ask before deleting. `then` is the page to go to afterwards (None: stay and rerun)."""
    st.markdown(f"Remove **{name}** from the detector?")
    st.caption("This deletes the PDF and every chunk, claim, evidence passage and verdict derived from it. "
               "It cannot be undone, but uploading the same PDF again re-creates the report from scratch.")
    with st.container(horizontal=True):
        remove = st.button("Remove", type="primary", icon=":material/delete:", key="confirm_remove")
        cancel = st.button("Cancel", key="cancel_remove")
    if cancel:
        st.rerun()
    if remove:
        try:
            api.delete_report(report_id)
        except api.ApiError as exc:
            st.error(str(exc), title="Not removed")
            return
        if st.session_state.get("tracked") == report_id:
            del st.session_state["tracked"]
        flash(f"Removed {name}.", ":material/delete:")
        if then:
            go(then)
        st.rerun()


def rerun_pipeline(report_id: int, name: str) -> None:
    """Re-queue a report, then follow its progress on the Upload page."""
    try:
        api.reprocess(report_id)
    except api.ApiError as exc:
        st.error(str(exc), title="Could not re-run")
        return
    st.session_state["tracked"] = report_id
    flash(f"{name} is queued again.", ":material/refresh:")
    go("app_pages/upload.py")
