import os
import shutil
import streamlit as st
import database as db
import config
from components import data_cleanup

SUBMITTED_RESUMES_DIR = config.SUBMITTED_RESUMES_DIR
SUBMITTED_BASE_DIR = config.SUBMITTED_BASE


def _clear_dashboard_state():
    """Remove dashboard session state (pagination, etc.) so dashboard resets to first page."""
    for key in list(st.session_state.keys()):
        if key.startswith("dashboard_"):
            del st.session_state[key]


def _delete_all_job_data_and_state():
    """Delete all jobs from DB, clear data folder (except profile-linked files), reset dashboard state."""
    n = db.delete_all_jobs()
    data_cleanup.clear_data_except_profile_linked()
    _clear_dashboard_state()
    return n


def render():
    st.header("Job Dashboard")
    # Row of actions: Refresh | Clear | Delete everything | Clear data folder
    act1, act2, act3, act4 = st.columns(4)
    with act1:
        if st.button("🔄 Refresh", key="refresh_dashboard", help="Reload dashboard data"):
            st.rerun()
    with act2:
        if st.button("Clear", key="clear_dashboard", help="Reset pagination"):
            _clear_dashboard_state()
            st.rerun()
    with act3:
        if st.button("Delete everything", key="clean_dashboard_data", type="primary", help="Delete all jobs and clear data folder. Keeps profile files only."):
            n = _delete_all_job_data_and_state()
            st.toast(f"Deleted {n} job(s). Everything cleared.")
            st.rerun()
    with act4:
        if st.button("Clear data folder", key="clear_data_folder_dash", help="Delete files under data/ only. Does NOT remove jobs."):
            deleted, dirs = data_cleanup.clear_data_except_profile_linked()
            _clear_dashboard_state()
            st.toast(f"Cleared data folder: {deleted} file(s), {dirs} dir(s) removed. Profile files kept.")
            st.rerun()
    
    all_jobs = db.get_jobs_by_status(None)
    if all_jobs.empty:
        pending_df = all_jobs
        tailoring_df = all_jobs
        ready_df = all_jobs
        success_df = all_jobs
        failed_df = all_jobs
    else:
        pending_df = all_jobs[all_jobs["status"] == db.JobStatus.PENDING]
        tailoring_df = all_jobs[all_jobs["status"] == db.JobStatus.APPROVED_NEEDS_TAILORING]
        ready_df = all_jobs[all_jobs["status"].astype(str).str.contains(db.JobStatus.READY_TO_APPLY, na=False)]
        success_df = all_jobs[all_jobs["status"] == db.JobStatus.SUCCESS]
        failed_df = all_jobs[all_jobs["status"].astype(str).str.startswith(db.JobStatus.FAILED, na=False)]
    
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Pending", len(pending_df), help="Not yet in tailoring (from Scraper)")
    col2.metric("Tailoring", len(tailoring_df), help="Profile assigned; tailor or enhance resume in Applicator tab.")
    col3.metric("Ready to Apply", len(ready_df), help="Queued for bot. Run: python run_applicator.py in a separate terminal.")
    col4.metric("Success", len(success_df), help="Jobs the applicator marked as successfully submitted. Check Applicator tab for each job; use ‘Details’ to see steps.")
    col5.metric("Failed", len(failed_df), help="Applicator tried and failed")
    
    _PAGE_SIZE = 20
    st.subheader("Ready to Apply (Applicator queue)")
    if not ready_df.empty:
        st.caption("Run the applicator to apply: open a terminal, activate venv, then run **python run_applicator.py**. Edge will open and the bot will process these jobs; they will move to Success or Failed.")
        total_ready = len(ready_df)
        total_ready_pages = max(1, (total_ready + _PAGE_SIZE - 1) // _PAGE_SIZE)
        if "dashboard_ready_page" not in st.session_state:
            st.session_state["dashboard_ready_page"] = 0
        p_ready = st.session_state["dashboard_ready_page"]
        if p_ready >= total_ready_pages:
            st.session_state["dashboard_ready_page"] = max(0, total_ready_pages - 1)
            p_ready = st.session_state["dashboard_ready_page"]
        start_r = p_ready * _PAGE_SIZE
        end_r = min(start_r + _PAGE_SIZE, total_ready)
        page_ready = ready_df.iloc[start_r:end_r]
        st.caption(f"Showing {start_r + 1}–{end_r} of {total_ready}. Page {p_ready + 1} of {total_ready_pages}.")
        r_col1, r_col2, _ = st.columns([1, 1, 4])
        with r_col1:
            if st.button("← Prev", key="dash_ready_prev", disabled=(p_ready == 0)):
                st.session_state["dashboard_ready_page"] = p_ready - 1
                st.rerun()
        with r_col2:
            if st.button("Next →", key="dash_ready_next", disabled=(p_ready >= total_ready_pages - 1)):
                st.session_state["dashboard_ready_page"] = p_ready + 1
                st.rerun()
        st.dataframe(
            page_ready[['title', 'company', 'url', 'date_added']],
            hide_index=True,
            use_container_width=True,
            column_config={"url": st.column_config.LinkColumn("URL", display_text="🔗 View Job")}
        )
    else:
        st.info("No jobs ready for the Applicator. Use the Applicator tab to tailor and approve jobs.")
    
    st.subheader("Recent Pending (not yet in tailoring)")
    if not pending_df.empty:
        total_pend = len(pending_df)
        total_pend_pages = max(1, (total_pend + _PAGE_SIZE - 1) // _PAGE_SIZE)
        if "dashboard_pending_page" not in st.session_state:
            st.session_state["dashboard_pending_page"] = 0
        p_pend = st.session_state["dashboard_pending_page"]
        if p_pend >= total_pend_pages:
            st.session_state["dashboard_pending_page"] = max(0, total_pend_pages - 1)
            p_pend = st.session_state["dashboard_pending_page"]
        start_p = p_pend * _PAGE_SIZE
        end_p = min(start_p + _PAGE_SIZE, total_pend)
        page_pending = pending_df.iloc[start_p:end_p]
        st.caption(f"Showing {start_p + 1}–{end_p} of {total_pend}. Page {p_pend + 1} of {total_pend_pages}.")
        p_col1, p_col2, _ = st.columns([1, 1, 4])
        with p_col1:
            if st.button("← Prev", key="dash_pending_prev", disabled=(p_pend == 0)):
                st.session_state["dashboard_pending_page"] = p_pend - 1
                st.rerun()
        with p_col2:
            if st.button("Next →", key="dash_pending_next", disabled=(p_pend >= total_pend_pages - 1)):
                st.session_state["dashboard_pending_page"] = p_pend + 1
                st.rerun()
        st.dataframe(
            page_pending[['title', 'company', 'url', 'date_added']],
            hide_index=True,
            use_container_width=True,
            column_config={"url": st.column_config.LinkColumn("URL", display_text="🔗 View Job")}
        )
    else:
        st.info("No pending jobs. Run the Scraper to add jobs.")
