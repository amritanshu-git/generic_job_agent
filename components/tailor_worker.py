"""
Standalone tailor/enhanced and cover letter generation. No Streamlit.
Used by 0_run_tailor_background.py and by job_queue for Re-create button.
"""
import os
import re
import tempfile
import database as db
import config
from openai import OpenAI
from components.pdf_utils import generate_pdf_from_markdown


def _sanitize_filename_part(s: str, max_len: int = 50) -> str:
    if not s or not isinstance(s, str):
        return "User" if s is None else ""
    for c in r'/\:*?"<>|':
        s = s.replace(c, "")
    s = s.strip().replace(" ", "_")[:max_len]
    return s or "User"


def tailored_resume_path(job_id: int, profile_id: int, kind: str, _profile_data=None, _applicant_data=None) -> str:
    """Path for tailored (kind='tailored') or enhanced (kind='enhanced') resume PDF."""
    if not profile_id:
        return os.path.join(config.RESUMES_DIR, f"{job_id}_tailored.pdf" if kind == "tailored" else f"{job_id}_enhanced.pdf")
    profile = _profile_data if _profile_data is not None else db.get_profile_by_id(profile_id)
    if not profile:
        return os.path.join(config.RESUMES_DIR, f"{job_id}_tailored.pdf" if kind == "tailored" else f"{job_id}_enhanced.pdf")
    applicant_id, profile_name = profile[0], (profile[1] or "Profile")
    applicant = _applicant_data if _applicant_data is not None else (db.get_applicant_by_id(applicant_id) if applicant_id else None)
    first = _sanitize_filename_part(applicant[0] if applicant else "User")
    last = _sanitize_filename_part(applicant[1] if applicant else "")
    profile_safe = _sanitize_filename_part(profile_name)
    suffix = "T" if kind == "tailored" else "TE"
    return os.path.join(config.RESUMES_DIR, f"{first}_{last}_{profile_safe}_{suffix}_{job_id}.pdf")


def clean_llm_markdown(text: str) -> str:
    """Strip markdown code fences and normalize whitespace."""
    if not text or not isinstance(text, str):
        return text
    text = re.sub(r"^\s*```(?:markdown)?\s*\n?", "", text)
    text = re.sub(r"\n?```\s*$", "", text)
    text = text.strip()
    text = re.sub(r"^\n{2,}", "\n", text)
    return text


def compute_resume_match_pct(job_description: str, resume_text: str) -> float:
    """Return 0-100 match score via OpenAI."""
    if not (job_description and resume_text) or len(resume_text.strip()) < 50:
        return 0.0
    try:
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        model = config.OPENAI_MODEL
        prompt = f"""Rate how well this resume matches this job description. Reply with ONLY a single number from 0 to 100 (no explanation).
Job description (excerpt):
{str(job_description)[:2500]}

Resume (excerpt):
{str(resume_text)[:2500]}

Reply with one integer, e.g. 75"""
        r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}])
        text = (r.choices[0].message.content or "").strip()
        digits = re.sub(r"[^0-9]", "", text)
        if not digits:
            return 0.0
        num = int(digits[:3]) if len(digits) >= 3 else int(digits)
        return float(max(0, min(100, num)))
    except Exception:
        return 0.0


def generate_tailored_and_enhanced(job_id: int, profile_id: int, base_resume: str, job_desc: str, title: str, company: str) -> None:
    """Generate tailored and enhanced resume text, PDFs, and match %. No-op if missing API key or inputs."""
    if not (base_resume and job_desc and len(base_resume.strip()) >= 50):
        return
    openai_key = os.getenv("OPENAI_API_KEY")
    openai_model = config.OPENAI_MODEL
    if not openai_key:
        print(f"Tailor: skipping job {job_id} (OPENAI_API_KEY not set)")
        return
    client = OpenAI(api_key=openai_key)
    job_desc_trim = job_desc[:config.JOB_DESC_TRIM_LEN]
    # Compute and store original resume match % (once tailor run starts)
    try:
        pct_orig = compute_resume_match_pct(job_desc_trim, base_resume)
        db.update_job_resume_match_pct(job_id, float(pct_orig), "original")
    except Exception:
        pass
    prompt_tailor = f"""Rewrite this resume to match the job requirements by ~90%. Do NOT delete URLs, contact, certs, education. Only alter Experience/Summary to align with the job. Double newlines before bullets. 1-2 pages. Return ONLY markdown.
Job ({title} at {company}):
{job_desc_trim}

Base Resume:
{base_resume}"""
    try:
        response = client.chat.completions.create(model=openai_model, messages=[{"role": "user", "content": prompt_tailor}])
        new_text = clean_llm_markdown(response.choices[0].message.content)
    except Exception as e:
        print(f"Tailor: job {job_id} tailored step failed: {e}")
        return
    db.update_job_profile_and_resume(job_id, profile_id, new_text, db.JobStatus.APPROVED_NEEDS_TAILORING, enhanced_resume_text="", selected_resume_version="tailored")
    try:
        pct_t = compute_resume_match_pct(job_desc_trim, new_text)
        db.update_job_resume_match_pct(job_id, float(pct_t), "tailored")
    except Exception:
        pass
    os.makedirs(config.RESUMES_DIR, exist_ok=True)
    fd_t, tmp_md_t = tempfile.mkstemp(suffix=".md")
    try:
        with os.fdopen(fd_t, "w", encoding="utf-8") as tf:
            tf.write(new_text)
        generate_pdf_from_markdown(tmp_md_t, tailored_resume_path(job_id, profile_id, "tailored"))
    finally:
        if os.path.exists(tmp_md_t):
            os.remove(tmp_md_t)
    prompt_enh = f"Format this resume (structure, spacing, bullets). Do NOT change content or meaning. Return ONLY markdown.\n\n{new_text}"
    try:
        response_enh = client.chat.completions.create(model=openai_model, messages=[{"role": "user", "content": prompt_enh}])
        new_enh_text = clean_llm_markdown(response_enh.choices[0].message.content)
    except Exception as e:
        print(f"Tailor: job {job_id} enhanced step failed: {e}")
        return
    db.update_job_profile_and_resume(job_id, profile_id, new_text, db.JobStatus.APPROVED_NEEDS_TAILORING, enhanced_resume_text=new_enh_text, selected_resume_version="enhanced")
    try:
        pct_e = compute_resume_match_pct(job_desc_trim, new_enh_text)
        db.update_job_resume_match_pct(job_id, float(pct_e), "enhanced")
    except Exception:
        pass
    fd_e, tmp_md_e = tempfile.mkstemp(suffix=".md")
    try:
        with os.fdopen(fd_e, "w", encoding="utf-8") as tf:
            tf.write(new_enh_text)
        generate_pdf_from_markdown(tmp_md_e, tailored_resume_path(job_id, profile_id, "enhanced"))
    finally:
        if os.path.exists(tmp_md_e):
            os.remove(tmp_md_e)


def _cover_letter_path(job_id: int) -> str:
    return os.path.join(config.COVER_LETTERS_DIR, f"{job_id}.pdf")


def generate_cover_letter(job_id: int, profile_id: int, job_desc: str, job_title: str, company: str, base_resume: str) -> None:
    """Generate cover letter PDF and save text/path in DB."""
    if not (job_desc and job_title and company):
        return
    openai_key = os.getenv("OPENAI_API_KEY")
    openai_model = config.OPENAI_MODEL
    if not openai_key:
        return
    profile_data = db.get_profile_by_id(profile_id)
    if not profile_data:
        return
    applicant_id, profile_name = profile_data[0], (profile_data[1] or "Profile")
    applicant = db.get_applicant_by_id(applicant_id) if applicant_id else None
    applicant_name = f"{applicant[0]} {applicant[1]}" if applicant and len(applicant) >= 2 else "Applicant"
    resume_excerpt = (base_resume or "")[:1500].strip()
    client = OpenAI(api_key=openai_key)
    prompt = f"""Write a professional cover letter in markdown (plain paragraphs, no code blocks). The letter should:
- Be addressed to the hiring team at {company}.
- Reference the specific role: {job_title}.
- Highlight why the candidate is a good fit using the job description and their background.
- Be 3–5 short paragraphs, concise and specific.
- Use first person ("I") and the candidate name where natural.

Job description (excerpt):
{str(job_desc)[:2500]}

Candidate profile name: {applicant_name}. Profile/role: {profile_name}.

Resume excerpt (for context):
{resume_excerpt}

Return ONLY the cover letter markdown, no explanation."""
    try:
        response = client.chat.completions.create(model=openai_model, messages=[{"role": "user", "content": prompt}])
        letter_md = clean_llm_markdown(response.choices[0].message.content or "")
    except Exception:
        return
    if not letter_md.strip():
        return
    os.makedirs(config.COVER_LETTERS_DIR, exist_ok=True)
    out_path = _cover_letter_path(job_id)
    try:
        generate_pdf_from_markdown(letter_md, out_path)
    except Exception:
        return
    db.update_job_cover_letter(job_id, path=out_path, text=letter_md)
