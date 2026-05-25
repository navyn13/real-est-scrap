#!/usr/bin/env python3
"""
Run all scripts in scripts/ (or pick one with --only).

  python run.py
  python run.py --only justdial_bulk
  python run.py --only justdial_bulk --pages 5
"""

import argparse
import logging
import sys

from config.settings import CONCURRENT_PAGES, JUSTDIAL_BULK_MAX_PAGES
from scripts import SCRIPTS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("run")


def main() -> int:
    names = {s.name for s in SCRIPTS}
    ap = argparse.ArgumentParser(description="Run Mumbai leads scrapers")
    ap.add_argument(
        "--only",
        nargs="+",
        metavar="NAME",
        help=f"Run only these scripts: {', '.join(sorted(names))}",
    )
    ap.add_argument("--pages", type=int, default=None, help="Max pages (justdial_bulk)")
    ap.add_argument(
        "--headless",
        type=str,
        default="true",
        choices=["true", "false"],
        help="Headless browser fallback (justdial_bulk)",
    )
    ap.add_argument("--url", type=str, default=None, help="Listing URL (justdial_bulk)")
    ap.add_argument(
        "--workers",
        type=int,
        default=None,
        help=f"Parallel page fetches per batch (default: {CONCURRENT_PAGES})",
    )
    ap.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max profiles to scrape (realestateindia_bulk)",
    )
    ap.add_argument(
        "--phones",
        type=str,
        default="false",
        choices=["true", "false"],
        help="Fetch phone via View Contact popup (realestateindia_bulk, slower)",
    )
    args = ap.parse_args()

    to_run = SCRIPTS
    if args.only:
        wanted = {n.lower() for n in args.only}
        to_run = [s for s in SCRIPTS if s.name.lower() in wanted]
        if not to_run:
            logger.error("Unknown script(s): %s. Available: %s", args.only, sorted(names))
            return 1

    headless = args.headless.lower() == "true"
    failed = 0

    for script in to_run:
        logger.info("=== Running %s ===", script.name)
        kwargs = {}
        if script.name == "justdial_bulk":
            kwargs = {
                "pages": args.pages if args.pages is not None else JUSTDIAL_BULK_MAX_PAGES,
                "headless": headless,
                "url": args.url,
                "workers": args.workers if args.workers is not None else CONCURRENT_PAGES,
            }
        elif script.name == "realestateindia_bulk":
            kwargs = {
                "pages": args.pages if args.pages is not None else 18,
                "headless": headless,
                "url": args.url,
                "limit": args.limit,
                "phones": args.phones.lower() == "true",
            }
        code = script.run(**{k: v for k, v in kwargs.items() if v is not None})
        if code != 0:
            failed += 1

    logger.info("Done. %d script(s), %d failed.", len(to_run), failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
