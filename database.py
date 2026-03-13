import sqlite3
import pandas as pd
from typing import List, Dict, Optional
from enum import Enum
import json
import os
import hashlib

import config as _config
DB_PATH = _config.DB_PATH
PortalType = _config.PortalType


class JobStatus(str, Enum):
    """Job application status. Use .value for DB storage; enum compares equal to its string value."""
    PENDING = "Pending"
    APPROVED_NEEDS_TAILORING = "Approved - Needs Tailoring"
    READY_TO_APPLY = "Ready to Apply"
    READY_TO_APPLY_ORIGINAL_PDF = "Ready to Apply (Original PDF)"
    SUCCESS = "Success"
    FAILED = "Failed"
    ALREADY_APPLIED = "Already Applied"
    REMOVED = "Removed"
    CANCELLED = "Cancelled"
    FAILED_PROFILE_NOT_FOUND = "Failed - Profile not found"
    FAILED_APPLICANT_NOT_FOUND = "Failed - Applicant not found"
    FAILED_BROWSER_SETUP = "Failed - Browser setup"
    FAILED_EDGE_NOT_READY = "Failed - Edge not ready"
    FAILED_AGENT_STUCK = "Failed - Agent stuck"
    FAILED_NEEDS_INFO = "Failed - Needs info"
    FAILED_MISSING_REQUIRED_FIELD = "Failed - Missing required field"
    FAILED_PDF_GENERATION = "Failed - PDF generation"
    FAILED_MAX_STEPS_REACHED = "Failed - Max steps reached"
    FAILED_NO_PROFILE = "Failed - No profile"


def is_failed_status(status: str) -> bool:
    """True if status is Failed or any Failed - ... variant."""
    return isinstance(status, str) and status.startswith(JobStatus.FAILED)

def init_db():
    """Initializes the SQLite database with required tables."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Create Jobs table
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            company TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            source TEXT,
            date_added TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            date_applied TIMESTAMP,
            target_profile_id INTEGER,
            tailored_resume_text TEXT,
            enhanced_resume_text TEXT,
            selected_resume_version TEXT DEFAULT 'original'
        )
    """)
    
    # Simple migration in case the table already exists but lacks the new columns
    try:
        cursor.execute("ALTER TABLE jobs ADD COLUMN enhanced_resume_text TEXT")
    except sqlite3.OperationalError:
        pass # Column already exists
        
    try:
        cursor.execute("ALTER TABLE jobs ADD COLUMN selected_resume_version TEXT DEFAULT 'original'")
    except sqlite3.OperationalError:
        pass # Column already exists
    try:
        cursor.execute("ALTER TABLE jobs ADD COLUMN failure_log TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute(f"ALTER TABLE jobs ADD COLUMN portal_type TEXT DEFAULT '{PortalType.GENERIC.value}'")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE jobs ADD COLUMN application_log TEXT")
    except sqlite3.OperationalError:
        pass
    for col in ("location", "external_job_id", "job_signature"):
        try:
            cursor.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    try:
        cursor.execute("ALTER TABLE jobs ADD COLUMN description TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE jobs ADD COLUMN resume_match_pct REAL")
    except sqlite3.OperationalError:
        pass
    for col in ("resume_match_pct_original", "resume_match_pct_tailored", "resume_match_pct_enhanced"):
        try:
            cursor.execute(f"ALTER TABLE jobs ADD COLUMN {col} REAL")
        except sqlite3.OperationalError:
            pass
    # Migrate legacy single match % into Original column for older data
    try:
        cursor.execute(
            "UPDATE jobs SET resume_match_pct_original = resume_match_pct WHERE resume_match_pct_original IS NULL AND resume_match_pct IS NOT NULL"
        )
    except sqlite3.OperationalError:
        pass
    for col in ("apply_url_initial", "apply_url_final"):
        try:
            cursor.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    for col in ("easy_apply", "work_type", "willing_to_sponsor", "portal_job_id", "posted_days_ago"):
        try:
            cursor.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    for col in ("cover_letter_path", "cover_letter_text"):
        try:
            cursor.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    # Backfill: treat all existing jobs as Ashby (only supported portal for now)
    try:
        cursor.execute(f"UPDATE jobs SET portal_type = ? WHERE portal_type IS NULL OR portal_type = ?", (PortalType.ASHBY.value, PortalType.GENERIC.value))
    except sqlite3.OperationalError:
        pass

    # Create Applicants table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS applicants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            email TEXT UNIQUE,
            phone TEXT,
            linkedin_url TEXT,
            github_url TEXT,
            total_experience TEXT,
            employment_history_json TEXT DEFAULT '[]'
        )
    ''')
    
    # Simple migration in case the table already exists but lacks the new columns
    try:
        cursor.execute("ALTER TABLE applicants ADD COLUMN linkedin_url TEXT")
    except sqlite3.OperationalError:
        pass # Column already exists
        
    try:
        cursor.execute("ALTER TABLE applicants ADD COLUMN github_url TEXT")
    except sqlite3.OperationalError:
        pass # Column already exists
        
    try:
        cursor.execute("ALTER TABLE applicants ADD COLUMN employment_history_json TEXT DEFAULT '[]'")
    except sqlite3.OperationalError:
        pass # Column already exists
    
    # Create Applicant Profiles table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS applicant_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            applicant_id INTEGER NOT NULL,
            profile_name TEXT NOT NULL,
            years_of_experience TEXT,
            resume_text TEXT,
            FOREIGN KEY (applicant_id) REFERENCES applicants (id)
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS application_defaults (
            applicant_id INTEGER NOT NULL,
            field_key TEXT NOT NULL,
            field_value TEXT NOT NULL,
            PRIMARY KEY (applicant_id, field_key),
            FOREIGN KEY (applicant_id) REFERENCES applicants (id)
        )
    ''')
    
    conn.commit()
    conn.close()

def get_portal_from_url(url: str) -> str:
    """Detect portal type from job URL. Returns PortalType.value (e.g. Ashby, Dice, Generic)."""
    if not url:
        return PortalType.GENERIC.value
    u = url.lower()
    if "ashby" in u or "ashbyhq" in u:
        return PortalType.ASHBY.value
    if "dice.com" in u:
        return PortalType.DICE.value
    return PortalType.GENERIC.value


def _normalize(s: Optional[str]) -> str:
    """Normalize for dedupe: strip and lower."""
    if s is None:
        return ""
    return (s or "").strip().lower()


def make_job_signature(portal_type: str, external_job_id: Optional[str], title: str, company: str, location: Optional[str], url: str) -> str:
    """Composite key for deduplication: portal + job_id + title + location + company. Uses url when external_job_id is missing."""
    job_id_part = _normalize(external_job_id) if external_job_id else _normalize(url)
    payload = "|".join([
        _normalize(portal_type) or "generic",
        job_id_part,
        _normalize(title),
        _normalize(company),
        _normalize(location),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_external_job_id_from_url(url: str, portal_type: Optional[str] = None) -> Optional[str]:
    """Extract portal-specific job id/slug from URL when possible (e.g. Ashby path slug)."""
    if not url or not url.strip():
        return None
    try:
        from urllib.parse import urlparse
        p = urlparse(url.strip())
        path = (p.path or "").strip().rstrip("/")
        if not path:
            return None
        segments = [s for s in path.split("/") if s]
        if not segments:
            return None
        portal = (portal_type or get_portal_from_url(url)).lower()
        if "ashby" in portal:
            # e.g. /company/name/job/abc-123 or /job/xyz
            if "job" in path.lower() and segments:
                return segments[-1]
            return segments[-1] if segments else None
        return segments[-1]
    except Exception:
        return None


def add_job_if_not_exists(
    url: str,
    title: str,
    company: str,
    source: str = "unknown",
    portal_type: Optional[str] = None,
    location: Optional[str] = None,
    external_job_id: Optional[str] = None,
    description: Optional[str] = None,
    easy_apply: Optional[str] = None,
    work_type: Optional[str] = None,
    willing_to_sponsor: Optional[str] = None,
    portal_job_id: Optional[str] = None,
    posted_days_ago: Optional[str] = None,
) -> bool:
    """Adds a job if the URL is not already in the database. Uniqueness: link (URL) only. Returns True if added."""
    if portal_type is None:
        portal_type = get_portal_from_url(url)
    if external_job_id is None:
        external_job_id = get_external_job_id_from_url(url, portal_type)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT id FROM jobs WHERE url = ?", (url,))
        if cursor.fetchone():
            conn.close()
            return False
        cursor.execute(
            """INSERT INTO jobs (url, title, company, status, source, portal_type, location, external_job_id, description,
               easy_apply, work_type, willing_to_sponsor, portal_job_id, posted_days_ago)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (url, title, company, JobStatus.PENDING, source, portal_type, location or None, external_job_id, description,
             easy_apply, work_type, willing_to_sponsor, portal_job_id, posted_days_ago),
        )
        conn.commit()
        conn.close()
        return True
    except sqlite3.IntegrityError:
        conn.close()
        return False

def get_jobs_by_status(status: Optional[str] = None):
    """Returns jobs as a Pandas DataFrame. If status is None, returns all."""
    conn = sqlite3.connect(DB_PATH)
    if status:
        df = pd.read_sql_query(f"SELECT * FROM jobs WHERE status='{status}' ORDER BY date_added DESC", conn)
    else:
        df = pd.read_sql_query("SELECT * FROM jobs ORDER BY date_added DESC", conn)
    conn.close()
    return df

def update_job_profile_and_resume(job_id: int, profile_id: int, resume_text: str, new_status: str, enhanced_resume_text: str = None, selected_resume_version: str = 'original'):
    """Updates a job with the assigned profile, custom resume, enhanced resume, selected version, and new status"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE jobs SET target_profile_id=?, tailored_resume_text=?, enhanced_resume_text=?, selected_resume_version=?, status=? WHERE id=?",
        (profile_id, resume_text, enhanced_resume_text, selected_resume_version, new_status, job_id)
    )
    conn.commit()
    conn.close()

def update_job_status(job_id: int, new_status: str, failure_log: Optional[str] = None, application_log: Optional[str] = None, apply_url_initial: Optional[str] = None, apply_url_final: Optional[str] = None):
    """Updates the status of a specific job. failure_log shown for Failed jobs; application_log is 'what was filled'. Optionally set apply_url_initial/apply_url_final (where the application was submitted)."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    if new_status in (JobStatus.SUCCESS, JobStatus.FAILED, JobStatus.ALREADY_APPLIED):
        cursor.execute(
            """UPDATE jobs SET status=?, date_applied=CURRENT_TIMESTAMP, failure_log=?, application_log=?,
               apply_url_initial=CASE WHEN ? IS NOT NULL AND ? != '' THEN ? ELSE apply_url_initial END,
               apply_url_final=? WHERE id=?""",
            (new_status, failure_log or None, application_log or None, apply_url_initial, apply_url_initial, apply_url_initial, apply_url_final or None, job_id)
        )
    else:
        cursor.execute("UPDATE jobs SET status=?, failure_log=? WHERE id=?", (new_status, failure_log if failure_log else None, job_id))
    conn.commit()
    conn.close()


def update_job_apply_urls(job_id: int, initial_url: Optional[str] = None, final_url: Optional[str] = None):
    """Set the URL(s) where the application was made (Dice vs redirect to company site, etc.)."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    if initial_url is not None:
        cursor.execute("UPDATE jobs SET apply_url_initial=? WHERE id=?", (initial_url, job_id))
    if final_url is not None:
        cursor.execute("UPDATE jobs SET apply_url_final=? WHERE id=?", (final_url, job_id))
    conn.commit()
    conn.close()


def clear_applicator_data() -> int:
    """Clear applicator-generated data from all jobs (failure_log, application_log, apply URLs, date_applied).
    Keeps jobs and all user/profile data (applicants, applicant_profiles, job tailoring, status, etc.).
    Returns number of jobs updated."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """UPDATE jobs SET failure_log = NULL, application_log = NULL,
           apply_url_initial = NULL, apply_url_final = NULL, date_applied = NULL"""
    )
    n = cursor.rowcount
    conn.commit()
    conn.close()
    return n


def delete_all_jobs() -> int:
    """Delete all jobs from the database. Keeps applicants, applicant_profiles, application_defaults. Returns count deleted."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM jobs")
    n = cursor.fetchone()[0]
    cursor.execute("DELETE FROM jobs")
    conn.commit()
    conn.close()
    return n


def update_job_cover_letter(job_id: int, path: Optional[str] = None, text: Optional[str] = None):
    """Set cover letter PDF path and/or markdown text for a job."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    if path is not None:
        cursor.execute("UPDATE jobs SET cover_letter_path=? WHERE id=?", (path, job_id))
    if text is not None:
        cursor.execute("UPDATE jobs SET cover_letter_text=? WHERE id=?", (text, job_id))
    conn.commit()
    conn.close()


def update_job_resume_match_pct(job_id: int, pct: Optional[float], version: str = "original"):
    """Set resume match percentage for a job (0–100) for the given version: 'original', 'tailored', or 'enhanced'."""
    if version not in ("original", "tailored", "enhanced"):
        version = "original"
    col = f"resume_match_pct_{version}"
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(f"UPDATE jobs SET {col}=? WHERE id=?", (pct, job_id))
    conn.commit()
    conn.close()


def update_job_description(job_id: int, description: Optional[str]):
    """Set job description (e.g. after fetching from portal)."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute("UPDATE jobs SET description=? WHERE id=?", (description or None, job_id))
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()

def get_all_applicants() -> pd.DataFrame:
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT id, first_name, last_name, email, phone, linkedin_url, github_url, total_experience, employment_history_json FROM applicants", conn)
    conn.close()
    return df

def get_applicant_by_email(email: str) -> Optional[int]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM applicants WHERE email=?", (email,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

def add_or_update_applicant(first_name: str, last_name: str, email: str, phone: str = "", total_experience: str = "", linkedin_url: str = "", github_url: str = "", applicant_id: Optional[int] = None) -> int:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    if applicant_id:
        cursor.execute('''
            UPDATE applicants SET first_name=?, last_name=?, email=?, phone=?, linkedin_url=?, github_url=?, total_experience=? WHERE id=?
        ''', (first_name, last_name, email, phone, linkedin_url, github_url, total_experience, applicant_id))
    else:
        cursor.execute('''
            INSERT INTO applicants (first_name, last_name, email, phone, linkedin_url, github_url, total_experience) VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (first_name, last_name, email, phone, linkedin_url, github_url, total_experience))
        applicant_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return applicant_id

def delete_applicant(applicant_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM applicant_profiles WHERE applicant_id=?", (applicant_id,))
    cursor.execute("DELETE FROM applicants WHERE id=?", (applicant_id,))
    conn.commit()
    conn.close()

def delete_profile(profile_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM applicant_profiles WHERE id=?", (profile_id,))
    conn.commit()
    conn.close()

def get_profiles_for_applicant(applicant_id: int) -> pd.DataFrame:
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(f"SELECT id, profile_name, years_of_experience, employment_history_json, skills_json FROM applicant_profiles WHERE applicant_id={applicant_id}", conn)
    conn.close()
    return df

def get_applicant_by_id(applicant_id: int) -> Optional[tuple]:
    """Returns (first_name, last_name) for the applicant, or None."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT first_name, last_name FROM applicants WHERE id=?", (applicant_id,))
    result = cursor.fetchone()
    conn.close()
    return result


def get_profile_by_id(profile_id: int) -> Optional[tuple]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT applicant_id, profile_name, years_of_experience, employment_history_json, skills_json, resume_text FROM applicant_profiles WHERE id=?", (profile_id,))
    result = cursor.fetchone()
    conn.close()
    return result


def get_profile_linked_path_components():
    """Return (profile_ids, applicant_ids, list of (first_name, last_name, profile_name)) for building profile-linked paths. Used by data cleanup."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT p.id, p.applicant_id, p.profile_name, a.first_name, a.last_name FROM applicant_profiles p JOIN applicants a ON p.applicant_id = a.id")
    rows = cursor.fetchall()
    conn.close()
    profile_ids = [r[0] for r in rows]
    applicant_ids = list({r[1] for r in rows})
    cover_components = [(r[3] or "", r[4] or "", r[2] or "") for r in rows]  # (first_name, last_name, profile_name)
    return profile_ids, applicant_ids, cover_components


def add_or_update_profile(applicant_id: int, profile_name: str, years_of_experience: str, resume_text: str, employment_history_json: str = "[]", skills_json: str = "[]", profile_id: Optional[int] = None) -> int:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    if profile_id:
        cursor.execute('''
            UPDATE applicant_profiles SET profile_name=?, years_of_experience=?, resume_text=?, employment_history_json=?, skills_json=? WHERE id=?
        ''', (profile_name, years_of_experience, resume_text, employment_history_json, skills_json, profile_id))
    else:
        cursor.execute('''
            INSERT INTO applicant_profiles (applicant_id, profile_name, years_of_experience, resume_text, employment_history_json, skills_json) VALUES (?, ?, ?, ?, ?, ?)
        ''', (applicant_id, profile_name, years_of_experience, resume_text, employment_history_json, skills_json))
        profile_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return profile_id

def update_profile_name(profile_id: int, new_name: str):
    """Updates only the profile_name of a specific profile."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE applicant_profiles SET profile_name=? WHERE id=?", (new_name, profile_id))
    conn.commit()
    conn.close()

def get_application_defaults(applicant_id: int) -> Dict[str, str]:
    """Returns dict of field_key -> field_value for this applicant's form defaults."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT field_key, field_value FROM application_defaults WHERE applicant_id=?", (applicant_id,))
    rows = cursor.fetchall()
    conn.close()
    return {r[0]: r[1] for r in rows}

def set_application_default(applicant_id: int, field_key: str, field_value: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO application_defaults (applicant_id, field_key, field_value) VALUES (?, ?, ?)",
        (applicant_id, field_key.strip(), field_value.strip())
    )
    conn.commit()
    conn.close()

def delete_application_default(applicant_id: int, field_key: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM application_defaults WHERE applicant_id=? AND field_key=?", (applicant_id, field_key))
    conn.commit()
    conn.close()

def append_employment_history(applicant_id: int, company: str, title: str, start_date: str, end_date: str):
    """Appends a new job entry to the applicant's employment_history_json array."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Fetch existing JSON
    cursor.execute("SELECT employment_history_json FROM applicants WHERE id=?", (applicant_id,))
    result = cursor.fetchone()
    if not result:
        conn.close()
        return
        
    current_json_str = result[0]
    try:
        history = json.loads(current_json_str) if current_json_str and current_json_str != '[]' else []
    except json.JSONDecodeError:
        history = []
        
    # Append the new entry
    new_job = {
        "company": company,
        "title": title,
        "start_date": start_date,
        "end_date": end_date,
        "description": "Manually added experience."
    }
    history.append(new_job)
    
    # Save it back
    updated_json_str = json.dumps(history)
    cursor.execute("UPDATE applicants SET employment_history_json=? WHERE id=?", (updated_json_str, applicant_id))
    
    conn.commit()
    conn.close()

# Initialize on import
init_db()
