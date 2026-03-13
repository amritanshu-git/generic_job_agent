# Scraper – How It Works

The scraper (AI ingestion) pulls job postings from a **job search URL** into your **Pending** queue so you can tailor resumes and run the applicator bot. It does **not** use a traditional site-specific scraper; it uses **Playwright + OpenAI** to read the page and extract jobs.

---

## 1. Where you use it

- **App:** Open the Streamlit app → **Scrape Job Boards** tab.
- **Input:** Paste a **Job Search URL** (e.g. a LinkedIn Jobs search, an Indeed results page, or a **single job posting URL**).
- **Action:** Click **Start AI Ingestion**.

---

## 2. What runs under the hood

### Step 1: Fetch the page (Playwright)

- **`job_ingestor.fetch_page_context(url)`** runs a **headless Chromium** browser (Playwright).
- It opens the URL, waits for `domcontentloaded`, then waits **3 seconds** so React/Vue-style apps can render.
- It extracts:
  - **Full page text:** `document.body.innerText`
  - **Links:** all `<a>` tags with `href` and text (up to 150 links used later), so the AI can match “Apply” / job links to URLs.

If the page returns too little text (< 50 chars), ingestion stops and no jobs are added.

### Step 2: AI extraction (OpenAI)

- **`job_ingestor.analyze_and_ingest_job(url, max_jobs=5)`** sends to OpenAI:
  - The **page text** (first ~7000 chars)
  - The **list of links** (first 150)
  - The **original URL**
- **Prompt job:** The model is asked to decide:
  - **SINGLE_JOB** – one job posting (e.g. one company’s job page).
  - **JOB_LIST** – multiple jobs (e.g. search results).
- For each job the model returns:
  - **job_title**, **company_name**, **url** (direct link to that job), **full_description**, **portal_source**, and optionally **location**, **external_job_id**.

The same flow handles both a single job URL and a search/results page; the AI infers which it is and how many jobs to return.

### Step 3: Save to database (dedupe by URL)

- For each extracted job (up to **max_jobs**, default **5**):
  - **Portal type** is set from the job URL (e.g. Ashby, LinkedIn) via **`db.get_portal_from_url(job_url)`**.
  - **External job ID** is parsed from the URL when possible (e.g. Ashby slug) via **`db.get_external_job_id_from_url()`**.
  - **`db.add_job_if_not_exists(...)`** is called with: url, title, company, source, portal_type, location, external_job_id.
- **Uniqueness:** Jobs are deduplicated by **URL**. If that URL already exists in the DB, the job is **not** inserted again.
- If the table has a **description** column, the **full_description** from the AI is stored for that job.

---

## 3. Flow summary

```
You paste URL → Scraper UI (Start AI Ingestion)
       ↓
Playwright opens URL → gets body text + links
       ↓
OpenAI gets text + links → returns page_type + list of jobs (title, company, url, description, etc.)
       ↓
For each job (max 5): get portal from URL → add_job_if_not_exists (by URL)
       ↓
New jobs appear in Pending queue (Dashboard / Applicator tab).
```

---

## 4. Limits and behavior

| Item | Detail |
|------|--------|
| **Max jobs per run** | 5 (configurable in code: `max_jobs=5` in the UI call). |
| **Deduplication** | By job **URL** only. Same URL = not added again. |
| **Portal detection** | From URL (e.g. ashbyhq.com → Ashby). Used later by the applicator (e.g. Ashby flow). |
| **Run from CLI** | `python job_ingestor.py <url>` runs ingestion for that URL (no UI). |

---

## 5. Files involved

| File | Role |
|------|------|
| **`components/scraper_ui.py`** | Streamlit “Scrape Job Boards” tab: input URL, button, calls `job_ingestor.analyze_and_ingest_job(url, max_jobs=5)`. |
| **`job_ingestor.py`** | `fetch_page_context(url)` (Playwright), `analyze_and_ingest_job(url, max_jobs)` (OpenAI + DB). |
| **`database.py`** | `get_portal_from_url`, `get_external_job_id_from_url`, `add_job_if_not_exists`; stores jobs in `jobs` table. |

---

## 6. What the scraper does *not* do

- It does **not** log into LinkedIn or any site; it only reads the page you give it (public or already-logged-in session if you opened the URL in a logged-in browser and the URL is the same).
- It does **not** click “Load more” or paginate; it only processes the **one** page you paste.
- It does **not** apply to jobs; that is done by the **applicator** (separate flow).

If you want, we can add a short “Scraper” section to the main README that points to this guide.
