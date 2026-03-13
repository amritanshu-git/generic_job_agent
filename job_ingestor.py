import asyncio
from playwright.async_api import async_playwright
import database as db
import os
import json
from openai import AsyncOpenAI
from dotenv import load_dotenv

load_dotenv()

# When showing the browser: use Edge (like applicator), wait for full load, and stay open so you can see
SCRAPER_VIEWER_DELAY_SEC = int(os.getenv("SCRAPER_VIEWER_DELAY_SEC", "10"))  # seconds to keep page visible before close
SCRAPER_PAGE_WAIT_SEC = int(os.getenv("SCRAPER_PAGE_WAIT_SEC", "6"))         # seconds to wait after load before extracting


async def fetch_page_context(url: str, headless: bool = True) -> dict:
    """Uses Playwright to render the page and extract text and links. Set headless=False to show Edge and keep it visible."""
    print(f"Starting fetch for: {url} (headless={headless})")
    context_data = {"text": "", "links": []}
    async with async_playwright() as p:
        if headless:
            browser = await p.chromium.launch(headless=True)
        else:
            # Use Edge (like applicator) so you see the same browser; run slow so you can watch
            browser = await p.chromium.launch(
                headless=False,
                channel="msedge",
                slow_mo=400,
            )
        context = await browser.new_context()
        page = await context.new_page()
        try:
            if headless:
                await page.goto(url, wait_until="domcontentloaded", timeout=15000)
                await asyncio.sleep(3)
            else:
                # Visible run: wait for full load so the page paints and you can see it
                await page.goto(url, wait_until="load", timeout=25000)
                await asyncio.sleep(SCRAPER_PAGE_WAIT_SEC)

            # Extract full body text and links
            context_data["text"] = await page.evaluate("() => document.body.innerText")
            context_data["links"] = await page.evaluate('''() => {
                return Array.from(document.querySelectorAll('a')).map(a => ({
                    text: (a.innerText || "").trim().substring(0, 100),
                    href: a.href
                })).filter(a => a.text && a.href && a.href.startsWith("http"));
            }''')

            if not headless:
                # Keep page open so you can see what was loaded before we close
                print(f"Page loaded. You have {SCRAPER_VIEWER_DELAY_SEC}s to view it, then closing.")
                await asyncio.sleep(SCRAPER_VIEWER_DELAY_SEC)
        except Exception as e:
            print(f"Error fetching URL: {e}")
        finally:
            await browser.close()
            
    return context_data

async def analyze_and_ingest_job(url: str, max_jobs: int = 5, headless: bool = True) -> bool:
    """
    Fetches raw text and links from a URL. Uses OpenAI to extract structured
    company/title details for a single job OR a list of search results.
    Adds at most max_jobs jobs to local SQLite per run.
    Returns True if successfully ingested at least one job.
    """
    openai_key = os.getenv("OPENAI_API_KEY")
    if not openai_key or openai_key == "your_api_key_here":
        print("ERROR: Invalid OpenAI API Key setup in .env")
        return False
        
    page_context = await fetch_page_context(url, headless=headless)
    page_text = page_context["text"]
    page_links = page_context["links"]
    
    if not page_text or len(page_text.strip()) < 50:
        print("ERROR: Failed to extract meaningful text from the page.")
        return False
        
    client = AsyncOpenAI(api_key=openai_key)
    openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    
    links_json = json.dumps(page_links[:150]) # cap to avoid token limits
    
    prompt = f"""
    You are an expert job extractor. Read the following text and links scraped from a webpage.
    Determine if this page represents a SINGLE specific job posting, or a SEARCH LIST of multiple job postings (e.g. Indeed search results).
    
    Return strictly a JSON object with this schema:
    - page_type: "SINGLE_JOB" or "JOB_LIST"
    - jobs: An array of objects, where each object has:
        - job_title: (str) The title of the role
        - company_name: (str) The name of the company hiring (or "Unknown")
        - url: (str) The direct application link to this specific job. If SINGLE_JOB, it should match the original URL. If JOB_LIST, pick the most relevant link from the extracted links list. Each URL must be unique in the list.
        - full_description: (str) The raw job description details. For JOB_LIST, this might be short or empty.
        - portal_source: (str) Guess the website host/portal.
        - location: (str, optional) Job location e.g. "Remote", "New York, NY", or empty string.
        - external_job_id: (str, optional) The portal's job id or slug if visible in the URL or page (e.g. last path segment of the job URL).
    For JOB_LIST pages: return as many distinct jobs as you can find (at least 20), so we can add new ones and skip any that are already saved.
    
    Original URL: {url}
    
    Page Text Context:
    {page_text[:7000]}
    
    Page Links Context:
    {links_json}
    """
    
    print("Calling OpenAI to analyze page context...")
    try:
        response = await client.chat.completions.create(
            model=openai_model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are a specialized parser returning valid JSON."},
                {"role": "user", "content": prompt}
            ]
        )
        
        result = json.loads(response.choices[0].message.content)
        page_type = result.get('page_type', 'SINGLE_JOB')
        jobs = result.get('jobs', [])
        
        print(f"Detected page type: {page_type} with {len(jobs)} jobs. Will add up to {max_jobs} new (skip duplicates).")
        added_any = False
        added_count = 0
        for job_data in jobs:
            if added_count >= max_jobs:
                break
            title = job_data.get('job_title', 'Unknown Title')
            company = job_data.get('company_name', 'Unknown Company')
            desc = job_data.get('full_description', '')
            source = job_data.get('portal_source', 'Direct Link')
            job_url = job_data.get('url', url)
            location = (job_data.get('location') or '').strip() or None
            external_job_id = (job_data.get('external_job_id') or '').strip() or None
            
            print(f"Parsed Job: {title} @ {company} via {source}" + (f" ({location})" if location else ""))
            portal_type = db.get_portal_from_url(job_url)
            if not external_job_id:
                external_job_id = db.get_external_job_id_from_url(job_url, portal_type)
            added = db.add_job_if_not_exists(job_url, title, company, source, portal_type, location=location, external_job_id=external_job_id)
            
            if added:
                added_any = True
                added_count += 1
                if desc:
                    conn = db.sqlite3.connect(db.DB_PATH)
                    cur = conn.cursor()
                    try:
                        cur.execute("ALTER TABLE jobs ADD COLUMN description TEXT")
                    except:
                        pass 
                    cur.execute("UPDATE jobs SET description=? WHERE url=?", (desc, job_url))
                    conn.commit()
                    conn.close()
                    
        return added_any
        
    except Exception as e:
        print(f"AI Parse/DB Error: {e}")
        return False

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        test_url = sys.argv[1]
        asyncio.run(analyze_and_ingest_job(test_url))
    else:
        print("Provide a URL to ingest.")
