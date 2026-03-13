import asyncio
import os
import sys
import time
import warnings
from dotenv import load_dotenv

# Suppress pymupdf_layout suggestion (optional package for PDF layout)
warnings.filterwarnings("ignore", message=".*pymupdf_layout.*")
from agent_applicator import run_applicator_queue

load_dotenv()

if __name__ == "__main__":
    print("=== Applicator Bot ===")
    run_once = os.getenv("APPLY_RUN_ONCE", "").strip().lower() in ("1", "true", "yes")
    interval_sec = max(60, int(os.getenv("APPLY_POLL_INTERVAL_SEC", "300")))  # default 5 min, minimum 1 min

    if run_once:
        print("Checking for queued jobs (Ready to Apply)...")
        asyncio.run(run_applicator_queue())
        print("\nDone.")
    else:
        print("Checking for queued jobs. If none, will re-check every {} minute(s). Press Ctrl+C to stop.".format(interval_sec // 60))
        while True:
            had_jobs = asyncio.run(run_applicator_queue())
            if had_jobs:
                print("\nChecking again for more jobs...")
            else:
                print("\nNo jobs. Next check in {} minute(s)...".format(interval_sec // 60))
                time.sleep(interval_sec)
    if sys.platform == "win32":
        input("Press Enter to close this window.")
