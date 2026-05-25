from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "output"
OUTPUT_CSV = OUTPUT_DIR / "leads.csv"
OUTPUT_XLSX = OUTPUT_DIR / "leads.xlsx"

OUTPUT_DIR.mkdir(exist_ok=True)

JUSTDIAL_BULK_BASE_URL = (
    "https://www.justdial.com/Mumbai/Construction-Companies/nct-10128251"
)
JUSTDIAL_BULK_MAX_PAGES = 999
# Pages fetched in parallel per batch (e.g. 1–8 at once, then 9–16, …)
CONCURRENT_PAGES = 8

REALESTATEINDIA_BULK_BASE_URL = (
    "https://www.realestateindia.com/building-contractors-in-mumbai.htm"
)
REALESTATEINDIA_BULK_MAX_PAGES = 18
