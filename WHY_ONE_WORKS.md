# Why job scraping works but applying needed a workaround

## In short

| Step | What runs | Browser | Why it works or not |
|------|-----------|---------|----------------------|
| **Pull jobs** (Scraper) | Playwright’s own Chromium, headless | No Edge/Chrome from your PC | Same browser engine runs briefly in the background; no profile, no exit 21. |
| **Apply** (Applicator) | Your Edge, controlled by the script | Edge you start with a special flag | Script **connecting** to Edge works; script **launching** Edge from code was failing (exit 21) on this setup. |

So: **pulling jobs** uses a different, simpler browser path than **applying**. Applying works when we **don’t** launch the browser from code and instead **connect** to an Edge you’ve already started.

---

## What you should do to easily apply

**Easiest: one double‑click**

1. Double‑click **`apply_to_jobs.bat`** in this folder.
2. It will:
   - Close any open Edge (so the next Edge is the one with debugging).
   - Start Edge with remote debugging (port 9222).
   - Wait a few seconds.
   - Run the applicator (which connects to that Edge and fills/upload/submits).

3. Use the app (http://localhost:8501) to add jobs, tailor, and **Approve for Bot** so jobs are **Queued**. Then run **`apply_to_jobs.bat`** whenever you want to apply to those queued jobs.

**If you prefer not to close Edge**

- Close all Edge windows yourself, then double‑click **`start_edge_for_bot.bat`**, wait until Edge is open, then run **`python run_applicator.py`** (or the Applicator Bot window from `run_both.bat`).

---

## Summary

- **Scraper** = headless Chromium (different path) → works for pulling jobs.
- **Applicator** = your Edge, started by you (or by `apply_to_jobs.bat`) and then connected to by the script → works for applying.
- **To apply easily:** queue jobs in the app, then run **`apply_to_jobs.bat`** once.
