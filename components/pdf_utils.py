import os
import re
import sys
import asyncio
import markdown
from playwright.sync_api import sync_playwright

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())


def strip_emphasis_from_markdown(md: str) -> str:
    """
    Remove bold (**text**, __text__) and italic (*text*) from markdown so regenerated PDFs
    don't show extra emphasis. PyMuPDF4LLM often marks text as bold from font
    flags even when the original PDF didn't look bold.
    """
    # Strip bold: **...** and __...__ (DOTALL so multiline works)
    md = re.sub(r"\*\*(.+?)\*\*", r"\1", md, flags=re.DOTALL)
    md = re.sub(r"__(.+?)__", r"\1", md, flags=re.DOTALL)
    # Strip italic: *...* (not list bullets: not ^\s*\*)
    md = re.sub(r"(?<!\n)\*([^*]+?)\*", r"\1", md)
    # Repeat until no change (handles nested/adjacent)
    prev = None
    while prev != md:
        prev = md
        md = re.sub(r"\*\*(.+?)\*\*", r"\1", md, flags=re.DOTALL)
        md = re.sub(r"__(.+?)__", r"\1", md, flags=re.DOTALL)
    return md


def _sanitize_unicode_for_display(s: str) -> str:
    """Remove zero-width and other chars that can cause charmap/encoding issues on Windows."""
    # Remove common problematic Unicode (zero-width space, zero-width no-break, etc.)
    for ch in ["\u200b", "\u200c", "\u200d", "\ufeff", "\u202a", "\u202b", "\u202c"]:
        s = s.replace(ch, "")
    return s


def generate_pdf_from_markdown(markdown_text: str, output_path: str, strip_emphasis: bool = False):
    """
    Converts markdown text to a highly professional PDF using Playwright to render HTML and CSS.
    markdown_text can be the markdown string, or a path to a UTF-8 file (avoids passing huge strings).
    If strip_emphasis is True, bold/italic in markdown are removed so the PDF renders as plain text
    (useful when reconstructing "original" PDF from markdown to avoid false bold from PDF extraction).
    """
    if isinstance(markdown_text, str) and os.path.isfile(markdown_text):
        with open(markdown_text, "r", encoding="utf-8", errors="replace") as f:
            markdown_text = f.read()
    markdown_text = _sanitize_unicode_for_display(markdown_text)
    if strip_emphasis:
        markdown_text = strip_emphasis_from_markdown(markdown_text)
    # Convert markdown to html
    html_body = markdown.markdown(markdown_text, extensions=['tables'])

    # When strip_emphasis is True, force all text to normal weight (no bold)
    body_class = ' class="no-emphasis"' if strip_emphasis else ''

    # Professional Resume CSS template
    css = """
    <style>
        body {
            font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif;
            color: #333;
            line-height: 1.5;
            margin: 0;
            padding: 24px 40px 40px 40px;
            font-size: 11pt;
            font-weight: normal;
        }
        body > *:first-child { margin-top: 0; }
        body.no-emphasis strong, body.no-emphasis b, body.no-emphasis h1, body.no-emphasis h2, body.no-emphasis h3 {
            font-weight: normal;
        }
        h1 {
            font-size: 24pt;
            margin-top: 0;
            margin-bottom: 5px;
            color: #000;
            text-align: left;
            border-bottom: 2px solid #333;
            padding-bottom: 5px;
        }
        h2 {
            font-size: 14pt;
            margin-top: 15px;
            margin-bottom: 10px;
            color: #222;
            border-bottom: 1px solid #ccc;
            padding-bottom: 3px;
        }
        h3 {
            font-size: 12pt;
            margin-top: 10px;
            margin-bottom: 5px;
            color: #333;
        }
        p {
            margin-bottom: 8px;
            margin-top: 0;
        }
        ul {
            margin-top: 5px;
            margin-bottom: 10px;
            padding-left: 20px;
        }
        li {
            margin-bottom: 4px;
        }
        a {
            color: #0066cc;
            text-decoration: none;
        }
        .header-contact {
            font-size: 10pt;
            color: #666;
            margin-bottom: 20px;
        }
    </style>
    """

    full_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        {css}
    </head>
    <body{body_class}>
        {html_body}
    </body>
    </html>
    """

    # Use sync playwright to render the html block and print to PDF.
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_content(full_html)
            page.emulate_media(media="print")
            page.pdf(path=output_path, format="A4", print_background=True, margin={"top": "0.5in", "bottom": "0.5in", "left": "0.5in", "right": "0.5in"})
            browser.close()
        return True
    except Exception as e:
        print(f"Failed to generate PDF via Playwright: {e}")
        return False
