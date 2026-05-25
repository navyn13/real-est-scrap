# Infinite Scroll Implementation

## Overview

JustDial does **NOT use pagination buttons**. Instead, it uses **infinite scroll** - as you scroll down, it dynamically loads more businesses via JavaScript.

## How It Works Now

### Previous Approach (Broken)
- ❌ Looked for "Next" page button (doesn't exist)
- ❌ Tried to navigate to `/page-2`, `/page-3`, etc.
- ❌ Failed because JustDial loads everything on a single page with dynamic scrolling

### New Approach (Working)
1. Load the initial listing page once
2. Scrape visible business cards
3. Scroll to the bottom to trigger loading more content
4. Wait for new cards to appear
5. Scrape the new cards (avoiding duplicates)
6. Repeat until:
   - Target count reached
   - No more content loads (end of listings)
   - 2 consecutive batches with no new unique businesses

## Key Functions

### `_scroll_to_load_more(page, prev_card_count, max_attempts=5)`
- Scrolls to bottom of page
- Waits for new cards to load
- Returns new card count, or -1 if no more content
- Includes human-like behavior (mouse movements, realistic delays)

### Main Scraping Loop
```python
while len(all_data) < target_count:
    # 1. Get all currently visible cards
    # 2. Filter for only NEW cards (not already processed)
    # 3. Scrape the new cards
    # 4. Add to results with deduplication
    # 5. Scroll to load more
    # 6. Repeat
```

## Deduplication Strategy

Uses two levels of deduplication:

1. **Card-level**: Tracks processed card IDs to avoid re-scraping same card
   ```python
   processed_card_ids = set()
   card_id = card.get('id') or card.get('aria-label')[:50] or hash(card_html)
   ```

2. **Business-level**: Tracks unique businesses by name+phone
   ```python
   key = (name.lower().strip(), first_10_digits_of_phone)
   if key not in seen:
       add_to_results()
   ```

## Parameters

### `--pages` Parameter
Now means **"scroll batches"** instead of page numbers:
- Each batch = ~30-50 businesses (varies by JustDial)
- `--pages 3` = ~90-150 businesses
- `--pages 10` = ~300-500 businesses
- `--pages 999` = scrape until end of listings

### Examples
```bash
# Scrape ~60-100 businesses (2 scroll batches)
python run.py --pages 2

# Scrape ~150 businesses (5 batches), watch browser
python run.py --pages 5 --headless false

# Scrape all available (until no more content)
python run.py --pages 999
```

## Performance

- **First batch**: ~45-60 seconds (includes page load, warm-up)
- **Subsequent batches**: ~30-45 seconds each
- **Per business**: ~2-4 seconds (includes phone dialog clicks)

## Anti-Detection Considerations

Infinite scroll actually **helps** with bot detection because:
- ✅ More natural behavior (scrolling vs clicking pagination)
- ✅ Mimics how real users browse listings
- ✅ Allows for realistic timing between content loads
- ✅ Fewer sudden navigation events

## Troubleshooting

### "No more content loaded — reached end"
- This is normal! It means you scraped all available businesses
- JustDial may limit results (e.g., only showing first 500)

### "No new unique businesses in 2 batches"
- All visible cards are duplicates (already scraped)
- Usually happens near the end of listings
- Scraper will stop automatically

### Getting fewer results than expected
- JustDial may show fewer results for some searches
- Some cards may have empty names (get filtered out)
- Try with `--headless false` to see what's happening

## Logging

Watch for these messages to understand progress:

```
── Scroll Batch 1 ────────────────────────────────────
Cards: 30 visible total, 30 new to process
  [1/30] Company Name                    | 9876543210
  ...
Batch result: +30 new | 30 total unique

  Loaded 20 new cards (total: 50)
Waiting 5.2s before next batch...

── Scroll Batch 2 ────────────────────────────────────
Cards: 50 visible total, 20 new to process
  [1/20] Another Company                 | 9876543211
  ...
```

## Technical Details

### Why Not Use Playwright's `page.evaluate()` to Detect Scroll End?

We could detect end of scroll with:
```javascript
// Check if at bottom
page.evaluate("window.innerHeight + window.scrollY >= document.body.scrollHeight")
```

But this doesn't work reliably because:
- Content loads asynchronously (race condition)
- May report "at bottom" before new content appears
- Different on different screen sizes

Our approach is more robust: actually check for NEW CARDS appearing.

### Card ID Generation

Cards may not have stable IDs, so we generate them:
```python
card_id = card.get('id')                    # Prefer actual ID
or card.get('aria-label', '')[:50]         # Or use aria-label
or str(hash(str(card)[:150]))              # Or hash of HTML content
```

This prevents re-processing the same card even if it shifts position during scrolling.

## Future Enhancements

Potential improvements:
- [ ] Detect scroll velocity from real users and mimic it
- [ ] Add random scroll pauses (like reading a card)
- [ ] Vary scroll depths (not always to absolute bottom)
- [ ] Add scroll-up occasionally (more human-like)
- [ ] Implement "lazy loading detection" (wait for skeleton loaders to disappear)
