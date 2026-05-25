"""
JustDial bulk listing scraper with anti-detection measures.

Extracts: name, phone (all numbers from dialog), location, experience, rating, reviews
Output:   output/leads.csv  (appends new records after each batch)
          output/leads.xlsx (updates after each batch)

How it works:
- JustDial uses INFINITE SCROLL (no pagination buttons)
- Loads initial page, then scrolls down to trigger loading more businesses
- Continues scrolling until target reached or no more content
- Appends new businesses to single output file (no duplicates)

Anti-Detection Features:
- Blocks telemetry endpoint (static.127777.com/collect)
- Stealth JS to mask automation (navigator.webdriver, chrome runtime, etc.)
- Human-like behavior (random scrolling, mouse movements, delays)
- Real Chrome browser with realistic fingerprint
- Session warm-up with homepage visit
- Non-headless mode by default for better fingerprinting

Run:
    python run.py                              # Non-headless, scroll batches (recommended)
    python run.py --pages 5 --headless false   # Watch browser, ~150 businesses
    python run.py --headless true --pages 10   # Headless, ~300 businesses
    python run.py --url "OTHER_URL"            # Different JD listing

Note: --pages = number of scroll batches (~30 businesses per batch)
      Results append to output/leads.csv (run multiple times to collect more)
"""

import base64, csv, logging, random, re, sys, time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import pandas as pd
from bs4 import BeautifulSoup
from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

# ── logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

# ── tuneable config ────────────────────────────────────────────────────────────
BASE_URL    = "https://www.justdial.com/Mumbai/Construction-Companies/nct-10128251"
MAX_PAGES   = 999
OUTPUT_DIR  = Path("output")
HEADLESS    = False  # Non-headless recommended for better fingerprinting
PAGE_DELAY  = (3.5, 7.0)   # (min, max) seconds between pages - more human-like
CARD_DELAY  = (1.2, 2.8)   # seconds between cards (dialog clicks) - slower
DIALOG_MS   = 5000          # ms to wait for phone dialog to appear

# Optional: persistent browser profile (uncomment to enable session persistence)
# PROFILE_DIR = Path("output/browser_profile")
PROFILE_DIR = None  # Set to Path("...") to reuse cookies/sessions between runs
# ──────────────────────────────────────────────────────────────────────────────

name = "justdial_bulk"      # required by run.py

# Anti-bot detection: JustDial uses fingerprinting + behavioral tracking
# Telemetry endpoint: https://static.127777.com/collect
# Tracks: mouse, scroll, FPS, canvas, audio, GPU, permissions, battery, etc.

CHROMIUM_ARGS = [
    "--no-sandbox",
    "--disable-blink-features=AutomationControlled",
    "--disable-dev-shm-usage",
    "--disable-http2",  # Fixes ERR_HTTP2_PROTOCOL_ERROR on some systems
    "--disable-web-security",  # Allow blocking telemetry
    "--window-size=1920,1080",  # Standard desktop size
    "--start-maximized",
]

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Telemetry/tracking endpoints to block
BLOCKED_URLS = [
    "*://static.127777.com/collect*",
    "*://static.127777.com/web-worker/*track*",
    "*://www.google-analytics.com/*",
    "*://www.googletagmanager.com/*",
]

# ── JD phone char-map decode ───────────────────────────────────────────────────
_PHONE_MAP = {"p":"0","q":"1","r":"2","s":"3","t":"4","u":"5","v":"6","w":"7","x":"8","y":"9"}

def _decode_jd(raw: str) -> str:
    if not raw:
        return ""
    # char-map
    decoded = "".join(_PHONE_MAP.get(c, c) for c in raw.lower())
    digits  = re.sub(r"[^0-9]", "", decoded)
    if len(digits) >= 7:
        return digits
    # base64
    try:
        b = base64.b64decode(raw + "==").decode("utf-8", errors="ignore")
        digits = re.sub(r"[^0-9]", "", b)
        if len(digits) >= 7:
            return digits
    except Exception:
        pass
    digits = re.sub(r"[^0-9]", "", raw)
    return digits if len(digits) >= 7 else ""

def _all_numbers_in_text(text: str) -> List[str]:
    """Return every 10-digit Indian number found in free text."""
    seen, out = set(), []
    for m in re.findall(r"(?:\+91[\s\-]?)?[6-9]\d{9}", text):
        d = re.sub(r"[^0-9]", "", m)[-10:]
        if d not in seen:
            seen.add(d); out.append(d)
    return out

def _dedup_phones(nums: List[str]) -> str:
    seen, out = set(), []
    for n in nums:
        d = re.sub(r"[^0-9]", "", n)[-10:]
        if d and d not in seen:
            seen.add(d); out.append(d)
    return ", ".join(out)


# ══════════════════════════════════════════════════════════════════════════════
#  SELECTOR MAPS  (ordered best-first; script tries each until one works)
# ══════════════════════════════════════════════════════════════════════════════

# Every selector that can be a business card <li> root
CARD_SELECTORS = [
    # 2026 layout (div-based cards) - MUST come first!
    "div.resultbox",
    # 2024-2025 layout
    "li.cntanr",
    "li[class*='cntanr']",
    # 2023 layout
    "li.resultbox_info",
    # NOTE: removed "li[class*='resultbox']" - too broad, matches rating elements
    # generic id pattern
    "li[id^='listing-']",
    "li[id^='listing']",
    # fallback
    "div[class*='resultbox_info']",
]

NAME_SELECTORS = [
    # 2024-2025
    "span.resultbox_title_anchor",
    "a.resultbox_title_anchorbox span",
    "h2.resultbox_title a span",
    "h2.resultbox_title",
    # 2023
    "span.lng_cont_name",
    "p.jcn a span",
    "a.jcn span",
    # generic
    "[class*='lng_cont_name']",
    "[class*='resultbox_title']",
    "[itemprop='name']",
]

LOCATION_SELECTORS = [
    "span.locatcity",
    "p.cont_fl_addr span",
    "p.cont_fl_addr",
    "span.cont_fl_addr",
    ".resultbox_address",
    "[itemprop='streetAddress']",
    "[class*='locatcity']",
    "[class*='cont_fl_addr']",
    "[class*='address']",
]

EXPERIENCE_SELECTORS = [
    "p.timings_new",           # "15 Years in Business"
    "span.yrsofexp",           # "Est. 2009"
    "[class*='yrsofexp']",
    "[class*='timings_new']",
    "[class*='exp']",
    "[class*='years']",
    "[class*='since']",
    "span.years_inbusiness",
]

EXP_PATTERNS = [
    r"(\d+)\+?\s*[Yy]ears?\s+in\s+[Bb]usiness",
    r"(\d+)\+?\s*[Yy]r?s?\.?\s+in\s+[Bb]usiness",
    r"[Ee]st(?:ablished)?\.?\s+(\d{4})",
    r"[Ss]ince\s+(\d{4})",
    r"(\d+)\+?\s*[Yy]r?s?\s+[Oo]f\s+[Ee]xp(?:erience)?",
    r"[Ee]xperience[:\s]+(\d+)\+?\s*[Yy]r?s?",
    r"(\d{4})\s+[Ee]stablished",
]

# "Show number" button inside a card
SHOW_BTN_SELECTORS = [
    "a.clicallcontent",
    "a[class*='clicallcontent']",
    "a.getflno",
    "a[class*='getflno']",
    "button[class*='show']",
    "[class*='callus']",
    "a[data-type='call']",
    "span[class*='callnow']",
    # generic fallbacks
    "a[onclick*='call']",
    "a[href*='callnow']",
]

# Phone dialog / popover container (appears after clicking Show number)
DIALOG_SELECTORS = [
    "div.popover:visible",
    "div[class*='popover']:visible",
    "div[class*='contactpop']:visible",
    "div[class*='callpop']:visible",
    "div[class*='phonepop']:visible",
    "div[id*='popover']",
    "div.jdpopover",
    "div.calldetails",
    "div[class*='modal']:visible",
    ".jd-popup",
    ".contact-popup",
]

# Phone number tags inside a card or dialog
PHONE_TAG_SELECTORS = [
    "span.callcontent",
    "span[class*='callcontent']",
    "a[href^='tel:']",
    "span[class*='mobilesv']",
    "p[class*='phone']",
    "div[class*='number']",
    "li[class*='phone']",
    ".contact-number",
    "a.callnow",
    "[class*='callnow']",
]

# Dialog close button
CLOSE_SELECTORS = [
    "button.close",
    "button[aria-label='Close']",
    "button[aria-label='close']",
    ".popover .close",
    "[class*='closemodal']",
    "[class*='closepop']",
    "[class*='closebtn']",
    "div.modal .close",
    "span.close",
]


# ══════════════════════════════════════════════════════════════════════════════
#  PARSE HELPERS (work on BeautifulSoup objects = static HTML)
# ══════════════════════════════════════════════════════════════════════════════

def _first_text(soup, selectors: list) -> str:
    for sel in selectors:
        try:
            tag = soup.select_one(sel)
            if tag:
                t = tag.get_text(" ", strip=True)
                if t:
                    return t
        except Exception:
            continue
    return ""

def _parse_experience(text: str) -> str:
    for pat in EXP_PATTERNS:
        m = re.search(pat, text)
        if m:
            val = m.group(1)
            if len(val) == 4 and 1900 <= int(val) <= datetime.now().year:
                yrs = datetime.now().year - int(val)
                return f"{yrs} years (Est. {val})"
            return f"{val} years"
    return ""

def _phones_from_soup(soup) -> List[str]:
    """Extract phones from any BeautifulSoup node using tag selectors + decode."""
    nums = []
    for sel in PHONE_TAG_SELECTORS:
        try:
            for tag in soup.select(sel):
                raw = (
                    tag.get("data-src") or
                    tag.get("data-encode") or
                    tag.get("href", "").replace("tel:", "") or
                    tag.get_text(strip=True)
                )
                n = _decode_jd(raw)
                if n:
                    nums.append(n)
        except Exception:
            continue
    if not nums:
        nums = _all_numbers_in_text(soup.get_text(" "))
    return nums

def parse_card_static(card_html: str) -> dict:
    """
    Parse all static (non-interactive) fields from a single card's HTML.
    Phone here is only what's already visible — dialog phones added later.
    """
    soup = BeautifulSoup(card_html, "html.parser")
    card_text = soup.get_text(" ", strip=True)

    name = _first_text(soup, NAME_SELECTORS)

    # location — strip experience text that sometimes bleeds in
    loc_raw = _first_text(soup, LOCATION_SELECTORS)
    location = re.sub(r"\d+\+?\s*[Yy]ears?\s*(in\s*[Bb]usiness)?.*", "", loc_raw).strip()

    # experience — dedicated tag first, then free-text scan
    exp_tag = _first_text(soup, EXPERIENCE_SELECTORS)
    experience = _parse_experience(exp_tag) or _parse_experience(card_text)

    # visible phone
    vis_phones = _phones_from_soup(soup)
    phone = _dedup_phones(vis_phones)

    # rating
    rating = ""
    for sel in ["span.star_m i", "span.star_m", "span[class*='star'] i", "span[class*='star']"]:
        tag = soup.select_one(sel)
        if tag:
            t = tag.get_text(strip=True)
            if re.search(r"[\d.]", t):
                rating = t; break

    # review count
    reviews = ""
    for sel in ["[class*='ratingcount']", "span[class*='review']", ".numreviews"]:
        tag = soup.select_one(sel)
        if tag:
            reviews = re.sub(r"[^0-9]", "", tag.get_text()); break

    return {
        "name": name, "phone": phone, "location": location,
        "experience": experience, "rating": rating, "reviews": reviews,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  BROWSER HELPERS (work on live Playwright page)
# ══════════════════════════════════════════════════════════════════════════════

def _close_dialog(page) -> None:
    for sel in CLOSE_SELECTORS:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible():
                btn.click(); time.sleep(0.25); return
        except Exception:
            continue
    try:
        page.keyboard.press("Escape"); time.sleep(0.2)
    except Exception:
        pass


def _get_card_handles(page):
    """Return all live card ElementHandles from the current page."""
    for sel in CARD_SELECTORS:
        try:
            cards = page.query_selector_all(sel)
            if cards:
                log.debug("Card selector matched: %s (%d cards)", sel, len(cards))
                return cards
        except Exception:
            continue
    return []


def _phones_via_dialog(page, card_handle) -> List[str]:
    """
    Click 'Show number' on one card, wait for dialog, extract all phones.
    Returns [] if button not found or dialog never appeared.
    """
    # Find button
    trigger = None
    for sel in SHOW_BTN_SELECTORS:
        try:
            trigger = card_handle.query_selector(sel)
            if trigger:
                break
        except Exception:
            continue

    if not trigger:
        return []

    try:
        # Human-like interaction: scroll into view, hover, then click
        trigger.scroll_into_view_if_needed()
        time.sleep(random.uniform(0.3, 0.7))
        
        # Hover over element before clicking (looks more human)
        try:
            trigger.hover()
            time.sleep(random.uniform(0.2, 0.5))
        except Exception:
            pass
        
        trigger.click()
        time.sleep(random.uniform(0.3, 0.6))
    except Exception as e:
        log.debug("Trigger click error: %s", e)
        return []

    # Wait for dialog
    dialog_handle = None
    for sel in DIALOG_SELECTORS:
        clean_sel = sel.replace(":visible", "")   # PW uses is_visible() separately
        try:
            page.wait_for_selector(clean_sel, timeout=DIALOG_MS)
            h = page.query_selector(clean_sel)
            if h and h.is_visible():
                dialog_handle = h; break
        except PWTimeout:
            continue
        except Exception:
            continue

    if not dialog_handle:
        # Some JD variants reveal numbers inline in the card after clicking
        try:
            inner = card_handle.inner_html()
            soup  = BeautifulSoup(inner, "html.parser")
            nums  = _phones_from_soup(soup)
        except Exception:
            nums = []
        _close_dialog(page)
        return nums

    # Extract from dialog
    try:
        dlg_html = dialog_handle.inner_html()
        soup = BeautifulSoup(dlg_html, "html.parser")
        nums = _phones_from_soup(soup)
    except Exception as e:
        log.debug("Dialog parse error: %s", e)
        nums = []

    _close_dialog(page)
    return nums


# ══════════════════════════════════════════════════════════════════════════════
#  PAGE SCRAPER
# ══════════════════════════════════════════════════════════════════════════════

def scrape_one_page(page, page_num: int) -> List[dict]:
    """
    Given a loaded Playwright page:
      - parse all cards (static fields)
      - for each card: click Show number → grab dialog phones
      - merge and return list of records
    """
    # --- get static HTML for all cards ---
    html = page.content()
    soup = BeautifulSoup(html, "html.parser")

    card_soups = []
    for sel in CARD_SELECTORS:
        try:
            card_soups = soup.select(sel)
            if card_soups:
                break
        except Exception:
            continue

    if not card_soups:
        log.warning("[p%d] No cards found in HTML with any selector", page_num)
        return []

    log.info("[p%d] %d cards found in HTML", page_num, len(card_soups))

    # --- get live handles for dialog interaction ---
    card_handles = _get_card_handles(page)
    if len(card_handles) != len(card_soups):
        log.warning(
            "[p%d] HTML cards (%d) ≠ live handles (%d) — will use min",
            page_num, len(card_soups), len(card_handles),
        )

    n = min(len(card_soups), len(card_handles)) if card_handles else len(card_soups)
    records = []

    for idx in range(n):
        rec = parse_card_static(str(card_soups[idx]))
        if not rec["name"]:
            continue

        # dialog phones
        if idx < len(card_handles):
            dlg_nums = _phones_via_dialog(page, card_handles[idx])
            if dlg_nums:
                all_p = ([rec["phone"]] if rec["phone"] else []) + dlg_nums
                rec["phone"] = _dedup_phones(all_p)

        if not rec["phone"]:
            rec["phone"] = "Hidden / login required"

        records.append(rec)
        log.info(
            "  [%d/%d] %-42s | %s",
            idx + 1, n,
            rec["name"][:42],
            rec["phone"],
        )
        time.sleep(random.uniform(*CARD_DELAY))

    return records


# ══════════════════════════════════════════════════════════════════════════════
#  NAVIGATION
# ══════════════════════════════════════════════════════════════════════════════

# No _page_url needed - JustDial uses infinite scroll, not pagination


def _load_page(page, url: str, page_num: int) -> bool:
    """Load URL with progressive fallback on wait_until strategy."""
    for attempt in range(1, 4):
        for strategy in ("domcontentloaded", "load", "commit"):
            try:
                page.goto(url, wait_until=strategy, timeout=45000)
                
                # CRITICAL: wait for at least one card to actually appear
                card_found = False
                for card_sel in CARD_SELECTORS[:4]:
                    try:
                        page.wait_for_selector(card_sel, state="visible", timeout=15000)
                        card_found = True
                        log.debug("[p%d] Card selector matched: %s", page_num, card_sel)
                        break
                    except PWTimeout:
                        continue
                
                if not card_found:
                    log.warning("[p%d] No cards visible after page load (%s)", page_num, strategy)
                    continue  # Try next strategy
                
                # Human-like scrolling to load lazy content and appear natural
                page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                time.sleep(random.uniform(0.3, 0.8))
                
                for frac in [0.25, 0.45, 0.65, 0.85, 1.0]:
                    scroll_pos = int(frac * 1000)  # Approximate scroll
                    page.evaluate(f"window.scrollTo({{top: {scroll_pos}, behavior: 'smooth'}})")
                    time.sleep(random.uniform(0.8, 1.8))
                    
                    # Random mouse movements to appear human
                    if random.random() > 0.5:
                        try:
                            x = random.randint(100, 800)
                            y = random.randint(100, 600)
                            page.mouse.move(x, y)
                        except Exception:
                            pass
                
                log.info("[p%d] Loaded (%s, attempt %d)", page_num, strategy, attempt)
                return True
            except Exception as e:
                log.warning("[p%d] attempt %d / %s: %s", page_num, attempt, strategy, e)
        time.sleep(2 * attempt)
    return False


def _scroll_to_load_more(page, prev_card_count: int, max_attempts: int = 5) -> int:
    """
    Scroll to bottom to trigger infinite scroll loading.
    Returns: new card count, or -1 if no more content loaded
    """
    for attempt in range(max_attempts):
        # Scroll to bottom with human-like behavior
        current_height = page.evaluate("document.body.scrollHeight")
        page.evaluate(f"window.scrollTo({{top: {current_height}, behavior: 'smooth'}})")
        
        # Wait for new content to load
        time.sleep(random.uniform(2.0, 4.0))
        
        # Check if new cards appeared
        for sel in CARD_SELECTORS:
            try:
                cards = page.query_selector_all(sel)
                if cards and len(cards) > prev_card_count:
                    log.info("  Loaded %d new cards (total: %d)", len(cards) - prev_card_count, len(cards))
                    return len(cards)
            except Exception:
                continue
        
        # Random mouse movement to appear human
        if random.random() > 0.6:
            try:
                x = random.randint(200, 1200)
                y = random.randint(200, 800)
                page.mouse.move(x, y)
            except Exception:
                pass
        
        log.debug("  Scroll attempt %d: no new cards yet", attempt + 1)
    
    log.info("  No new cards after %d scroll attempts — reached end", max_attempts)
    return -1  # No more content


# ══════════════════════════════════════════════════════════════════════════════
#  SAVE
# ══════════════════════════════════════════════════════════════════════════════

def _save(data: List[dict], tag: str = "") -> dict:
    """
    Append new data to single output files (leads.csv, leads.xlsx).
    Deduplicates against existing data before appending.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_p  = OUTPUT_DIR / "leads.csv"
    xlsx_p = OUTPUT_DIR / "leads.xlsx"
    
    if not data:
        return {"csv": str(csv_p), "xlsx": str(xlsx_p)}
    
    fields = list(data[0].keys())
    
    # Load existing data from CSV to deduplicate
    existing_data = []
    existing_keys = set()
    if csv_p.exists():
        try:
            with open(csv_p, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    existing_data.append(row)
                    # Create dedup key (name + phone)
                    first_num = re.sub(r"[^0-9]", "", row.get("phone", "").split(",")[0])[:10]
                    key = (row.get("name", "").lower().strip(), first_num)
                    existing_keys.add(key)
        except Exception as e:
            log.warning("Could not read existing CSV: %s", e)
    
    # Filter out duplicates
    new_records = []
    for rec in data:
        first_num = re.sub(r"[^0-9]", "", rec["phone"].split(",")[0])[:10]
        key = (rec["name"].lower().strip(), first_num)
        if key not in existing_keys:
            new_records.append(rec)
            existing_keys.add(key)
    
    if not new_records:
        log.info("No new unique records to append (all duplicates)")
        return {"csv": str(csv_p), "xlsx": str(xlsx_p)}
    
    # Append to CSV
    file_exists = csv_p.exists()
    with open(csv_p, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if not file_exists:
            w.writeheader()
        w.writerows(new_records)
    
    # For Excel: combine existing + new and rewrite
    all_data = existing_data + new_records
    df = pd.DataFrame(all_data)
    with pd.ExcelWriter(xlsx_p, engine="openpyxl") as ew:
        df.to_excel(ew, index=False, sheet_name="Leads")
        ws = ew.sheets["Leads"]
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(
                max(len(str(c.value or "")) for c in col) + 4, 55
            )
    
    log.info("Appended %d new records → %s (total: %d)", len(new_records), csv_p, len(all_data))
    return {"csv": str(csv_p), "xlsx": str(xlsx_p)}


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════

def run(pages: int = MAX_PAGES, headless: bool = HEADLESS, url: str = BASE_URL, workers: int = 1) -> int:
    max_pages = pages
    global BASE_URL
    BASE_URL = url
    if workers and workers != 1:
        log.warning("Phone dialog needs one browser session; ignoring --workers %s (forced to 1)", workers)

    stealth_status = "✓ Active (telemetry blocked, stealth JS, human behavior)"
    profile_status = f"✓ Persistent ({PROFILE_DIR})" if PROFILE_DIR else "✗ Disabled"
    target_estimate = max_pages * 30 if max_pages < 999 else "all available"
    
    print(f"""
╔══════════════════════════════════════════════════════════╗
║  JustDial Bulk Scraper - Anti-Detection Enhanced        ║
╚══════════════════════════════════════════════════════════╝
  URL            : {BASE_URL}
  Scroll Batches : {max_pages} (target: ~{target_estimate} businesses)
  Headless       : {headless}
  Output dir     : {OUTPUT_DIR}/
  
  Note: JustDial uses infinite scroll (not pagination)
        Scraper will scroll down to load more content automatically
  
  Anti-Detection : {stealth_status}
  Profile/Session: {profile_status}
""")

    all_data: List[dict] = []
    seen:     set        = set()

    with sync_playwright() as pw:
        # Use persistent context if PROFILE_DIR is set (maintains cookies/session)
        if PROFILE_DIR:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            log.info("Using persistent profile: %s", PROFILE_DIR)
            try:
                ctx = pw.chromium.launch_persistent_context(
                    str(PROFILE_DIR),
                    channel="chrome",
                    headless=headless,
                    args=CHROMIUM_ARGS,
                    user_agent=BROWSER_UA,
                    locale="en-IN",
                    viewport={"width": 1920, "height": 1080},
                    ignore_https_errors=True,
                    permissions=["geolocation"],
                    geolocation={"latitude": 19.0760, "longitude": 72.8777},
                    timezone_id="Asia/Kolkata",
                )
                browser = None  # Not used with persistent context
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                log.info("Browser: Chrome (persistent)")
            except Exception as e:
                log.error("Failed to launch persistent context: %s", e)
                return 1
        else:
            # Standard browser launch: try system Chrome → bundled Chromium → Firefox
            browser = None
            for label, launcher in [
                ("Chrome",   lambda: pw.chromium.launch(channel="chrome",  headless=headless, args=CHROMIUM_ARGS)),
                ("Chromium", lambda: pw.chromium.launch(                    headless=headless, args=CHROMIUM_ARGS)),
                ("Firefox",  lambda: pw.firefox.launch(                     headless=headless)),
            ]:
                try:
                    browser = launcher()
                    log.info("Browser: %s", label); break
                except Exception as e:
                    log.warning("%s unavailable: %s", label, e)

            if not browser:
                log.error("No browser could be launched. Run: python -m playwright install")
                return 1

            # Create context with realistic settings
            ctx = browser.new_context(
                user_agent=BROWSER_UA,
                locale="en-IN",
                viewport={"width": 1920, "height": 1080},
                ignore_https_errors=True,
                permissions=["geolocation"],  # Make browser seem more legitimate
                geolocation={"latitude": 19.0760, "longitude": 72.8777},  # Mumbai
                timezone_id="Asia/Kolkata",
                extra_http_headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                    "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
                    "Accept-Encoding": "gzip, deflate, br",
                    "DNT": "1",
                    "Connection": "keep-alive",
                    "Upgrade-Insecure-Requests": "1",
                    "Sec-Fetch-Dest": "document",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Site": "none",
                    "Sec-Fetch-User": "?1",
                    "Referer": "https://www.google.com/",
                },
            )
            
            page = ctx.new_page()
        
        # Block telemetry and tracking endpoints
        def block_telemetry(route):
            url = route.request.url
            if any(pattern.replace("*://", "").replace("*", "") in url for pattern in BLOCKED_URLS):
                log.debug("Blocked telemetry: %s", url)
                route.abort()
            else:
                route.continue_()
        
        page.route("**/*", block_telemetry)
        
        # Advanced stealth scripts to avoid detection
        stealth_js = """
        // Override navigator.webdriver
        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
        
        // Add chrome runtime
        window.chrome = {runtime: {}, loadTimes: function() {}, csi: function() {}};
        
        // Override permissions
        const originalQuery = window.navigator.permissions.query;
        window.navigator.permissions.query = (parameters) => (
            parameters.name === 'notifications' ?
                Promise.resolve({state: Notification.permission}) :
                originalQuery(parameters)
        );
        
        // Mock plugins
        Object.defineProperty(navigator, 'plugins', {
            get: () => [
                {name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer'},
                {name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai'},
                {name: 'Native Client', filename: 'internal-nacl-plugin'}
            ]
        });
        
        // Mock languages
        Object.defineProperty(navigator, 'languages', {get: () => ['en-IN', 'en-US', 'en']});
        
        // Connection
        Object.defineProperty(navigator, 'connection', {
            get: () => ({effectiveType: '4g', rtt: 50, downlink: 10, saveData: false})
        });
        
        // Battery
        navigator.getBattery = () => Promise.resolve({
            charging: true, chargingTime: 0, dischargingTime: Infinity, level: 1
        });
        
        // Remove automation indicators
        delete navigator.__proto__.webdriver;
        """
        page.add_init_script(stealth_js)
        
        # Warm-up: visit homepage to establish session + cookies
        try:
            log.info("Warming up session (JD homepage)...")
            page.goto("https://www.justdial.com/", wait_until="domcontentloaded", timeout=30000)
            
            # Human-like behavior: random scroll
            for _ in range(random.randint(2, 4)):
                scroll_y = random.randint(200, 800)
                page.evaluate(f"window.scrollTo({{top: {scroll_y}, behavior: 'smooth'}})")
                time.sleep(random.uniform(0.5, 1.5))
            
            time.sleep(random.uniform(2.0, 3.5))
        except Exception as e:
            log.warning("Homepage warm-up skipped: %s", e)

        # JustDial uses INFINITE SCROLL - no pagination buttons
        # Strategy: Load page once, then scroll to trigger loading more content
        
        log.info("\n── Loading Initial Page ─────────────────────────────")
        if not _load_page(page, BASE_URL, 1):
            log.error("Failed to load initial page")
            return 1
        
        # Track processed cards by ID to avoid duplicates
        processed_card_ids = set()
        scroll_batch = 0
        no_new_cards_count = 0
        target_count = max_pages * 30 if max_pages < 999 else 999999
        
        log.info("Target: ~%d businesses (will scroll until reached or no more content)\n", 
                 min(target_count, 500))
        
        while len(all_data) < target_count:
            scroll_batch += 1
            log.info("── Scroll Batch %d ────────────────────────────────────", scroll_batch)
            
            # Get all currently visible cards
            html = page.content()
            soup = BeautifulSoup(html, "html.parser")
            
            card_soups = []
            for sel in CARD_SELECTORS:
                try:
                    card_soups = soup.select(sel)
                    if card_soups:
                        break
                except Exception:
                    continue
            
            if not card_soups:
                log.warning("No cards found")
                no_new_cards_count += 1
                if no_new_cards_count >= 2:
                    log.info("No cards found twice — end of listings")
                    break
                time.sleep(3)
                continue
            
            # Filter for only new cards (not already processed)
            new_cards = []
            for card in card_soups:
                card_id = card.get('id') or card.get('aria-label', '')[:50] or str(hash(str(card)[:150]))
                if card_id not in processed_card_ids:
                    new_cards.append(card)
                    processed_card_ids.add(card_id)
            
            log.info("Cards: %d visible total, %d new to process", len(card_soups), len(new_cards))
            
            if not new_cards:
                # All cards already processed - scroll to load more
                log.info("All visible cards already scraped — scrolling for more...")
                prev_count = len(card_soups)
                new_count = _scroll_to_load_more(page, prev_count)
                if new_count == -1:
                    log.info("No more content loaded — reached end")
                    break
                continue
            
            # Get live card handles
            card_handles = _get_card_handles(page)
            
            # Process new cards
            batch_records = []
            for idx, card_soup in enumerate(new_cards):
                rec = parse_card_static(str(card_soup))
                if not rec["name"]:
                    continue
                
                # Try to get phone from dialog using matching handle
                card_index_in_full_list = card_soups.index(card_soup)
                if card_index_in_full_list < len(card_handles):
                    dlg_nums = _phones_via_dialog(page, card_handles[card_index_in_full_list])
                    if dlg_nums:
                        all_p = ([rec["phone"]] if rec["phone"] else []) + dlg_nums
                        rec["phone"] = _dedup_phones(all_p)
                
                if not rec["phone"]:
                    rec["phone"] = "Hidden / login required"
                
                batch_records.append(rec)
                log.info("  [%d/%d] %-42s | %s",
                        idx + 1, len(new_cards), rec["name"][:42], rec["phone"])
                time.sleep(random.uniform(*CARD_DELAY))
            
            # Add with deduplication
            added = 0
            for rec in batch_records:
                first_num = re.sub(r"[^0-9]", "", rec["phone"].split(",")[0])[:10]
                key = (rec["name"].lower().strip(), first_num)
                if key[0] and key not in seen:
                    seen.add(key)
                    all_data.append(rec)
                    added += 1
            
            log.info("Batch result: +%d new | %d total unique\n", added, len(all_data))
            
            # Save after each batch (appends to single file)
            if all_data:
                _save(all_data)
            
            if added > 0:
                no_new_cards_count = 0
            else:
                no_new_cards_count += 1
                if no_new_cards_count >= 2:
                    log.info("No new unique businesses in 2 batches — stopping")
                    break
            
            # Check if target reached
            if len(all_data) >= target_count:
                log.info("Target count reached (%d) — stopping", target_count)
                break
            
            # Scroll to load more content
            prev_count = len(card_soups)
            new_count = _scroll_to_load_more(page, prev_count)
            if new_count == -1:
                log.info("No more content — end of listings")
                break
            
            # Human-like delay before next batch
            delay = random.uniform(*PAGE_DELAY)
            log.info("Waiting %.1fs before next batch...\n", delay)
            time.sleep(delay)

        # Cleanup
        try:
            if PROFILE_DIR:
                ctx.close()  # Close persistent context
            elif browser:
                browser.close()  # Close regular browser
        except Exception:
            pass

    print(f"\n{'═'*55}")
    if all_data:
        # Final save (will deduplicate against what's already in file)
        result = _save(all_data)
        print(f"  DONE — {len(all_data)} unique businesses in this session")
        print(f"  Output: {result['csv']}")
    else:
        print("  No data scraped.")
    print('═'*55)

    return 0 if all_data else 1


# ── CLI ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="JustDial bulk scraper")
    ap.add_argument("--pages",    type=int, default=MAX_PAGES)
    ap.add_argument("--headless", type=str, default="true", choices=["true","false"])
    ap.add_argument("--url",      type=str, default=BASE_URL)
    args = ap.parse_args()
    sys.exit(run(
        max_pages=args.pages,
        headless=args.headless == "true",
        url=args.url,
    ))