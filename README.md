# Mumbai Leads - JustDial Scraper

Bulk scraper for extracting business leads from JustDial with advanced anti-detection measures.

## 🛡️ Anti-Detection Features

JustDial uses sophisticated bot detection (fingerprinting + behavioral tracking via `static.127777.com/collect`). This scraper includes:

- ✓ **Telemetry Blocking**: Blocks tracking endpoints and analytics
- ✓ **Stealth JavaScript**: Masks automation signals (navigator.webdriver, chrome runtime, plugins, etc.)
- ✓ **Human-Like Behavior**: 
  - Random mouse movements and hovering
  - Smooth scrolling with variable speeds
  - Realistic delays between actions (3-7 seconds between pages)
- ✓ **Real Chrome Browser**: Uses system Chrome with realistic fingerprint
- ✓ **Session Warm-up**: Visits homepage first to establish cookies
- ✓ **Non-Headless Default**: Better fingerprinting than headless mode
- ✓ **Optional Persistent Profile**: Maintains cookies/session between runs

## 📊 Data Extracted

- Company Name
- Phone Number (from interactive dialogs)
- Location
- Years of Experience
- Rating & Reviews

## 🚀 Setup (once)

```bash
python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chrome  # Install Chrome browser
```

## 💻 Usage

**Note**: JustDial uses **infinite scroll**, not pagination. The `--pages` parameter now means "scroll batches" (~30 businesses per batch).

```bash
# Recommended: Non-headless mode (better anti-detection)
python run.py --pages 5  # ~150 businesses

# Watch the browser scrape in real-time
python run.py --pages 10 --headless false  # ~300 businesses

# Headless mode (faster but easier to detect)
python run.py --headless true --pages 20  # ~600 businesses

# Scrape all available businesses (until no more content)
python run.py --pages 999

# Different URL
python run.py --url "https://www.justdial.com/Mumbai/Other-Category/nct-12345678" --pages 5
```

## ⚙️ Advanced Configuration

### Enable Persistent Browser Profile

Edit `scripts/justdial_bulk.py` (line ~40):

```python
# Change from:
PROFILE_DIR = None

# To:
PROFILE_DIR = Path("output/browser_profile")
```

This maintains cookies and session between runs, significantly reducing bot detection.

### Adjust Scraping Speed

In `scripts/justdial_bulk.py`:

```python
PAGE_DELAY  = (3.5, 7.0)   # (min, max) seconds between pages
CARD_DELAY  = (1.2, 2.8)   # (min, max) seconds between card clicks
```

**Increase these values for more cautious scraping** or if you're getting blocked.

## 📁 Output

Results are saved to `output/` directory as **single files** that grow over time:

- **`leads.csv`** - All scraped businesses (CSV format)
- **`leads.xlsx`** - All scraped businesses (Excel format)

**Features**:
- ✅ New records are **appended** after each scroll batch
- ✅ **No duplicates** - automatically deduplicates against existing data
- ✅ **Run multiple times** to collect more businesses
- ✅ Safe interruption - progress is saved incrementally

**Example**:
```bash
# First run: scrapes ~150 businesses → output/leads.csv (150 rows)
python run.py --pages 5

# Second run (same or different category): adds ~150 more → output/leads.csv (300 rows)
python run.py --pages 5 --url "OTHER_URL"

# Existing records are skipped, only new ones are added
```

## 🔧 Troubleshooting

### "No data scraped" or empty results

1. **Try non-headless mode**:
   ```bash
   python run.py --headless false
   ```

2. **Enable persistent profile** (see Advanced Configuration above)

3. **Increase delays** in `scripts/justdial_bulk.py`:
   ```python
   PAGE_DELAY  = (5.0, 10.0)  # More conservative
   CARD_DELAY  = (2.0, 4.0)
   ```

4. **Check rate limiting**: Wait 15-30 minutes before trying again

### HTTP/2 Protocol Errors

The script automatically:
- Tries different browsers (Chrome → Chromium → Firefox)
- Includes `--disable-http2` flag
- Falls back to different wait strategies

If errors persist, try non-headless mode.

### CAPTCHA Challenges

If you encounter CAPTCHA:
1. Run in **non-headless mode** (`--headless false`)
2. **Manually solve the CAPTCHA** in the browser
3. The script will continue scraping
4. Enable **persistent profile** to reuse the session

## 📂 Project Structure

```
run.py                          ← main entry point
scripts/
  __init__.py                   ← script registry
  justdial_bulk.py              ← JustDial scraper with anti-detection
config/
  settings.py                   ← configuration
output/                         ← scraped data (CSV/Excel)
  browser_profile/              ← persistent session (if enabled)
```

## 🔍 How It Works

1. **Launches Chrome** with stealth arguments
2. **Blocks telemetry** endpoints that track bot behavior
3. **Injects stealth JS** to mask automation
4. **Warms up session** by visiting homepage with human-like scrolling
5. **Navigates to listings** page and waits for JS-rendered content
6. **Extracts visible data** (name, location, experience)
7. **Clicks "Show Number"** buttons to reveal phone numbers
8. **Saves incrementally** after each page to prevent data loss

## ⚠️ Best Practices

- **Start slow**: Begin with `--pages 3` to test
- **Use non-headless**: Better fingerprinting, can solve CAPTCHAs
- **Enable persistent profile**: Reuses session, looks more legitimate
- **Don't scrape too fast**: Increase delays if getting blocked
- **Run during business hours**: More natural traffic pattern
- **Take breaks**: Don't run continuously for hours

## 📝 Add Your Own Scraper

1. Create `scripts/my_scraper.py`:
   ```python
   name = "my_scraper"  # Required
   
   def run(pages=10, headless=True, url=None, workers=1):
       # Your scraping logic here
       return 0  # 0 = success, 1 = failure
   ```

2. Register in `scripts/__init__.py`:
   ```python
   from scripts import my_scraper
   SCRIPTS = [justdial_bulk, my_scraper]
   ```

3. Run it:
   ```bash
   python run.py --only my_scraper
   ```
# real-est-scrap
