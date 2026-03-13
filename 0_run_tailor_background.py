"""
Standalone script: find jobs in DB that need tailored/enhanced resume (and cover letter), create them.
Run this separately from the Streamlit app (e.g. in another terminal or as a scheduled task).
By default runs in a loop: check for jobs every 5 minutes. Set TAILOR_RUN_ONCE=1 to run once and exit.
"""
import math
import os
import sys
import time
from dotenv import load_dotenv

load_dotenv()

# Project root
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import database as db
from components.tailor_worker import generate_tailored_and_enhanced, generate_cover_letter


def _first_profile_id():
    """Return the first available profile id, or None."""
    applicants_df = db.get_all_applicants()
    if applicants_df is None or applicants_df.empty:
        return None
    for _, app_row in applicants_df.iterrows():
        app_id = app_row["id"]
        prof_df = db.get_profiles_for_applicant(app_id)
        if prof_df is not None and not prof_df.empty:
            return int(prof_df.iloc[0]["id"])
    return None


def main():
    jobs_df = db.get_jobs_by_status(None)
    if jobs_df is None or jobs_df.empty:
        print("No jobs in queue.")
        return 0
    status_col = "status"
    tailored_col = "tailored_resume_text"
    skip_statuses = {str(db.JobStatus.CANCELLED).strip(), "Cancelled", str(db.JobStatus.REMOVED).strip(), "Removed"}
    default_prof_id = _first_profile_id()
    total = len(jobs_df)
    print(f"Total jobs: {total}. Checking all for missing tailor/enhanced (status ignored).")
    if default_prof_id is not None:
        print(f"Default profile id {default_prof_id} will be assigned to jobs with no profile.")
    count = 0
    for _, row in jobs_df.iterrows():
        row_status = str(row.get(status_col) or "").strip()
        if row_status in skip_statuses:
            continue
        job_id = row["id"]
        raw_prof = row.get("target_profile_id")
        # Normalize: None or pandas NaN means no profile assigned
        if raw_prof is None or (isinstance(raw_prof, float) and math.isnan(raw_prof)):
            prof_id = None
        else:
            try:
                prof_id = int(raw_prof)
            except (TypeError, ValueError):
                prof_id = None
        if prof_id is None:
            if default_prof_id is None:
                print(f"Job {job_id}: skip (no profile assigned and no default profile in DB)")
                continue
            prof_id = default_prof_id
            prof = db.get_profile_by_id(prof_id)
            if not prof:
                print(f"Job {job_id}: skip (default profile {prof_id} not found)")
                continue
            base_resume = (prof[5] or "").strip()
            db.update_job_profile_and_resume(
                job_id, prof_id, base_resume, db.JobStatus.APPROVED_NEEDS_TAILORING,
                enhanced_resume_text=None, selected_resume_version="original"
            )
            print(f"Job {job_id}: assigned default profile {prof_id}.")
        else:
            prof = db.get_profile_by_id(prof_id)
        existing = (row.get(tailored_col) or "").strip()
        if len(existing) >= 50:
            print(f"Job {job_id}: skip (already has tailored text, len={len(existing)})")
            continue
        if not prof:
            print(f"Job {job_id}: skip (profile id {prof_id} not found)")
            continue
        base_resume = (prof[5] or "").strip()
        job_desc = (row.get("description") or "").strip()
        if len(base_resume) < 50:
            print(f"Job {job_id}: skip (profile resume too short: {len(base_resume)} chars)")
            continue
        if len(job_desc) < 50:
            print(f"Job {job_id}: skip (job description too short: {len(job_desc)} chars — add description in app)")
            continue
        job_title = str(row.get("title") or "")
        company = str(row.get("company") or "")
        print(f"Job {job_id}: generating tailor & enhanced...")
        try:
            generate_tailored_and_enhanced(job_id, int(prof_id), base_resume, job_desc, job_title, company)
            generate_cover_letter(job_id, int(prof_id), job_desc, job_title, company, base_resume)
            db.update_job_status(job_id, db.JobStatus.READY_TO_APPLY)
            count += 1
            print(f"Job {job_id}: done. Status set to Ready to Apply.")
        except Exception as e:
            print(f"Job {job_id}: error - {e}")
    print(f"Created tailor/enhanced for {count} job(s).")
    return count


if __name__ == "__main__":
    run_once = os.getenv("TAILOR_RUN_ONCE", "").strip().lower() in ("1", "true", "yes")
    interval_sec = max(60, int(os.getenv("TAILOR_POLL_INTERVAL_SEC", "300")))  # default 5 min, minimum 1 min

    if run_once:
        main()
    else:
        print(f"Tailor background: checking for jobs. If none, will re-check every {interval_sec // 60} minute(s). Press Ctrl+C to stop.")
        while True:
            count = main()
            if count:
                print("Checking again for more jobs...")
            else:
                print(f"No jobs. Next check in {interval_sec // 60} minute(s)...")
                time.sleep(interval_sec)
