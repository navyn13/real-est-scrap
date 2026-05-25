"""
RealEstateIndia.com bulk listing scraper.

Listing:  https://www.realestateindia.com/building-contractors-in-mumbai.htm
Flow:     Collect profile URLs from listing (+ AJAX "Display More Results"),
          visit each profile, parse Overview / "More information" block.

Extracts: name, contact_person, address, website, location, rating, reviews,
          experience, description, profile_url, phone (optional)

Output:   output/rei_leads.csv, output/rei_leads.xlsx

Run:
    python run.py --only realestateindia_bulk
    python run.py --only realestateindia_bulk --pages 3
    python run.py --only realestateindia_bulk --limit 10
    python run.py --only realestateindia_bulk --phones true
"""

from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
import cloudscraper
import pandas as pd
from bs4 import BeautifulSoup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

name = "realestateindia_bulk"

BASE_URL = "https://www.realestateindia.com/building-contractors-in-mumbai.htm"
OUTPUT_DIR = Path("output")
CSV_PATH = OUTPUT_DIR / "rei_leads.csv"
XLSX_PATH = OUTPUT_DIR / "rei_leads.xlsx"

REQUEST_DELAY = (0.8, 1.6)
PROFILE_DELAY = (0.6, 1.2)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

FETCH_MORE_URL = "https://www.realestateindia.com/Functions/fetch_service_classified_results.php"


def _sleep(lo_hi: Tuple[float, float]) -> None:
    time.sleep(random.uniform(*lo_hi))


def _session() -> cloudscraper.CloudScraper:
    return cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "darwin", "desktop": True}
    )


def _listing_ajax_params(html: str, listing_url: str) -> Dict[str, str]:
    """Read AJAX pagination params embedded in the listing page JS."""
    total_pages = 1
    m = re.search(r"total_pages\s*=\s*(\d+)", html)
    if m:
        total_pages = int(m.group(1))

    solr = ""
    for pat in (
        r"['\"]solr_rand_no['\"]\s*:\s*['\"](\d+)['\"]",
        r"solr_rand_no['\"]:\s*['\"](\d+)['\"]",
    ):
        m = re.search(pat, html)
        if m:
            solr = m.group(1)
            break

    city_level = "2"
    cat_id = "117"
    city_id = "2298"
    file_name = "mumbai"
    ref_state = "maharashtra"
    ref_city = "mumbai"

    for key, var, cast in (
        ("city_level", "city_level", str),
        ("cat_id", "cat_id", str),
        ("city_id", "city_id", str),
        ("file_name", "file_name", str),
        ("ref_state_file_name", "ref_state_file_name", str),
        ("ref_city_file_name", "ref_city_file_name", str),
    ):
        m = re.search(rf"['\"]{var}['\"]\s*:\s*['\"]?([^,'\"]+)", html)
        if m:
            val = m.group(1).strip("'\"")
            if key == "city_level":
                city_level = val
            elif key == "cat_id":
                cat_id = val
            elif key == "city_id":
                city_id = val
            elif key == "file_name":
                file_name = val
            elif key == "ref_state_file_name":
                ref_state = val
            elif key == "ref_city_file_name":
                ref_city = val

    return {
        "total_pages": str(total_pages),
        "solr_rand_no": solr,
        "city_level": city_level,
        "cat_id": cat_id,
        "city_id": city_id,
        "file_name": file_name,
        "ref_state_file_name": ref_state,
        "ref_city_file_name": ref_city,
        "location": listing_url,
        "people_also_search_for": "",
        "people_also_search_cat": "",
    }


def _profile_urls_from_html(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    urls: List[str] = []
    seen: Set[str] = set()
    for div in soup.select("div.agent_item.pr_list[data-url]"):
        url = (div.get("data-url") or "").strip()
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _fetch_listing_profile_urls(
    sess: cloudscraper.CloudScraper,
    listing_url: str,
    max_pages: int,
) -> List[str]:
    log.info("Fetching listing page: %s", listing_url)
    resp = sess.get(listing_url, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    html = resp.text
    ajax = _listing_ajax_params(html, listing_url)
    total_pages = min(int(ajax["total_pages"]), max_pages)

    all_urls: List[str] = []
    seen: Set[str] = set()
    for url in _profile_urls_from_html(html):
        if url not in seen:
            seen.add(url)
            all_urls.append(url)
    log.info("  Page 1: %d profiles", len(all_urls))

    for pageno in range(2, total_pages + 1):
        _sleep(REQUEST_DELAY)
        payload = {
            "pageno": str(pageno),
            "city_level": ajax["city_level"],
            "cat_id": ajax["cat_id"],
            "city_id": ajax["city_id"],
            "file_name": ajax["file_name"],
            "ref_state_file_name": ajax["ref_state_file_name"],
            "ref_city_file_name": ajax["ref_city_file_name"],
            "solr_rand_no": ajax["solr_rand_no"],
            "location": ajax["location"],
            "people_also_search_for": ajax["people_also_search_for"],
            "people_also_search_cat": ajax["people_also_search_cat"],
        }
        log.info("  Loading listing batch %d / %d …", pageno, total_pages)
        r = sess.post(
            FETCH_MORE_URL,
            data=payload,
            headers={
                "User-Agent": USER_AGENT,
                "Referer": listing_url,
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=60,
        )
        r.raise_for_status()
        batch = _profile_urls_from_html(r.text)
        new = 0
        for url in batch:
            if url not in seen:
                seen.add(url)
                all_urls.append(url)
                new += 1
        log.info("    +%d new (%d total)", new, len(all_urls))

    return all_urls


def _json_ld_local_business(soup: BeautifulSoup) -> dict:
    for tag in soup.select('script[type="application/ld+json"]'):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "LocalBusiness":
            return data
    return {}


def _text_after_icon(li) -> str:
    for tag in li.find_all(["i", "img"]):
        tag.decompose()
    return li.get_text(" ", strip=True)


def _icon_classes(tag) -> str:
    if not tag:
        return ""
    cls = tag.get("class") or []
    if isinstance(cls, str):
        return cls
    return " ".join(cls)


def _parse_profile_html(html: str, profile_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    ld = _json_ld_local_business(soup)

    rec = {
        "name": "",
        "contact_person": "",
        "address": "",
        "website": "",
        "phone": "",
        "location": "",
        "rating": "",
        "reviews": "",
        "experience": "",
        "description": "",
        "profile_url": profile_url,
        "source": "realestateindia",
        "scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }

    if ld.get("name"):
        rec["name"] = str(ld["name"]).strip()
    addr = ld.get("address") or {}
    if isinstance(addr, dict) and addr.get("streetAddress"):
        rec["address"] = str(addr["streetAddress"]).strip()

    agg = ld.get("aggregateRating") or {}
    if isinstance(agg, dict):
        if agg.get("ratingValue") is not None:
            rec["rating"] = str(agg["ratingValue"])
        if agg.get("ratingCount") is not None:
            rec["reviews"] = str(agg["ratingCount"])

    h1 = soup.select_one(".company-info h1, header.company-info h1, h1")
    if h1 and not rec["name"]:
        rec["name"] = h1.get_text(strip=True)

    # Overview tab / "More information" block
    info_root = soup.select_one(".adls-mi ul") or soup.select_one(".overview-other")
    if info_root:
        for li in info_root.find_all("li", recursive=False):
            classes = " ".join(li.get("class") or [])
            if "ood-sh" in classes or li.find("h3"):
                continue
            icon = li.find("i")
            icls = _icon_classes(icon)
            if "fa-user" in icls:
                rec["contact_person"] = _text_after_icon(li)
                continue
            img = li.find("img", src=True)
            if img and "map-marker" in (img.get("src") or ""):
                rec["address"] = _text_after_icon(li) or rec["address"]
                continue
            if "fa-globe" in icls:
                a = li.find("a", href=True)
                rec["website"] = (a["href"] if a else _text_after_icon(li)).strip()

    if not rec["website"]:
        for a in soup.select("a.web_link span, .company-info a.web_link"):
            t = a.get_text(strip=True)
            if t.startswith("http"):
                rec["website"] = t
                break

    loc = soup.select_one(".company-info .loc, .company-info p.loc, .loc-name")
    if loc:
        rec["location"] = loc.get_text(strip=True)

    desc = soup.select_one(".company-info .desc, .company-desc, .js-dynamic-height")
    if desc:
        rec["description"] = desc.get_text(" ", strip=True)[:500]

    body = soup.get_text(" ", strip=True)
    m = re.search(r"(\d+)\s*Years?\s*Experience", body, re.I)
    if m:
        rec["experience"] = f"{m.group(1)} Years"

    return rec


def _fetch_profile(
    sess: cloudscraper.CloudScraper,
    profile_url: str,
) -> dict:
    resp = sess.get(
        profile_url,
        headers={"User-Agent": USER_AGENT, "Referer": BASE_URL},
        timeout=60,
    )
    resp.raise_for_status()
    return _parse_profile_html(resp.text, profile_url)


def _fetch_phone_playwright(profile_url: str, company_id: str) -> str:
    """Optional: open View Contact popup in browser and scrape phone from iframe."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning("playwright not installed; skipping phone fetch")
        return ""

    phone = ""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=USER_AGENT)
        try:
            page.goto(profile_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            btn = page.query_selector("a.view-contact, a.btn-link[title='View Contact']")
            if btn:
                btn.click()
                page.wait_for_timeout(2500)
            text = page.content()
            nums = re.findall(r"(?:\+91[\s\-]?)?[6-9]\d{9}", text)
            if nums:
                phone = re.sub(r"[^0-9]", "", nums[0])[-10:]
        except Exception as exc:
            log.debug("Phone fetch failed for %s: %s", company_id, exc)
        finally:
            browser.close()
    return phone


def _company_id_from_url(url: str) -> str:
    m = re.search(r"-(\d+)/?$", url.rstrip("/"))
    return m.group(1) if m else ""


def _save(records: List[dict]) -> dict:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if not records:
        return {"csv": str(CSV_PATH), "xlsx": str(XLSX_PATH)}

    fields = list(records[0].keys())
    existing: List[dict] = []
    seen_urls: Set[str] = set()

    if CSV_PATH.exists():
        try:
            with open(CSV_PATH, "r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    existing.append(row)
                    seen_urls.add((row.get("profile_url") or "").strip())
        except Exception as exc:
            log.warning("Could not read %s: %s", CSV_PATH, exc)

    new_rows = []
    for rec in records:
        url = (rec.get("profile_url") or "").strip()
        if url and url not in seen_urls:
            seen_urls.add(url)
            new_rows.append(rec)

    if not new_rows:
        log.info("No new records to append (all duplicates)")
        return {"csv": str(CSV_PATH), "xlsx": str(XLSX_PATH)}

    write_header = not CSV_PATH.exists()
    with open(CSV_PATH, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if write_header:
            w.writeheader()
        w.writerows(new_rows)

    all_data = existing + new_rows
    df = pd.DataFrame(all_data)
    with pd.ExcelWriter(XLSX_PATH, engine="openpyxl") as ew:
        df.to_excel(ew, index=False, sheet_name="REI Leads")
        ws = ew.sheets["REI Leads"]
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(
                max(len(str(c.value or "")) for c in col) + 4, 55
            )

    log.info("Appended %d → %s (total %d)", len(new_rows), CSV_PATH, len(all_data))
    return {"csv": str(CSV_PATH), "xlsx": str(XLSX_PATH)}


def run(
    pages: int = 18,
    headless: bool = True,
    url: str = BASE_URL,
    workers: int = 1,
    limit: Optional[int] = None,
    phones: bool = False,
) -> int:
    del headless, workers  # reserved for optional phone scraping

    listing_url = url or BASE_URL
    print(f"""
╔══════════════════════════════════════════════════════════╗
║  RealEstateIndia Bulk Scraper                            ║
╚══════════════════════════════════════════════════════════╝
  Listing URL    : {listing_url}
  Listing pages  : {pages} (AJAX batches)
  Profile limit  : {limit or "all"}
  Fetch phones   : {phones}
  Output         : {OUTPUT_DIR}/rei_leads.csv
""")

    sess = _session()
    try:
        profile_urls = _fetch_listing_profile_urls(sess, listing_url, max_pages=pages)
    except Exception as exc:
        log.error("Failed to load listing: %s", exc)
        return 1

    if limit:
        profile_urls = profile_urls[:limit]

    log.info("Scraping %d profile pages …", len(profile_urls))
    records: List[dict] = []
    failed = 0

    for i, profile_url in enumerate(profile_urls, 1):
        _sleep(PROFILE_DELAY)
        try:
            rec = _fetch_profile(sess, profile_url)
            if not rec["name"]:
                log.warning("[%d/%d] No name: %s", i, len(profile_urls), profile_url)
                failed += 1
                continue
            if phones:
                cid = _company_id_from_url(profile_url)
                rec["phone"] = _fetch_phone_playwright(profile_url, cid)
            records.append(rec)
            log.info(
                "[%d/%d] %s | %s | %s",
                i,
                len(profile_urls),
                rec["name"][:40],
                rec["contact_person"] or "—",
                (rec["address"] or rec["location"] or "—")[:50],
            )
            if i % 10 == 0:
                _save(records)
        except Exception as exc:
            failed += 1
            log.warning("[%d/%d] %s — %s", i, len(profile_urls), profile_url, exc)

    if records:
        _save(records)
        print(f"\nDone: {len(records)} profiles saved, {failed} failed.")
        print(f"  CSV  → {CSV_PATH}")
        print(f"  XLSX → {XLSX_PATH}")
        return 0 if failed < len(profile_urls) else 1

    log.error("No profiles scraped")
    return 1
