import asyncio
from playwright.async_api import async_playwright
import database as db

async def scrape_jobs(search_url: str):
    """
    Navigates to a job search URL, extracts job listings, 
    and saves them to the database as 'Pending'.
    """
    print(f"Starting scraper for: {search_url}")
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False) # Visually see it for now
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = await context.new_page()
        
        try:
            await page.goto(search_url, wait_until="networkidle")
            # Wait for some listings to appear
            await asyncio.sleep(3) 
            
            # This is highly dependent on the target site (e.g., LinkedIn vs Indeed)
            # For demonstration, we will just try to find standard links that look like jobs
            
            # Simple heuristic: look for links containing '/jobs/view' or similar
            links = await page.eval_on_selector_all(
                "a", "(elements) => elements.map(e => ({href: e.href, text: e.innerText}))"
            )
            
            found_jobs = 0
            for link in links:
                href = link.get('href', '')
                text = link.get('text', '').strip()
                
                # Very naive filter - in reality, you'd use specific selectors for the target board
                if href and text and len(text) > 5 and ('job' in href.lower() or 'careers' in href.lower()):
                    # Try to separate title and company (naive approach based on newlines)
                    parts = text.split('\\n')
                    title = parts[0] if len(parts) > 0 else "Unknown Title"
                    company = parts[1] if len(parts) > 1 else "Unknown Company"
                    
                    portal_type = db.get_portal_from_url(href)
                    external_job_id = db.get_external_job_id_from_url(href, portal_type)
                    added = db.add_job_if_not_exists(href, title, company, source="Scraper", portal_type=portal_type, external_job_id=external_job_id)
                    if added:
                        print(f"Added pending job: {title} at {company}")
                        found_jobs += 1
                        
            print(f"Scraper finished. Found {found_jobs} new jobs.")
            
        except Exception as e:
            print(f"Scraper error: {e}")
            
        finally:
            await browser.close()

if __name__ == "__main__":
    # Test execution
    test_url = "https://www.linkedin.com/jobs/search?keywords=Python%20Developer&location=Remote"
    asyncio.run(scrape_jobs(test_url))
