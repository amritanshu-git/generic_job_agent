import streamlit as st
import subprocess
import sys
import os
import config

def render():
    head_col, refresh_col = st.columns([10, 1])
    with head_col:
        st.header("Apply from Portal")
        st.write("Run the bot in your **Edge** browser. You stay logged in; the bot searches and applies to Easy Apply jobs. All activity is visible in Edge.")
    with refresh_col:
        if st.button("🔄 Refresh", key="refresh_portal", help="Reload this tab"):
            st.rerun()

    st.subheader("Dice")
    st.caption("Search by job title (e.g. **AI engineer**), location **Bay Area** by default. Grabs new jobs and saves them to the Applicator queue (no applying yet). Use the same Edge window as the applicator.")
    st.markdown("""
**Before clicking:**
1. Start Edge with remote debugging: run **`1_start_edge_for_bot.bat`** and wait until Edge is open.
2. Log in to [Dice](https://www.dice.com/) in that Edge window if you haven’t already.
3. Set **Job title** and filters below (optional), then click **Get Dice Jobs**. A terminal will open; Edge will show the search and job pages. New jobs are saved to the Applicator tab (Pending). Tailor and apply from there.
    """)
    # Job title search + dropdowns + Get Dice Jobs + Apply to Dice in one row; limit dropdown width to 200px
    st.markdown("""<style>div[data-testid="stSelectbox"] { max-width: 200px !important; }</style>""", unsafe_allow_html=True)
    search_col, max_col, filter_col1, filter_col2, filter_col3, filter_col4, btn_col1, btn_col2 = st.columns([1.2, 0.5, 0.5, 0.6, 0.6, 0.6, 1, 1])
    with search_col:
        dice_job_title = st.text_input("Job title", value="", key="dice_job_title", placeholder="e.g. AI engineer, Software Developer", help="Search Dice by this job title. Leave empty for default (AI engineer).")
    with max_col:
        dice_max_jobs_options = [5, 10, 50, 100, 500]
        dice_max_jobs = st.selectbox("Jobs to import", dice_max_jobs_options, index=4, key="dice_max_jobs", help="How many jobs to fetch from Dice search results")
    with filter_col1:
        dice_posted_date = st.selectbox("Posted date", ["Today", "No preference"], index=0, key="dice_posted_date", help="Today = only jobs posted today. No preference = no date filter.")
    with filter_col2:
        dice_easy_apply = st.selectbox("Easy Apply", ["Yes", "No"], index=0, key="dice_easy_apply", help="Filter to jobs with Easy Apply only (Yes) or all jobs (No)")
    with filter_col3:
        dice_work_type = st.selectbox("Work type", ["Any", "Remote", "Hybrid", "On-site"], index=0, key="dice_work_type", help="Filter by work arrangement: Remote, Hybrid, or On-site")
    with filter_col4:
        dice_willing_sponsor = st.checkbox("Willing to sponsor", value=False, key="dice_willing_sponsor", help="Filter to employers willing to sponsor (e.g. visa)")
    with btn_col1:
        get_dice_clicked = st.button("🎲 Get Dice Jobs", key="run_dice", type="primary", help="Open Edge, search Dice with selected filters, grab jobs to Applicator (Pending)")
    with btn_col2:
        apply_dice_clicked = st.button("📤 Apply to Dice", key="apply_dice", help="Run the Dice apply script for queued Dice jobs")
    if get_dice_clicked:
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        run_dice_path = os.path.join(script_dir, "run_dice.py")
        if not os.path.exists(run_dice_path):
            st.error("run_dice.py not found. It should be in the project root.")
            return
        env = os.environ.copy()
        env["DICE_MAX_JOBS"] = str(dice_max_jobs)
        env["DICE_POSTED_DATE"] = "today" if (dice_posted_date == "Today") else "all"
        env["DICE_EASY_APPLY"] = "yes" if dice_easy_apply == "Yes" else "no"
        env["DICE_WORK_TYPE"] = dice_work_type.lower().replace("-", "")  # any, remote, hybrid, onsite
        env["DICE_WILLING_SPONSOR"] = "1" if dice_willing_sponsor else "0"
        env["DICE_SEARCH_QUERY"] = (dice_job_title or "AI engineer").strip()
        try:
            if sys.platform == "win32":
                subprocess.Popen(
                    [sys.executable, run_dice_path],
                    cwd=script_dir,
                    env=env,
                    creationflags=subprocess.CREATE_NEW_CONSOLE,
                )
            else:
                subprocess.Popen([sys.executable, run_dice_path], cwd=script_dir, env=env)
            search_browser = "Chrome" if config.DICE_SEARCH_CDP_URL else "Edge"
            st.success(f"Dice bot started with your filters. Check the new terminal and your {search_browser} window. Jobs will be saved to the Applicator (Pending).")
        except Exception as e:
            st.error(f"Could not start Dice bot: {e}")

    if apply_dice_clicked:
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        run_dice_apply_path = os.path.join(script_dir, "run_dice_apply.py")
        if not os.path.exists(run_dice_apply_path):
            st.error("run_dice_apply.py not found. It should be in the project root.")
        else:
            try:
                if sys.platform == "win32":
                    subprocess.Popen(
                        [sys.executable, run_dice_apply_path],
                        cwd=script_dir,
                        creationflags=subprocess.CREATE_NEW_CONSOLE,
                    )
                else:
                    subprocess.Popen([sys.executable, run_dice_apply_path], cwd=script_dir)
                st.success("Dice apply bot started. Check the new terminal and Edge. Jobs marked Ready to Apply (Dice) will be applied in order.")
            except Exception as e:
                st.error(f"Could not start Dice apply bot: {e}")
