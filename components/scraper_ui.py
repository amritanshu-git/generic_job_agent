import streamlit as st
import database as db
import job_ingestor
import asyncio

def render():
    head_col, refresh_col = st.columns([10, 1])
    with head_col:
        st.header("Scrape Job Boards")
        st.write("Enter a search URL (e.g., from LinkedIn Jobs or Indeed) to extract job postings into the 'Pending' queue.")
    with refresh_col:
        if st.button("🔄 Refresh", key="refresh_scraper", help="Reload this tab"):
            st.rerun()
    
    search_url = st.text_input("Job Search URL")
    
    # Open in browser link when URL is present
    if search_url and search_url.strip().startswith(("http://", "https://")):
        st.markdown(f"**[Open this URL in your browser]({search_url.strip()})** — view the page in a new tab while ingesting.")
    
    show_browser = st.checkbox("Show browser window while ingesting", value=True, help="Open a visible browser (like Applicator) so you can see the page being scraped.")
    
    if st.button("Start AI Ingestion"):
        if not search_url:
            st.warning("Please enter a valid Job URL.")
            return
            
        with st.spinner(f"AI is reading {search_url}..." + (" Browser window will open." if show_browser else "")):
            try:
                success = asyncio.run(job_ingestor.analyze_and_ingest_job(search_url, max_jobs=5, headless=not show_browser))
                if success:
                    st.toast("AI Successfully Ingested Job! Check the Applicator queue.", icon="✅")
                    st.success("Successfully added to Pending Jobs! (Max 5 per run.)")
                else:
                    st.error("AI Failed to extract job data or URL already exists. Extract another job.")
            except Exception as e:
                st.error(f"Ingestion crashed: {e}")
