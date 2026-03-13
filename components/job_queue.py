import re
import shutil
import threading
import streamlit as st
import database as db
import config
import os
import tempfile
from components import data_cleanup
from openai import OpenAI
from components.pdf_utils import generate_pdf_from_markdown
from components.profile_settings import _profile_cover_letter_path as _profile_cl_path_by_name, profile_resume_path_from_data
from components.tailor_worker import (
    generate_tailored_and_enhanced as _generate_tailored_and_enhanced,
    generate_cover_letter as _generate_cover_letter,
    tailored_resume_path as _tailored_resume_path,
    clean_llm_markdown as _clean_llm_markdown,
    compute_resume_match_pct as _compute_resume_match_pct,
)
import io

# Background Proceed: thread-safe set of job IDs currently being processed
_proceed_running: set = set()
_proceed_lock = threading.Lock()
_recreate_tailor_running: set = set()
_recreate_tailor_lock = threading.Lock()


def _best_resume_version_for_job(job_row) -> str:
    """Return 'original', 'tailored', or 'enhanced' with the highest match % (only versions that exist)."""
    def pct(version: str):
        key = f"resume_match_pct_{version}"
        val = job_row.get(key) if hasattr(job_row, "get") else None
        if val is None and version == "original":
            val = job_row.get("resume_match_pct") if hasattr(job_row, "get") else None
        try:
            return float(val) if val is not None else -1.0
        except (TypeError, ValueError):
            return -1.0
    has_tailored = bool((job_row.get("tailored_resume_text") if hasattr(job_row, "get") else "") or "").strip()
    has_enhanced = bool((job_row.get("enhanced_resume_text") if hasattr(job_row, "get") else "") or "").strip()
    candidates = [("original", pct("original"))]
    if has_tailored:
        candidates.append(("tailored", pct("tailored")))
    if has_enhanced:
        candidates.append(("enhanced", pct("enhanced")))
    if not candidates:
        return "original"
    return max(candidates, key=lambda x: x[1])[0]


def _run_proceed_background(specs: list) -> None:
    """Proceed: assign profile, set status to Tailoring, original match %, and best version only. No tailor/enhanced here — run 0_run_tailor_background.py separately."""
    for spec in specs:
        try:
            job_id = int(spec[0])
            job_desc = (spec[1] or "").strip() if len(spec) > 1 else ""
            job_title = str(spec[2] or "") if len(spec) > 2 else ""
            company = str(spec[3] or "") if len(spec) > 3 else ""
            prof_id = int(spec[4]) if len(spec) > 4 else None
            if prof_id is None:
                continue
            prof_data = db.get_profile_by_id(prof_id)
            base_resume = (prof_data[5] if prof_data else "") or ""
            jobs_df = db.get_jobs_by_status(None)
            job_row = jobs_df[jobs_df["id"] == job_id].iloc[0] if not jobs_df.empty and (jobs_df["id"] == job_id).any() else None
            existing_tailored = (job_row.get("tailored_resume_text") or "").strip() if job_row is not None else ""
            existing_enhanced = (job_row.get("enhanced_resume_text") or "").strip() if job_row is not None else ""
            resume_text = existing_tailored if existing_tailored else base_resume
            enh_text = existing_enhanced if existing_enhanced else ""
            db.update_job_profile_and_resume(
                job_id, prof_id, resume_text, db.JobStatus.APPROVED_NEEDS_TAILORING,
                enhanced_resume_text=enh_text or None, selected_resume_version="original"
            )
            if job_desc and base_resume and len(base_resume.strip()) >= 50:
                try:
                    pct = _compute_resume_match_pct(job_desc, base_resume)
                    db.update_job_resume_match_pct(job_id, float(pct), "original")
                except Exception:
                    pass
            if job_row is not None:
                best = _best_resume_version_for_job(job_row)
                db.update_job_profile_and_resume(
                    job_id, prof_id, resume_text, db.JobStatus.APPROVED_NEEDS_TAILORING,
                    enhanced_resume_text=enh_text or None, selected_resume_version=best
                )
        except Exception as e:
            print(f"Proceed background error for job {job_id}: {e}")
        finally:
            with _proceed_lock:
                _proceed_running.discard(job_id)


def _run_recreate_tailor_background(job_id: int, prof_id: int, job_desc: str, job_title: str, company: str, base_resume: str) -> None:
    """Re-create tailored & enhanced resumes and cover letter for one job. Runs in background (e.g. from Refresh re-create)."""
    try:
        if job_desc and base_resume and len(base_resume.strip()) >= 50:
            _generate_tailored_and_enhanced(job_id, prof_id, base_resume, job_desc, job_title, company)
            _generate_cover_letter(job_id, prof_id, job_desc, job_title, company, base_resume)
    except Exception as e:
        print(f"Re-create tailor error for job {job_id}: {e}")
    finally:
        with _recreate_tailor_lock:
            _recreate_tailor_running.discard(job_id)


def _recreate_tailor_running_ids() -> set:
    with _recreate_tailor_lock:
        return set(_recreate_tailor_running)


def _proceed_running_ids() -> set:
    """Thread-safe copy of currently running job IDs."""
    with _proceed_lock:
        return set(_proceed_running)


def _profile_cover_letter_path_from_data(profile_data, app_data) -> str:
    """Return path for profile cover letter: data/resumes/FirstName_LastName_ProfileName_CoverLetter.pdf."""
    first = (app_data[0] if app_data and len(app_data) > 0 else "") or ""
    last = (app_data[1] if app_data and len(app_data) > 1 else "") or ""
    profile_name = (profile_data[1] if profile_data and len(profile_data) > 1 else "") or ""
    return _profile_cl_path_by_name(first, last, profile_name)


@st.dialog("Failure reason")
def _show_failure_popup(log_text: str):
    """Show failure log in a modal. Close button clears session state."""
    st.text_area("Log", value=log_text or "No details stored.", height=400, disabled=True, label_visibility="collapsed")
    if st.button("Close"):
        if "failure_popup_job_id" in st.session_state:
            del st.session_state["failure_popup_job_id"]
        st.rerun()


@st.dialog("Job description")
def _show_job_description_popup(description: str, job_title: str = "", job_url: str = ""):
    """Show saved job description in a popup. Link opens the job URL in a new tab."""
    if job_title:
        st.caption(f"**{job_title}**")
    if job_url:
        st.markdown(f"[Open job posting in browser]({job_url})")
    st.divider()
    st.text_area("Description", value=description or "No description saved for this job.", height=400, disabled=True, label_visibility="collapsed")
    if st.button("Close"):
        if "job_description_popup_id" in st.session_state:
            del st.session_state["job_description_popup_id"]
        st.rerun()


@st.dialog("Cover letter")
def _show_cover_letter_popup(letter_text: str, job_title: str = "", company: str = ""):
    """Show cover letter text in a popup (markdown rendered)."""
    if job_title or company:
        st.caption(f"**{job_title}** at {company}" if (job_title and company) else (job_title or company))
    st.divider()
    if letter_text:
        st.markdown(letter_text)
    else:
        st.caption("No cover letter text saved.")
    if st.button("Close"):
        if "cover_letter_popup_job_id" in st.session_state:
            del st.session_state["cover_letter_popup_job_id"]
        st.rerun()


@st.dialog("Details")
def _show_application_log_popup(log_text: str, job_id: int = None, apply_url_initial: str = None, apply_url_final: str = None):
    """Show applicator action history (what the AI filled/clicked), apply URL(s), and link to download submitted resume."""
    st.caption("Details from the last applicator run: steps and submitted answers (question → answer). Use this to verify what was submitted or where it got stuck.")
    if apply_url_initial or apply_url_final:
        if apply_url_initial:
            st.markdown(f"**Apply URL (initial):** [Open]({apply_url_initial})")
        if apply_url_final and apply_url_final != apply_url_initial:
            st.markdown(f"**Apply URL (final):** [Open]({apply_url_final})")
        st.divider()
    # Resume submitted: download link if we saved a copy
    if job_id is not None:
        submitted_path = os.path.join("data", "submitted_resumes", f"job_{job_id}_resume.pdf")
        if os.path.exists(submitted_path):
            with open(submitted_path, "rb") as f:
                st.download_button("📥 Download resume submitted for this application", f.read(), f"resume_submitted_job_{job_id}.pdf", "application/pdf", key="dl_submitted_resume")
        else:
            st.caption("Resume submitted: no copy saved for this run (e.g. run before this feature).")
    st.divider()
    st.text_area("Steps & submitted answers", value=log_text or "No steps recorded.", height=380, disabled=True, label_visibility="collapsed")
    if st.button("Close"):
        if "application_log_popup_job_id" in st.session_state:
            del st.session_state["application_log_popup_job_id"]
        st.rerun()


def _fmt_match_pct(val) -> str:
    """Format a match % value for display; returns '—' if missing or invalid."""
    try:
        pct_val = float(val) if val is not None else None
        if pct_val is not None and 0 <= pct_val <= 100 and pct_val == pct_val:
            return f"{int(round(pct_val))}%"
    except (TypeError, ValueError):
        pass
    return "—"


def _profile_matching_job_title(job_title: str, profile_options: dict) -> str:
    """Return the profile label (key) that best matches the job title by word overlap; else first key."""
    if not profile_options:
        return ""
    keys = list(profile_options.keys())
    if not job_title or not str(job_title).strip():
        return keys[0]
    job_words = set(re.findall(r"\w+", str(job_title).lower()))
    if not job_words:
        return keys[0]
    best_label = None
    best_score = -1
    for label in keys:
        name = label.split(" - ", 1)[0].strip() if " - " in label else label
        name_words = set(re.findall(r"\w+", name.lower()))
        overlap = len(job_words & name_words)
        if overlap > best_score:
            best_score = overlap
            best_label = label
    return best_label if best_label is not None else keys[0]


def _load_queue_data():
    """Load applicants, profile options, and jobs (no cache)."""
    applicants_df = db.get_all_applicants()
    profile_options = {}
    profile_id_to_applicant_id = {}
    applicant_profile_options = {}
    for _, app_row in applicants_df.iterrows():
        app_id = app_row["id"]
        app_name = f"{app_row['first_name']} {app_row['last_name']}"
        prof_df = db.get_profiles_for_applicant(app_id)
        applicant_profile_options[app_id] = {}
        for _, prof_row in prof_df.iterrows():
            prof_id = prof_row["id"]
            pname = prof_row["profile_name"] or "Profile"
            profile_options[f"{pname} - {app_name}"] = prof_id
            profile_id_to_applicant_id[prof_id] = app_id
            applicant_profile_options[app_id][pname] = prof_id
    all_jobs = db.get_jobs_by_status(None)
    return applicants_df, profile_options, all_jobs, profile_id_to_applicant_id, applicant_profile_options


def _tailored_or_enhanced_path(job_id: int, profile_id: int, kind: str, legacy_fallback: bool = True, _profile_data=None, _applicant_data=None) -> str:
    """Return path for tailored/enhanced resume; if legacy_fallback and new path doesn't exist, return legacy path for backwards compatibility."""
    new_path = _tailored_resume_path(job_id, profile_id, kind, _profile_data=_profile_data, _applicant_data=_applicant_data)
    if legacy_fallback:
        legacy = os.path.join(config.RESUMES_DIR, f"{job_id}_tailored.pdf" if kind == "tailored" else f"{job_id}_enhanced.pdf")
        if not os.path.exists(new_path) and os.path.exists(legacy):
            return legacy
    return new_path


def _cover_letter_path(job_id: int) -> str:
    """Return path for job cover letter PDF."""
    return os.path.join(config.COVER_LETTERS_DIR, f"{job_id}.pdf")


def _render_cover_letter_cell(job_id: int, job, profile_data=None, applicant_data=None) -> None:
    """Render Read + Download for cover letter. Path: selected profile's cover letter if present, else job's."""
    path = None
    if profile_data is not None and applicant_data is not None:
        profile_cl_path = _profile_cover_letter_path_from_data(profile_data, applicant_data)
        if os.path.exists(profile_cl_path):
            path = profile_cl_path
    if path is None:
        path = job.get("cover_letter_path")
        if not path or not isinstance(path, str):
            path = _cover_letter_path(job_id)
    if not os.path.exists(path):
        st.write("—")
        return
    letter_text = job.get("cover_letter_text")
    if isinstance(letter_text, str) and letter_text.strip():
        if st.button("📖 Read", key=f"cl_read_{job_id}", help="Open cover letter in popup"):
            st.session_state["cover_letter_popup_job_id"] = job_id
            st.session_state["cover_letter_popup_text"] = letter_text
            st.session_state["cover_letter_popup_title"] = str(job.get("title") or "")
            st.session_state["cover_letter_popup_company"] = str(job.get("company") or "")
            st.rerun()
    try:
        with open(path, "rb") as f:
            st.download_button("Download cover letter", f.read(), f"Cover_letter_{job_id}.pdf", "application/pdf", key=f"dl_cl_{job_id}", help="Download cover letter PDF")
    except Exception:
        st.caption("—")


def render():
    # Load data first
    applicants_df, profile_options, all_jobs, profile_id_to_applicant_id, applicant_profile_options = _load_queue_data()
    # Exclude cancelled and compute paging before any early return
    if not all_jobs.empty:
        all_jobs = all_jobs[~all_jobs["status"].astype(str).str.lower().eq("cancelled")].copy()
    filtered = all_jobs.copy()
    page_size = 20
    total = len(filtered)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page_key = "applicator_page"
    if page_key not in st.session_state:
        st.session_state[page_key] = 0
    current_page = st.session_state[page_key]
    if current_page >= total_pages:
        st.session_state[page_key] = max(0, total_pages - 1)
        current_page = st.session_state[page_key]
    start = current_page * page_size
    end = min(start + page_size, total)
    page_jobs = filtered.iloc[start:end] if total else filtered

    # --- Always show header and actions first (so "Delete everything" is always visible) ---
    st.header("Job Queue & Tailoring")
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        if st.button("← Prev", key="applicator_prev", disabled=(current_page == 0)):
            st.session_state[page_key] = current_page - 1
            st.rerun()
    with c2:
        if st.button("Next →", key="applicator_next", disabled=(current_page >= total_pages - 1)):
            st.session_state[page_key] = current_page + 1
            st.rerun()
    with c3:
        if st.button("🔄 Refresh", key="refresh_applicator"):
            pass  # no cache
            st.rerun()
    with c4:
        if st.button("Delete everything", key="clean_applicator_data_btn", type="primary"):
            n = db.delete_all_jobs()
            data_cleanup.clear_data_except_profile_linked()
            pass  # no cache
            st.toast(f"Deleted {n} job(s). Everything cleared.")
            st.rerun()
    with c5:
        if st.button("Clear data folder", key="clear_data_folder_app"):
            deleted, dirs = data_cleanup.clear_data_except_profile_linked()
            pass  # no cache
            st.toast(f"Cleared data folder: {deleted} file(s) removed.")
            st.rerun()
    st.divider()

    if applicants_df.empty:
        st.warning("Please create an Applicant in 'Profile Settings' first.")
        return
    if not profile_options:
        st.warning("No Job Profiles found. Please add a resume profile in 'Profile Settings'.")
        return

    if all_jobs.empty:
        st.info("No jobs in queue. Use Apply from Portal (e.g. Dice) to grab jobs.")
    else:
        applicant_names_list = [f"{r['first_name']} {r['last_name']}" for _, r in applicants_df.iterrows()]
        applicant_filter_opts = ["All"] + applicant_names_list
        default_applicant_idx = 1 if len(applicant_filter_opts) > 1 else 0
        filter_applicant = st.selectbox("Applicant", applicant_filter_opts, index=default_applicant_idx, key="applicator_filter_applicant")
        selected_applicant_id = None
        if filter_applicant != "All":
            for _, r in applicants_df.iterrows():
                if f"{r['first_name']} {r['last_name']}" == filter_applicant:
                    selected_applicant_id = r["id"]
                    break
        # Status filter: checkbox list; default = Pending, Ready to apply, Tailoring
        _status_labels = ("Pending", "Ready to apply", "Tailoring", "Success", "Already applied", "Removed", "Failed")
        _default_checked = {"Pending", "Ready to apply", "Tailoring"}

        def _status_group(s):
            s = str(s).strip() if s else ""
            if s == db.JobStatus.PENDING:
                return "Pending"
            if s == db.JobStatus.APPROVED_NEEDS_TAILORING:
                return "Tailoring"
            if s in (db.JobStatus.READY_TO_APPLY, db.JobStatus.READY_TO_APPLY_ORIGINAL_PDF):
                return "Ready to apply"
            if s == db.JobStatus.SUCCESS:
                return "Success"
            if s == db.JobStatus.ALREADY_APPLIED:
                return "Already applied"
            if s == db.JobStatus.REMOVED:
                return "Removed"
            if db.is_failed_status(s):
                return "Failed"
            return None

        # Scrollable status expander so it takes less space
        st.markdown("""
        <style>
          section[data-testid="stExpander"] div[data-testid="stVerticalBlock"] {
            max-height: 180px;
            overflow-y: auto;
          }
        </style>
        """, unsafe_allow_html=True)
        filter_col1, filter_col2, filter_col3, filter_col4 = st.columns(4)
        with filter_col1:
            with st.expander("Status", expanded=False):
                for label in _status_labels:
                    _key = f"applicator_status_cb_{label}"
                    st.checkbox(label, value=st.session_state.get(_key, label in _default_checked), key=_key)
        with filter_col2:
            easy_opts = ["All", "Yes", "No"]
            filter_easy = st.selectbox("Easy Apply", easy_opts, key="applicator_filter_easy")
        with filter_col3:
            work_opts = ["All", "Remote", "Hybrid", "On-site"]
            filter_work = st.selectbox("Work type", work_opts, key="applicator_filter_work")
        with filter_col4:
            sponsor_opts = ["All", "Yes", "No"]
            filter_sponsor = st.selectbox("Willing to sponsor", sponsor_opts, key="applicator_filter_sponsor")
        filter_job_title = st.text_input("Job title / role contains", key="applicator_filter_job_title", placeholder="e.g. Engineer", help="Filter by job role/title text")
        filtered = all_jobs.copy()
        if selected_applicant_id is not None:
            def _job_belongs_to_applicant(job):
                pid = job.get("target_profile_id")
                if pid is None:
                    return True
                try:
                    pid_int = int(pid)
                except (TypeError, ValueError):
                    return True
                return profile_id_to_applicant_id.get(pid_int) == selected_applicant_id
            filtered = filtered[filtered.apply(_job_belongs_to_applicant, axis=1)]
        def _job_in_selected_status_groups(row):
            g = _status_group(row.get("status"))
            if g is None:
                return False
            return st.session_state.get(f"applicator_status_cb_{g}", g in _default_checked)
        filtered = filtered[filtered.apply(_job_in_selected_status_groups, axis=1)]
        if filter_easy != "All" and "easy_apply" in filtered.columns:
            ea = "Yes" if filter_easy == "Yes" else "No"
            filtered = filtered[filtered["easy_apply"].fillna("").astype(str).str.strip().str.lower() == ea.lower()]
        if filter_work != "All" and "work_type" in filtered.columns:
            filtered = filtered[filtered["work_type"].fillna("").astype(str).str.strip() == filter_work]
        if filter_sponsor != "All" and "willing_to_sponsor" in filtered.columns:
            sp = "Yes" if filter_sponsor == "Yes" else "No"
            filtered = filtered[filtered["willing_to_sponsor"].fillna("").astype(str).str.strip().str.lower() == sp.lower()]
        if filter_job_title and str(filter_job_title).strip():
            title_sub = str(filter_job_title).strip().lower()
            if "title" in filtered.columns:
                filtered = filtered[filtered["title"].fillna("").astype(str).str.lower().str.contains(title_sub, na=False)]
        total = len(filtered)
        total_pages = max(1, (total + page_size - 1) // page_size)
        if current_page >= total_pages:
            st.session_state[page_key] = max(0, total_pages - 1)
            current_page = st.session_state[page_key]
        start = current_page * page_size
        end = min(start + page_size, total)
        page_jobs = filtered.iloc[start:end]
        st.caption(f"Showing {start + 1}–{end} of {total} jobs. Page {current_page + 1} of {total_pages}.")
        st.divider()
        pending_on_page = [int(j["id"]) for _, j in page_jobs.iterrows() if str(j.get("status")) == db.JobStatus.PENDING]
        tailoring_on_page = [int(j["id"]) for _, j in page_jobs.iterrows() if str(j.get("status")) == db.JobStatus.APPROVED_NEEDS_TAILORING]
        applicant_names = {int(r["id"]): f"{r['first_name']} {r['last_name']}" for _, r in applicants_df.iterrows()}
        if selected_applicant_id is not None and selected_applicant_id in applicant_profile_options:
            profile_options_for_row = applicant_profile_options[selected_applicant_id]
            profile_id_to_label = {pid: name for name, pid in profile_options_for_row.items()}
        else:
            profile_options_for_row = profile_options
            profile_id_to_label = {v: k for k, v in profile_options.items()}
        profile_id_to_profile_name = {pid: (label.split(" - ", 1)[0].strip() if " - " in label else label) for pid, label in profile_id_to_label.items()}
        # Preload profile + applicant data for this page (assigned jobs + all options for Pending dropdown/cover letter)
        profile_id_to_data = {}
        pids_from_jobs = set(page_jobs["target_profile_id"].dropna().unique().tolist())
        pids_from_options = set(profile_options_for_row.values()) if profile_options_for_row else set()
        for pid in pids_from_jobs | pids_from_options:
            try:
                pid_int = int(pid)
            except (TypeError, ValueError):
                continue
            if pid_int in profile_id_to_data:
                continue
            prof = db.get_profile_by_id(pid_int)
            if not prof:
                continue
            app_id = prof[0]
            profile_id_to_data[pid_int] = (prof, db.get_applicant_by_id(app_id) if app_id else None)
        # Header: Select | Status (with Proceed/Approve) | Job title | Portal | ...
        selectable_on_page = list(set(pending_on_page) | set(tailoring_on_page))
        st.session_state["applicator_page_selectable_ids"] = selectable_on_page
        # Keep row checkboxes in sync with header on every run (header drives row state)
        header_checked = st.session_state.get("applicator_select_all", False)
        for jid in selectable_on_page:
            st.session_state[f"cb_{jid}"] = header_checked

        def _sync_applicator_select_all():
            checked = st.session_state.get("applicator_select_all", False)
            for jid in st.session_state.get("applicator_page_selectable_ids", []):
                st.session_state[f"cb_{jid}"] = checked
            st.rerun()

        c_bulk, c_status, c_title, c_portal, c_profile, c_original, c_tailor, c_enhanced, c_cover, c_apply, c_action = st.columns([0.45, 0.8, 1.8, 0.7, 0.85, 0.9, 1, 1, 0.9, 1.2, 1.2])
        with c_bulk:
            st.checkbox("Select all", key="applicator_select_all", label_visibility="collapsed", help="Select all Pending jobs for Proceed, or Tailoring jobs for Approve", on_change=_sync_applicator_select_all)
        with c_status:
            st.markdown("**Status**")
            proceed_bulk_clicked = st.button("Proceed", key="proceed_bulk", help="Assign profile and set best-match resume. Run 0_run_tailor_background.py separately to create tailor & enhanced.")
            approve_bulk_clicked = st.button("✅ Approve", key="approve_bulk", help="Approve all checked Tailoring jobs for Bot (Ready to Apply).")
        if approve_bulk_clicked and tailoring_on_page:
            selected_approve_ids = tailoring_on_page if st.session_state.get("applicator_select_all") else [jid for jid in tailoring_on_page if st.session_state.get(f"cb_{jid}")]
            if not selected_approve_ids:
                st.warning("No Tailoring jobs selected. Check **Select all** or select individual row checkboxes for Tailoring jobs, then click **Approve**.")
            else:
                for jid in selected_approve_ids:
                    row = page_jobs[page_jobs["id"] == jid]
                    if row.empty:
                        continue
                    job_row = row.iloc[0]
                    current_text = (job_row.get("tailored_resume_text") or "").strip()
                    enhanced_text = (job_row.get("enhanced_resume_text") or "").strip()
                    new_sel = (job_row.get("selected_resume_version") or "original").strip()
                    pid = job_row.get("target_profile_id")
                    try:
                        pid_int = int(pid) if pid is not None else None
                    except (TypeError, ValueError):
                        pid_int = None
                    if pid_int is not None:
                        db.update_job_profile_and_resume(jid, pid_int, current_text, db.JobStatus.READY_TO_APPLY, enhanced_resume_text=enhanced_text, selected_resume_version=new_sel)
                st.toast(f"Approved {len(selected_approve_ids)} job(s) for Bot. Run the applicator to apply.")
                st.rerun()
        if proceed_bulk_clicked and pending_on_page:
            selected_ids = pending_on_page if st.session_state.get("applicator_select_all") else [jid for jid in pending_on_page if st.session_state.get(f"cb_{jid}")]
            if not selected_ids:
                st.warning("No jobs selected. Check **Select all** or select individual row checkboxes, then click **Proceed**.")
            else:
                specs = []
                for jid in selected_ids:
                    row = page_jobs[page_jobs["id"] == jid]
                    if row.empty:
                        continue
                    job_row = row.iloc[0]
                    target_prof_label = st.session_state.get(f"sel_{jid}")
                    prof_id = profile_options_for_row.get(target_prof_label) if target_prof_label else (list(profile_options_for_row.values())[0] if profile_options_for_row else None)
                    if not prof_id:
                        continue
                    job_desc = str(job_row.get("description") or "").strip()
                    job_title = str(job_row.get("title") or "")
                    company = str(job_row.get("company") or "")
                    specs.append((jid, job_desc, job_title, company, prof_id))
                if specs:
                    with _proceed_lock:
                        for jid, _, _, _, _ in specs:
                            _proceed_running.add(jid)
                    thread = threading.Thread(target=_run_proceed_background, args=(specs,), daemon=True)
                    thread.start()
                    st.toast(f"Proceed running for {len(specs)} job(s). Run 0_run_tailor_background.py to create tailor & enhanced. Click Refresh to update.")
                    st.rerun()
        for h, col in [(c_title, "**Job title**"), (c_portal, "**Portal**"), (c_profile, "**Profile**"), (c_original, "**Original**"), (c_tailor, "**Tailor**"), (c_enhanced, "**Enhanced**"), (c_cover, "**Cover letter**"), (c_apply, "**Apply with**"), (c_action, "**Action**")]:
            with h:
                st.markdown(col)
        st.divider()
        for _, job in page_jobs.iterrows():
                job_id = int(job["id"])
                status = str(job["status"])
                is_pending = status == db.JobStatus.PENDING
                is_tailoring = status == db.JobStatus.APPROVED_NEEDS_TAILORING
                applied_statuses = [db.JobStatus.READY_TO_APPLY, db.JobStatus.READY_TO_APPLY_ORIGINAL_PDF, db.JobStatus.SUCCESS, db.JobStatus.FAILED, db.JobStatus.ALREADY_APPLIED, db.JobStatus.REMOVED]
                is_applied = status in applied_statuses or db.is_failed_status(status)
                pid = job.get("target_profile_id")
                try:
                    pid_int = int(pid) if pid is not None else None
                except (TypeError, ValueError):
                    pid_int = None
                row_prof_data, row_app_data = profile_id_to_data.get(pid_int, (None, None)) if pid_int is not None else (None, None)
                if is_pending:
                    status_label = "Pending"
                elif is_tailoring:
                    status_label = "Tailoring"
                else:
                    if status and db.JobStatus.READY_TO_APPLY in str(status):
                        status_label = "Queued"  # not applied yet — waiting for applicator bot
                    elif status == db.JobStatus.SUCCESS:
                        status_label = "Success"
                    elif status == db.JobStatus.ALREADY_APPLIED:
                        status_label = "Already applied"
                    elif status == db.JobStatus.REMOVED:
                        status_label = "Removed"
                    else:
                        status_label = str(status) if status else "Failed"  # show full reason e.g. "Failed - Agent stuck"
                c_bulk, c_status, c_title, c_portal, c_profile, c_original, c_tailor, c_enhanced, c_cover, c_apply, c_action = st.columns([0.45, 0.8, 1.8, 0.7, 0.85, 0.9, 1, 1, 0.9, 1.2, 1.2])
                date_added = job.get("date_added")
                imp_str = ""
                if date_added:
                    try:
                        imp_str = date_added.strftime("%Y-%m-%d") if hasattr(date_added, "strftime") else str(date_added)[:10]
                    except Exception:
                        pass
                with c_bulk:
                    if is_pending or is_tailoring:
                        st.checkbox("Select", key=f"cb_{job_id}", help="Select for bulk Proceed (Pending) or bulk Approve (Tailoring)", label_visibility="collapsed")
                    else:
                        st.write("")
                with c_status:
                    st.caption(status_label)
                    if imp_str:
                        st.caption(f"Imported: {imp_str}")
                with c_title:
                    st.caption(job["company"])
                    st.markdown(f"**{job['title']}**")
                    portal_id = job.get("portal_job_id") or job.get("external_job_id")
                    posted = job.get("posted_days_ago")
                    if portal_id or posted:
                        parts = []
                        if portal_id:
                            parts.append(f"Id: {portal_id}")
                        if posted:
                            parts.append(f"Posted {posted} days ago")
                        st.caption(" · ".join(parts))
                with c_portal:
                    pt = (job.get("portal_type") or "Generic").strip()
                    link_text = "LinkedIn" if "linkedin" in pt.lower() else (pt.upper() if pt.upper() == "ASHBY" else pt)
                    st.markdown(f"[{link_text}]({job['url']})")
                    if st.button("📋 Job description", key=f"desc_{job_id}", help="Read saved job description in popup"):
                        st.session_state["job_description_popup_id"] = job_id
                        st.rerun()
                # --- Pending row: Profile dropdown + Proceed / Cancel ---
                if is_pending:
                    with c_profile:
                        prof_list = list(profile_options_for_row.keys())
                        default_label = _profile_matching_job_title(str(job.get("title") or ""), profile_options_for_row)
                        try:
                            default_idx = prof_list.index(default_label) if default_label in prof_list else 0
                        except (ValueError, TypeError):
                            default_idx = 0
                        sel_kw = {"key": f"sel_{job_id}", "label_visibility": "collapsed"}
                        if f"sel_{job_id}" not in st.session_state:
                            sel_kw["index"] = default_idx
                        target_prof = st.selectbox("Profile", prof_list, **sel_kw)
                        if imp_str:
                            st.caption(imp_str)
                    with c_original:
                        st.write("—")
                    with c_tailor:
                        st.write("—")
                    with c_enhanced:
                        st.write("—")
                    with c_cover:
                        pending_prof_label = st.session_state.get(f"sel_{job_id}")
                        pending_prof_id = profile_options_for_row.get(pending_prof_label) if pending_prof_label else (list(profile_options_for_row.values())[0] if profile_options_for_row else None)
                        pending_prof_data, pending_app_data = profile_id_to_data.get(pending_prof_id, (None, None)) if pending_prof_id is not None else (None, None)
                        _render_cover_letter_cell(job_id, job, profile_data=pending_prof_data, applicant_data=pending_app_data)
                    with c_apply:
                        st.write("—")
                    with c_action:
                        running_ids = _proceed_running_ids()
                        if job_id in running_ids:
                            st.caption("Running…")
                        elif st.button("Proceed", key=f"proceed_{job_id}", help="Assign profile and set best-match resume. Run 0_run_tailor_background.py to create tailor & enhanced."):
                            prof_id = profile_options_for_row[target_prof]
                            job_desc = str(job.get("description") or "").strip()
                            job_title = str(job.get("title") or "")
                            company = str(job.get("company") or "")
                            spec = [(job_id, job_desc, job_title, company, prof_id)]
                            with _proceed_lock:
                                _proceed_running.add(job_id)
                            thread = threading.Thread(target=_run_proceed_background, args=(spec,), daemon=True)
                            thread.start()
                            st.toast("Proceed running. Run 0_run_tailor_background.py to create tailor & enhanced. Click Refresh to update.")
                            st.rerun()
                        if job_id not in running_ids and st.button("Cancel", key=f"cancel_{job_id}", help="Remove from queue"):
                            db.update_job_status(job_id, db.JobStatus.CANCELLED)
                            pass  # no cache
                            st.toast("Cancelled")
                            st.rerun()
                # --- Tailoring row: full controls ---
                elif is_tailoring:
                    prof_data = row_prof_data or db.get_profile_by_id(job["target_profile_id"])
                    app_data_eff = row_app_data or (db.get_applicant_by_id(prof_data[0]) if prof_data else None)
                    base_resume = (prof_data[5] if prof_data else "") or ""
                    profile_name = profile_id_to_profile_name.get(job["target_profile_id"], "—")
                    current_text = job.get("tailored_resume_text") or ""
                    enhanced_text = job.get("enhanced_resume_text") or ""
                    selected_version = job.get("selected_resume_version") or "original"
                    with c_profile:
                        prof_list = list(profile_options_for_row.keys())
                        current_label = profile_id_to_label.get(job["target_profile_id"], prof_list[0] if prof_list else None)
                        try:
                            idx_prof = prof_list.index(current_label) if current_label and current_label in prof_list else 0
                        except (ValueError, TypeError):
                            idx_prof = 0
                        new_prof = st.selectbox("Profile", prof_list, key=f"sel_tailor_{job_id}", label_visibility="collapsed", index=idx_prof)
                        new_prof_id = profile_options_for_row[new_prof]
                        if new_prof_id != job["target_profile_id"]:
                            pdata = db.get_profile_by_id(new_prof_id)
                            br = pdata[5] if pdata else ""
                            db.update_job_profile_and_resume(job_id, new_prof_id, br, db.JobStatus.APPROVED_NEEDS_TAILORING)
                            job_desc_prof = str(job.get("description") or "").strip()
                            if job_desc_prof and br and len(br.strip()) >= 50:
                                try:
                                    pct = _compute_resume_match_pct(job_desc_prof, br)
                                    db.update_job_resume_match_pct(job_id, float(pct), "original")
                                except Exception:
                                    pass
                            pass  # no cache
                            st.rerun()
                        if imp_str:
                            st.caption(imp_str)
                    job_desc = str(job.get("description") or "").strip()
                    with c_original:
                        st.caption(_fmt_match_pct(job.get("resume_match_pct_original") or job.get("resume_match_pct")))
                        if job_desc and base_resume and st.button("↻", key=f"match_orig_{job_id}", help="Compute match % for original resume"):
                            pct = _compute_resume_match_pct(job_desc, base_resume)
                            db.update_job_resume_match_pct(job_id, float(pct), "original")
                            pass  # no cache
                            st.rerun()
                        pdf_path = profile_resume_path_from_data(prof_data, app_data_eff) if (prof_data and app_data_eff is not None) else ""
                        if pdf_path and os.path.exists(pdf_path):
                            with open(pdf_path, "rb") as f:
                                st.download_button("📄", f.read(), f"Original_{job_id}.pdf", "application/pdf", key=f"dl_orig_{job_id}")
                        elif base_resume:
                            tmp_path = f"tmp_orig_{job_id}.pdf"
                            try:
                                generate_pdf_from_markdown(base_resume, tmp_path, strip_emphasis=True)
                                with open(tmp_path, "rb") as f:
                                    st.download_button("📄", f.read(), f"Original_{job_id}.pdf", "application/pdf", key=f"dl_orig_{job_id}")
                                if os.path.exists(tmp_path):
                                    os.remove(tmp_path)
                            except Exception:
                                st.caption("Err")
                        else:
                            st.write("—")
                    with c_tailor:
                        st.caption(_fmt_match_pct(job.get("resume_match_pct_tailored")))
                        if job_desc and current_text and st.button("↻", key=f"match_tailor_{job_id}", help="Compute match % for tailored resume"):
                            pct = _compute_resume_match_pct(job_desc, current_text)
                            db.update_job_resume_match_pct(job_id, float(pct), "tailored")
                            pass  # no cache
                            st.rerun()
                        if st.button("✨", key=f"ai_{job_id}", help="AI Tailor"):
                            openai_key = os.getenv("OPENAI_API_KEY")
                            openai_model = config.OPENAI_MODEL
                            if not openai_key:
                                st.error("No API Key")
                            else:
                                with st.spinner("..."):
                                    try:
                                        client = OpenAI(api_key=openai_key)
                                        job_desc = str(job.get("description") or "")[:config.JOB_DESC_TRIM_LEN]
                                        prompt = f"""Rewrite this resume to match the job requirements by ~90%. Do NOT delete URLs, contact, certs, education. Only alter Experience/Summary to align with the job. Double newlines before bullets. 1-2 pages. Return ONLY markdown.
Job ({job['title']} at {job['company']}):
{job_desc}

Base Resume:
{base_resume}"""
                                        response = client.chat.completions.create(model=openai_model, messages=[{"role": "user", "content": prompt}])
                                        new_text = _clean_llm_markdown(response.choices[0].message.content)
                                        db.update_job_profile_and_resume(job_id, job["target_profile_id"], new_text, db.JobStatus.APPROVED_NEEDS_TAILORING, enhanced_resume_text="", selected_resume_version="tailored")
                                        match_pct = _compute_resume_match_pct(job_desc, new_text)
                                        db.update_job_resume_match_pct(job_id, float(match_pct), "tailored")
                                        fd, tmp_md = tempfile.mkstemp(suffix=".md")
                                        try:
                                            with os.fdopen(fd, "w", encoding="utf-8") as tf:
                                                tf.write(new_text)
                                            generate_pdf_from_markdown(tmp_md, _tailored_resume_path(job_id, job["target_profile_id"], "tailored", _profile_data=row_prof_data, _applicant_data=row_app_data))
                                        finally:
                                            if os.path.exists(tmp_md):
                                                os.remove(tmp_md)
                                        pass  # no cache
                                        st.rerun()
                                    except Exception as e:
                                        st.error(str(e)[:150])
                        tailored_path = _tailored_or_enhanced_path(job_id, job["target_profile_id"], "tailored", _profile_data=row_prof_data, _applicant_data=row_app_data)
                        if os.path.exists(tailored_path):
                            with open(tailored_path, "rb") as f:
                                st.download_button("📥", f.read(), f"Tailored_{job_id}.pdf", "application/pdf", key=f"dl_tailor_{job_id}")
                        else:
                            st.download_button("📥", b"", "_.pdf", "application/pdf", key=f"dl_tailor_{job_id}", disabled=True)
                    with c_enhanced:
                        st.caption(_fmt_match_pct(job.get("resume_match_pct_enhanced")))
                        if job_desc and enhanced_text and st.button("↻", key=f"match_enh_{job_id}", help="Compute match % for enhanced resume"):
                            pct = _compute_resume_match_pct(job_desc, enhanced_text)
                            db.update_job_resume_match_pct(job_id, float(pct), "enhanced")
                            pass  # no cache
                            st.rerun()
                        if st.button("🪄", key=f"fmt_{job_id}", help="Enhance"):
                            openai_key = os.getenv("OPENAI_API_KEY")
                            openai_model = config.OPENAI_MODEL
                            if openai_key and current_text:
                                with st.spinner("..."):
                                    try:
                                        client = OpenAI(api_key=openai_key)
                                        prompt = f"Format this resume (structure, spacing, bullets). Do NOT change content or meaning. Return ONLY markdown.\n\n{current_text}"
                                        response = client.chat.completions.create(model=openai_model, messages=[{"role": "user", "content": prompt}])
                                        new_enh_text = _clean_llm_markdown(response.choices[0].message.content)
                                        db.update_job_profile_and_resume(job_id, job["target_profile_id"], current_text, db.JobStatus.APPROVED_NEEDS_TAILORING, enhanced_resume_text=new_enh_text, selected_resume_version="enhanced")
                                        try:
                                            enh_pct = _compute_resume_match_pct(str(job.get("description") or "")[:config.JOB_DESC_TRIM_LEN], new_enh_text)
                                            db.update_job_resume_match_pct(job_id, float(enh_pct), "enhanced")
                                        except Exception:
                                            pass
                                        fd, tmp_md = tempfile.mkstemp(suffix=".md")
                                        try:
                                            with os.fdopen(fd, "w", encoding="utf-8") as tf:
                                                tf.write(new_enh_text)
                                            generate_pdf_from_markdown(tmp_md, _tailored_resume_path(job_id, job["target_profile_id"], "enhanced", _profile_data=row_prof_data, _applicant_data=row_app_data))
                                        finally:
                                            if os.path.exists(tmp_md):
                                                os.remove(tmp_md)
                                        pass  # no cache
                                        st.rerun()
                                    except Exception as e:
                                        st.error(str(e)[:100])
                        enh_path = _tailored_or_enhanced_path(job_id, job["target_profile_id"], "enhanced", _profile_data=row_prof_data, _applicant_data=row_app_data)
                        if os.path.exists(enh_path):
                            with open(enh_path, "rb") as f:
                                st.download_button("📥", f.read(), f"Enhanced_{job_id}.pdf", "application/pdf", key=f"dl_enh_{job_id}")
                        else:
                            st.download_button("📥", b"", "_.pdf", "application/pdf", key=f"dl_enh_{job_id}", disabled=True)
                    with c_cover:
                        _render_cover_letter_cell(job_id, job, profile_data=row_prof_data, applicant_data=row_app_data)
                    with c_apply:
                        options = ["original", "tailored", "enhanced"]
                        idx = options.index(selected_version) if selected_version in options else 0
                        new_sel = st.radio("Apply with", options, index=idx, horizontal=True, key=f"radio_{job_id}", label_visibility="collapsed")
                        if new_sel != selected_version:
                            db.update_job_profile_and_resume(job_id, job["target_profile_id"], current_text, job["status"], enhanced_resume_text=enhanced_text, selected_resume_version=new_sel)
                            pass  # no cache
                            st.rerun()
                    with c_action:
                        recreate_ids = _recreate_tailor_running_ids()
                        if job_id in recreate_ids:
                            st.caption("Re-creating…")
                        elif st.button("↻ Re-create", key=f"recreate_{job_id}", help="Refresh re-create: generate tailor & enhanced resume and cover letter"):
                            with _recreate_tailor_lock:
                                _recreate_tailor_running.add(job_id)
                            thread = threading.Thread(
                                target=_run_recreate_tailor_background,
                                args=(job_id, int(job["target_profile_id"]), job_desc or "", job_title or "", company or "", base_resume),
                                daemon=True,
                            )
                            thread.start()
                            st.toast("Re-creating tailor & enhanced for this job. Click Refresh to update.")
                            st.rerun()
                        if st.button("✅ Approve", key=f"bot_{job_id}", help="Approve for Bot"):
                            db.update_job_profile_and_resume(job_id, job["target_profile_id"], current_text, db.JobStatus.READY_TO_APPLY, enhanced_resume_text=enhanced_text, selected_resume_version=new_sel)
                            pass  # no cache
                            st.toast("Queued for Bot!")
                            st.rerun()
                # --- Applied row: read-only status ---
                else:
                    profile_display = profile_id_to_profile_name.get(job["target_profile_id"], "—") if job.get("target_profile_id") else "—"
                    with c_profile:
                        st.write(profile_display)
                        if imp_str:
                            st.caption(imp_str)
                    with c_original:
                        st.caption(_fmt_match_pct(job.get("resume_match_pct_original") or job.get("resume_match_pct")))
                        prof_orig = row_prof_data or (db.get_profile_by_id(job["target_profile_id"]) if job.get("target_profile_id") else None)
                        app_orig = row_app_data or (db.get_applicant_by_id(prof_orig[0]) if prof_orig else None)
                        op = profile_resume_path_from_data(prof_orig, app_orig) if (prof_orig and app_orig is not None) else ""
                        if op and os.path.exists(op):
                            with open(op, "rb") as f:
                                st.download_button("📄", f.read(), f"Orig_{job_id}.pdf", "application/pdf", key=f"dlo_{job_id}")
                        elif prof_orig and (prof_orig[5] or "").strip():
                            _base = (prof_orig[5] or "").strip()
                            try:
                                _tmp = f"tmp_orig_app_{job_id}.pdf"
                                generate_pdf_from_markdown(_base, _tmp, strip_emphasis=True)
                                with open(_tmp, "rb") as f:
                                    st.download_button("📄", f.read(), f"Orig_{job_id}.pdf", "application/pdf", key=f"dlo_{job_id}")
                                if os.path.exists(_tmp):
                                    os.remove(_tmp)
                            except Exception:
                                st.caption("—")
                        else:
                            st.caption("Original" if job.get("target_profile_id") else "—")
                    with c_tailor:
                        st.caption(_fmt_match_pct(job.get("resume_match_pct_tailored")))
                        tp = _tailored_or_enhanced_path(job_id, job["target_profile_id"], "tailored", _profile_data=row_prof_data, _applicant_data=row_app_data)
                        if os.path.exists(tp):
                            with open(tp, "rb") as f:
                                st.download_button("📥", f.read(), f"Tailored_{job_id}.pdf", "application/pdf", key=f"dlt_{job_id}")
                        else:
                            st.write("—")
                    with c_enhanced:
                        st.caption(_fmt_match_pct(job.get("resume_match_pct_enhanced")))
                        ep = _tailored_or_enhanced_path(job_id, job["target_profile_id"], "enhanced", _profile_data=row_prof_data, _applicant_data=row_app_data)
                        if os.path.exists(ep):
                            with open(ep, "rb") as f:
                                st.download_button("📥", f.read(), f"Enhanced_{job_id}.pdf", "application/pdf", key=f"dle_{job_id}")
                        else:
                            st.write("—")
                    with c_cover:
                        _render_cover_letter_cell(job_id, job, profile_data=row_prof_data, applicant_data=row_app_data)
                    with c_apply:
                        sel = (job.get("selected_resume_version") or "original").strip().lower()
                        apply_label = "Original" if sel == "original" else ("Tailored" if sel == "tailored" else "Enhanced")
                        st.caption(apply_label)
                    with c_action:
                        is_failed = db.is_failed_status(status)
                        failure_log = job.get("failure_log") if isinstance(job.get("failure_log"), str) else None
                        application_log = job.get("application_log") if isinstance(job.get("application_log"), str) else None
                        if is_failed:
                            if st.button("📋 Failure reason", key=f"view_fail_{job_id}", help="Open failure log in popup"):
                                st.session_state["failure_popup_job_id"] = job_id
                                st.rerun()
                        if application_log:
                            if st.button("📋 Details", key=f"view_app_log_{job_id}", help="See what the AI filled and clicked"):
                                st.session_state["application_log_popup_job_id"] = job_id
                                st.rerun()
                        if is_failed:
                            if st.button("🔄 Retry", key=f"retry_{job_id}", help="Re-queue for Applicator"):
                                db.update_job_status(job_id, db.JobStatus.READY_TO_APPLY)
                                pass  # no cache
                                st.toast("Re-queued for Applicator. Run the applicator again.")
                                st.rerun()
                        # No Re-apply or Pending for Success, Already applied, Removed
                        if status not in (db.JobStatus.SUCCESS, db.JobStatus.ALREADY_APPLIED, db.JobStatus.REMOVED):
                            if st.button("↩️ Pending", key=f"pending_{job_id}", help="Move back to Pending to pick a new profile"):
                                db.update_job_status(job_id, db.JobStatus.PENDING)
                                pass  # no cache
                                st.toast("Moved to Pending. Pick a profile and click Proceed.")
                                st.rerun()
                st.divider()
        # Open failure-reason popup if a row's "Failure reason" was clicked
        popup_job_id = st.session_state.get("failure_popup_job_id")
        if popup_job_id is not None and not all_jobs.empty:
            row = all_jobs[all_jobs["id"] == popup_job_id]
            if not row.empty:
                log = row.iloc[0].get("failure_log")
                if not isinstance(log, str):
                    log = "No details stored. Retry the applicator to capture a log."
                _show_failure_popup(log or "No details stored. Retry the applicator to capture a log.")
        # Open Details popup if that button was clicked
        app_log_popup_id = st.session_state.get("application_log_popup_job_id")
        if app_log_popup_id is not None and not all_jobs.empty:
            row = all_jobs[all_jobs["id"] == app_log_popup_id]
            if not row.empty:
                r = row.iloc[0]
                app_log = r.get("application_log")
                apply_initial = r.get("apply_url_initial") if isinstance(r.get("apply_url_initial"), str) else None
                apply_final = r.get("apply_url_final") if isinstance(r.get("apply_url_final"), str) else None
                _show_application_log_popup(
                    app_log if isinstance(app_log, str) else "No steps recorded.",
                    job_id=int(app_log_popup_id),
                    apply_url_initial=apply_initial,
                    apply_url_final=apply_final,
                )
        # Open Job description popup if that button was clicked
        desc_popup_id = st.session_state.get("job_description_popup_id")
        if desc_popup_id is not None and not all_jobs.empty:
            row = all_jobs[all_jobs["id"] == desc_popup_id]
            if not row.empty:
                r = row.iloc[0]
                desc = r.get("description")
                _show_job_description_popup(
                    desc if isinstance(desc, str) else "No description saved for this job.",
                    job_title=str(r.get("title", "")),
                    job_url=str(r.get("url", "")),
                )
        # Open Cover letter popup if Read was clicked
        cl_popup_id = st.session_state.get("cover_letter_popup_job_id")
        if cl_popup_id is not None:
            letter_text = st.session_state.get("cover_letter_popup_text") or ""
            letter_title = st.session_state.get("cover_letter_popup_title") or ""
            letter_company = st.session_state.get("cover_letter_popup_company") or ""
            _show_cover_letter_popup(letter_text, job_title=letter_title, company=letter_company)
