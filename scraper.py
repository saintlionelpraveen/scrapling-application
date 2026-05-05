"""
scraper.py — Pure Scrapling-based grant extraction (NO LLM required).

Uses CSS selectors and regex pattern matching to extract structured
grant data directly from HTML.  Works with any grant listing site that
follows common patterns (article listings, card layouts, table rows).

Falls back to a generic text-based regex extractor for non-standard
layouts.
"""
import os
import re
import logging
from typing import Optional
from urllib.parse import urljoin, urlparse
from dotenv import load_dotenv

load_dotenv()
from scrapling.fetchers import Fetcher

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Regex helpers for grant field extraction
# ──────────────────────────────────────────────────────────────
_COUNTRY_RE = re.compile(r"\(([A-Z][A-Za-z\s,&\-\.]+)\)\s*$")

_DEADLINE_PATTERNS = [
    # "Deadline: 30-Apr-2026"
    re.compile(r"[Dd]eadline[:\s]+(\d{1,2}[-/]\w{3,9}[-/]\d{4})"),
    # "Deadline: April 30, 2026"
    re.compile(r"[Dd]eadline[:\s]+(\w{3,9}\s+\d{1,2},?\s+\d{4})"),
    # "Deadline: 2026-04-30"
    re.compile(r"[Dd]eadline[:\s]+(\d{4}[-/]\d{1,2}[-/]\d{1,2})"),
    # "Due: ..." or "Closes: ..."
    re.compile(r"(?:Due|Closes|Closing)[:\s]+(\d{1,2}[-/]\w{3,9}[-/]\d{4})"),
    re.compile(r"(?:Due|Closes|Closing)[:\s]+(\w{3,9}\s+\d{1,2},?\s+\d{4})"),
]

_AMOUNT_PATTERNS = [
    # "$50,000", "USD 50,000", "US$50,000"
    re.compile(r"(?:US)?\$[\d,]+(?:\.\d{2})?(?:\s*(?:to|–|-)\s*(?:US)?\$[\d,]+(?:\.\d{2})?)?"),
    # "€100,000", "EUR 100,000"
    re.compile(r"€[\d,]+(?:\.\d{2})?|EUR\s*[\d,]+"),
    # "£2,000", "GBP 2,000"
    re.compile(r"£[\d,]+(?:\.\d{2})?|GBP\s*[\d,]+"),
    # "CAD 20,000 to CAD 50,000"
    re.compile(r"(?:CAD|AUD|NZD|CHF|SEK|NOK|DKK|KRW|JPY|INR|BRL|ZAR|UAH)\s*[\d,]+(?:\s*(?:to|–|-)\s*(?:CAD|AUD|NZD|CHF|SEK|NOK|DKK|KRW|JPY|INR|BRL|ZAR|UAH)?\s*[\d,]+)?"),
    # "Up to $50,000" or "up to €100,000"
    re.compile(r"[Uu]p\s+to\s+[\$€£][\d,]+"),
    # Generic with currency codes
    re.compile(r"(?:up to |over |approximately )?\$[\d,]+(?:\s*(?:million|billion))?"),
]

_STATUS_KEYWORDS = {
    "open": ["open", "accepting", "now open", "apply now", "call for", "submit"],
    "closed": ["closed", "no longer accepting", "expired", "ended"],
    "upcoming": ["upcoming", "coming soon", "announced", "pre-register"],
}


def _extract_country_from_title(title: str) -> str:
    """Extract country from parenthetical at end of title, e.g. '... (Canada)'."""
    match = _COUNTRY_RE.search(title)
    if match:
        country = match.group(1).strip()
        # Filter out non-country text
        if len(country) < 50 and not any(w in country.lower() for w in ["read more", "click", "learn"]):
            return country
    return "N/A"


def _extract_deadline(text: str) -> str:
    """Extract deadline from text using multiple patterns."""
    for pattern in _DEADLINE_PATTERNS:
        match = pattern.search(text)
        if match:
            raw_date = match.group(1).strip()
            return _normalize_date(raw_date)
    return "N/A"


def _normalize_date(raw: str) -> str:
    """Try to convert a date string to YYYY-MM-DD format."""
    import calendar

    month_map = {}
    for i, name in enumerate(calendar.month_name):
        if name:
            month_map[name.lower()] = i
    for i, name in enumerate(calendar.month_abbr):
        if name:
            month_map[name.lower()] = i

    # Try "DD-Mon-YYYY" or "DD/Mon/YYYY"
    m = re.match(r"(\d{1,2})[-/](\w{3,9})[-/](\d{4})", raw)
    if m:
        day, mon_str, year = m.group(1), m.group(2).lower(), m.group(3)
        month = month_map.get(mon_str, month_map.get(mon_str[:3], 0))
        if month:
            return f"{year}-{month:02d}-{int(day):02d}"

    # Try "Mon DD, YYYY" or "Mon DD YYYY"
    m = re.match(r"(\w{3,9})\s+(\d{1,2}),?\s+(\d{4})", raw)
    if m:
        mon_str, day, year = m.group(1).lower(), m.group(2), m.group(3)
        month = month_map.get(mon_str, month_map.get(mon_str[:3], 0))
        if month:
            return f"{year}-{month:02d}-{int(day):02d}"

    # Try "YYYY-MM-DD"
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", raw)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

    return raw  # Return raw if we can't parse


def _extract_amount(text: str) -> str:
    """Extract funding amount from text."""
    for pattern in _AMOUNT_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(0).strip()
    return "N/A"


def _guess_status(text: str) -> str:
    """Guess grant status from text keywords."""
    text_lower = text.lower()
    for status, keywords in _STATUS_KEYWORDS.items():
        for kw in keywords:
            if kw in text_lower:
                return status.capitalize()
    # Default to Open for active listings
    return "Open"


# ──────────────────────────────────────────────────────────────
# Article-based extraction (for blog/listing style sites)
# ──────────────────────────────────────────────────────────────
def _extract_from_articles(page, base_url: str) -> list[dict]:
    """Extract grants from <article> elements (common blog/listing pattern)."""
    grants = []

    articles = page.css("article")
    if not articles:
        return grants

    logger.info("Found %d <article> elements", len(articles))

    for art in articles:
        # Get title and link
        title_el = None
        for sel in ["h2.entry-title a", "h3.entry-title a", "h2 a", "h3 a",
                     ".entry-title a", ".post-title a", ".card-title a"]:
            found = art.css(sel)
            if found:
                title_el = found[0]
                break

        if not title_el:
            continue

        title = (title_el.text or "").strip()
        link = title_el.attrib.get("href", "")
        if link and not link.startswith("http"):
            link = urljoin(base_url, link)

        if not title or len(title) < 5:
            continue

        # Get the full text of the article for pattern matching
        # Combine excerpt/content paragraphs
        content_text = ""
        for sel in [".entry-content", ".entry-summary", ".post-content", ".excerpt"]:
            content_els = art.css(sel)
            if content_els:
                content_text = content_els[0].text or ""
                break
        if not content_text:
            # Fallback to all <p> tags
            paragraphs = art.css("p")
            content_text = " ".join(p.text for p in paragraphs if p.text)

        full_text = f"{title} {content_text}"

        # Extract fields
        country = _extract_country_from_title(title)
        deadline = _extract_deadline(full_text)
        amount = _extract_amount(content_text)
        status = _guess_status(full_text)

        grants.append({
            "organization": title.strip(),
            "amount": amount,
            "country": country,
            "deadline": deadline,
            "status": status,
            "url": link or "N/A",
        })

    return grants


# ──────────────────────────────────────────────────────────────
# Table-based extraction (for sites listing grants in tables)
# ──────────────────────────────────────────────────────────────
def _extract_from_tables(page, base_url: str) -> list[dict]:
    """Extract grants from HTML tables."""
    grants = []

    tables = page.css("table")
    if not tables:
        return grants

    for table in tables:
        rows = table.css("tr")
        if len(rows) < 2:
            continue

        # Try to identify header row
        headers = []
        header_row = rows[0]
        for th in header_row.css("th, td"):
            headers.append((th.text or "").strip().lower())

        if not headers:
            continue

        # Map header positions to fields
        field_map = {}
        for idx, h in enumerate(headers):
            if any(kw in h for kw in ["organization", "name", "title", "grant", "programme", "program"]):
                field_map["organization"] = idx
            elif any(kw in h for kw in ["amount", "funding", "value", "budget"]):
                field_map["amount"] = idx
            elif any(kw in h for kw in ["country", "region", "location"]):
                field_map["country"] = idx
            elif any(kw in h for kw in ["deadline", "date", "due", "closes"]):
                field_map["deadline"] = idx
            elif any(kw in h for kw in ["status", "state"]):
                field_map["status"] = idx

        if "organization" not in field_map:
            continue

        # Extract data rows
        for row in rows[1:]:
            cells = row.css("td")
            if len(cells) < len(headers):
                continue

            org_idx = field_map["organization"]
            org_text = (cells[org_idx].text or "").strip()
            if not org_text:
                continue

            # Get link from the org cell
            link_els = cells[org_idx].css("a")
            link = ""
            if link_els:
                link = link_els[0].attrib.get("href", "")
                if link and not link.startswith("http"):
                    link = urljoin(base_url, link)

            grant = {
                "organization": org_text,
                "amount": "N/A",
                "country": "N/A",
                "deadline": "N/A",
                "status": "Open",
                "url": link or "N/A",
            }

            if "amount" in field_map and field_map["amount"] < len(cells):
                grant["amount"] = (cells[field_map["amount"]].text or "N/A").strip()
            if "country" in field_map and field_map["country"] < len(cells):
                grant["country"] = (cells[field_map["country"]].text or "N/A").strip()
            if "deadline" in field_map and field_map["deadline"] < len(cells):
                raw_d = (cells[field_map["deadline"]].text or "N/A").strip()
                grant["deadline"] = _normalize_date(raw_d) if raw_d != "N/A" else raw_d
            if "status" in field_map and field_map["status"] < len(cells):
                grant["status"] = (cells[field_map["status"]].text or "Open").strip()

            grants.append(grant)

    return grants


# ──────────────────────────────────────────────────────────────
# Card / list-based extraction (for div-based grid/card layouts)
# ──────────────────────────────────────────────────────────────
def _extract_from_cards(page, base_url: str) -> list[dict]:
    """Extract grants from card/list layouts (div-based)."""
    grants = []

    # Common card selectors
    cards = []
    for sel in [".grant-card", ".funding-card", ".card", ".listing-item",
                ".post-item", ".grid-item", "li.grant", ".opportunity"]:
        cards = page.css(sel)
        if len(cards) >= 3:  # Need at least 3 to be a real listing
            break

    if len(cards) < 3:
        return grants

    logger.info("Found %d card elements", len(cards))

    for card in cards:
        # Title
        title = ""
        link = ""
        for sel in ["h2 a", "h3 a", "h4 a", ".title a", "a.title", "a"]:
            found = card.css(sel)
            if found:
                title = (found[0].text or "").strip()
                link = found[0].attrib.get("href", "")
                if link and not link.startswith("http"):
                    link = urljoin(base_url, link)
                break

        if not title or len(title) < 5:
            continue

        card_text = card.text or ""
        country = _extract_country_from_title(title)
        deadline = _extract_deadline(card_text)
        amount = _extract_amount(card_text)
        status = _guess_status(card_text)

        grants.append({
            "organization": title,
            "amount": amount,
            "country": country,
            "deadline": deadline,
            "status": status,
            "url": link or "N/A",
        })

    return grants


# ──────────────────────────────────────────────────────────────
# Generic text-based fallback extractor
# ──────────────────────────────────────────────────────────────
def _extract_from_text(page, base_url: str) -> list[dict]:
    """
    Fallback: scan the full page text for grant-like blocks.
    Looks for patterns like title + deadline + description.
    """
    grants = []
    text = page.get_all_text(ignore_tags=("script", "style", "noscript", "iframe"))
    if not text:
        return grants

    # Split into blocks on double newlines
    blocks = re.split(r"\n{2,}", text)

    for block in blocks:
        block = block.strip()
        if len(block) < 30:
            continue

        # A block likely describes a grant if it contains a deadline
        deadline = _extract_deadline(block)
        if deadline == "N/A":
            continue

        # First line is usually the title
        lines = block.split("\n")
        title = lines[0].strip()
        if len(title) < 10:
            title = " ".join(lines[:2]).strip()

        country = _extract_country_from_title(title)
        amount = _extract_amount(block)
        status = _guess_status(block)

        # Try to find links in the page near this text
        link = "N/A"
        all_links = page.css("a[href]")
        for a in all_links:
            a_text = (a.text or "").strip()
            if a_text and len(a_text) > 10 and a_text in title:
                href = a.attrib.get("href", "")
                if href and not href.startswith("#"):
                    link = urljoin(base_url, href)
                    break

        grants.append({
            "organization": title[:200],
            "amount": amount,
            "country": country,
            "deadline": deadline,
            "status": status,
            "url": link,
        })

    return grants


# ──────────────────────────────────────────────────────────────
# Page Fetching
# ──────────────────────────────────────────────────────────────
def _fetch_page(url: str):
    """Fetch a page and return the Scrapling page object."""
    try:
        page = Fetcher.get(url, stealthy_headers=True, follow_redirects=True, timeout=30)
        if page.status != 200:
            logger.warning("Non-200 status %d for %s", page.status, url)
            return None
        return page
    except Exception as e:
        logger.error("Scrapling fetch failed for %s: %s", url, e)
        return None


# ──────────────────────────────────────────────────────────────
# Page Count Discovery (for UI auto-detection)
# ──────────────────────────────────────────────────────────────
_PAGE_NUM_URL_PATTERNS = [
    re.compile(r"[?&]page=(\d+)", re.IGNORECASE),
    re.compile(r"/page/(\d+)"),
    re.compile(r"[?&]paged=(\d+)", re.IGNORECASE),
    re.compile(r"[?&]p=(\d+)", re.IGNORECASE),
]


def discover_page_count(url: str) -> dict:
    """
    Discover the actual total number of pages at a URL by analysing
    pagination links.  Extracts page *numbers* from URLs and link text
    rather than just counting the number of visible links.

    Handles three scenarios:
      1) Traditional pagination URLs  (?page=74, /page/74, etc.)
      2) SPA/JS pagination where links have numeric text but no
         ?page= in the URL (e.g. simpler.grants.gov)
      3) "Page X of Y" text patterns in the page body

    Returns:
        {
            "pagination_pages": int,   # max page number found
            "content_pages":   int,   # grant-related content links
        }
    """
    page = _fetch_page(url)
    if page is None:
        return {"pagination_pages": 1, "content_pages": 0}

    base_domain = urlparse(url).netloc
    max_page_num = 1
    content_links: set[str] = set()

    # Collect all links whose text is a digit — used for SPA detection
    numeric_link_values: list[int] = []

    try:
        for a in page.css("a[href]"):
            href = a.attrib.get("href", "")
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue

            full_url = urljoin(url, href)
            parsed = urlparse(full_url)

            # Skip external, non-http, and binary file links
            if parsed.netloc and parsed.netloc != base_domain:
                continue
            if parsed.scheme in ("mailto", "tel"):
                continue
            if any(full_url.lower().endswith(ext) for ext in
                   [".pdf", ".jpg", ".png", ".gif", ".zip", ".doc", ".docx"]):
                continue

            href_lower = href.lower()
            is_pagination = False

            # ── 1. Extract page numbers from URL query/path ──────
            for pat in _PAGE_NUM_URL_PATTERNS:
                m = pat.search(full_url)
                if m:
                    num = int(m.group(1))
                    if 1 <= num <= 50000:
                        max_page_num = max(max_page_num, num)
                    is_pagination = True
                    break

            # ── 2. Offset-based pagination ───────────────────────
            if not is_pagination:
                offset_m = re.search(r"[?&]offset=(\d+)", full_url, re.IGNORECASE)
                if offset_m:
                    is_pagination = True

            # ── 3. Link text is a number AND href has page-like kw ─
            if not is_pagination:
                try:
                    link_text = (a.text or "").strip()
                    if link_text.isdigit():
                        num = int(link_text)
                        if 1 <= num <= 50000:
                            numeric_link_values.append(num)

                            # If href explicitly contains pagination keywords
                            if any(p in href_lower for p in ["page", "?p=", "paged", "offset"]):
                                max_page_num = max(max_page_num, num)
                                is_pagination = True
                except Exception:
                    pass

            # ── Content link detection ───────────────────────────
            if not is_pagination:
                path = parsed.path.rstrip("/")
                if path and path != "/" and len(path) > 10:
                    link_text = ""
                    try:
                        link_text = (a.text or "").strip() if hasattr(a, "text") and a.text else ""
                    except Exception:
                        pass
                    if len(link_text) > 15 or any(kw in href_lower for kw in [
                        "grant", "fund", "call", "opportunity", "award", "scholar",
                        "fellowship", "programme", "program", "application", "apply",
                        "proposal", "deadline", "open", "announce",
                    ]):
                        content_links.add(full_url)

        # ── 4. SPA pagination detection via numeric link clusters ─
        #    If we found multiple <a> tags whose text is just a number,
        #    AND those numbers look like a pagination sequence (1,2,3..N),
        #    extract the max as the page count.
        if numeric_link_values and max_page_num <= 1:
            numeric_link_values.sort()
            # Must contain 1 (first page) and at least 2 numbers
            if 1 in numeric_link_values and len(numeric_link_values) >= 2:
                candidate = max(numeric_link_values)
                if candidate >= 2:
                    max_page_num = candidate
                    logger.info("SPA pagination detected via numeric links: max=%d", candidate)

        # ── 5. Scan for pagination nav containers ────────────────
        try:
            for nav in page.css("nav[aria-label], [role='navigation'], .pagination, .pager"):
                nav_text = nav.text or ""
                # Find all numbers in the nav text
                nums = [int(n) for n in re.findall(r"\b(\d+)\b", nav_text) if 1 <= int(n) <= 50000]
                if nums and max(nums) > max_page_num:
                    max_page_num = max(nums)
                    logger.info("Pagination nav detected: max=%d", max_page_num)
        except Exception:
            pass

        # ── 6. Text patterns: "Page X of Y", "X pages total" ────
        try:
            page_text = page.get_all_text(ignore_tags=("script", "style", "noscript"))
            if page_text:
                for pat in [
                    re.compile(r"page\s+\d+\s+of\s+(\d[\d,]*)", re.IGNORECASE),
                    re.compile(r"(\d[\d,]*)\s+pages?\s+total", re.IGNORECASE),
                ]:
                    m = pat.search(page_text)
                    if m:
                        num = int(m.group(1).replace(",", ""))
                        if 1 <= num <= 50000:
                            max_page_num = max(max_page_num, num)

                # ── 7. Detect "1 2 3 ... N Next" text sequences ──
                #    Common in SPAs where the text is rendered but links
                #    are handled by JavaScript.
                pag_match = re.search(
                    r"(?:Previous\s+)?1\s+(?:\d+\s+)*…\s+(\d+)(?:\s+Next)?",
                    page_text,
                )
                if pag_match:
                    num = int(pag_match.group(1))
                    if 1 <= num <= 50000 and num > max_page_num:
                        max_page_num = num
                        logger.info("Text sequence pagination detected: max=%d", num)
        except Exception:
            pass

    except Exception as e:
        logger.warning("Page count discovery failed: %s", e)

    content_links = {l for l in content_links if l.rstrip("/") != url.rstrip("/")}

    logger.info(
        "Page count discovery: max_page=%d, content_links=%d for %s",
        max_page_num, len(content_links), url,
    )
    return {
        "pagination_pages": max_page_num,
        "content_pages": len(content_links),
    }


# ──────────────────────────────────────────────────────────────
# Link Discovery
# ──────────────────────────────────────────────────────────────
def _discover_subpage_links(url: str, page_limit: int) -> list[str]:
    """
    Discover sub-page links (pagination + grant detail pages).
    Returns up to (page_limit - 1) URLs.
    """
    page = _fetch_page(url)
    if page is None:
        return []

    base_domain = urlparse(url).netloc
    pagination_links = set()
    content_links = set()

    try:
        for a in page.css("a[href]"):
            href = a.attrib.get("href", "")
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue

            full_url = urljoin(url, href)
            parsed = urlparse(full_url)

            if parsed.netloc and parsed.netloc != base_domain:
                continue
            if any(full_url.lower().endswith(ext) for ext in [".pdf", ".jpg", ".png", ".gif", ".zip", ".doc", ".docx"]):
                continue
            if parsed.scheme in ("mailto", "tel"):
                continue

            href_lower = href.lower()
            if any(p in href_lower for p in ["page=", "/page/", "?p=", "offset=", "paged="]):
                pagination_links.add(full_url)
            else:
                path = parsed.path.rstrip("/")
                if path and path != "/" and len(path) > 10:
                    link_text = ""
                    try:
                        link_text = a.text.strip() if hasattr(a, "text") and a.text else ""
                    except Exception:
                        pass
                    if len(link_text) > 15 or any(kw in href_lower for kw in [
                        "grant", "fund", "call", "opportunity", "award", "scholar",
                        "fellowship", "programme", "program", "application", "apply",
                        "proposal", "deadline", "open", "announce"
                    ]):
                        content_links.add(full_url)
    except Exception as e:
        logger.warning("Link discovery failed: %s", e)

    all_links = list(pagination_links) + [l for l in content_links if l not in pagination_links]
    all_links = [l for l in all_links if l.rstrip("/") != url.rstrip("/")]

    max_extra = page_limit - 1 if page_limit > 0 else len(all_links)
    result = all_links[:max_extra]

    logger.info(
        "Discovered %d pagination + %d content links, using %d (limit=%d)",
        len(pagination_links), len(content_links), len(result), page_limit,
    )
    return result


# ──────────────────────────────────────────────────────────────
# Deduplication
# ──────────────────────────────────────────────────────────────
def _deduplicate_grants(grants: list[dict]) -> list[dict]:
    """Remove duplicate grants based on organization name."""
    seen = set()
    unique = []
    for g in grants:
        key = (g.get("organization") or "").strip().lower()
        if key and key != "n/a" and key in seen:
            continue
        if key and key != "n/a":
            seen.add(key)
        unique.append(g)
    return unique


# ──────────────────────────────────────────────────────────────
# LLM Universal Extraction (AI-based)
# ──────────────────────────────────────────────────────────────
import httpx
import json

SYSTEM_PROMPT = """You are a grant information extraction assistant.
You will receive the text content of a web page. Your job is to extract ALL grants or funding opportunities found on the page.

For EACH grant found, extract:
- "organization": The name of the organization offering the grant
- "amount": The grant amount or funding range
- "country": The country or region where the grant is available
- "deadline": The application deadline in ISO format YYYY-MM-DD if possible
- "status": One of "Open", "Closed", "Upcoming", or "N/A"
- "url": A direct link to the specific grant page if available, otherwise "N/A"

Return ONLY a valid JSON array of objects. If no grants are found, return an empty array [].
Do NOT include any markdown formatting, code fences, or explanatory text — only the raw JSON array."""

async def _call_llm(text: str, provider: str, api_key: str) -> dict:
    """Call Groq or Gemini to extract grant details.

    Returns:
        {
            "grants": list[dict],
            "usage": dict or None,
            "error": str or None
        }
    """
    empty = {"grants": [], "usage": None, "error": None}
    if not api_key:
        return empty

    text = text[:12000]  # Chunk text to avoid token limits

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            if provider == "groq":
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": "llama-3.3-70b-versatile",
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": f"Extract grants from this text:\n\n{text}"}
                        ],
                        "temperature": 0.1
                    }
                )
            else:  # gemini
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}",
                    json={
                        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                        "contents": [{"parts": [{"text": f"Extract grants from this text:\n\n{text}"}]}],
                        "generationConfig": {"temperature": 0.1}
                    }
                )

            resp.raise_for_status()
            data = resp.json()

            # ── Extract token usage from API response ────────────
            usage = None
            if provider == "groq":
                raw_text = data["choices"][0]["message"]["content"]
                # Groq follows OpenAI format: data["usage"]
                u = data.get("usage", {})
                usage = {
                    "provider": "groq",
                    "model": data.get("model", "llama-3.3-70b-versatile"),
                    "prompt_tokens": u.get("prompt_tokens", 0),
                    "completion_tokens": u.get("completion_tokens", 0),
                    "total_tokens": u.get("total_tokens", 0),
                }
            else:
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                # Gemini returns usageMetadata at top level
                u = data.get("usageMetadata", {})
                usage = {
                    "provider": "gemini",
                    "model": "gemini-2.5-flash",
                    "prompt_tokens": u.get("promptTokenCount", 0),
                    "completion_tokens": u.get("candidatesTokenCount", 0),
                    "total_tokens": u.get("totalTokenCount", 0),
                }

            logger.info(
                "LLM usage [%s]: prompt=%d  completion=%d  total=%d",
                usage["provider"], usage["prompt_tokens"],
                usage["completion_tokens"], usage["total_tokens"],
            )

            try:
                # Parse JSON
                raw_text = raw_text.strip()
                if raw_text.startswith("```json"):
                    raw_text = raw_text[7:]
                if raw_text.startswith("```"):
                    raw_text = raw_text[3:]
                if raw_text.endswith("```"):
                    raw_text = raw_text[:-3]

                grants = json.loads(raw_text.strip())
                if isinstance(grants, list):
                    return {"grants": grants, "usage": usage, "error": None}
            except Exception as e:
                logger.error(f"JSON Parse error ({provider}): {e} — Raw response: {raw_text[:200]}")
                return {"grants": [], "usage": usage, "error": f"JSON Parse error: {str(e)}"}
    except Exception as e:
        logger.error(f"LLM API error ({provider}): {e}")
        return {"grants": [], "usage": None, "error": f"API error ({provider}): {str(e)}"}
    return empty

GROQ_KEY = os.environ.get("GROQ_API_KEY", "")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")

# ──────────────────────────────────────────────────────────────
# Main Scraping Orchestrator
# ──────────────────────────────────────────────────────────────
async def scrape_grants(
    url: str,
    page_limit: int = 1,
    llm_provider: str = "auto",
    api_key: str = "",
) -> dict:
    """
    Orchestrates the full scrape pipeline.
    If llm_provider is "auto":
      1. Fetch the target URL
      2. Try article-based extraction (pattern matching)
      3. If 0 grants found, fallback to Groq
      4. If Groq fails/finds 0, fallback to Gemini
    """
    import asyncio
    from time import time as _time

    all_grants = []
    pages_scraped = 0
    errors = []
    ai_usage_list = []  # Collect per-call AI usage
    start_ts = _time()

    # Build page list — run blocking link discovery in a thread
    urls_to_scrape = [url]
    if page_limit != 1:
        extra_pages = await asyncio.to_thread(_discover_subpage_links, url, page_limit)
        urls_to_scrape.extend(extra_pages)

    logger.info("═" * 60)
    logger.info("SCRAPE JOB: %d page(s) to process (Provider: %s)", len(urls_to_scrape), llm_provider)
    logger.info("═" * 60)

    for idx, page_url in enumerate(urls_to_scrape):
        logger.info("─" * 40)
        logger.info("Page %d/%d: %s", idx + 1, len(urls_to_scrape), page_url)
        logger.info("─" * 40)

        # Run blocking Scrapling fetch in a thread to avoid starving the event loop
        page = await asyncio.to_thread(_fetch_page, page_url)
        if page is None:
            errors.append(f"Failed to fetch {page_url}")
            continue

        grants = []
        strategy = ""
        
        # Helper to do pattern matching
        def do_pattern_match():
            g = _extract_from_articles(page, page_url)
            if g: return g, "article"
            g = _extract_from_tables(page, page_url)
            if g: return g, "table"
            g = _extract_from_cards(page, page_url)
            if g: return g, "card"
            g = _extract_from_text(page, page_url)
            if g: return g, "text-fallback"
            return [], ""

        text = page.get_all_text(ignore_tags=("script", "style", "noscript", "iframe"))

        if llm_provider == "auto":
            # 1. Pattern Matching
            grants, strategy = do_pattern_match()
            
            # 2. Groq Fallback
            if not grants:
                logger.info("Pattern matching found 0 grants. Falling back to Groq...")
                llm_result = await _call_llm(text, "groq", GROQ_KEY)
                grants = llm_result["grants"]
                if llm_result["usage"]:
                    ai_usage_list.append(llm_result["usage"])
                if llm_result.get("error"):
                    errors.append(f"Groq API Error on {page_url}: {llm_result['error']}")
                strategy = "ai-groq"
                
            # 3. Gemini Fallback
            if not grants:
                logger.info("Groq found 0 grants. Falling back to Gemini...")
                llm_result = await _call_llm(text, "gemini", GEMINI_KEY)
                grants = llm_result["grants"]
                if llm_result["usage"]:
                    ai_usage_list.append(llm_result["usage"])
                if llm_result.get("error"):
                    errors.append(f"Gemini API Error on {page_url}: {llm_result['error']}")
                strategy = "ai-gemini"

        elif llm_provider in ("groq", "gemini"):
            # Forced AI Extraction
            key_to_use = api_key if api_key else (GROQ_KEY if llm_provider == "groq" else GEMINI_KEY)
            llm_result = await _call_llm(text, llm_provider, key_to_use)
            grants = llm_result["grants"]
            if llm_result["usage"]:
                ai_usage_list.append(llm_result["usage"])
            if llm_result.get("error"):
                errors.append(f"{llm_provider.title()} API Error on {page_url}: {llm_result['error']}")
            strategy = f"ai-{llm_provider}"
                
        else:
            # Forced Pattern Matching
            grants, strategy = do_pattern_match()

        # Backfill missing URLs
        for g in grants:
            if not g.get("url") or g["url"] == "N/A":
                g["url"] = page_url

        logger.info(
            "✓ Page %d done: %d grant(s) extracted via [%s] strategy",
            idx + 1, len(grants), strategy,
        )
        all_grants.extend(grants)
        pages_scraped += 1

    # Deduplicate
    before_dedup = len(all_grants)
    all_grants = _deduplicate_grants(all_grants)

    duration_sec = round(_time() - start_ts, 2)

    # Aggregate AI usage totals
    total_prompt = sum(u["prompt_tokens"] for u in ai_usage_list)
    total_completion = sum(u["completion_tokens"] for u in ai_usage_list)
    total_tokens = sum(u["total_tokens"] for u in ai_usage_list)
    ai_calls = len(ai_usage_list)

    logger.info("═" * 60)
    logger.info(
        "SCRAPE COMPLETE: %d pages | %d grants found | %d after dedup | "
        "%d AI calls | %d tokens | %.1fs",
        pages_scraped, before_dedup, len(all_grants),
        ai_calls, total_tokens, duration_sec,
    )
    logger.info("═" * 60)

    return {
        "grants": all_grants,
        "metadata": {
            "pages_scraped": pages_scraped,
            "total_grants_found": len(all_grants),
            "errors": errors,
            "extraction_method": strategy or "pattern-matching",
            "duration_sec": duration_sec,
            "ai_usage": {
                "calls": ai_calls,
                "prompt_tokens": total_prompt,
                "completion_tokens": total_completion,
                "total_tokens": total_tokens,
                "details": ai_usage_list,
            },
        },
    }
