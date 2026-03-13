import asyncio
import math
import re
import tempfile
import traceback
import shutil
from datetime import date
from typing import Optional
from playwright.async_api import async_playwright
import os
import json
import pandas as pd
from dotenv import load_dotenv
from openai import AsyncOpenAI
import database as db
import config
from components.pdf_utils import generate_pdf_from_markdown
from components.profile_settings import profile_resume_path_from_data

load_dotenv()

SUBMITTED_BASE = config.SUBMITTED_BASE


def _resumes_folder() -> str:
    """Absolute path to the folder where resume PDFs are stored. From env RESUMES_FOLDER or config RESUMES_DIR."""
    folder = config.RESUMES_FOLDER
    if folder:
        return os.path.abspath(folder) if not os.path.isabs(folder) else folder
    return os.path.abspath(config.RESUMES_DIR)


def _resolve_resume_abs(resume_path: str) -> str:
    """Resolve resume path to absolute. If RESUMES_FOLDER is set and path is under data/resumes, use configured folder."""
    if not resume_path:
        return ""
    base = _resumes_folder()
    configured = config.RESUMES_FOLDER
    if configured and (resume_path.startswith("data/resumes") or resume_path.startswith("data\\resumes") or config.RESUMES_DIR in resume_path):
        candidate = os.path.join(base, os.path.basename(resume_path))
        if os.path.exists(candidate):
            return candidate
    return os.path.abspath(resume_path)


def _sanitize_filename_part(s, max_len=50):
    """For UserName_Profile_CoverLetter: replace spaces with underscore, remove invalid path chars."""
    if not s or not isinstance(s, str):
        return "User" if s is None else ""
    for c in r'/\:*?"<>|':
        s = s.replace(c, "")
    s = s.strip().replace(" ", "_")[:max_len]
    return s or "Profile"


def _profile_cover_letter_path(profile_data: tuple, app_data: tuple) -> str:
    """Return path for this profile's cover letter: data/resumes/UserName_SelectedProfile_CoverLetter.pdf (selected profile = the one user chose for this application)."""
    # profile_data: (applicant_id, profile_name, ...) — profile_name is the one user selected for this job
    # app_data: (first_name, last_name) or full row (id, first_name, last_name, ...)
    first = app_data[1] if app_data and len(app_data) > 2 else (app_data[0] if app_data and len(app_data) > 0 else "")
    last = app_data[2] if app_data and len(app_data) > 2 else (app_data[1] if app_data and len(app_data) > 1 else "")
    first = _sanitize_filename_part(first)
    last = _sanitize_filename_part(last)
    # Use the profile name the user selected for this application; fallback "UserProfile" when missing
    profile_name = _sanitize_filename_part(profile_data[1] if profile_data and len(profile_data) > 1 else "") or "UserProfile"
    return os.path.join(config.RESUMES_DIR, f"{first}_{last}_{profile_name}_CoverLetter.pdf")


def _get_cover_letter_path(profile_data: tuple, app_data: tuple, job_cover_letter_path: Optional[str]) -> Optional[str]:
    """Use only profile's cover letter (UserName_Profile_CoverLetter.pdf), or job-generated; no hardcoded path."""
    profile_cl = _profile_cover_letter_path(profile_data, app_data)
    if os.path.exists(profile_cl):
        return profile_cl
    if job_cover_letter_path and os.path.exists(job_cover_letter_path):
        return job_cover_letter_path
    return None


def _cover_letter_path_for_upload(cover_letter_path: str, profile_data: tuple, app_data) -> str:
    """Copy cover letter to a file named UserName_Profile_CoverLetter.pdf so the browser shows that name (not e.g. tmp_resume or 123.pdf). Returns path to use with set_input_files."""
    base_name = os.path.basename(_profile_cover_letter_path(profile_data, app_data))
    dest = os.path.join(tempfile.gettempdir(), base_name)
    try:
        shutil.copy2(cover_letter_path, dest)
        return dest
    except Exception as e:
        print(f"Could not copy cover letter for display name: {e}")
        return cover_letter_path

def _submitted_dir(portal_name: str) -> str:
    """Return path: data/submitted/PortalName/DD_MM (e.g. data/submitted/Dice/04_03)."""
    d = date.today()
    dd_mm = d.strftime("%d_%m")
    safe_portal = re.sub(r"[^\w\-]", "_", (portal_name or "Unknown").strip())
    return os.path.join(SUBMITTED_BASE, safe_portal, dd_mm)


def _user_name_from_app_data(app_data) -> str:
    """FirstName_LastName from app_data (full row or (first_name, last_name))."""
    if not app_data:
        return "User"
    first = app_data[1] if len(app_data) > 2 else (app_data[0] if app_data else "")
    last = app_data[2] if len(app_data) > 2 else (app_data[1] if len(app_data) > 1 else "")
    f = _sanitize_filename_part(first)
    l = _sanitize_filename_part(last)
    return f"{f}_{l}" if (f or l) else "User"


def _save_submitted_resume(job_id: int, source_path: str, portal_type: str, app_data) -> None:
    """Save submitted resume to data/submitted/PortalName/DD_MM/UserName_Resume.pdf."""
    if not source_path or not os.path.exists(source_path):
        return
    base_dir = _submitted_dir(portal_type)
    os.makedirs(base_dir, exist_ok=True)
    user_name = _user_name_from_app_data(app_data) if app_data else f"job_{job_id}"
    dest = os.path.join(base_dir, f"{user_name}_Resume.pdf")
    try:
        shutil.copy2(source_path, dest)
    except Exception as e:
        print(f"Could not save copy of submitted resume: {e}")


def _save_submitted_cover_letter(source_path: str, portal_type: str, app_data) -> None:
    """Save submitted cover letter to data/submitted/PortalName/DD_MM/CoverLetter/UserName_CoverLetter.pdf."""
    if not source_path or not os.path.exists(source_path):
        return
    base_dir = _submitted_dir(portal_type)
    cover_dir = os.path.join(base_dir, "CoverLetter")
    os.makedirs(cover_dir, exist_ok=True)
    user_name = _user_name_from_app_data(app_data) if app_data else "User"
    dest = os.path.join(cover_dir, f"{user_name}_CoverLetter.pdf")
    try:
        shutil.copy2(source_path, dest)
    except Exception as e:
        print(f"Could not save copy of submitted cover letter: {e}")

async def _diagnose_page(page, label: str, job_id: int = 0, save_screenshot: bool = True, extra: dict = None):
    """Log URL, body snippet, and optionally save screenshot to data/debug/ for diagnosing failures."""
    try:
        url_fn = getattr(page, "url", None)
        url = await url_fn() if callable(url_fn) else str(url_fn or "")
        eval_fn = getattr(page, "evaluate", None)
        body = await eval_fn("() => document.body.innerText") if callable(eval_fn) else ""
        snippet = (body or "")[:500].replace("\n", " ")
        print(f"[DIAG] {label} | url={(url or '')[:80]} | body_len={len(body or '')} | snippet={(snippet[:120] + '...') if len(snippet) > 120 else snippet}")
        if extra:
            print(f"[DIAG] {label} | extra: {extra}")
        if save_screenshot and getattr(page, "screenshot", None) and callable(getattr(page, "screenshot")):
            debug_dir = os.path.join("data", "debug")
            os.makedirs(debug_dir, exist_ok=True)
            safe_label = re.sub(r"[^\w\-]", "_", str(label))[:50]
            path = os.path.join(debug_dir, f"job{job_id}_{safe_label}.png")
            await page.screenshot(path=path)
            print(f"[DIAG] Screenshot saved: {path}")
    except Exception as e:
        print(f"[DIAG] Failed to capture state: {e}")


def _build_application_log(action_history: list, submitted_answers: list) -> str:
    """Build full application log including steps and Q&A of submitted answers."""
    log = "\n".join(action_history) if action_history else "No steps recorded."
    if submitted_answers:
        log += "\n\n--- Submitted answers (question → answer) ---\n"
        for q, v in submitted_answers:
            q_display = (q or "Field").strip()[:200]
            v_display = (v[:1000] + "...") if len(v) > 1000 else v
            log += f"Q: {q_display}\nA: {v_display}\n\n"
    return log

async def _file_input_already_has_file(page, selector: str) -> bool:
    """Return True if the file input already has a file (e.g. pre-selected by the portal). Leave as is when True."""
    try:
        loc = page.locator(selector)
        if await loc.count() == 0:
            return False
        return await loc.first.evaluate("""el => {
            if (el.files && el.files.length > 0) return true;
            if (el.value && String(el.value).trim() !== '') return true;
            return false;
        }""")
    except Exception:
        return False


def _pdf_for_file_input(inputs: list, target_id: str, cover_letter_path: Optional[str], profile_id: int, profile_data: tuple, tailored_resume: str, selected_version: str):
    """Return (path_or_none, is_cover_letter_field, is_resume_field). Match by label: e.g. 'Upload your resume' -> resume, 'Upload your cover letter' -> cover. Unknown -> (None, False, False)."""
    inp = next((i for i in inputs if i.get("id") == target_id), None)
    inp_text = ((inp.get("labelOrContext") or inp.get("text") or "") if inp else "").lower().strip()
    # Match "Upload your cover letter", "Cover letter", "Add cover letter", etc.
    is_cover_field = (
        ("cover" in inp_text and "letter" in inp_text)
        or ("cover" in inp_text and "upload" in inp_text)
        or inp_text.strip() == "cover letter"
    )
    is_cover_field = is_cover_field and "resume" not in inp_text and "cv" not in inp_text and "curriculum" not in inp_text
    is_resume_field = "resume" in inp_text or "cv" in inp_text or "curriculum" in inp_text
    if is_cover_field and not is_resume_field:
        if cover_letter_path and os.path.exists(cover_letter_path):
            return (cover_letter_path, True, False)
        return (None, True, False)
    if not is_resume_field:
        return (None, False, False)  # unknown: never upload resume here
    if selected_version == "original":
        applicant_id = profile_data[0] if profile_data else None
        app_data = db.get_applicant_by_id(applicant_id) if applicant_id else None
        profile_pdf = profile_resume_path_from_data(profile_data, app_data) if (profile_data and app_data) else ""
        master_pdf = os.path.join(config.RESUMES_DIR, f"{applicant_id}_master.pdf") if applicant_id else None
        if profile_pdf and os.path.exists(profile_pdf):
            return (profile_pdf, False, True)
        if master_pdf and os.path.exists(master_pdf):
            return (master_pdf, False, True)
        return (None, False, True)  # resume field; caller may generate PDF
    return (None, False, True)


async def apply_to_job(job_id: int, url: str, profile_id: int, tailored_resume: str, selected_version: str = 'original', portal_type: str = 'Ashby', job_company: str = '', job_title: str = '', cover_letter_path: Optional[str] = None):
    """
    Takes a single job URL, opens the page, and starts the LLM loop to apply using a specific tailored resume.
    When a form has a cover letter file field, uses cover_letter_path if provided.
    """
    profile_data = db.get_profile_by_id(profile_id)
    if not profile_data:
        log = f"Profile id {profile_id} was deleted or invalid. Use 'Pending' to assign a valid profile."
        print(f"ERROR: Job {job_id}: {log}")
        db.update_job_status(job_id, db.JobStatus.FAILED_PROFILE_NOT_FOUND, log)
        return
    print(f"Starting application for job {job_id}: {url} using Profile {profile_data[1]}")
    
    # Get Applicant Details (id, name, email, phone, location, linkedin, github, cur_exp, history)
    conn = db.sqlite3.connect(db.DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT * FROM applicants WHERE id=?", (profile_data[0],))
    app_data = cur.fetchone()
    conn.close()
    if not app_data:
        log = "Applicant for this profile was deleted or invalid. Use 'Pending' to assign a valid profile."
        print(f"ERROR: {log}")
        db.update_job_status(job_id, db.JobStatus.FAILED_APPLICANT_NOT_FOUND, log)
        return
    applicant_id = profile_data[0]
    application_defaults = db.get_application_defaults(applicant_id)  # e.g. {"Salary expectations": "...", "Work authorization": "..."}
    
    # Resolve cover letter: prefer profile's UserName_Profile_CoverLetter.pdf, then job's, then static
    cover_letter_path = _get_cover_letter_path(profile_data, app_data, cover_letter_path)
    
    context = None
    browser = None  # only set when using non-persistent launch (for finally cleanup)
    
    # In a full integration, the AI will be given:
    # 1. profile_data (Name, Exp, Skills)
    # 2. tailored_resume (The specific text for this job)
    
    cdp_url = config.BROWSER_CDP_URL
    if not cdp_url:
        msg = "BROWSER_CDP_URL is empty. Set it in .env (e.g. http://127.0.0.1:9222)."
        print(msg)
        db.update_job_status(job_id, db.JobStatus.FAILED_BROWSER_SETUP, msg)
        return

    async with async_playwright() as p:
        browser = None
        context = None
        page = None
        try:
            print(f"Connecting to Edge at {cdp_url}...")
            last_err = None
            for attempt in range(5):
                try:
                    browser = await p.chromium.connect_over_cdp(cdp_url, timeout=config.CDP_CONNECT_TIMEOUT_MS)
                    break
                except Exception as e:
                    last_err = e
                    if attempt < 4:
                        print(f"  Waiting for Edge... ({attempt + 1}/5)")
                        await asyncio.sleep(3)
            if browser is None:
                err_detail = str(last_err) if last_err else "unknown"
                msg = (
                    f"Could not connect to browser at {cdp_url}.\n\n"
                    "Do this every time BEFORE running the applicator:\n"
                    "1) Close ALL Edge windows (so a fresh Edge can start with debugging).\n"
                    "2) Double-click 1_start_edge_for_bot.bat (in the project folder) and wait until it says 'Edge is ready for the bot'.\n"
                    "3) Then run the applicator (or Apply to Dice). If it still fails, close Edge fully (Task Manager -> End msedge.exe), then do steps 2 and 3 again.\n"
                    "      In .env set BROWSER_CDP_URL (see .env.example)."
                )
                print(msg)
                print(f"Connection error: {err_detail}")
                db.update_job_status(job_id, db.JobStatus.FAILED_EDGE_NOT_READY, msg)
                return
            # Use the default context (same window as google.com) so the job opens in a new tab there
            contexts = browser.contexts
            if contexts:
                context = contexts[0]
            else:
                context = await browser.new_context()
            page = await context.new_page()
            
            # 2. Navigate to Application Page
            print(f"Opening job URL in Edge (new tab in same window): {url[:80]}...")
            await page.goto(url, wait_until="domcontentloaded", timeout=config.PAGE_GOTO_TIMEOUT_MS)
            await page.bring_to_front()
            print("Job page should now be the active tab in Edge. Watch the bot fill the form.")
            if (portal_type or "").strip().lower() == db.PortalType.ASHBY.value.lower():
                print("Ashby portal — using Ashby application flow.")
            if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                print("Dice portal — looking for Apply, Easy Apply, or Continue Application button...")
                await asyncio.sleep(2)  # let the page settle
                try:
                    await page.wait_for_load_state("networkidle", timeout=config.PAGE_NETWORK_IDLE_TIMEOUT_MS)
                except Exception:
                    pass
                clicked = False
                click_timeout = config.CLICK_TIMEOUT_MS
                # 1) Prefer "Easy Apply" (button, link, or text)
                for locator_desc, loc in [
                    ("button 'Easy Apply'", page.get_by_role("button", name=re.compile(r"Easy\s*Apply", re.I))),
                    ("link 'Easy Apply'", page.get_by_role("link", name=re.compile(r"Easy\s*Apply", re.I))),
                    ("text 'Easy Apply'", page.get_by_text("Easy Apply", exact=False)),
                ]:
                    try:
                        if await loc.count() > 0:
                            first = loc.first
                            await first.scroll_into_view_if_needed(timeout=config.SCROLL_VIEW_TIMEOUT_MS)
                            await first.click(timeout=click_timeout)
                            print(f"  Clicked {locator_desc}.")
                            clicked = True
                            break
                    except Exception:
                        continue
                # 2) Else try "Apply" (button first, then link, then text)
                if not clicked:
                    for locator_desc, loc in [
                        ("button 'Apply' (exact)", page.get_by_role("button", name=re.compile(r"^Apply$", re.I))),
                        ("button containing 'Apply'", page.get_by_role("button", name=re.compile(r"Apply", re.I))),
                        ("link 'Apply'", page.get_by_role("link", name=re.compile(r"^Apply$", re.I))),
                        ("text 'Apply' (exact)", page.get_by_text("Apply", exact=True)),
                    ]:
                        try:
                            if await loc.count() > 0:
                                first = loc.first
                                await first.scroll_into_view_if_needed(timeout=config.SCROLL_VIEW_TIMEOUT_MS)
                                await first.click(timeout=click_timeout)
                                print(f"  Clicked {locator_desc}.")
                                clicked = True
                                break
                        except Exception:
                            continue
                # 3) Else try "Continue Application" (when Apply / Easy Apply not present)
                if not clicked:
                    for locator_desc, loc in [
                        ("button 'Continue Application'", page.get_by_role("button", name=re.compile(r"Continue\s*Application", re.I))),
                        ("link 'Continue Application'", page.get_by_role("link", name=re.compile(r"Continue\s*Application", re.I))),
                        ("text 'Continue Application'", page.get_by_text("Continue Application", exact=False)),
                    ]:
                        try:
                            if await loc.count() > 0:
                                first = loc.first
                                await first.scroll_into_view_if_needed(timeout=config.SCROLL_VIEW_TIMEOUT_MS)
                                await first.click(timeout=click_timeout)
                                print(f"  Clicked {locator_desc}.")
                                clicked = True
                                break
                        except Exception:
                            continue
                if not clicked:
                    print("  No 'Apply', 'Easy Apply', or 'Continue Application' button found on the Dice page. The form may already be open or the page layout may have changed.")
                await asyncio.sleep(2)
            # Save the URL where we are actually applying (Dice, redirect to company site, etc.)
            try:
                initial_apply_url = await page.url()
                db.update_job_apply_urls(job_id, initial_url=initial_apply_url)
            except Exception as e:
                print(f"Could not save initial apply URL: {e}")

            # Check page content: job no longer available (Dice), or already applied
            job_marked_removed = False
            try:
                body_text = await page.evaluate("() => document.body.innerText")
                body_lower = (body_text or "").lower()
                # Dice: "Sorry this job is no longer available" — mark as Removed and skip
                if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                    removed_phrases = [
                        "sorry this job is no longer available",
                        "this job is no longer available",
                        "job is no longer available",
                        "job has been removed",
                        "no longer available",
                    ]
                    if any(p in body_lower for p in removed_phrases):
                        print("Dice shows job no longer available. Marking as Removed.")
                        try: _url = await page.url()
                        except Exception: _url = None
                        db.update_job_status(job_id, db.JobStatus.REMOVED, application_log="Portal showed job no longer available.", apply_url_final=_url)
                        job_marked_removed = True
                if not job_marked_removed:
                    already_applied_phrases = [
                        "already applied", "you have already applied", "you've already applied",
                        "already applied to this job", "application already submitted"
                    ]
                    if any(p in body_lower for p in already_applied_phrases):
                        print("Portal indicates already applied (page text). Marking as Already Applied.")
                        try: _url = await page.url()
                        except Exception: _url = None
                        db.update_job_status(job_id, db.JobStatus.ALREADY_APPLIED, application_log="Portal showed already-applied message.", apply_url_final=_url)
                    else:
                        # Check for a visible button/link with exact text "Applied" (common on job boards)
                        applied_btn = False
                        try:
                            loc = page.get_by_role("button", name=re.compile(r"^Applied$", re.I))
                            if await loc.count() > 0:
                                applied_btn = await loc.first.is_visible()
                            if not applied_btn:
                                txt_loc = page.get_by_text("Applied", exact=True)
                                if await txt_loc.count() > 0:
                                    applied_btn = await txt_loc.first.is_visible()
                        except Exception:
                            pass
                        if applied_btn:
                            print("Portal shows 'Applied' button — already applied. Marking as Already Applied.")
                            try: _url = await page.url()
                            except Exception: _url = None
                            db.update_job_status(job_id, db.JobStatus.ALREADY_APPLIED, application_log="Portal showed Applied button (already applied).", apply_url_final=_url)
            except Exception as e:
                print(f"Could not check already-applied state: {e}")

            # If we set Already Applied or Removed, skip the agent loop
            try:
                _current = db.sqlite3.connect(db.DB_PATH).execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                _skip_loop = _current and _current[0] in (db.JobStatus.ALREADY_APPLIED, db.JobStatus.REMOVED)
            except Exception:
                _skip_loop = False

            if not _skip_loop:
                # OpenAI Setup
                openai_key = os.getenv("OPENAI_API_KEY")
                openai_model = config.OPENAI_MODEL
                client = AsyncOpenAI(api_key=openai_key)
                # --- BEGIN AGENT LOOP ---
                max_steps = config.BOT_MAX_STEPS
                action_history = []
                submitted_answers = []  # (question/reason, value) for each TYPE so user can review
                uploaded_ids = set()  # do not upload to same element again
                filled_ids = set()    # do not type into same field again — move to next question
                clicked_ids = set()   # do not click the same button/element again (e.g. same Yes/No choice)
                dice_resume_uploaded_via_chooser = False  # True after Dice Replace + file chooser success
                step_delay = config.BOT_STEP_DELAY_SEC
                action_delay = config.BOT_ACTION_DELAY_SEC
                for step in range(max_steps):
                    print(f"--- Step {step+1} ---")
                    await asyncio.sleep(step_delay)
                    body_text = await page.evaluate("() => document.body.innerText")
                    body_lower = body_text.lower()
                    success_phrases = [
                        "application submitted", "application received", "thank you for applying",
                        "successfully submitted", "your application has been", "application sent",
                        "we have received your application", "application complete"
                    ]
                    if any(p in body_lower for p in success_phrases):
                        print("Success detected on page!")
                        app_log = _build_application_log(action_history, submitted_answers) if action_history else "Success detected on page load (no steps)."
                        try: _final_url = await page.url()
                        except Exception: _final_url = None
                        db.update_job_status(job_id, db.JobStatus.SUCCESS, application_log=app_log, apply_url_final=_final_url)
                        break
                    
                    # Stable IDs by position; include role=button/menuitem so popup actions (e.g. Dice "Delete"/"Remove") are clickable
                    inputs = await page.evaluate('''() => {
                        const q = (s) => Array.from(document.querySelectorAll(s));
                        const primary = q('input, button, select, textarea, a');
                        const roleButtons = q('[role="button"], [role="menuitem"], [role="option"]');
                        const seen = new Set(primary);
                        roleButtons.forEach(el => { if (!seen.has(el)) seen.add(el); });
                        const elements = Array.from(seen);
                        const withRect = elements.map(el => {
                            let rect = el.getBoundingClientRect();
                            let isVisible = rect.width > 0 && rect.height > 0;
                            return { el, rect, visible: isVisible };
                        }).filter(x => x.visible);
                        withRect.sort((a, b) => (a.rect.top - b.rect.top) || (a.rect.left - b.rect.left));
                        return withRect.map((x, i) => {
                            const el = x.el;
                            const id = 'ai-target-' + i;
                            if (el.id !== id) el.id = id;
                            const text = (el.innerText || el.value || el.placeholder || el.name || "").substring(0, 100).replace(/\\n/g, ' ').trim();
                            let labelOrContext = "";
                            const labelEl = document.querySelector('label[for="' + id + '"]');
                            if (labelEl) labelOrContext = (labelEl.innerText || "").replace(/\\s+/g, ' ').trim().substring(0, 150);
                            if (!labelOrContext && el.closest('label')) labelOrContext = (el.closest('label').innerText || "").replace(/\\s+/g, ' ').trim().substring(0, 150);
                            if (!labelOrContext && el.parentElement) {
                                const p = el.parentElement;
                                const prev = p.previousElementSibling;
                                if (prev) labelOrContext = (prev.innerText || "").replace(/\\s+/g, ' ').trim().substring(0, 150);
                                else labelOrContext = (p.innerText || "").replace(/\\s+/g, ' ').trim().substring(0, 150);
                            }
                            return { tag: el.tagName, type: el.type || '', id: id, text: text, labelOrContext: labelOrContext, visible: true };
                        });
                    }''')
                
                    print(f"Found {len(inputs)} visible interactive elements.")
                
                    history_str = ""
                    if action_history:
                        history_str = "Recent actions (do NOT repeat these; try something new or SUBMIT if form looks complete):\n" + "\n".join(action_history[-8:])
                    if uploaded_ids:
                        history_str = (history_str + "\nAlready uploaded resume to: " + ", ".join(sorted(uploaded_ids)) + ". Do NOT UPLOAD again; click Next/Continue or fill fields.") if history_str else ("Already uploaded resume to: " + ", ".join(sorted(uploaded_ids)) + ". Do NOT UPLOAD again; click Next/Continue or fill other fields.")
                    if filled_ids:
                        history_str = (history_str + "\nAlready filled these fields (do NOT type again): " + ", ".join(sorted(filled_ids)) + ". Click Next/Continue or fill the NEXT empty field only.") if history_str else ("Already filled: " + ", ".join(sorted(filled_ids)) + ". Do not re-fill; click Next/Continue or the next question.")
                    if clicked_ids:
                        history_str = (history_str + "\nAlready clicked these (do NOT click again — e.g. same Yes/No or option): " + ", ".join(sorted(clicked_ids)) + ". Click Next/Continue or the next field instead.") if history_str else ("Already clicked (do not repeat): " + ", ".join(sorted(clicked_ids)) + ". Click Next/Continue instead.")
                    # Detect "Your form needs corrections" / "Missing entry for required field" and list missing fields so LLM fills them
                    missing_required = []
                    if "your form needs corrections" in body_lower or "missing entry for required field" in body_lower:
                        for m in re.finditer(r"missing entry for required field:\s*([^\n]+)", body_lower, re.IGNORECASE):
                            field_text = m.group(1).strip()[:200]
                            if field_text and field_text not in missing_required:
                                missing_required.append(field_text)
                        if not missing_required and "missing entry" in body_lower:
                            idx = body_lower.find("missing entry for required field")
                            if idx >= 0:
                                snippet = body_text[max(0, idx):idx + 600]
                                for line in snippet.split("\n"):
                                    if ":" in line and ("required" in line.lower() or "missing" in line.lower()):
                                        part = line.split(":", 1)[-1].strip()[:200]
                                        if part and part not in missing_required:
                                            missing_required.append(part)
                    if missing_required:
                        missing_list = "\n".join(f"  • {f}" for f in missing_required)
                        history_str = (history_str + "\n\nREQUIRED — The form reports missing required fields. You MUST fill these textboxes before submitting (find the input/textarea for each question and TYPE an answer from EXTRA FORM ANSWERS, resume, or job context):\n" + missing_list) if history_str else ("The form reports missing required fields. Fill these now (TYPE into the matching field for each):\n" + missing_list)
                        print(f"Detected missing required fields: {missing_required}")
                    # File inputs: only upload resume to one labeled resume/CV and cover letter to one labeled cover letter (never resume into cover field)
                    file_inputs = [i for i in inputs if (i.get("type") or "").lower() == "file"]
                    # Dice: we cannot interact with the popup — skip resume, only upload cover letter and proceed
                    resume_uploaded = dice_resume_uploaded_via_chooser or ((portal_type or "").strip().lower() == db.PortalType.DICE.value.lower())
                    cover_uploaded = False
                    for fi in file_inputs:
                        fid = fi.get("id")
                        if fid not in uploaded_ids:
                            continue
                        _, is_cover, is_resume = _pdf_for_file_input(inputs, fid, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                        if is_cover:
                            cover_uploaded = True
                        elif is_resume:
                            resume_uploaded = True
                    if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                        print(f"[Dice] Step {step+1}: file_inputs={len(file_inputs)} | resume_uploaded={resume_uploaded} | cover_uploaded={cover_uploaded} | uploaded_ids={uploaded_ids}")
                    if file_inputs and (not resume_uploaded or not cover_uploaded):
                        # Dice: upload cover letter from step 1; others from step 2
                        allow_upload = step >= 2 or ((portal_type or "").strip().lower() == db.PortalType.DICE.value.lower() and not cover_uploaded and cover_letter_path)
                        if allow_upload:
                            try:
                                did_any = False
                                for file_inp in file_inputs:
                                    file_id = file_inp.get("id")
                                    if not file_id or file_id in uploaded_ids:
                                        continue
                                    pdf_path, is_cover, is_resume = _pdf_for_file_input(inputs, file_id, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                    if await _file_input_already_has_file(page, f"#{file_id}") and is_cover and pdf_path:
                                        print(f"  File input {file_id} already has cover letter. Skipping.")
                                        uploaded_ids.add(file_id)
                                        did_any = True
                                        continue
                                    if is_cover:
                                        if not pdf_path:
                                            continue
                                        upload_path = _cover_letter_path_for_upload(pdf_path, profile_data, app_data)
                                        await page.set_input_files(f"#{file_id}", upload_path)
                                        _save_submitted_cover_letter(pdf_path, portal_type, app_data)
                                        uploaded_ids.add(file_id)
                                        action_history.append(f"Step {step+1}: UPLOAD {file_id} (cover letter)")
                                        did_any = True
                                        print(f"[Dice] Auto-uploaded cover letter to {file_id}.")
                                        break
                                    if is_resume and (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                                        uploaded_ids.add(file_id)
                                        did_any = True
                                        break
                                    if is_resume and (pdf_path or tailored_resume):
                                        if not pdf_path:
                                            if selected_version == "original":
                                                ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf", True)
                                            else:
                                                ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf")
                                            if ok and os.path.exists("tmp_resume.pdf"):
                                                pdf_path = "tmp_resume.pdf"
                                        if pdf_path and os.path.exists(pdf_path):
                                            await page.set_input_files(f"#{file_id}", [])
                                            await page.set_input_files(f"#{file_id}", pdf_path)
                                            _save_submitted_resume(job_id, pdf_path, portal_type, app_data)
                                            uploaded_ids.add(file_id)
                                            action_history.append(f"Step {step+1}: UPLOAD {file_id} (resume)")
                                            did_any = True
                                            break
                                # Fallback: "Upload your cover letter" is the button; find the file input associated with it (may be hidden)
                                if not did_any and (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower() and not cover_uploaded and cover_letter_path and os.path.exists(cover_letter_path):
                                    try:
                                        sel = await page.evaluate('''() => {
                                            const text = "upload your cover letter";
                                            const all = document.querySelectorAll("input, button, label, span, div, a");
                                            for (const el of all) {
                                                const t = (el.innerText || el.textContent || "").toLowerCase().trim();
                                                if (t.includes(text) || t === "upload your cover letter") {
                                                    let input = null;
                                                    const parent = el.closest("div") || el.closest("form") || el.parentElement;
                                                    if (parent) input = parent.querySelector("input[type=file]");
                                                    if (!input && el.parentElement) input = el.parentElement.querySelector("input[type=file]");
                                                    if (!input) {
                                                        const form = el.closest("form");
                                                        if (form) {
                                                            const files = form.querySelectorAll("input[type=file]");
                                                            if (files.length >= 2) input = files[1];
                                                            else if (files.length === 1) input = files[0];
                                                        }
                                                    }
                                                    if (input) {
                                                        const id = input.id || "cover-letter-file-input";
                                                        input.id = id;
                                                        return "#" + id;
                                                    }
                                                }
                                            }
                                            return null;
                                        }''')
                                        if sel:
                                            upload_path = _cover_letter_path_for_upload(cover_letter_path, profile_data, app_data)
                                            await page.set_input_files(sel, upload_path)
                                            _save_submitted_cover_letter(cover_letter_path, portal_type, app_data)
                                            fid_used = sel.lstrip("#")
                                            uploaded_ids.add(fid_used)
                                            action_history.append(f"Step {step+1}: UPLOAD {fid_used} (cover letter via button)")
                                            did_any = True
                                            print(f"[Dice] Auto-uploaded cover letter via 'Upload your cover letter' button (selector {sel}).")
                                    except Exception as e:
                                        print(f"Dice cover letter via button fallback: {e}")
                                if did_any:
                                    await asyncio.sleep(action_delay)
                                    # Dice: after uploading cover letter, try to click Next/Continue so we don't rely on LLM
                                    if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                                        try:
                                            clicked_next = False
                                            for _name, loc in [
                                                ("button Next", page.get_by_role("button", name=re.compile(r"^Next$", re.I))),
                                                ("button Continue", page.get_by_role("button", name=re.compile(r"^Continue$", re.I))),
                                                ("text Next", page.get_by_text(re.compile(r"^Next$", re.I))),
                                                ("text Continue", page.get_by_text(re.compile(r"^Continue$", re.I))),
                                            ]:
                                                if clicked_next:
                                                    break
                                                n = await loc.count()
                                                if n == 0:
                                                    continue
                                                first = loc.first
                                                if not await first.is_visible():
                                                    continue
                                                txt = (await first.text_content() or "").strip().lower()
                                                if "application" in txt:
                                                    continue
                                                await first.click(timeout=config.CLICK_TIMEOUT_MS)
                                                action_history.append(f"Step {step+1}: CLICK Next/Continue (auto after cover letter)")
                                                await asyncio.sleep(action_delay)
                                                clicked_next = True
                                                break
                                        except Exception as e:
                                            print(f"Dice auto Next click: {e}")
                                    continue
                            except Exception as e:
                                print(f"Auto-upload failed: {e}")
                        else:
                            resume_id = None
                            for file_inp in file_inputs:
                                fid = file_inp.get("id")
                                _, is_cover, is_resume = _pdf_for_file_input(inputs, fid, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                if is_resume and fid and fid not in uploaded_ids:
                                    resume_id = fid
                                    break
                            if resume_id:
                                if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                                    history_str = (history_str + "\nDICE: Do NOT open the three-dot popup (we cannot interact with it). UPLOAD cover letter only to the field labeled 'Upload your cover letter', then click Next/Continue or fill other fields and SUBMIT.") if history_str else "DICE: Do not open popup. Upload cover letter only, then proceed."
                                else:
                                    history_str = (history_str + "\nCRITICAL (DICE): (1) CLICK three-dot (⋯ or ⋮) to open the popup. (2) In the popup, CLICK 'Replace'; close the file dialog when it opens. (3) UPLOAD resume to the field labeled 'Upload your resume' and UPLOAD cover letter to the field labeled 'Upload your cover letter' — use each field's exact id from the list.") if history_str else "CRITICAL (DICE): Open popup, CLICK Replace; close dialog. Then UPLOAD to 'Upload your resume' and 'Upload your cover letter'."
                    # If stuck alternating between two buttons (e.g. Yes/No), try to auto-click Next/Continue
                    recent_clicks = [h for h in action_history[-6:] if "CLICK" in h]
                    stuck_two_ids = set()
                    stuck_click_ids = set()  # ids we must not let the LLM click again this round
                    if len(recent_clicks) >= 4:
                        for h in recent_clicks:
                            for inp in inputs:
                                if inp.get("id") and inp["id"] in h:
                                    stuck_two_ids.add(inp["id"])
                                    break
                    if len(stuck_two_ids) <= 2 and stuck_two_ids:
                        stuck_click_ids = stuck_two_ids
                        # Find Next / Continue / Submit button and click it to advance
                        next_id = None
                        for inp in inputs:
                            t = (inp.get("text") or "").lower().strip()
                            if not t:
                                continue
                            if t in ("next", "continue") or "next" in t or "continue" in t:
                                next_id = inp.get("id")
                                break
                            if t == "submit" or (t.startswith("submit") and "application" in t):
                                next_id = inp.get("id")
                                break
                        # Don't auto-click Next again if we already did so recently (page didn't advance)
                        recent_auto = [h for h in action_history[-3:] if "(auto" in h and "advance" in h]
                        if recent_auto and len(recent_auto) >= 2:
                            history_str = (history_str + "\nNext was clicked but the page did not advance. Try SCROLL to reveal more content, or fill any visible required field, or SUBMIT if the form looks complete. Do NOT click Next again.") if history_str else "Next was clicked but page did not advance. Use SCROLL or fill required fields or SUBMIT."
                            await page.mouse.wheel(0, 400)
                            await asyncio.sleep(action_delay)
                            # Fall through to LLM with updated history_str (do not overwrite with STUCK message below)
                        elif next_id and next_id not in stuck_two_ids:
                            print(f"Stuck on Yes/No toggle. Auto-clicking Next/Continue: {next_id}")
                            try:
                                await page.click(f"#{next_id}", timeout=config.CLICK_TIMEOUT_MS)
                                action_history.append(f"Step {step+1}: CLICK {next_id} (auto - advance past Yes/No)")
                                await asyncio.sleep(action_delay)
                                continue
                            except Exception as e:
                                print(f"Auto-click failed: {e}")
                        # No Next button found or click failed: strong nudge (we'll override CLICK on stuck ids below)
                        history_str = (history_str + "\nSTUCK on Yes/No: Do NOT click " + " or ".join(sorted(stuck_two_ids)) + " again. You MUST click an element whose text is 'Next' or 'Continue' (or SCROLL to reveal it). Reply with that CLICK only.") if history_str else ("STUCK: Do NOT click " + " or ".join(sorted(stuck_two_ids)) + ". Click ONLY an element that says Next or Continue.")
                    else:
                        stuck_click_ids = set()
                    defaults_str = ""
                    if application_defaults:
                        defaults_str = "EXTRA FORM ANSWERS — use when the question or label is SIMILAR in meaning (e.g. 'Do you need sponsorship?' matches Work authorization; 'Salary?' matches Salary expectations). For Yes/No questions, choose the option that fits the value below.\n" + "\n".join(f"  {k} -> {v}" for k, v in application_defaults.items())
                    is_ashby = (portal_type or "").strip().lower() == db.PortalType.ASHBY.value.lower()
                    site_instructions = ""
                    system_content = "You are a specialized automation engine. Reply ONLY in strict JSON matching the schema."
                    if is_ashby:
                        already_uploaded_note = ""
                        if uploaded_ids:
                            already_uploaded_note = f" ALREADY UPLOADED resume to: {', '.join(sorted(uploaded_ids))}. Do NOT UPLOAD to these again — click Next/Continue or fill other fields instead."
                        site_instructions = f"""
    You are on the ASHBY portal (e.g. jobs.ashbyhq.com). CRITICAL — STAY ON ASHBY: Do NOT click any link that goes to the company's own website, careers page, or any URL outside ashbyhq.com. On Ashby there is always an "Application" tab or "Apply" button that keeps you on the portal — you MUST use that. Never click "Apply on company site", "Careers", "Company website", or similar; those leave the portal. Only follow a link away from Ashby if the page text explicitly says something like "To apply, go to [external link]" or "Apply at our website [url]" and clearly instructs the user to leave this page to apply. Otherwise: stay on Ashby and use only the Application/Apply control on this page.
    Ashby flow: (1) Upload resume/CV ONCE on type=file (use UPLOAD). (2) After uploading, click "Next" or "Continue".{already_uploaded_note} (3) Fill name, email, phone: match each field by its label/placeholder. Single "Name" or "Full name" field → type full name (first + last). Separate first/last fields → use first name and last name. Email field → email only. Phone field → phone only. Never put phone in a name field; check the field before choosing value. (4) "Permitted to work in the US" / "Authorized to work" / "Legally allowed to work": if the applicant has work authorization (e.g. does not need sponsorship, or has visa/green card), answer YES. Do NOT choose No just because they are not a US citizen; non-citizens can be permitted to work — choose Yes when they are authorized. (5) Other Yes/No (e.g. sponsorship needed): if applicant is authorized to work, choose NO for "need sponsorship". (6) Yes/No buttons: pick the ONE option that fits, CLICK once, then Next. (7) Essay questions: match by MEANING; answer from resume. (8) After filling a field, do not re-fill — click Next. (9) SUBMIT when done. (6) For essay questions: match by MEANING (wording and company name may differ); answer from resume using the actual company/role name. Do not ASK_USER for "why interested" or "relevant project" type questions. (7) After filling ANY field (text/textarea), do NOT fill it again — click Next/Continue or move to the next question. Same for each question: answer once, then advance. (8) Keep clicking Next until the final step, then SUBMIT. For type=file use UPLOAD only once. Use exact element ids from the list.
    """
                        system_content = "You are an automation engine for Ashby. Stay on the Ashby portal; use only Application/Apply. When filling fields: name/first/last field gets first or last name only; email field gets email only; phone field gets phone only — never put phone in a name field. For 'permitted to work in the US' answer YES if applicant has work authorization. Reply ONLY in valid JSON."
                    else:
                        # Dice: skip popup (we cannot interact with it). LLM chooses: UPLOAD cover letter only, fill fields, SUBMIT.
                        already_uploaded_note = ""
                        if uploaded_ids:
                            already_uploaded_note = f" ALREADY UPLOADED to: {', '.join(sorted(uploaded_ids))}. Do NOT UPLOAD again — click Next/Continue or fill other fields."
                        site_instructions = f"""
    DICE — Do NOT open the three-dot (⋮) popup; we cannot interact with it. (1) UPLOAD cover letter ONLY: use UPLOAD with the element whose label is "Upload your cover letter". Do NOT click three-dot or Replace. (2) Fill name, email, phone by matching the field label; use the exact value from APPLICANT DATA. (3) Click Next/Continue to advance. (4) SUBMIT when the form is complete. Use exact element ids from the list.{already_uploaded_note}
    """
                        system_content = "You are an automation engine. On Dice: do NOT open the three-dot popup. UPLOAD cover letter only to 'Upload your cover letter'. Fill other fields from APPLICANT DATA, then SUBMIT. Reply ONLY in valid JSON."
                    job_context = ""
                    if job_company or job_title:
                        job_context = f"This application is for: {job_company or 'Company'} — {job_title or 'Role'}.\n\n"
                    prompt = f"""
    {site_instructions}
    You are applying for a job. Fill every required field, then SUBMIT. Same element IDs are stable across steps.
    {job_context}APPLICANT DATA — match the FIELD first by its label/placeholder/text, then use ONLY the value for that field. Never put phone in a name field or name in phone field.
    • Field is for NAME / FULL NAME (single name field) → value must be: {app_data[1]} {app_data[2]}
    • Field is for FIRST NAME / GIVEN NAME only → value must be: {app_data[1]}
    • Field is for LAST NAME / FAMILY NAME / SURNAME only → value must be: {app_data[2]}
    • Field is for EMAIL / E-MAIL / EMAIL ADDRESS → value must be: {app_data[3]}
    • Field is for PHONE / TELEPHONE / PHONE NUMBER → value must be: {app_data[4]}
    • Field is for LINKEDIN / LINKED IN → value must be: {app_data[5]}
    • Field is for GITHUB → value must be: {app_data[6]}
    Before replying with TYPE: check that the element's text/label/placeholder matches the row above, then use only that row's value. Reply with "reason" set to the field you are filling (e.g. "Full name", "Email", "Phone") so the mapping is clear.
    {defaults_str}
    WORK AUTHORIZATION: For "Are you permitted to work in the US?" / "Authorized to work?" / "Legally permitted to work and reside in the US?" — if the applicant has work authorization (they can work legally, e.g. no sponsorship needed or they have visa/green card), choose YES. Do NOT choose No just because they are not a US citizen. Non-citizens are often permitted to work; answer Yes when they are authorized.

    Long-answer / essay questions — READ THE QUESTION and match by MEANING, not exact wording. The company name in the question will change (e.g. "Why are you interested in joining Verge?" vs "Why Acme?"); treat these as the same type. (1) If EXTRA FORM ANSWERS has a matching meaning, use that answer and substitute the actual company name from this job ({job_company or 'the company'}) where appropriate. (2) For "why interested in joining [Company]" / "why do you want to work here" / "why [Company]": always TYPE a short answer using the company name from the page and resume. Do NOT use ASK_USER. (3) For "most relevant project" / "relevant experience": TYPE an answer from the resume. Do NOT use ASK_USER. (4) Only use ASK_USER for questions that have no matching default and cannot be answered from resume. No hardcoding — read each question and answer intelligently using job context and resume.

    Resume context (tailored): {tailored_resume[:800]}...

    Page text:
    {body_text[:1200]}...

    Interactive elements (use exact id). IMPORTANT: type="file" means resume/CV or cover letter upload — use UPLOAD only, never TYPE. Use each element's "text" and "labelOrContext" to tell resume vs cover letter: upload RESUME only to resume/CV field, COVER LETTER only to cover letter field. Do NOT CLICK links/buttons that say "Apply on company site", "Careers", "Company website". Only CLICK "Application", "Apply", "Easy Apply", "Continue Application", or form controls that keep you on this page.
    {json.dumps([{ 'tag': i['tag'], 'type': (i.get('type') or '').lower(), 'id': i['id'], 'text': i.get('text') or '', 'labelOrContext': i.get('labelOrContext') or '' } for i in inputs], indent=2)}

    {history_str}

    Commands: TYPE — match the field to the value: name/first/last field gets name only; email field gets email only; phone field gets phone only. Set "reason" to the field you are filling. Never put phone in a name field. CLICK (button/link/radio — for Yes/No pick ONE, then click Next; do NOT click the same element again). SUBMIT (when every required field is filled), SCROLL (reveal more), UPLOAD (type=file only), ASK_USER (only when no default and cannot infer), DONE (only if truly stuck). Do not repeat: do not click an element you already clicked; click Next/Continue instead.
    Reply ONLY with JSON:
    {{"action": "TYPE|CLICK|SUBMIT|SCROLL|UPLOAD|ASK_USER|DONE", "target_id": "element id or empty", "value": "text for TYPE else empty", "reason": "brief reason or field label for ASK_USER"}}
    """
                
                    response = await client.chat.completions.create(
                        model=openai_model,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system", "content": system_content},
                            {"role": "user", "content": prompt}
                        ]
                    )
                
                    try:
                        command = json.loads(response.choices[0].message.content)
                        action = command.get('action')
                        target_id = command.get('target_id')
                        value = command.get('value', '')
                        reason = command.get('reason', '')
                    
                        print(f"LLM Decision: {action} on [{target_id}] - Reason: {reason}")
                        if action == "TYPE" and value:
                            action_history.append(f"Step {step+1}: {action} {target_id or ''} - {reason} → {(value[:80] + '...') if len(value) > 80 else value}")
                        else:
                            action_history.append(f"Step {step+1}: {action} {target_id or ''} - {reason}")
                    
                        if action == "DONE":
                            log = "Last actions:\n" + "\n".join(action_history[-8:]) if action_history else "LLM returned DONE (stuck)."
                            print("LLM requested to stop. Assuming failure or stuck state.")
                            app_log = _build_application_log(action_history, submitted_answers)
                            try: _final_url = await page.url()
                            except Exception: _final_url = None
                            db.update_job_status(job_id, db.JobStatus.FAILED_AGENT_STUCK, log, application_log=app_log, apply_url_final=_final_url)
                            break
                        elif action == "ASK_USER":
                            msg = (reason or "unknown field").strip()[:300]
                            status = f"{db.JobStatus.FAILED_NEEDS_INFO}: {msg}"
                            log = f"Add this question and your answer in Profile Settings > Application info (e.g. Question: \"{msg}\" -> Your answer). Then click Retry on this job so the bot can fill it next time."
                            print(f"Agent needs answer for: {msg}")
                            print("Add it in Profile Settings > Application info, then Retry this job.")
                            app_log = _build_application_log(action_history, submitted_answers)
                            try: _final_url = await page.url()
                            except Exception: _final_url = None
                            db.update_job_status(job_id, status, log, application_log=app_log, apply_url_final=_final_url)
                            break
                        elif action == "SUBMIT":
                            if target_id:
                                print(f"Clicking submit button #{target_id}...")
                                await page.click(f"#{target_id}", timeout=config.CLICK_TIMEOUT_MS)
                                await asyncio.sleep(3)
                                body_after_raw = await page.evaluate("() => document.body.innerText")
                                body_after = body_after_raw.lower()
                                # Check for validation/required-field errors (don't mark success)
                                validation_error_phrases = [
                                    "your form needs corrections",
                                    "missing entry for required field",
                                    "required field",
                                    "this field is required",
                                    "please complete",
                                    "fill in the required",
                                    "please fill",
                                    "complete the required",
                                    "answer the required",
                                ]
                                missing_after_submit = []
                                for m in re.finditer(r"missing entry for required field:\s*([^\n]+)", body_after_raw, re.IGNORECASE):
                                    field_text = m.group(1).strip()[:200]
                                    if field_text and field_text not in missing_after_submit:
                                        missing_after_submit.append(field_text)
                                has_validation_error = any(p in body_after for p in validation_error_phrases)
                                if has_validation_error and missing_after_submit:
                                    missing_list_str = "; ".join(missing_after_submit)
                                    action_history.append(f"Submit attempted but form reported missing required fields: {missing_list_str}. Fill these textboxes and try again.")
                                    print(f"Submit failed - validation error. Missing: {missing_after_submit}")
                                    await asyncio.sleep(action_delay)
                                    continue
                                elif has_validation_error:
                                    idx = body_after_raw.lower().find("missing entry for required field")
                                    if idx >= 0:
                                        snippet = body_after_raw[max(0, idx):idx + 500]
                                        for line in snippet.split("\n"):
                                            if ":" in line and ("required" in line.lower() or "missing" in line.lower()):
                                                part = line.split(":", 1)[-1].strip()[:200]
                                                if part:
                                                    missing_after_submit.append(part)
                                    if missing_after_submit:
                                        action_history.append(f"Submit failed - missing: {'; '.join(missing_after_submit)}. Fill these and retry.")
                                        print(f"Submit failed - missing: {missing_after_submit}")
                                        await asyncio.sleep(action_delay)
                                        continue
                                    status = db.JobStatus.FAILED_MISSING_REQUIRED_FIELD
                                    log = "The form reported missing required fields. Add answers in Profile Settings → Application info, then Retry."
                                    app_log = _build_application_log(action_history, submitted_answers)
                                    try: _final_url = await page.url()
                                    except Exception: _final_url = None
                                    db.update_job_status(job_id, status, log, application_log=app_log, apply_url_final=_final_url)
                                    break
                                if any(p in body_after for p in success_phrases):
                                    print("Success confirmed after submit click.")
                                else:
                                    print("Submit clicked; assuming success.")
                            app_log = _build_application_log(action_history, submitted_answers)
                            try: _final_url = await page.url()
                            except Exception: _final_url = None
                            db.update_job_status(job_id, db.JobStatus.SUCCESS, application_log=app_log, apply_url_final=_final_url)
                            break
                        elif action == "SCROLL":
                            await page.mouse.wheel(0, 500)
                            await asyncio.sleep(action_delay)
                        elif action == "CLICK" and target_id:
                            # File inputs: use set_input_files (no click — overlay intercepts). Same as UPLOAD.
                            is_file_input = next((True for i in inputs if i.get("id") == target_id and (i.get("type") or "").lower() == "file"), False)
                            if is_file_input:
                                if target_id in uploaded_ids:
                                    print(f"Already uploaded to {target_id}, skipping.")
                                    await asyncio.sleep(action_delay)
                                    continue
                                pdf_path, is_cover, is_resume = _pdf_for_file_input(inputs, target_id, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                if not is_cover and not is_resume:
                                    print(f"  File input {target_id} is not labeled resume or cover letter; skipping upload.")
                                    await asyncio.sleep(action_delay)
                                    continue
                                if await _file_input_already_has_file(page, f"#{target_id}") and is_cover:
                                    print(f"  File input {target_id} already has a cover letter. Leaving as is.")
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                    continue
                                if is_cover and not pdf_path:
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                    continue
                                if is_cover and pdf_path:
                                    upload_path = _cover_letter_path_for_upload(pdf_path, profile_data, app_data)
                                    await page.set_input_files(f"#{target_id}", upload_path)
                                    _save_submitted_cover_letter(pdf_path, portal_type, app_data)
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                    continue
                                if is_resume:
                                    if pdf_path:
                                        await page.set_input_files(f"#{target_id}", [])
                                        await page.set_input_files(f"#{target_id}", pdf_path)
                                        _save_submitted_resume(job_id, pdf_path, portal_type, app_data)
                                    else:
                                        if selected_version == "original":
                                            ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf", True)
                                        else:
                                            ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf")
                                        if ok and os.path.exists("tmp_resume.pdf"):
                                            await page.set_input_files(f"#{target_id}", [])
                                            await page.set_input_files(f"#{target_id}", "tmp_resume.pdf")
                                            _save_submitted_resume(job_id, "tmp_resume.pdf", portal_type, app_data)
                                        else:
                                            print("Resume PDF generation failed; skipping upload.")
                                            try: _fu = await page.url()
                                            except Exception: _fu = None
                                            db.update_job_status(job_id, db.JobStatus.FAILED_PDF_GENERATION, "Resume PDF could not be generated (run in thread to avoid async conflict). Check console for Playwright errors.", apply_url_final=_fu)
                                            break
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                    continue
                                await asyncio.sleep(action_delay)
                                continue
                            # Skip duplicate CLICK: already clicked this element (e.g. same Yes/No twice)
                            if target_id in clicked_ids:
                                print(f"Already clicked {target_id}, skipping duplicate. Clicking Next/Continue to advance.")
                                action_history[-1] = f"Step {step+1}: Skipped duplicate CLICK on {target_id} (already selected) - {reason}"
                                next_id = None
                                for inp in inputs:
                                    t = (inp.get("text") or "").lower().strip()
                                    if not t:
                                        continue
                                    if t in ("next", "continue") or "next" in t or "continue" in t:
                                        next_id = inp.get("id")
                                        break
                                    if t == "submit" or (t.startswith("submit") and "application" in t):
                                        next_id = inp.get("id")
                                        break
                                if next_id:
                                    await page.click(f"#{next_id}", timeout=config.CLICK_TIMEOUT_MS)
                                    action_history[-1] = f"Step {step+1}: CLICK {next_id} (skipped duplicate {target_id}) - {reason}"
                                await asyncio.sleep(action_delay)
                                continue
                            # If LLM chose one of the stuck Yes/No ids again, click Next/Continue instead
                            if target_id in stuck_click_ids:
                                next_id = None
                                for inp in inputs:
                                    t = (inp.get("text") or "").lower().strip()
                                    if not t:
                                        continue
                                    if t in ("next", "continue") or "next" in t or "continue" in t:
                                        next_id = inp.get("id")
                                        break
                                    if t == "submit" or (t.startswith("submit") and "application" in t):
                                        next_id = inp.get("id")
                                        break
                                if next_id:
                                    print(f"Overriding CLICK {target_id} -> CLICK {next_id} (advance past Yes/No)")
                                    action_history[-1] = f"Step {step+1}: CLICK {next_id} (override - was {target_id}) - {reason}"
                                    await page.click(f"#{next_id}", timeout=config.CLICK_TIMEOUT_MS)
                                else:
                                    print(f"Skipping CLICK on stuck id {target_id}; no Next/Continue found.")
                            else:
                                # Dice: clicking Replace opens a file chooser — supply our resume so the dialog closes with the file set
                                if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                                    target_inp = next((i for i in inputs if i.get("id") == target_id), None)
                                    target_text = ((target_inp.get("text") or target_inp.get("labelOrContext") or "") if target_inp else "").lower().strip()
                                    if target_text == "replace":
                                        # Dice: cannot interact with popup — skip resume, mark done, proceed to cover letter
                                        if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                                            file_inputs_here = [i for i in inputs if (i.get("type") or "").lower() == "file"]
                                            resume_input_id = None
                                            for fi in file_inputs_here:
                                                fid = fi.get("id")
                                                _, _c, is_r = _pdf_for_file_input(inputs, fid, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                                if is_r:
                                                    resume_input_id = fid
                                                    break
                                            if resume_input_id:
                                                uploaded_ids.add(resume_input_id)
                                            dice_resume_uploaded_via_chooser = True
                                            clicked_ids.add(target_id)
                                            action_history[-1] = f"Step {step+1}: Skipped Replace (Dice: no popup) — upload cover letter and proceed - {reason}"
                                            print("[Dice] Skipping popup/Replace; upload cover letter and proceed.")
                                            await asyncio.sleep(1.0)
                                            await asyncio.sleep(action_delay)
                                            continue
                                        file_inputs_here = [i for i in inputs if (i.get("type") or "").lower() == "file"]
                                        resume_path = None
                                        resume_input_id = None
                                        for fi in file_inputs_here:
                                            fid = fi.get("id")
                                            path, is_c, is_r = _pdf_for_file_input(inputs, fid, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                            if is_r:
                                                resume_input_id = fid
                                                if path and os.path.exists(path):
                                                    resume_path = path
                                                    break
                                                resume_path = None
                                                break
                                        if resume_path is None and resume_input_id:
                                            if selected_version == "original":
                                                ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf", True)
                                            else:
                                                ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf")
                                            if ok and os.path.exists("tmp_resume.pdf"):
                                                resume_path = "tmp_resume.pdf"
                                        # Use configured RESUMES_FOLDER (.env) for dialog path when set; else project-relative data/resumes
                                        resume_abs = None
                                        if resume_path and os.path.exists(resume_path):
                                            resume_abs = _resolve_resume_abs(resume_path)
                                            if not os.path.exists(resume_abs):
                                                resume_abs = os.path.abspath(resume_path)
                                        print(f"[Dice] Replace flow: target_id={target_id} | file_inputs={len(file_inputs_here)} | resume_input_id={resume_input_id} | resume_path={resume_path} | resume_abs={resume_abs} | path_exists={bool(resume_abs and os.path.exists(resume_abs))}")
                                        if file_inputs_here and not resume_input_id:
                                            labels = [(i.get("id"), (i.get("labelOrContext") or i.get("text") or "")[:60]) for i in file_inputs_here]
                                            print(f"[Dice] File input labels (no resume id matched): {labels}")
                                        if resume_abs and os.path.exists(resume_abs):
                                            uploaded_via_direct = False
                                            # 1) Try direct set_input_files on resume field first (avoids opening dialog)
                                            if resume_input_id:
                                                try:
                                                    print(f"[Dice] Trying direct set_input_files on resume field #{resume_input_id} (no dialog)...")
                                                    await page.set_input_files(f"#{resume_input_id}", resume_abs)
                                                    _save_submitted_resume(job_id, resume_abs, portal_type, app_data)
                                                    uploaded_ids.add(resume_input_id)
                                                    dice_resume_uploaded_via_chooser = True
                                                    clicked_ids.add(target_id)
                                                    action_history[-1] = f"Step {step+1}: UPLOAD resume to #{resume_input_id} (Dice direct) - {reason}"
                                                    print("Dice: uploaded resume via direct set_input_files (no dialog).")
                                                    uploaded_via_direct = True
                                                except Exception as direct_err:
                                                    print(f"[Dice] Direct set_input_files failed: {direct_err}; will try Replace + file chooser.")
                                            if not uploaded_via_direct:
                                                try:
                                                    print(f"[Dice] Expecting file chooser, then clicking Replace #{target_id} (use absolute path)...")
                                                    async with page.expect_file_chooser(timeout=config.FILE_CHOOSER_TIMEOUT_MS) as fc_info:
                                                        await page.click(f"#{target_id}", timeout=config.CLICK_TIMEOUT_MS)
                                                    file_chooser = await fc_info.value
                                                    await file_chooser.set_files(resume_abs)
                                                    _save_submitted_resume(job_id, resume_abs, portal_type, app_data)
                                                    if resume_input_id:
                                                        uploaded_ids.add(resume_input_id)
                                                    dice_resume_uploaded_via_chooser = True
                                                    clicked_ids.add(target_id)
                                                    action_history[-1] = f"Step {step+1}: CLICK Replace (Dice) + upload via file chooser - {reason}"
                                                    print("Dice: clicked Replace and set resume via file chooser; dialog closed with file.")
                                                except Exception as e:
                                                    traceback.print_exc()
                                                    print(f"[Dice] File chooser failed: {e}. Dialog may be open — will try type path, then paste, then Escape+set_input_files; else skip resume and upload cover letter only.")
                                                    await _diagnose_page(page, f"Dice_Replace_failed_step{step+1}", job_id, save_screenshot=True, extra={"error": str(e), "target_id": target_id})
                                                    # Dialog opens with cursor in "File name" — type complete path (folder + file) and Enter.
                                                    resume_uploaded_here = False
                                                    await asyncio.sleep(1.2)
                                                    try:
                                                        await page.keyboard.type(resume_abs, delay=50)
                                                        await asyncio.sleep(0.3)
                                                        await page.keyboard.press("Enter")
                                                        await asyncio.sleep(1.5)
                                                        _save_submitted_resume(job_id, resume_abs, portal_type, app_data)
                                                        if resume_input_id:
                                                            uploaded_ids.add(resume_input_id)
                                                        dice_resume_uploaded_via_chooser = True
                                                        clicked_ids.add(target_id)
                                                        action_history[-1] = f"Step {step+1}: UPLOAD resume (typed path in dialog) - {reason}"
                                                        print("Dice: typed full path into dialog and Enter; file selected.")
                                                        resume_uploaded_here = True
                                                    except Exception as type_err:
                                                        print(f"[Dice] Typing path failed: {type_err}. Trying paste (clipboard) then Enter...")
                                                    # Try 2: paste from clipboard (Windows: set clipboard then Ctrl+V; pass path via env to avoid quoting)
                                                    if not resume_uploaded_here:
                                                        try:
                                                            env = os.environ.copy()
                                                            env["_RESUME_PATH"] = resume_abs
                                                            proc = await asyncio.create_subprocess_exec(
                                                                "powershell", "-NoProfile", "-Command", "$env:_RESUME_PATH | Set-Clipboard",
                                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=env
                                                            )
                                                            await proc.wait()
                                                            await asyncio.sleep(0.3)
                                                            await page.keyboard.press("Control+v")
                                                            await asyncio.sleep(0.2)
                                                            await page.keyboard.press("Enter")
                                                            await asyncio.sleep(1.5)
                                                            _save_submitted_resume(job_id, resume_abs, portal_type, app_data)
                                                            if resume_input_id:
                                                                uploaded_ids.add(resume_input_id)
                                                            dice_resume_uploaded_via_chooser = True
                                                            clicked_ids.add(target_id)
                                                            action_history[-1] = f"Step {step+1}: UPLOAD resume (pasted path in dialog) - {reason}"
                                                            print("Dice: pasted path into dialog and Enter; file selected.")
                                                            resume_uploaded_here = True
                                                        except Exception as paste_err:
                                                            print(f"[Dice] Paste path failed: {paste_err}. Closing dialog, then set_input_files or skip resume.")
                                                    if not resume_uploaded_here:
                                                        for _ in range(3):
                                                            await page.keyboard.press("Escape")
                                                            await asyncio.sleep(0.3)
                                                        await asyncio.sleep(0.5)
                                                        if resume_input_id:
                                                            try:
                                                                print(f"[Dice] Trying set_input_files on #{resume_input_id} after closing dialog...")
                                                                await page.set_input_files(f"#{resume_input_id}", resume_abs)
                                                                _save_submitted_resume(job_id, resume_abs, portal_type, app_data)
                                                                uploaded_ids.add(resume_input_id)
                                                                dice_resume_uploaded_via_chooser = True
                                                                clicked_ids.add(target_id)
                                                                action_history[-1] = f"Step {step+1}: UPLOAD resume after dialog close - {reason}"
                                                                print("Dice: uploaded resume via set_input_files after Escape.")
                                                                resume_uploaded_here = True
                                                            except Exception as e2:
                                                                pass
                                                        if not resume_uploaded_here:
                                                            if resume_input_id:
                                                                uploaded_ids.add(resume_input_id)
                                                            dice_resume_uploaded_via_chooser = True
                                                            clicked_ids.add(target_id)
                                                            action_history[-1] = f"Step {step+1}: Skipped resume (could not set file in dialog); upload cover letter only - {reason}"
                                                            print("[Dice] Could not change file in dialog. Skipping resume upload; will upload cover letter only.")
                                        else:
                                            if not resume_path:
                                                print(f"[Dice] No resume path (resume_input_id={resume_input_id}); clicking Replace only.")
                                            await page.click(f"#{target_id}", timeout=config.CLICK_TIMEOUT_MS)
                                            clicked_ids.add(target_id)
                                        await asyncio.sleep(1.0)
                                        await asyncio.sleep(action_delay)
                                        continue
                                await page.click(f"#{target_id}", timeout=config.CLICK_TIMEOUT_MS)
                                clicked_ids.add(target_id)
                                if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                                    await asyncio.sleep(1.0)
                                    # If we didn't click Replace (e.g. we clicked three-dot), popup is open — click Replace to open the file dialog
                                    target_inp = next((i for i in inputs if i.get("id") == target_id), None)
                                    target_text = ((target_inp.get("text") or target_inp.get("labelOrContext") or "") if target_inp else "").lower().strip()
                                    if target_text != "replace":
                                        replace_clicked = False
                                        try:
                                            for replace_loc in [
                                                page.get_by_role("button", name=re.compile(r"^Replace$", re.I)),
                                                page.get_by_role("menuitem", name=re.compile(r"^Replace$", re.I)),
                                                page.get_by_text(re.compile(r"^Replace$", re.I)),
                                            ]:
                                                if await replace_loc.count() > 0:
                                                    await replace_loc.first.click(timeout=config.CLICK_TIMEOUT_MS)
                                                    print("Dice: auto-clicked Replace in popup to open file dialog.")
                                                    action_history.append(f"Step {step+1}: CLICK Replace (auto in popup) - {reason}")
                                                    replace_clicked = True
                                                    break
                                        except Exception as rep_err:
                                            print(f"[Dice] Auto-click Replace in popup failed: {rep_err}")
                                        if replace_clicked:
                                            await asyncio.sleep(1.2)
                                            file_inputs_here = [i for i in inputs if (i.get("type") or "").lower() == "file"]
                                            resume_path = None
                                            resume_input_id = None
                                            for fi in file_inputs_here:
                                                fid = fi.get("id")
                                                path, is_c, is_r = _pdf_for_file_input(inputs, fid, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                                if is_r:
                                                    resume_input_id = fid
                                                    resume_path = path if path and os.path.exists(path) else None
                                                    break
                                            if resume_path is None and resume_input_id and tailored_resume:
                                                ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf", True) if selected_version == "original" else await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf")
                                                if ok and os.path.exists("tmp_resume.pdf"):
                                                    resume_path = "tmp_resume.pdf"
                                            resume_abs = None
                                            if resume_path and os.path.exists(resume_path):
                                                resume_abs = _resolve_resume_abs(resume_path)
                                                if not os.path.exists(resume_abs):
                                                    resume_abs = os.path.abspath(resume_path)
                                            if resume_abs and os.path.exists(resume_abs):
                                                try:
                                                    await page.keyboard.type(resume_abs, delay=50)
                                                    await asyncio.sleep(0.3)
                                                    await page.keyboard.press("Enter")
                                                    await asyncio.sleep(1.5)
                                                    _save_submitted_resume(job_id, resume_abs, portal_type, app_data)
                                                    if resume_input_id:
                                                        uploaded_ids.add(resume_input_id)
                                                    dice_resume_uploaded_via_chooser = True
                                                    action_history.append(f"Step {step+1}: UPLOAD resume (typed complete path in File name) - {reason}")
                                                    print("Dice: typed complete path in File name dialog after auto Replace; file selected.")
                                                except Exception as type_err:
                                                    print(f"[Dice] Type path in dialog after auto Replace failed: {type_err}")
                                            await asyncio.sleep(1.0)
                            await asyncio.sleep(action_delay)
                        elif action == "TYPE" and target_id:
                            if target_id in filled_ids:
                                print(f"Already filled {target_id}, skipping. Click Next/Continue to go to next question.")
                                await asyncio.sleep(action_delay)
                                continue
                            is_file = next((True for i in inputs if i.get('id') == target_id and (i.get('type') or '').lower() == 'file'), False)
                            if is_file:
                                print(f"Treating file input {target_id} as UPLOAD (LLM said TYPE).")
                                pdf_path, is_cover, is_resume = _pdf_for_file_input(inputs, target_id, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                                if not is_cover and not is_resume:
                                    print(f"  File input not labeled resume or cover letter; skipping.")
                                    await asyncio.sleep(action_delay)
                                elif await _file_input_already_has_file(page, f"#{target_id}") and is_cover:
                                    print(f"  File input already has a cover letter. Leaving as is.")
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                elif is_cover and not pdf_path:
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                elif is_cover and pdf_path:
                                    upload_path = _cover_letter_path_for_upload(pdf_path, profile_data, app_data)
                                    await page.set_input_files(f"#{target_id}", upload_path)
                                    _save_submitted_cover_letter(pdf_path, portal_type, app_data)
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                                elif is_resume:
                                    if pdf_path:
                                        await page.set_input_files(f"#{target_id}", [])
                                        await page.set_input_files(f"#{target_id}", pdf_path)
                                        _save_submitted_resume(job_id, pdf_path, portal_type, app_data)
                                    else:
                                        if selected_version == 'original':
                                            ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf", True)
                                        else:
                                            ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf")
                                        if ok and os.path.exists("tmp_resume.pdf"):
                                            await page.set_input_files(f"#{target_id}", [])
                                            await page.set_input_files(f"#{target_id}", "tmp_resume.pdf")
                                            _save_submitted_resume(job_id, "tmp_resume.pdf", portal_type, app_data)
                                        else:
                                            print("Resume PDF generation failed; skipping upload.")
                                            try: _fu = await page.url()
                                            except Exception: _fu = None
                                            db.update_job_status(job_id, db.JobStatus.FAILED_PDF_GENERATION, "Resume PDF could not be generated. Check console for Playwright errors.", application_log=_build_application_log(action_history, submitted_answers), apply_url_final=_fu)
                                            break
                                    uploaded_ids.add(target_id)
                                    await asyncio.sleep(action_delay)
                            else:
                                # Only fill actual inputs/textareas; buttons and other elements cause "not editable" errors
                                target_inp = next((i for i in inputs if i.get("id") == target_id), None)
                                tag = (target_inp.get("tag") or "").upper()
                                type_attr = (target_inp.get("type") or "").lower()
                                is_fillable = tag in ("INPUT", "TEXTAREA", "SELECT") and type_attr not in ("button", "submit", "hidden", "image", "reset")
                                if not is_fillable:
                                    print(f"[TYPE] Skipping fill: #{target_id} is {tag} type={type_attr} (not an editable input). Find the actual text field for this value.")
                                    action_history[-1] = f"Step {step+1}: Skipped TYPE on {target_id} (element is {tag or 'unknown'}/button — not fillable). Find the INPUT or TEXTAREA for this value."
                                    await asyncio.sleep(action_delay)
                                else:
                                    # Avoid select-all for role/title fields: set value via JS so we don't trigger focus/select-all
                                    label_or_reason = (reason or target_inp.get("labelOrContext") or target_inp.get("text") or "").lower()
                                    is_role_like = any(k in label_or_reason for k in ("role", "title", "position", "current job", "job title"))
                                    if is_role_like:
                                        try:
                                            await page.evaluate(f'''() => {{
                                                const el = document.querySelector("#{target_id}");
                                                if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA")) {{
                                                    el.value = {json.dumps(value)};
                                                    el.dispatchEvent(new Event("input", {{ bubbles: true }}));
                                                    el.dispatchEvent(new Event("change", {{ bubbles: true }}));
                                                }}
                                            }}''')
                                        except Exception as e:
                                            print(f"[TYPE] Set value via JS failed for {target_id}: {e}, falling back to fill()")
                                            await page.fill(f"#{target_id}", value, timeout=config.CLICK_TIMEOUT_MS)
                                    else:
                                        await page.fill(f"#{target_id}", value, timeout=config.CLICK_TIMEOUT_MS)
                                    filled_ids.add(target_id)
                                    submitted_answers.append((reason.strip() or target_id, value or ""))
                                    await asyncio.sleep(action_delay)
                        elif action == "UPLOAD" and target_id:
                            if target_id in uploaded_ids:
                                print(f"Already uploaded to {target_id}, skipping. Click Next/Continue to advance.")
                                await asyncio.sleep(action_delay)
                                continue
                            pdf_path, is_cover, is_resume = _pdf_for_file_input(inputs, target_id, cover_letter_path, profile_id, profile_data, tailored_resume, selected_version)
                            if not is_cover and not is_resume:
                                print(f"  File input not labeled resume or cover letter; skipping UPLOAD.")
                                await asyncio.sleep(action_delay)
                                continue
                            if await _file_input_already_has_file(page, f"#{target_id}") and is_cover:
                                print(f"  File input already has a cover letter. Leaving as is.")
                                uploaded_ids.add(target_id)
                                await asyncio.sleep(action_delay)
                                continue
                            if is_cover and not pdf_path:
                                uploaded_ids.add(target_id)
                                await asyncio.sleep(action_delay)
                                continue
                            if is_cover and pdf_path:
                                upload_path = _cover_letter_path_for_upload(pdf_path, profile_data, app_data)
                                print(f"Uploading cover letter ({os.path.basename(upload_path)})...")
                                await page.set_input_files(f"#{target_id}", upload_path)
                                _save_submitted_cover_letter(pdf_path, portal_type, app_data)
                                uploaded_ids.add(target_id)
                                await asyncio.sleep(action_delay)
                                continue
                            if is_resume:
                                if pdf_path:
                                    print(f"Uploading resume ({os.path.basename(pdf_path)})...")
                                    await page.set_input_files(f"#{target_id}", [])
                                    await page.set_input_files(f"#{target_id}", pdf_path)
                                    _save_submitted_resume(job_id, pdf_path, portal_type, app_data)
                                else:
                                    if selected_version == 'original':
                                        print("No original PDF on disk; generating from resume text (plain, no emphasis)...")
                                        ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf", True)
                                    else:
                                        print(f"Generating High-Fidelity PDF for {selected_version} Resume...")
                                        ok = await asyncio.to_thread(generate_pdf_from_markdown, tailored_resume, "tmp_resume.pdf")
                                    if ok and os.path.exists("tmp_resume.pdf"):
                                        await page.set_input_files(f"#{target_id}", [])
                                        await page.set_input_files(f"#{target_id}", "tmp_resume.pdf")
                                        _save_submitted_resume(job_id, "tmp_resume.pdf", portal_type, app_data)
                                    else:
                                        print("Resume PDF generation failed.")
                                        try: _fu = await page.url()
                                        except Exception: _fu = None
                                        db.update_job_status(job_id, db.JobStatus.FAILED_PDF_GENERATION, "Resume PDF could not be generated. Check console for Playwright errors.", apply_url_final=_fu)
                                        break
                                uploaded_ids.add(target_id)
                                await asyncio.sleep(action_delay)
                        else:
                            if action not in ("TYPE", "CLICK", "SCROLL", "SUBMIT", "UPLOAD", "ASK_USER", "DONE"):
                                print("Invalid command received from LLM.")
                        
                    except Exception as eval_err:
                        traceback.print_exc()
                        print(f"Error executing LLM command: {eval_err}")
                        try:
                            await _diagnose_page(page, "LLM_command_error", job_id, save_screenshot=True, extra={"error": str(eval_err)})
                        except Exception: pass
                        await asyncio.sleep(2)
                    else: # This else block executes if the loop completes without a 'break'
                        log = "Last actions:\n" + "\n".join(action_history[-10:]) if action_history else "Reached max steps without completing."
                    print(f"Application for job {job_id} reached max steps without completion.")
                    app_log = _build_application_log(action_history, submitted_answers)
                    try: _final_url = await page.url()
                    except Exception: _final_url = None
                    db.update_job_status(job_id, db.JobStatus.FAILED_MAX_STEPS_REACHED, log, application_log=app_log, apply_url_final=_final_url)
        except Exception as e:
            tb = traceback.format_exc()
            print(f"Application failed for job {job_id}: {e}")
            print(tb)
            err_text = str(e).lower()
            if "browser" in err_text or "target closed" in err_text or "context" in err_text or "exit" in err_text or "21" in tb or "econnrefused" in err_text:
                log = (
                    "Could not connect to Edge (or browser closed).\n"
                    "Fix: 1) Run 1_start_edge_for_bot.bat and wait for Edge to open.\n"
                    "     2) In .env set BROWSER_CDP_URL (see .env.example).\n"
                    "     3) Run 2_run_applicator.bat again.\n\n" + tb
                )
            else:
                log = tb
            try:
                app_log = _build_application_log(action_history, submitted_answers)
            except NameError:
                app_log = None
            try: _final_url = await page.url()
            except Exception: _final_url = None
            db.update_job_status(job_id, db.JobStatus.FAILED, log, application_log=app_log, apply_url_final=_final_url)
            print("Failure reason saved. In the app, click 'Failure reason' on this job to see details.")
        finally:
            if (portal_type or "").strip().lower() == db.PortalType.DICE.value.lower():
                if page:
                    try:
                        await page.close()
                        print("Closed Dice application tab.")
                    except Exception as e:
                        print(f"Could not close tab: {e}")
            else:
                if context:
                    await context.close()
            # Don't close browser — it's the user's Edge (CDP)

async def run_applicator_queue():
    """Pulls jobs ready to apply and processes them sequentially. Only Ashby portal is supported for now."""
    
    conn = db.sqlite3.connect(db.DB_PATH)
    ashby_val = db.PortalType.ASHBY.value
    ready_df = pd.read_sql_query(
        "SELECT * FROM jobs WHERE status IN (?, ?) AND (portal_type = ? OR (portal_type IS NULL AND url LIKE '%ashby%'))",
        conn,
        params=(db.JobStatus.READY_TO_APPLY, db.JobStatus.READY_TO_APPLY_ORIGINAL_PDF, ashby_val),
    )
    conn.close()
    # Normalize: treat NULL portal_type but ashby URL as Ashby for this run
    if not ready_df.empty and 'portal_type' in ready_df.columns:
        ready_df = ready_df.copy()
        mask = ready_df['portal_type'].isna() & ready_df['url'].str.lower().str.contains('ashby', na=False)
        ready_df.loc[mask, 'portal_type'] = ashby_val

    if ready_df.empty:
        print(f"No jobs currently marked as 'Ready to Apply' with portal {ashby_val}.")
        print("")
        print("To queue jobs for the bot:")
        print("  1. Open the Streamlit app (Job Queue & Tailoring tab).")
        print("  2. For each job: pick a Profile -> Proceed -> then click 'Approve for Bot'.")
        print(f"  3. The job status must show 'Queued' and Portal '{ashby_val}'.")
        print("  4. Then run this script again.")
        return False

    max_per_run = config.BOT_MAX_JOBS_PER_RUN
    jobs_to_run = ready_df.head(max_per_run)
    if len(ready_df) > max_per_run:
        print(f"Limiting to {max_per_run} job(s) this run ({len(ready_df)} queued). Run again later for the rest.")
    print(f"Found {len(jobs_to_run)} job(s) to apply now. Edge will open in a moment...")

    for idx, job in jobs_to_run.iterrows():
        job_id = job['id']
        url = job['url']
        raw_prof = job.get('target_profile_id')
        if raw_prof is None or (isinstance(raw_prof, float) and math.isnan(raw_prof)):
            profile_id = None
        else:
            try:
                profile_id = int(raw_prof)
            except (TypeError, ValueError):
                profile_id = None
        if profile_id is None:
            print(f"SKIP job {job_id}: no profile assigned. In the app, move to Pending and pick a profile, then Proceed and Approve for Bot.")
            db.update_job_status(job_id, db.JobStatus.FAILED_NO_PROFILE, "Job had no profile assigned. Move to Pending, pick a profile, Proceed, then Approve for Bot.")
            continue
        selected_version = job.get('selected_resume_version') or 'original'
        
        # Decide which text to bundle purely for the LLM context prompt and fallback generation
        if selected_version == 'enhanced':
            text_to_use = job.get('enhanced_resume_text') or job.get('tailored_resume_text') or ""
        elif selected_version == 'tailored':
            text_to_use = job.get('tailored_resume_text') or ""
        else:
            prof_data = db.get_profile_by_id(profile_id)
            text_to_use = prof_data[5] if prof_data else ""
            
        portal_type = (job.get('portal_type') or db.get_portal_from_url(url) or db.PortalType.ASHBY.value)
        job_company = (job.get('company') or '').strip()
        job_title = (job.get('title') or '').strip()
        cl_path = job.get('cover_letter_path')
        if cl_path and not os.path.exists(cl_path):
            cl_path = None
        if not cl_path and os.path.exists(os.path.join(config.COVER_LETTERS_DIR, f"{job_id}.pdf")):
            cl_path = os.path.join(config.COVER_LETTERS_DIR, f"{job_id}.pdf")
        print(f"\n>>> Opening Edge for job {job_id}: {job_title} at {job_company} [Portal: {portal_type}] <<<\n")
        try:
            await apply_to_job(job_id, url, profile_id, text_to_use, selected_version, portal_type, job_company=job_company, job_title=job_title, cover_letter_path=cl_path)
        except Exception as e:
            print(f"Job {job_id} failed with error: {e}")
            print(traceback.format_exc())
            db.update_job_status(job_id, db.JobStatus.FAILED, traceback.format_exc())
        await asyncio.sleep(config.APPLY_SLEEP_BETWEEN_JOBS_SEC)
    return True

if __name__ == "__main__":
    asyncio.run(run_applicator_queue())
