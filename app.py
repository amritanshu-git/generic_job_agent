import streamlit as st
import os
from dotenv import load_dotenv

# Load modular components (Scraper removed — use Apply from Portal to grab jobs)
from components import dashboard, job_queue, profile_settings, portal_apply, data_cleanup
import database as db

load_dotenv()

st.set_page_config(page_title="Generic Job Applicant", layout="wide")

# Maximize content: hide Streamlit header/footer/menu, reduce padding
st.markdown("""
<style>
    /* Hide header bar, footer, and deploy/menu */
    [data-testid="stHeader"] { display: none !important; }
    header { display: none !important; }
    #MainMenu { visibility: hidden; }
    footer { visibility: hidden; }
    /* Tighten main content area */
    .block-container { padding-top: 0.5rem !important; padding-bottom: 0.5rem !important; max-width: 100%; }
    /* Main app title: 10% larger */
    .compact-title { font-size: 1.21rem; font-weight: 600; margin: 0 0 0.25rem 0; }
    /* Smaller section headers and subheadings (Dashboard, Job Queue & Tailoring, etc.) */
    .stMarkdown h2, .block-container h2 { font-size: 1.15rem !important; font-weight: 600; margin: 0.5rem 0 0.25rem 0 !important; }
    .stMarkdown h3, .block-container h3 { font-size: 1rem !important; font-weight: 600; margin: 0.35rem 0 0.2rem 0 !important; }
</style>
""", unsafe_allow_html=True)

st.markdown('<p class="compact-title">Automated Job Applicant</p>', unsafe_allow_html=True)

# --- Navigation: only render the selected tab (keeps Apply from Portal / Profile Settings fast)
TAB_OPTIONS = ["📊 Dashboard", "🚀 Applicator", "🌐 Apply from Portal", "🔧 Profile Settings"]
current = st.radio("Tabs", TAB_OPTIONS, key="tab_radio", horizontal=True, label_visibility="collapsed")

# Always-visible: Delete everything / Clear data folder (same on every tab)
ax1, ax2, ax3 = st.columns([1, 1, 4])
with ax1:
    if st.button("Delete everything", key="app_delete_everything", type="primary"):
        n = db.delete_all_jobs()
        data_cleanup.clear_data_except_profile_linked()
        st.toast(f"Deleted {n} job(s). Everything cleared.")
        st.rerun()
with ax2:
    if st.button("Clear data folder", key="app_clear_data_folder"):
        deleted, _ = data_cleanup.clear_data_except_profile_linked()
        st.toast(f"Cleared data folder: {deleted} file(s) removed.")
        st.rerun()

st.divider()
if current == TAB_OPTIONS[0]:
    dashboard.render()
elif current == TAB_OPTIONS[1]:
    job_queue.render()
elif current == TAB_OPTIONS[2]:
    portal_apply.render()
else:
    profile_settings.render()
