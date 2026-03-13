import streamlit as st
import database as db
import pandas as pd
import config
from openai import OpenAI
import os
import json
import datetime


def _sanitize_filename_part(s, max_len=50):
    """For UserName_Profile_CoverLetter.pdf: replace spaces with underscore, remove invalid path chars."""
    if not s or not isinstance(s, str):
        return "User" if s is None else ""
    for c in r'/\:*?"<>|':
        s = s.replace(c, "")
    s = s.strip().replace(" ", "_")[:max_len]
    return s or "Profile"


def _profile_cover_letter_path(first_name: str, last_name: str, profile_name: str) -> str:
    """Return path for profile cover letter: data/resumes/UserName_ProfileName_CoverLetter.pdf"""
    first = _sanitize_filename_part(first_name)
    last = _sanitize_filename_part(last_name)
    profile = _sanitize_filename_part(profile_name)
    return os.path.join(config.RESUMES_DIR, f"{first}_{last}_{profile}_CoverLetter.pdf")


def _profile_resume_path(first_name: str, last_name: str, profile_name: str) -> str:
    """Return path for profile resume PDF: data/resumes/username_profileName.pdf (username = first_last)."""
    first = _sanitize_filename_part(first_name)
    last = _sanitize_filename_part(last_name)
    profile = _sanitize_filename_part(profile_name)
    return os.path.join(config.RESUMES_DIR, f"{first}_{last}_{profile}.pdf")


def profile_resume_path_from_data(profile_data, app_data) -> str:
    """Return profile resume path from profile_data (applicant_id, profile_name, ...) and app_data (id, first_name, last_name, ...)."""
    first = (app_data[1] if app_data and len(app_data) > 2 else (app_data[0] if app_data else "")) or ""
    last = (app_data[2] if app_data and len(app_data) > 2 else (app_data[1] if app_data and len(app_data) > 1 else "")) or ""
    profile_name = (profile_data[1] if profile_data and len(profile_data) > 1 else "") or ""
    return _profile_resume_path(first, last, profile_name)


def render():
    head_col, refresh_col = st.columns([10, 1])
    with head_col:
        st.header("Profile & Resume Management")
        st.write("Manage distinct applicant identities and tailored job profiles.")
    with refresh_col:
        if st.button("🔄 Refresh", key="refresh_profile", help="Reload profiles and applicants"):
            st.rerun()
    
    # 1. Applicant Selection
    st.subheader("1. Select or Create Applicant")
    applicants_df = db.get_all_applicants()
    
    applicant_options = {"New Applicant...": None}
    for _, row in applicants_df.iterrows():
        label = f"{row['first_name']} {row['last_name']} (ID: {row['id']})"
        applicant_options[label] = row['id']
        
    default_idx = 0
    if "active_applicant_id" in st.session_state and st.session_state["active_applicant_id"] is not None:
        target_id = st.session_state["active_applicant_id"]
        for idx, lbl in enumerate(applicant_options.keys()):
            if applicant_options[lbl] == target_id:
                default_idx = idx
                break

    selected_applicant_label = st.selectbox("Applicant identity:", list(applicant_options.keys()), index=default_idx)
    selected_applicant_id = applicant_options[selected_applicant_label]
    st.session_state["active_applicant_id"] = selected_applicant_id
    
    cur_fname, cur_lname, cur_email, cur_phone, cur_exp, cur_linkedin, cur_github = "", "", "", "", "", "", ""
    if selected_applicant_id is not None:
        row = applicants_df[applicants_df['id'] == selected_applicant_id].iloc[0]
        cur_fname, cur_lname, cur_email, cur_phone = row['first_name'], row['last_name'], row['email'], row['phone']
        cur_linkedin = row.get('linkedin_url', '')
        cur_github = row.get('github_url', '')
        cur_exp = str(row['total_experience']) if pd.notna(row['total_experience']) else ""

    st.write("**Auto-fill details from a Master Resume (Optional)**")
    base_resume = st.file_uploader("Upload Master Resume to auto-fill details (PDF)", type="pdf", key="base_resume")
    if base_resume and st.button("Extract & Auto-Fill Applicant"):
        openai_key = os.getenv("OPENAI_API_KEY")
        openai_model = config.OPENAI_MODEL
        if not openai_key or openai_key == "your_api_key_here":
            st.error("Please add your OpenAI API Key to the `.env` file.")
        else:
            with st.spinner("Extracting applicant details..."):
                try:
                    import pymupdf4llm
                    with open("_tmp.pdf", "wb") as f:
                        base_resume.seek(0)
                        f.write(base_resume.read())
                    resume_text = pymupdf4llm.to_markdown("_tmp.pdf")
                    
                    client = OpenAI(api_key=openai_key)
                    prompt = f"""
                    You are extracting core applicant details from a resume.
                    Extract the following and return strictly as JSON:
                    - first_name (string)
                    - last_name (string)
                    - email (string)
                    - phone (string)
                    - total_experience_years (string, e.g. '5', '10+')
                    
                    Resume Text:
                    {resume_text[:config.LLM_MAX_TOKENS]}
                    """
                    response = client.chat.completions.create(
                        model=openai_model,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system", "content": "You are a specialized parser returning valid JSON."},
                            {"role": "user", "content": prompt}
                        ]
                    )
                    
                    parsed_data = json.loads(response.choices[0].message.content)
                    nf = parsed_data.get("first_name", cur_fname)
                    nl = parsed_data.get("last_name", cur_lname)
                    ne = parsed_data.get("email", cur_email)
                    np = parsed_data.get("phone", cur_phone)
                    nx = str(parsed_data.get("total_experience_years", cur_exp))
                    
                    if nf and nl:
                        target_id = selected_applicant_id
                        if target_id is None and ne:
                            existing_id = db.get_applicant_by_email(ne.strip())
                            if existing_id:
                                target_id = existing_id
                                
                        new_id = db.add_or_update_applicant(nf.strip(), nl.strip(), ne.strip(), np.strip(), nx.strip(), applicant_id=target_id)
                        
                        # Save the PDF to disk for this applicant
                        os.makedirs(config.RESUMES_DIR, exist_ok=True)
                        with open(os.path.join(config.RESUMES_DIR, f"{new_id}_master.pdf"), "wb") as f:
                            base_resume.seek(0)
                            f.write(base_resume.read())
                            
                        st.session_state["active_applicant_id"] = new_id
                        st.toast("Extracted and saved applicant details!", icon="🎉")
                        st.rerun()
                    else:
                        st.error("Could not find a First and Last name in the resume.")
                except Exception as e:
                    st.error(f"Error extracting details: {e}")
                    
    with st.form("applicant_form"):
        col1, col2 = st.columns(2)
        fname = col1.text_input("First Name", value=cur_fname)
        lname = col2.text_input("Last Name", value=cur_lname)
        email = col1.text_input("Email", value=cur_email)
        phone = col2.text_input("Phone", value=cur_phone)
        
        col3, col4 = st.columns(2)
        linkedin = col3.text_input("LinkedIn Profile URL", value=cur_linkedin)
        github = col4.text_input("GitHub Profile URL", value=cur_github)
        
        submitted = st.form_submit_button("Save Applicant info")
        if submitted:
            if not fname or not lname:
                st.error("First and Last name are required.")
            else:
                target_id = selected_applicant_id
                if target_id is None and email:
                    existing_id = db.get_applicant_by_email(email.strip())
                    if existing_id:
                        target_id = existing_id
                        
                new_id = db.add_or_update_applicant(fname.strip(), lname.strip(), email.strip(), phone.strip(), cur_exp, linkedin.strip(), github.strip(), applicant_id=target_id)
                st.session_state["active_applicant_id"] = new_id
                st.toast("Applicant details saved!", icon="💾")
                st.rerun()

    if selected_applicant_id is not None:
        st.divider()
        st.subheader("Application info (for job forms)")
        st.caption("Default answers for fields the applicator often sees (e.g. Salary expectations, Work authorization, Address, Willing to relocate). If a form asks for something not listed here, the agent will fail with \"Needs info: [field]\" — add that field below and Retry the job.")
        defaults = db.get_application_defaults(selected_applicant_id)
        if defaults:
            for key, val in list(defaults.items()):
                col1, col2, col3 = st.columns([1.5, 1.5, 0.2])
                with col1:
                    st.text(key)
                with col2:
                    st.text(val)
                with col3:
                    if st.button("🗑️", key=f"del_def_{key}_{selected_applicant_id}", help="Remove"):
                        db.delete_application_default(selected_applicant_id, key)
                        st.rerun()
        else:
            st.info("No default answers yet. Add common form fields below so the applicator can fill them.")
        with st.form("app_defaults_form"):
            new_key = st.text_input("Field name (e.g. Salary expectations, Work authorization)", placeholder="e.g. Salary expectations")
            new_val = st.text_input("Value to use", placeholder="e.g. Market rate / Negotiable")
            if st.form_submit_button("Add default answer"):
                if new_key and new_val:
                    db.set_application_default(selected_applicant_id, new_key.strip(), new_val.strip())
                    st.toast("Added. It will be used when the applicator fills forms.", icon="✅")
                    st.rerun()
                else:
                    st.error("Field name and value are required.")

        st.divider()
        st.subheader(f"Master Experience History for {cur_fname}")
        st.write("Jobs added here can be used as a source of truth for all tailored Job Profiles.")
        
        # Display existing applicant-level history
        try:
            row = applicants_df[applicants_df['id'] == selected_applicant_id].iloc[0]
            raw_json = row.get('employment_history_json', '[]')
            history = json.loads(raw_json) if pd.notna(raw_json) else []
            if history:
                for job in history:
                    st.write(f"- **{job.get('title', 'Unknown Title')}** at {job.get('company', 'Unknown Company')} ({job.get('start_date', '')} - {job.get('end_date', '')})")
            else:
                st.info("No master experience recorded yet.")
        except Exception as e:
            st.warning("Could not parse existing master history.")
            
        with st.expander("➕ Add Manual Experience"):
            with st.form("manual_exp_form_master"):
                c1, c2 = st.columns(2)
                m_company = c1.text_input("Company Name")
                m_title = c2.text_input("Job Title")
                
                c3, c4 = st.columns(2)
                m_start = c3.date_input("Start Date", value=datetime.date.today())
                m_end = c4.date_input("End Date (ignored if current)", value=datetime.date.today())
                m_is_current = st.checkbox("I currently work here", value=False)
                
                if st.form_submit_button("Save Experience to Applicant"):
                    if not m_company or not m_title:
                        st.error("Company and Title are required.")
                    else:
                        start_str = m_start.strftime("%b %Y")
                        end_str = "Present" if m_is_current else m_end.strftime("%b %Y")
                        db.append_employment_history(selected_applicant_id, m_company.strip(), m_title.strip(), start_str, end_str)
                        st.toast("Master experience added manually!", icon="✅")
                        st.rerun()

    # 2. Profile Management requires a saved applicant
    if selected_applicant_id is not None:
        st.divider()
        st.subheader(f"2. Job Profiles for {cur_fname}")

        st.write("---")
        with st.form("new_profile_form"):
            new_profile_name = st.text_input("Profile Role (e.g. 'Frontend Engineer', 'AI Dev')")
            uploaded_resume = st.file_uploader("Upload Tailored Resume (PDF)", type="pdf")
            uploaded_cover_letter = st.file_uploader("Upload Cover Letter (PDF, optional)", type="pdf", key="new_profile_cover_letter")
            submit_profile = st.form_submit_button("Parse & Save Profile")
            
            if submit_profile:
                if not new_profile_name:
                    st.error("Please specify a profile role.")
                elif not uploaded_resume:
                    st.error("Please upload a resume for this profile.")
                else:
                    openai_key = os.getenv("OPENAI_API_KEY")
                    openai_model = config.OPENAI_MODEL
                    
                    if not openai_key or openai_key == "your_api_key_here":
                        st.error("Please add your OpenAI API Key to the `.env` file.")
                    else:
                        with st.spinner("Extracting detailed resume data..."):
                            try:
                                import pymupdf4llm
                                with open("_tmp.pdf", "wb") as f:
                                    uploaded_resume.seek(0)
                                    f.write(uploaded_resume.read())
                                resume_text = pymupdf4llm.to_markdown("_tmp.pdf")
                                
                                client = OpenAI(api_key=openai_key)
                                prompt = f"""
                                You are evaluating a resume for a '{new_profile_name}' role.
                                Extract the structured employment history and skills. 
                                Return strictly as a JSON object with the following schema:
                                - years_of_experience_for_role (string)
                                - skills (array of strings)
                                - employment_history (array of objects, each containing:
                                    - company (string)
                                    - title (string)
                                    - start_date (string, e.g. 'Jan 2020')
                                    - end_date (string, 'Present' if current)
                                    - description (string, bullet points joined by newlines)
                                )
                                
                                Resume Text:
                                {resume_text[:config.LLM_MAX_TOKENS]}
                                """
                                
                                response = client.chat.completions.create(
                                    model=openai_model,
                                    response_format={"type": "json_object"},
                                    messages=[
                                        {"role": "system", "content": "You are a specialized parser returning valid JSON."},
                                        {"role": "user", "content": prompt}
                                    ]
                                )
                                
                                result_text = response.choices[0].message.content
                                parsed_data = json.loads(result_text)
                                
                                years_exp = str(parsed_data.get("years_of_experience_for_role", "Unknown"))
                                history_json = json.dumps(parsed_data.get("employment_history", []))
                                skills_json = json.dumps(parsed_data.get("skills", []))
                                
                                new_prof_id = db.add_or_update_profile(selected_applicant_id, new_profile_name, years_exp, resume_text, employment_history_json=history_json, skills_json=skills_json)
                                
                                os.makedirs(config.RESUMES_DIR, exist_ok=True)
                                app_row = applicants_df[applicants_df["id"] == selected_applicant_id].iloc[0]
                                resume_path = _profile_resume_path(
                                    str(app_row.get("first_name", "")),
                                    str(app_row.get("last_name", "")),
                                    new_profile_name.strip(),
                                )
                                with open(resume_path, "wb") as f:
                                    uploaded_resume.seek(0)
                                    f.write(uploaded_resume.read())
                                if uploaded_cover_letter:
                                    app_row = applicants_df[applicants_df["id"] == selected_applicant_id].iloc[0]
                                    cl_path = _profile_cover_letter_path(
                                        str(app_row.get("first_name", "")),
                                        str(app_row.get("last_name", "")),
                                        new_profile_name.strip(),
                                    )
                                    with open(cl_path, "wb") as f:
                                        uploaded_cover_letter.seek(0)
                                        f.write(uploaded_cover_letter.read())
                                    
                                st.toast(f"Successfully created '{new_profile_name}' profile!", icon="📑")
                                st.rerun()
                                
                            except Exception as e:
                                st.error(f"Error parsing tailored resume: {e}")

        # Display existing profiles 
        st.write("---")
        profiles_df = db.get_profiles_for_applicant(selected_applicant_id)
        if not profiles_df.empty:
            for _, profile in profiles_df.iterrows():
                with st.expander(f"Profile: {profile['profile_name']} ({profile['years_of_experience']} exp)"):
                    st.write("**Extracted Skills:**")
                    try:
                        skills = json.loads(profile.get('skills_json', '[]'))
                        if skills:
                            st.write(", ".join(skills))
                        else:
                            st.write("None extracted.")
                    except:
                        st.write("Error parsing skills.")
                        
                    st.write("**Employment History:**")
                    try:
                        history = json.loads(profile.get('employment_history_json', '[]'))
                        if history:
                            for job in history:
                                st.write(f"- **{job.get('title', 'Unknown Title')}** at {job.get('company', 'Unknown Company')} ({job.get('start_date', '')} - {job.get('end_date', '')})")
                        else:
                            st.write("No detailed history extracted.")
                    except:
                        st.write("Error parsing history.")
                    
                    st.divider()
                    col1, col2 = st.columns([2, 1])
                    
                    with col1:
                        # Rename Profile
                        new_name = st.text_input("Rename Profile", value=profile['profile_name'], key=f"rename_{profile['id']}")
                        if st.button("Update Name", key=f"btn_rename_{profile['id']}"):
                            if new_name and new_name != profile['profile_name']:
                                db.update_profile_name(profile['id'], new_name.strip())
                                st.toast(f"Profile renamed to {new_name}!", icon="🏷️")
                                st.rerun()
                                
                    with col2:
                        # Download Original Parsed Text
                        st.write("📄 **Raw Text**")
                        
                        full_prof = db.get_profile_by_id(profile['id'])
                        if full_prof and full_prof[5]:
                            st.download_button(
                                label="Download Resume Text",
                                data=full_prof[5],
                                file_name=f"{profile['profile_name'].replace(' ', '_')}_resume.txt",
                                mime="text/plain",
                                key=f"dl_{profile['id']}"
                            )
                        else:
                            st.info("No raw text available.")
                            
                    # Cover letter (per profile): UserName_Profile_CoverLetter.pdf
                    app_row = applicants_df[applicants_df["id"] == selected_applicant_id].iloc[0]
                    cl_path = _profile_cover_letter_path(
                        str(app_row.get("first_name", "")),
                        str(app_row.get("last_name", "")),
                        str(profile.get("profile_name", "")),
                    )
                    st.write("**Cover Letter**")
                    if os.path.exists(cl_path):
                        with open(cl_path, "rb") as f:
                            st.download_button("📥 Download Cover Letter", f.read(), os.path.basename(cl_path), "application/pdf", key=f"dl_cl_{profile['id']}")
                    else:
                        st.caption("No cover letter uploaded for this profile.")
                    cover_letter_upload = st.file_uploader("Upload / replace cover letter (PDF)", type="pdf", key=f"cl_upload_{profile['id']}")
                    if cover_letter_upload and st.button("Save Cover Letter", key=f"save_cl_{profile['id']}"):
                        os.makedirs(config.RESUMES_DIR, exist_ok=True)
                        with open(cl_path, "wb") as f:
                            cover_letter_upload.seek(0)
                            f.write(cover_letter_upload.read())
                        st.toast("Cover letter saved.")
                        st.rerun()
                    st.divider()
                    with col2:
                        if st.button("🗑️ Delete Profile", key=f"del_prof_{profile['id']}", type="primary"):
                            db.delete_profile(profile['id'])
                            st.toast(f"Profile deleted!", icon="🗑️")
                            st.rerun()
        else:
            st.info("No job profiles created yet.")
