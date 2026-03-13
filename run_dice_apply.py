import asyncio
import os
import sys
import time
import warnings
from dotenv import load_dotenv

warnings.filterwarnings("ignore", message=".*pymupdf_layout.*")
from agent_dice_apply import run_dice_apply_queue

load_dotenv()

if __name__ == "__main__":
    print("=== Dice Apply Bot ===")
    run_once = os.getenv("APPLY_RUN_ONCE", "").strip().lower() in ("1", "true", "yes")
    interval_sec = max(60, int(os.getenv("APPLY_POLL_INTERVAL_SEC", "300")))  # default 5 min, minimum 1 min

    if run_once:
        print("Checking for Dice jobs (Ready to Apply)...")
        asyncio.run(run_dice_apply_queue())
        print("\nDone.")
    else:
        print("Checking for Dice jobs. If none, will re-check every {} minute(s). Press Ctrl+C to stop.".format(interval_sec // 60))
        while True:
            had_jobs = asyncio.run(run_dice_apply_queue())
            if had_jobs:
                print("\nChecking again for more jobs...")
            else:
                print("\nNo jobs. Next check in {} minute(s)...".format(interval_sec // 60))
                time.sleep(interval_sec)
    if sys.platform == "win32":
        input("Press Enter to close this window.")
