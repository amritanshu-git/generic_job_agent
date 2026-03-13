"""
Dice apply queue: runs the applicator bot on jobs marked Ready to Apply with portal Dice.
Uses the same apply_to_job() from agent_applicator (which clicks Easy Apply on Dice then fills the form).
"""
import asyncio
import math
import os
import traceback
import pandas as pd
import database as db
import config
from agent_applicator import apply_to_job


async def run_dice_apply_queue():
    """Pulls Dice jobs ready to apply and processes them sequentially."""
    dice_val = db.PortalType.DICE.value
    conn = db.sqlite3.connect(db.DB_PATH)
    ready_df = pd.read_sql_query(
        "SELECT * FROM jobs WHERE status IN (?, ?) AND (portal_type = ? OR (portal_type IS NULL AND url LIKE '%dice%')) ORDER BY date_added ASC",
        conn,
        params=(db.JobStatus.READY_TO_APPLY, db.JobStatus.READY_TO_APPLY_ORIGINAL_PDF, dice_val),
    )
    conn.close()

    if not ready_df.empty and "portal_type" in ready_df.columns:
        ready_df = ready_df.copy()
        mask = ready_df["portal_type"].isna() & ready_df["url"].str.lower().str.contains("dice", na=False)
        ready_df.loc[mask, "portal_type"] = dice_val

    if ready_df.empty:
        print(f"No jobs currently marked as 'Ready to Apply' with portal {dice_val}.")
        print("")
        print("To apply to Dice jobs:")
        print("  1. In the app, use Run Dice to grab jobs, then in Applicator assign a profile and set status to Ready to Apply.")
        print("  2. Then run this script again.")
        return False

    max_per_run = config.DICE_MAX_JOBS_APPLY
    jobs_to_run = ready_df.head(max_per_run)
    if len(ready_df) > max_per_run:
        print(f"Limiting to {max_per_run} job(s) this run ({len(ready_df)} queued). Run again later for the rest.")
    print(f"Found {len(jobs_to_run)} Dice job(s) to apply. Edge will open in a moment...")

    for idx, job in jobs_to_run.iterrows():
        job_id = job["id"]
        url = job["url"]
        raw_prof = job.get("target_profile_id")
        if raw_prof is None or (isinstance(raw_prof, float) and math.isnan(raw_prof)):
            profile_id = None
        else:
            try:
                profile_id = int(raw_prof)
            except (TypeError, ValueError):
                profile_id = None
        if profile_id is None:
            print(f"SKIP job {job_id}: no profile assigned. In the app, assign a profile and set Ready to Apply.")
            db.update_job_status(job_id, db.JobStatus.FAILED_NO_PROFILE, "Job had no profile assigned.")
            continue
        selected_version = job.get("selected_resume_version") or "original"

        if selected_version == "enhanced":
            text_to_use = job.get("enhanced_resume_text") or job.get("tailored_resume_text") or ""
        elif selected_version == "tailored":
            text_to_use = job.get("tailored_resume_text") or ""
        else:
            prof_data = db.get_profile_by_id(profile_id)
            text_to_use = prof_data[5] if prof_data else ""

        portal_type = job.get("portal_type") or db.get_portal_from_url(url) or db.PortalType.DICE.value
        job_company = (job.get("company") or "").strip()
        job_title = (job.get("title") or "").strip()
        cl_path = job.get("cover_letter_path")
        if cl_path and not os.path.exists(cl_path):
            cl_path = None
        if not cl_path and os.path.exists(os.path.join(config.COVER_LETTERS_DIR, f"{job_id}.pdf")):
            cl_path = os.path.join(config.COVER_LETTERS_DIR, f"{job_id}.pdf")
        print(f"\n>>> Opening Edge for Dice job {job_id}: {job_title} at {job_company} <<<\n")
        try:
            await apply_to_job(job_id, url, profile_id, text_to_use, selected_version, portal_type, job_company=job_company, job_title=job_title, cover_letter_path=cl_path)
        except Exception as e:
            print(f"Job {job_id} failed with error: {e}")
            print(traceback.format_exc())
            db.update_job_status(job_id, db.JobStatus.FAILED, traceback.format_exc())
        await asyncio.sleep(config.APPLY_SLEEP_BETWEEN_JOBS_SEC)
    return True
