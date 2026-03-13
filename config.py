"""
Central configuration from environment. Use these constants instead of hardcoded values.
"""
import os
from enum import Enum

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


class PortalType(str, Enum):
    """Supported job portals. Use .value for DB storage and URL detection."""
    ASHBY = "Ashby"
    DICE = "Dice"
    GENERIC = "Generic"


# ----- Data paths (all from env with defaults) -----
DATA_DIR = os.getenv("DATA_DIR", "data").strip().replace("\\", "/").rstrip("/") or "data"
SUBMITTED_BASE = os.path.join(DATA_DIR, "submitted")
RESUMES_DIR = os.path.join(DATA_DIR, "resumes")
COVER_LETTERS_DIR = os.path.join(DATA_DIR, "cover_letters")
SUBMITTED_RESUMES_DIR = os.path.join(DATA_DIR, "submitted_resumes")

def _abs_data_path(rel_path: str) -> str:
    """Absolute path for a path under DATA_DIR (e.g. data/resumes -> abs)."""
    p = os.path.join(DATA_DIR, rel_path.replace("data/", "").replace("data\\", "").lstrip("/\\"))
    return os.path.abspath(p)


# ----- Database -----
DB_PATH = os.getenv("DB_PATH", "jobs.db")


# ----- Browser / CDP -----
BROWSER_CDP_URL = (os.getenv("BROWSER_CDP_URL", "http://127.0.0.1:9222").strip() or "http://127.0.0.1:9222").replace("localhost", "127.0.0.1")
DICE_SEARCH_CDP_URL = os.getenv("DICE_SEARCH_CDP_URL", "").strip() or None  # e.g. http://127.0.0.1:9223 for Chrome
CDP_CONNECT_TIMEOUT_MS = int(os.getenv("CDP_CONNECT_TIMEOUT_MS", "10000"))
PAGE_GOTO_TIMEOUT_MS = int(os.getenv("PAGE_GOTO_TIMEOUT_MS", "60000"))
PAGE_NETWORK_IDLE_TIMEOUT_MS = int(os.getenv("PAGE_NETWORK_IDLE_TIMEOUT_MS", "8000"))
CLICK_TIMEOUT_MS = int(os.getenv("CLICK_TIMEOUT_MS", "5000"))
FILE_CHOOSER_TIMEOUT_MS = int(os.getenv("FILE_CHOOSER_TIMEOUT_MS", "10000"))
SCROLL_VIEW_TIMEOUT_MS = int(os.getenv("SCROLL_VIEW_TIMEOUT_MS", "3000"))


# ----- Applicator bot -----
BOT_MAX_STEPS = int(os.getenv("BOT_MAX_STEPS", "40"))
BOT_STEP_DELAY_SEC = int(os.getenv("BOT_STEP_DELAY", "4"))
BOT_ACTION_DELAY_SEC = int(os.getenv("BOT_ACTION_DELAY", "2"))
BOT_MAX_JOBS_PER_RUN = int(os.getenv("BOT_MAX_JOBS_PER_RUN", "2"))
APPLY_SLEEP_BETWEEN_JOBS_SEC = int(os.getenv("APPLY_SLEEP_BETWEEN_JOBS_SEC", "3"))
APPLY_POLL_INTERVAL_SEC = max(60, int(os.getenv("APPLY_POLL_INTERVAL_SEC", "300")))
APPLY_RUN_ONCE = (os.getenv("APPLY_RUN_ONCE", "").strip().lower() in ("1", "true", "yes"))


# ----- Dice -----
DICE_MAX_JOBS = int(os.getenv("DICE_MAX_JOBS", "20"))
DICE_MAX_JOBS_APPLY = int(os.getenv("DICE_MAX_JOBS_APPLY", os.getenv("BOT_MAX_JOBS_PER_RUN", "5")))
DICE_SEARCH_QUERY = os.getenv("DICE_SEARCH_QUERY", "AI engineer")
DICE_LOCATION = os.getenv("DICE_LOCATION", "Bay Area")
DICE_STEP_DELAY_SEC = int(os.getenv("DICE_STEP_DELAY", "3"))
DICE_EASY_APPLY = (os.getenv("DICE_EASY_APPLY", "yes") or "yes").strip().lower() == "yes"
DICE_WORK_TYPE = (os.getenv("DICE_WORK_TYPE", "any") or "any").strip().lower()
DICE_WILLING_SPONSOR = (os.getenv("DICE_WILLING_SPONSOR", "0") or "0").strip().lower() in ("1", "true", "yes")
# Posted date: "today" = only today's jobs (clicks Today radio on Dice), "all" = no date filter
DICE_POSTED_DATE = (os.getenv("DICE_POSTED_DATE", "today") or "today").strip().lower()
DICE_PAGE_GOTO_TIMEOUT_MS = int(os.getenv("DICE_PAGE_GOTO_TIMEOUT_MS", "25000"))


# ----- Tailor -----
TAILOR_POLL_INTERVAL_SEC = max(60, int(os.getenv("TAILOR_POLL_INTERVAL_SEC", "300")))
TAILOR_RUN_ONCE = (os.getenv("TAILOR_RUN_ONCE", "").strip().lower() in ("1", "true", "yes"))


# ----- Scraper / ingestor -----
SCRAPER_VIEWER_DELAY_SEC = int(os.getenv("SCRAPER_VIEWER_DELAY_SEC", "10"))
SCRAPER_PAGE_WAIT_SEC = int(os.getenv("SCRAPER_PAGE_WAIT_SEC", "6"))
SCRAPER_GOTO_TIMEOUT_MS = int(os.getenv("SCRAPER_GOTO_TIMEOUT_MS", "15000"))
SCRAPER_GOTO_LOAD_TIMEOUT_MS = int(os.getenv("SCRAPER_GOTO_LOAD_TIMEOUT_MS", "25000"))


# ----- LLM (optional: can still use os.getenv at call sites) -----
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "5000"))
JOB_DESC_TRIM_LEN = int(os.getenv("JOB_DESC_TRIM_LEN", "2000"))


# ----- Resume folder override (for file dialog path on Dice) -----
RESUMES_FOLDER = os.getenv("RESUMES_FOLDER", "").strip()
