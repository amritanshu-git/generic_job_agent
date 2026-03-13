"""
Dice.com bot: connects to your Edge (CDP), searches for jobs (e.g. AI engineer in Bay Area),
and saves them to the database. No applying — just grab new jobs so you can tailor and apply later from Applicator.
All activity is visible in the browser.
"""
import asyncio
import os
import re
from urllib.parse import quote_plus

from playwright.async_api import async_playwright
from dotenv import load_dotenv
import database as db
import config

load_dotenv()

DICE_MAX_JOBS = config.DICE_MAX_JOBS
DICE_SEARCH_QUERY = config.DICE_SEARCH_QUERY
DICE_LOCATION = config.DICE_LOCATION
STEP_DELAY = config.DICE_STEP_DELAY_SEC
DICE_EASY_APPLY = config.DICE_EASY_APPLY
DICE_WORK_TYPE = config.DICE_WORK_TYPE
DICE_WILLING_SPONSOR = config.DICE_WILLING_SPONSOR
DICE_POSTED_DATE = config.DICE_POSTED_DATE  # "today" or "all"


async def _connect_browser(p):
    """Connect to browser via CDP for Dice search. Uses DICE_SEARCH_CDP_URL or fallback BROWSER_CDP_URL."""
    cdp_url = config.DICE_SEARCH_CDP_URL or config.BROWSER_CDP_URL
    if not cdp_url:
        print("DICE_SEARCH_CDP_URL (or BROWSER_CDP_URL) is empty. Set in .env. Run 1_start_chrome_for_dice.bat or 1_start_edge_for_bot.bat first.")
        return None
    browser_name = "Chrome" if config.DICE_SEARCH_CDP_URL else "browser"
    print(f"Connecting to CDP at: {cdp_url}")
    for attempt in range(5):
        try:
            browser = await p.chromium.connect_over_cdp(cdp_url, timeout=config.CDP_CONNECT_TIMEOUT_MS)
            print(f"Connected to {browser_name}. All activity will be visible in your browser.")
            return browser
        except Exception as e:
            if attempt < 4:
                print(f"  Waiting for browser... ({attempt + 1}/5)")
                await asyncio.sleep(3)
            else:
                print("Could not connect. Run 1_start_chrome_for_dice.bat (Chrome) or 1_start_edge_for_bot.bat (Edge), then try again.")
    return None


def _dice_search_url():
    return f"https://www.dice.com/jobs?q={quote_plus(DICE_SEARCH_QUERY)}&l={quote_plus(DICE_LOCATION)}"


async def _apply_dice_filters(page):
    """Apply Easy Apply, Work type (Remote/Hybrid/On-site), and Willing to sponsor on the Dice search page."""
    await asyncio.sleep(STEP_DELAY)
    # Expand "All filters" if present so filter options are visible
    try:
        all_filters = page.get_by_text("All filters", exact=False).first
        if await all_filters.is_visible(timeout=config.SCROLL_VIEW_TIMEOUT_MS):
            await all_filters.click(timeout=config.CLICK_TIMEOUT_MS)
            await asyncio.sleep(1.5)
    except Exception:
        pass
    # Posted date: select "Today" (not "No preference") when DICE_POSTED_DATE=today
    # Dice markup: radiogroup "Posted date" with input name="postedDateOption", value="NO_PREFERENCE"|"ONE"|"THREE"|"SEVEN".
    # "Today" = value "ONE", label text like "Today (93)". Input is visually hidden; click the label.
    if DICE_POSTED_DATE == "today":
        try:
            today_clicked = False
            # 1) Dice-specific: label that wraps the radio with value="ONE" (Today)
            today_label = page.locator('label:has(input[name="postedDateOption"][value="ONE"])')
            if await today_label.count() > 0 and await today_label.first.is_visible(timeout=config.SCROLL_VIEW_TIMEOUT_MS):
                await today_label.first.scroll_into_view_if_needed(timeout=config.SCROLL_VIEW_TIMEOUT_MS)
                await today_label.first.click(timeout=config.CLICK_TIMEOUT_MS)
                await asyncio.sleep(0.8)
                print("  Applied filter: Posted date = Today")
                today_clicked = True
            if not today_clicked:
                # 2) Radiogroup (aria-label contains "date the job was posted") -> radio whose name starts with "Today" (e.g. "Today (93)")
                rg = page.get_by_role("radiogroup", name=re.compile(r"date the job was posted|Posted date", re.I))
                if await rg.count() > 0:
                    today_radio = rg.get_by_role("radio", name=re.compile(r"^Today\s*", re.I))
                    if await today_radio.count() > 0 and await today_radio.first.is_visible(timeout=1000):
                        await today_radio.first.click(timeout=config.CLICK_TIMEOUT_MS)
                        await asyncio.sleep(0.8)
                        print("  Applied filter: Posted date = Today")
                        today_clicked = True
            if not today_clicked:
                # 3) Fallback: in Posted date section, click label whose text starts with "Today" (e.g. "Today" or "Today (93)")
                container = page.locator("[role='radiogroup'], fieldset, section").filter(has_text=re.compile(r"Posted\s+date|Date\s+posted", re.I)).first
                if await container.count() > 0 and await container.is_visible(timeout=config.SCROLL_VIEW_TIMEOUT_MS):
                    lbl = container.locator("label").filter(has_text=re.compile(r"^Today\s*\(?\d*\)?$", re.I))
                    if await lbl.count() > 0 and await lbl.first.is_visible(timeout=1000):
                        await lbl.first.click(timeout=config.CLICK_TIMEOUT_MS)
                        await asyncio.sleep(0.8)
                        print("  Applied filter: Posted date = Today")
                        today_clicked = True
            if not today_clicked:
                # 4) JS: find input[name="postedDateOption"][value="ONE"] and click its parent label
                clicked = await page.evaluate("""() => {
                    const input = document.querySelector('input[name="postedDateOption"][value="ONE"]');
                    if (!input) return false;
                    const label = input.closest('label');
                    if (label) {
                        label.click();
                        return true;
                    }
                    input.click();
                    return true;
                }""")
                if clicked:
                    await asyncio.sleep(0.8)
                    print("  Applied filter: Posted date = Today")
        except Exception as e:
            print(f"  Could not set Posted date = Today: {e}")
    # Easy Apply: look for label/checkbox containing "Easy Apply"
    if DICE_EASY_APPLY:
        try:
            easy = page.get_by_text("Easy Apply", exact=False).first
            await easy.click(timeout=config.CLICK_TIMEOUT_MS)
            await asyncio.sleep(1)
            print("  Applied filter: Easy Apply")
        except Exception as e:
            print(f"  Could not set Easy Apply filter: {e}")
    # Work type: Remote / Hybrid / On-site
    if DICE_WORK_TYPE and DICE_WORK_TYPE != "any":
        work_labels = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}
        label = work_labels.get(DICE_WORK_TYPE) or DICE_WORK_TYPE
        try:
            work_opt = page.get_by_text(label, exact=False).first
            await work_opt.click(timeout=config.CLICK_TIMEOUT_MS)
            await asyncio.sleep(1)
            print(f"  Applied filter: Work type = {label}")
        except Exception as e:
            print(f"  Could not set Work type filter: {e}")
    # Willing to sponsor (visa sponsorship)
    if DICE_WILLING_SPONSOR:
        try:
            sponsor = page.get_by_text("sponsor", exact=False).first
            await sponsor.click(timeout=config.CLICK_TIMEOUT_MS)
            await asyncio.sleep(1)
            print("  Applied filter: Willing to sponsor")
        except Exception:
            try:
                visa = page.get_by_text("visa", exact=False).first
                await visa.click(timeout=config.CLICK_TIMEOUT_MS)
                await asyncio.sleep(1)
                print("  Applied filter: Visa sponsorship")
            except Exception as e:
                print(f"  Could not set sponsor/visa filter: {e}")
    # Click "Apply filter" / "Apply filters" to apply the selected filters
    try:
        clicked = False
        for label in ["Apply filter", "Apply filters", "Apply"]:
            loc = page.get_by_role("button", name=re.compile(re.escape(label), re.I))
            if await loc.count() > 0 and await loc.first.is_visible(timeout=config.SCROLL_VIEW_TIMEOUT_MS):
                await loc.first.click(timeout=config.CLICK_TIMEOUT_MS)
                print(f"  Clicked '{label}'.")
                await asyncio.sleep(STEP_DELAY + 1)
                clicked = True
                break
        if not clicked:
            loc = page.get_by_text(re.compile(r"Apply\s+filter(s)?", re.I))
            if await loc.count() > 0 and await loc.first.is_visible(timeout=config.SCROLL_VIEW_TIMEOUT_MS):
                await loc.first.click(timeout=config.CLICK_TIMEOUT_MS)
                print("  Clicked Apply filter.")
                await asyncio.sleep(STEP_DELAY + 1)
    except Exception as e:
        print(f"  Apply filter click: {e}")
    await asyncio.sleep(STEP_DELAY)


async def _get_job_links_from_search(page, max_jobs: int):
    """From current Dice search results page, collect job detail URLs. Skip cards that show 'Applied'."""
    await asyncio.sleep(STEP_DELAY)
    urls = await page.evaluate("""(max) => {
        const links = [];
        const seen = new Set();
        document.querySelectorAll('a[href*="dice.com"]').forEach(a => {
            const href = (a.href || '').split('?')[0];
            if (!href.includes('/job') || href.length <= 30 || seen.has(href)) return;
            const card = a.closest('article') || a.closest('[data-cy*="card"]') || a.closest('[class*="card"]') || a.closest('li') || a.parentElement?.parentElement || a;
            const cardText = (card?.innerText || '').toLowerCase();
            if (cardText.includes('applied')) return;
            seen.add(href);
            links.push(href);
        });
        return links.slice(0, max);
    }""", max_jobs)
    return urls


def _parse_pagination_of(body_text: str) -> tuple:
    """Parse 'X of Y' (e.g. '1 of 20') from page text. Return (current_1based, total) or (None, None)."""
    if not body_text:
        return (None, None)
    m = re.search(r"(\d+)\s+of\s+(\d+)", body_text, re.I)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return (None, None)


async def _get_dice_pagination(page) -> tuple:
    """Return (current_page_1based, total_pages) from pagination text like '1 of 20', or (None, None)."""
    try:
        text = await page.evaluate("() => document.body.innerText || ''")
        return _parse_pagination_of(text)
    except Exception:
        return (None, None)


async def _click_dice_next_page(page) -> bool:
    """Click the pagination Next / '>' button if present. Return True if clicked."""
    try:
        for loc in [
            page.get_by_text(">", exact=True),
            page.get_by_text("»", exact=True),
            page.get_by_role("link", name=re.compile(r"^Next$", re.I)),
            page.get_by_role("button", name=re.compile(r"^Next$", re.I)),
        ]:
            if await loc.count() > 0 and await loc.first.is_visible(timeout=config.SCROLL_VIEW_TIMEOUT_MS):
                await loc.first.click(timeout=config.CLICK_TIMEOUT_MS)
                await asyncio.sleep(STEP_DELAY + 1)
                return True
    except Exception as e:
        print(f"  Pagination click: {e}")
    return False


_JOB_PAGE_EVALUATE = """() => {
    const titleEl = document.querySelector('h1') || document.querySelector('[data-cy="jobTitle"]') || document.querySelector('.job-title');
    const title = (titleEl && titleEl.innerText) ? titleEl.innerText.trim() : (document.title || 'Unknown Title');
    const companyEl = document.querySelector('[data-cy="companyName"]') || document.querySelector('.company-name') || document.querySelector('a[href*="/company/"]');
    const company = (companyEl && companyEl.innerText) ? companyEl.innerText.trim() : 'Unknown Company';
    const descEl = document.querySelector('[data-cy="jobDescription"]') || document.querySelector('.job-description') || document.querySelector('.description') || document.querySelector('article') || document.body;
    const description = (descEl && descEl.innerText) ? descEl.innerText.trim().substring(0, 15000) : document.body.innerText.substring(0, 15000);
    let portalJobId = '';
    let postedDaysAgo = '';
    const bodyText = document.body.innerText || '';
    const bodyLower = bodyText.toLowerCase();
    const idMatch = bodyText.match(/Id:\\s*([0-9]+)/i) || bodyText.match(/Job ID[:\\s]+([0-9]+)/i) || bodyText.match(/ID[:\\s]+([0-9]+)/i);
    if (idMatch) portalJobId = idMatch[1].trim();
    const postedMatch = bodyText.match(/Posted\\s+(\\d+)\\s+days?\\s+ago/i) || bodyText.match(/(\\d+)\\s+days?\\s+ago/i);
    if (postedMatch) postedDaysAgo = postedMatch[1].trim();
    const alreadyAppliedPhrases = ['already applied', 'you have already applied', "you've already applied", 'application already submitted'];
    let alreadyApplied = alreadyAppliedPhrases.some(p => bodyLower.includes(p));
    if (!alreadyApplied) {
        document.querySelectorAll('button, [role="button"], a').forEach(el => {
            if ((el.innerText || '').trim().toLowerCase() === 'applied') alreadyApplied = true;
        });
    }
    return { title, company, description, portalJobId, postedDaysAgo, alreadyApplied };
}"""


async def _scrape_job_page_content(page):
    """Read title, company, description, etc. from the current page (job detail). No navigation."""
    try:
        data = await page.evaluate(_JOB_PAGE_EVALUATE)
        title = data.get("title") or "Unknown Title"
        company = data.get("company") or "Unknown Company"
        description = (data.get("description") or "").strip()
        portal_job_id = (data.get("portalJobId") or "").strip() or None
        posted_days_ago = (data.get("postedDaysAgo") or "").strip() or None
        is_already_applied = bool(data.get("alreadyApplied"))
        return title, company, description, portal_job_id, posted_days_ago, is_already_applied
    except Exception as e:
        print(f"  Error scraping job page: {e}")
        return None, None, None, None, None, False


async def _scrape_job_page(page, job_url: str):
    """Open a job detail page and return title, company, description, portal_job_id, posted_days_ago, is_already_applied."""
    try:
        await page.goto(job_url, wait_until="domcontentloaded", timeout=config.DICE_PAGE_GOTO_TIMEOUT_MS)
        await page.bring_to_front()
        await asyncio.sleep(STEP_DELAY)
        return await _scrape_job_page_content(page)
    except Exception as e:
        print(f"  Error scraping {job_url[:50]}...: {e}")
        return None, None, None, None, None, False


async def run_dice():
    """Connect to Edge, go to Dice, search (AI engineer, Bay Area), apply filters, grab jobs and save to DB. No applying."""
    db.init_db()
    print("=== Dice Bot (grab jobs only) ===")
    print(f"Search: '{DICE_SEARCH_QUERY}' in '{DICE_LOCATION}'. Will save up to {DICE_MAX_JOBS} new jobs to the Applicator queue.")
    print(f"Filters: Easy Apply={DICE_EASY_APPLY}, Work type={DICE_WORK_TYPE or 'any'}, Willing to sponsor={DICE_WILLING_SPONSOR}")
    print("All activity will be visible in your Edge window.")

    async with async_playwright() as p:
        browser = await _connect_browser(p)
        if not browser:
            return
        try:
            contexts = browser.contexts
            context = contexts[0] if contexts else await browser.new_context()
            page = await context.new_page()

            url = _dice_search_url()
            print(f"Opening Dice search: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=config.PAGE_GOTO_TIMEOUT_MS)
            await page.bring_to_front()
            await asyncio.sleep(STEP_DELAY)

            # Apply filters from UI / env: Easy Apply, Work type, Willing to sponsor
            print("Applying filters (Easy Apply, Work type, Willing to sponsor)...")
            await _apply_dice_filters(page)

            easy_apply_val = "Yes" if DICE_EASY_APPLY else "No"
            wt = (DICE_WORK_TYPE or "").strip().lower()
            work_type_val = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}.get(wt) if wt and wt != "any" else None
            willing_val = "Yes" if DICE_WILLING_SPONSOR else "No"

            # On each search results page: get job links (excluding Applied), go to each job page and scrape description; then next page until enough saved or end.
            added = 0
            page_num = 1
            while added < DICE_MAX_JOBS:
                urls_this_page = await _get_job_links_from_search(page, DICE_MAX_JOBS)
                cur, tot = await _get_dice_pagination(page)
                pagination_str = f" ({cur} of {tot})" if (cur is not None and tot is not None) else ""
                print(f"\n--- Search results page {page_num}{pagination_str}: {len(urls_this_page)} job(s) (excluding Applied) ---")
                if not urls_this_page:
                    print("No job links on this page.")
                    if cur is not None and tot is not None and cur >= tot:
                        break
                    if not await _click_dice_next_page(page):
                        break
                    page_num += 1
                    continue

                for i, job_url in enumerate(urls_this_page):
                    if added >= DICE_MAX_JOBS:
                        break
                    print(f"\n--- Job {i + 1}/{len(urls_this_page)} on this page: {job_url[:65]}... ---")
                    # Open job in new tab, read description, close tab, stay on search results tab
                    job_tab = None
                    try:
                        job_tab = await page.context.new_page()
                        await job_tab.goto(job_url, wait_until="domcontentloaded", timeout=config.DICE_PAGE_GOTO_TIMEOUT_MS)
                        await job_tab.bring_to_front()
                        await asyncio.sleep(STEP_DELAY)
                        title, company, description, portal_job_id, posted_days_ago, is_already_applied = await _scrape_job_page_content(job_tab)
                    finally:
                        if job_tab:
                            await job_tab.close()
                    if is_already_applied:
                        print("  Already applied — skipping.")
                        await asyncio.sleep(STEP_DELAY)
                        continue
                    if not title:
                        await asyncio.sleep(STEP_DELAY)
                        continue
                    portal_type = "Dice"
                    added_this = db.add_job_if_not_exists(
                        job_url, title, company, source="Dice", portal_type=portal_type, description=description or None,
                        easy_apply=easy_apply_val, work_type=work_type_val, willing_to_sponsor=willing_val,
                        portal_job_id=portal_job_id, posted_days_ago=posted_days_ago
                    )
                    if added_this:
                        added += 1
                        print(f"  Saved: {title} at {company}")
                    else:
                        print("  Already in DB; skipped.")
                    await asyncio.sleep(STEP_DELAY)

                if added >= DICE_MAX_JOBS:
                    break
                if cur is not None and tot is not None and cur >= tot:
                    print("Reached last page of pagination.")
                    break
                if not await _click_dice_next_page(page):
                    break
                page_num += 1

            print(f"\nDone. Saved {added} new job(s) to the Applicator. Open the Applicator tab to tailor and apply.")
        finally:
            pass  # Don't close browser — user's Edge


if __name__ == "__main__":
    asyncio.run(run_dice())
    if os.name == "nt":
        input("Press Enter to close.")
