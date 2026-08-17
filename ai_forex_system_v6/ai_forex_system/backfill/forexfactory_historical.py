"""
backfill/forexfactory_historical.py
Scrapes ForexFactory's archived economic calendar going back years.

ForexFactory keeps a full archive at:
  https://www.forexfactory.com/calendar?week=YYYY-MM-DD

This script walks backwards week by week, scrapes each page,
extracts all news events with actual/forecast/previous values,
scores sentiment, and stores everything to the database.

After this runs you will have months or years of:
  - News events with timestamps
  - Impact levels (High/Medium/Low)
  - Actual vs forecast values (the surprise factor)
  - Currency affected
  - Ready for correlation matching with candle data

Run:
  python -m backfill.forexfactory_historical
  python -m backfill.forexfactory_historical --months 12
  python -m backfill.forexfactory_historical --months 24 --impact High
  python -m backfill.forexfactory_historical --from-date 2023-01-01
  python -m backfill.forexfactory_historical --dry-run

Time estimate:
  6 months  = approx 15-25 minutes (polite scraping with delays)
  12 months = approx 30-50 minutes
  24 months = approx 60-90 minutes

IMPORTANT: This scraper is polite — it waits 3-5 seconds between
requests so ForexFactory does not block you. Do not reduce the delays.
"""

import sys
import os
import time
import logging
import argparse
import random
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Dict, Optional
from dataclasses import dataclass, field

sys.path.insert(0, str(Path(__file__).parent.parent.resolve()))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("logs/backfill_news.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
logger = logging.getLogger(__name__)

G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"
C = "\033[96m"; B = "\033[1m";  N = "\033[0m"

# ── Scraping config ───────────────────────────────────────────
BASE_URL       = "https://www.forexfactory.com/calendar"
MIN_DELAY_S    = 3.0    # minimum seconds between requests
MAX_DELAY_S    = 6.0    # maximum seconds between requests
MAX_RETRIES    = 3
RETRY_DELAY_S  = 30     # wait 30s before retrying a failed request

# Impact filter map
IMPACT_MAP = {
    "icon--ff-impact-red":    "High",
    "icon--ff-impact-orange": "Medium",
    "icon--ff-impact-yellow": "Low",
    "icon--ff-impact-gray":   "Holiday",
}

# Currencies we care about
TARGET_CURRENCIES = {"USD","EUR","GBP","JPY","AUD","CAD","CHF","NZD"}

# High-impact event categories we specifically want
HIGH_VALUE_KEYWORDS = [
    "CPI", "NFP", "Non-Farm", "Interest Rate", "GDP", "Unemployment",
    "Retail Sales", "PMI", "Trade Balance", "Inflation", "FOMC",
    "Federal Reserve", "ECB", "Bank of England", "BOE", "BOJ", "RBA",
    "Employment", "Housing", "Durable Goods", "PPI", "ISM",
]


@dataclass
class ScrapedEvent:
    headline:   str
    timestamp:  datetime
    currency:   str
    impact:     str
    actual:     str = ""
    forecast:   str = ""
    previous:   str = ""
    source:     str = "forexfactory_historical"
    category:   str = ""


# ─────────────────────────────────────────────────────────────
# Main runner
# ─────────────────────────────────────────────────────────────

def run(
    months:      int   = 6,
    from_date:   Optional[str] = None,
    impact_filter: Optional[str] = None,  # "High", "Medium", None=all
    dry_run:     bool  = False,
    score_sentiment: bool = True,
):
    from config.settings import Settings
    from database.db_connection import init_db

    settings = Settings()
    os.makedirs("logs", exist_ok=True)
    init_db(settings.DATABASE_URL)

    # ── Date range ────────────────────────────────────────────
    end_date   = datetime.now(timezone.utc)
    if from_date:
        start_date = datetime.strptime(from_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        start_date = end_date - timedelta(days=30 * months)

    total_weeks = max(1, int((end_date - start_date).days / 7))

    _print_plan(start_date, end_date, total_weeks, impact_filter, dry_run)

    if dry_run:
        logger.info("Dry run complete — no data fetched")
        return

    # ── Build list of weekly URLs to scrape ───────────────────
    weeks = _build_week_list(start_date, end_date)
    logger.info(f"Scraping {len(weeks)} weeks of calendar data...\n")

    # ── Scrape each week ──────────────────────────────────────
    all_events  = []
    failed_weeks= []
    session     = _build_session()

    for i, week_date in enumerate(weeks):
        url    = f"{BASE_URL}?week={week_date.strftime('%b%d.%Y').lower()}"
        events = _scrape_week(session, url, week_date, impact_filter)

        if events is None:
            failed_weeks.append(week_date)
            logger.warning(f"  Week {week_date.date()} failed — will retry later")
        else:
            all_events.extend(events)
            logger.info(
                f"  Week {week_date.date()}: "
                f"{G}{len(events)} events{N} "
                f"(total: {len(all_events)}) "
                f"[{i+1}/{len(weeks)}]"
            )

        # Polite delay — random between min and max
        delay = random.uniform(MIN_DELAY_S, MAX_DELAY_S)
        time.sleep(delay)

    # ── Retry failed weeks ────────────────────────────────────
    if failed_weeks:
        logger.info(f"\nRetrying {len(failed_weeks)} failed weeks...")
        time.sleep(RETRY_DELAY_S)
        for week_date in failed_weeks:
            url    = f"{BASE_URL}?week={week_date.strftime('%b%d.%Y').lower()}"
            events = _scrape_week(session, url, week_date, impact_filter)
            if events:
                all_events.extend(events)
                logger.info(f"  Retry OK: {week_date.date()} — {len(events)} events")
            else:
                logger.error(f"  Retry failed: {week_date.date()} — skipping")
            time.sleep(random.uniform(MIN_DELAY_S, MAX_DELAY_S))

    if not all_events:
        logger.error("No events scraped. Check your internet connection.")
        logger.error("ForexFactory may have blocked the scraper — wait 1 hour and retry.")
        return

    # ── Deduplicate ───────────────────────────────────────────
    unique_events = _deduplicate(all_events)
    logger.info(f"\nTotal unique events: {len(unique_events)} "
                f"(from {len(all_events)} raw)")

    # ── Store to DB ───────────────────────────────────────────
    stored = _store_events(unique_events)
    logger.info(f"{G}Stored {stored} new events to database{N}")

    # ── Score sentiment ───────────────────────────────────────
    if score_sentiment and stored > 0:
        logger.info(f"\nScoring sentiment for {stored} new events...")
        _score_all_unscored(settings)

    # ── Build correlations ────────────────────────────────────
    _try_build_correlations(settings)

    # ── Final report ──────────────────────────────────────────
    _print_final_report(unique_events)


# ─────────────────────────────────────────────────────────────
# Week scraper
# ─────────────────────────────────────────────────────────────

def _scrape_week(
    session,
    url:          str,
    week_date:    datetime,
    impact_filter:Optional[str],
) -> Optional[List[ScrapedEvent]]:
    """
    Scrape one week of ForexFactory calendar.
    Returns list of events or None on failure.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = session.get(url, timeout=20)

            if resp.status_code == 429:
                logger.warning(f"  Rate limited (429) — waiting 60s...")
                time.sleep(60)
                continue

            if resp.status_code == 403:
                logger.error(f"  Blocked (403) — ForexFactory may require browser headers")
                return None

            if resp.status_code != 200:
                logger.warning(f"  HTTP {resp.status_code} for {url}")
                time.sleep(RETRY_DELAY_S)
                continue

            events = _parse_week_html(resp.text, week_date, impact_filter)
            return events

        except Exception as e:
            logger.warning(f"  Attempt {attempt}/{MAX_RETRIES} failed: {e}")
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY_S)

    return None


def _parse_week_html(
    html:          str,
    week_date:     datetime,
    impact_filter: Optional[str],
) -> List[ScrapedEvent]:
    """Parse ForexFactory calendar HTML for one week."""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        logger.error("beautifulsoup4 not installed: pip install beautifulsoup4")
        return []

    soup   = BeautifulSoup(html, "html.parser")
    events = []

    # ForexFactory uses a table with class "calendar__table"
    rows = soup.select("tr.calendar__row")
    if not rows:
        # Try alternative selectors for different FF layouts
        rows = soup.select("tr.calendar_row") or soup.select("table.calendar tr")

    current_date = week_date.date()

    for row in rows:
        try:
            event = _parse_row(row, current_date)
            if event is None:
                continue

            # Update current_date if this row has a date cell
            date_cell = row.select_one(".calendar__cell.calendar__date")
            if date_cell and date_cell.text.strip():
                parsed = _parse_date_cell(date_cell.text.strip(), week_date)
                if parsed:
                    current_date = parsed
                    event.timestamp = event.timestamp.replace(
                        year=current_date.year,
                        month=current_date.month,
                        day=current_date.day,
                    )

            # Apply impact filter
            if impact_filter and event.impact != impact_filter:
                continue

            # Only keep currencies we care about
            if event.currency not in TARGET_CURRENCIES:
                continue

            # Classify category
            event.category = _classify_category(event.headline)

            events.append(event)

        except Exception as e:
            logger.debug(f"Row parse error: {e}")
            continue

    return events


def _parse_row(row, current_date) -> Optional[ScrapedEvent]:
    """Parse a single calendar table row into a ScrapedEvent."""
    # Extract cells
    time_cell     = row.select_one(".calendar__cell.calendar__time")
    currency_cell = row.select_one(".calendar__cell.calendar__currency")
    impact_cell   = row.select_one(".calendar__cell.calendar__impact span")
    event_cell    = row.select_one(".calendar__cell.calendar__event span") or \
                    row.select_one(".calendar__cell.calendar__event")
    actual_cell   = row.select_one(".calendar__cell.calendar__actual")
    forecast_cell = row.select_one(".calendar__cell.calendar__forecast")
    previous_cell = row.select_one(".calendar__cell.calendar__previous")

    if not event_cell:
        return None

    headline = event_cell.text.strip()
    if not headline or len(headline) < 3:
        return None

    # Impact
    impact = "Low"
    if impact_cell:
        classes = impact_cell.get("class", [])
        for cls in classes:
            if cls in IMPACT_MAP:
                impact = IMPACT_MAP[cls]
                break

    # Currency
    currency = currency_cell.text.strip() if currency_cell else ""

    # Time
    time_str  = time_cell.text.strip() if time_cell else ""
    timestamp = _parse_event_time(current_date, time_str)

    # Values
    actual   = _clean_value(actual_cell.text   if actual_cell   else "")
    forecast = _clean_value(forecast_cell.text if forecast_cell else "")
    previous = _clean_value(previous_cell.text if previous_cell else "")

    return ScrapedEvent(
        headline=headline, timestamp=timestamp,
        currency=currency, impact=impact,
        actual=actual, forecast=forecast, previous=previous,
    )


# ─────────────────────────────────────────────────────────────
# Parsing helpers
# ─────────────────────────────────────────────────────────────

def _parse_event_time(date, time_str: str) -> datetime:
    """Convert a date + time string into a UTC datetime."""
    time_str = time_str.strip().upper()

    # Common FF formats: "8:30am", "2:00pm", "All Day", "Tentative"
    patterns = [
        "%I:%M%p",   # 8:30AM
        "%I%p",      # 8AM
    ]

    for pattern in patterns:
        try:
            t = datetime.strptime(time_str.replace(" ", ""), pattern)
            return datetime(
                date.year, date.month, date.day,
                t.hour, t.minute, tzinfo=timezone.utc
            )
        except ValueError:
            continue

    # Default to midnight if unparseable (All Day, Tentative, etc.)
    return datetime(date.year, date.month, date.day, 0, 0, tzinfo=timezone.utc)


def _parse_date_cell(text: str, week_date: datetime) -> Optional[object]:
    """Parse ForexFactory date cell like 'Mon Jan 15' into a date."""
    text = text.strip()
    patterns = [
        "%a %b %d",   # Mon Jan 15
        "%A %b %d",   # Monday Jan 15
        "%a %B %d",   # Mon January 15
    ]
    for pattern in patterns:
        try:
            parsed = datetime.strptime(f"{text} {week_date.year}", f"{pattern} %Y")
            return parsed.date()
        except ValueError:
            continue
    return None


def _clean_value(text: str) -> str:
    """Clean actual/forecast/previous values."""
    if not text:
        return ""
    text = text.strip()
    # Remove HTML entities and non-breaking spaces
    text = text.replace("\xa0", "").replace("&nbsp;", "").strip()
    # ForexFactory uses "..." or "—" for unavailable values
    if text in ("...", "—", "-", ""):
        return ""
    return text


def _classify_category(headline: str) -> str:
    """Classify a news headline into a category."""
    headline_upper = headline.upper()
    for keyword in HIGH_VALUE_KEYWORDS:
        if keyword.upper() in headline_upper:
            return keyword
    return "Other"


# ─────────────────────────────────────────────────────────────
# Storage and scoring
# ─────────────────────────────────────────────────────────────

def _deduplicate(events: List[ScrapedEvent]) -> List[ScrapedEvent]:
    """Remove duplicate events by headline + timestamp + currency."""
    seen   = set()
    unique = []
    for e in events:
        key = f"{e.headline}|{e.timestamp}|{e.currency}"
        if key not in seen:
            seen.add(key)
            unique.append(e)
    # Sort chronologically
    unique.sort(key=lambda x: x.timestamp)
    return unique


def _store_events(events: List[ScrapedEvent]) -> int:
    """Store scraped events to database. Returns count of new records."""
    from database.db_connection import get_connection

    sql = """
    INSERT INTO news_events
        (headline, timestamp, currency, impact, category,
         actual, forecast, previous, source)
    VALUES
        (%(headline)s, %(timestamp)s, %(currency)s, %(impact)s, %(category)s,
         %(actual)s, %(forecast)s, %(previous)s, %(source)s)
    ON CONFLICT DO NOTHING
    """

    stored     = 0
    batch_size = 500

    for i in range(0, len(events), batch_size):
        batch = events[i: i + batch_size]
        rows  = [
            {
                "headline":  e.headline,
                "timestamp": e.timestamp,
                "currency":  e.currency,
                "impact":    e.impact,
                "category":  e.category,
                "actual":    e.actual,
                "forecast":  e.forecast,
                "previous":  e.previous,
                "source":    e.source,
            }
            for e in batch
        ]
        try:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.executemany(sql, rows)
            stored += len(batch)
        except Exception as e:
            logger.error(f"DB store error (batch {i//batch_size}): {e}")

    return stored


def _score_all_unscored(settings):
    """Score all unscored headlines using the sentiment engine."""
    from sentiment_engine.finbert_model import SentimentEngine
    from database.db_connection import get_connection

    engine = SentimentEngine(settings)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, headline FROM news_events
                WHERE sentiment_score IS NULL
                ORDER BY timestamp DESC
                LIMIT 500
            """)
            rows = cur.fetchall()

    if not rows:
        logger.info("All events already scored")
        return

    logger.info(f"Scoring {len(rows)} headlines...")
    scored = 0

    for i, row in enumerate(rows):
        try:
            score = engine.score(row["headline"])
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        UPDATE news_events
                        SET sentiment_score = %s,
                            sentiment_dir   = %s,
                            sentiment_conf  = %s
                        WHERE id = %s
                    """, (score["sentiment_score"], score["direction"],
                          score["confidence"], row["id"]))
            scored += 1

            if (i + 1) % 50 == 0:
                logger.info(f"  Scored {i+1}/{len(rows)}...")

        except Exception as e:
            logger.error(f"Score failed for id={row['id']}: {e}")

    logger.info(f"{G}Sentiment scoring complete: {scored}/{len(rows)}{N}")


def _try_build_correlations(settings):
    """
    Try to build correlations between news events and candle data.
    Only runs if candle data exists in the database.
    """
    from database.db_connection import get_connection

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM candles")
                n_candles = cur.fetchone()["n"]

        if n_candles < 1000:
            logger.info(f"\nOnly {n_candles} candles in DB — run MT5 backfill first for correlations")
            logger.info("Then run: python main.py --mode analyze")
            return

        logger.info(f"\nBuilding correlations ({n_candles:,} candles available)...")
        from scheduler.jobs import build_correlations
        build_correlations(settings)

    except Exception as e:
        logger.warning(f"Correlation building skipped: {e}")


# ─────────────────────────────────────────────────────────────
# Session setup
# ─────────────────────────────────────────────────────────────

def _build_session():
    """Build a requests session that looks like a real browser."""
    import requests
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Cache-Control": "no-cache",
        "Referer": "https://www.forexfactory.com/",
    })
    return session


# ─────────────────────────────────────────────────────────────
# Week list builder
# ─────────────────────────────────────────────────────────────

def _build_week_list(start: datetime, end: datetime) -> List[datetime]:
    """
    Build list of Monday dates for each week in the range.
    ForexFactory calendar URLs use the Monday of each week.
    """
    weeks  = []
    cursor = start

    # Wind back to Monday
    cursor -= timedelta(days=cursor.weekday())

    while cursor <= end:
        weeks.append(cursor)
        cursor += timedelta(weeks=1)

    # Most recent first so we get newest data fastest
    return list(reversed(weeks))


# ─────────────────────────────────────────────────────────────
# Print helpers
# ─────────────────────────────────────────────────────────────

def _print_plan(start, end, weeks, impact_filter, dry_run):
    print(f"\n{B}{'━'*55}")
    print(f"  ForexFactory Historical Calendar Scraper")
    print(f"{'━'*55}{N}")
    print(f"  Date range   : {start.date()} → {end.date()}")
    print(f"  Total weeks  : {weeks}")
    print(f"  Impact filter: {impact_filter or 'All (High + Medium + Low)'}")
    print(f"  Mode         : {'DRY RUN' if dry_run else 'LIVE'}")
    print(f"  Est. time    : {weeks * 4 // 60}–{weeks * 7 // 60} minutes\n")
    print(f"  {Y}Delays: 3–6 seconds between requests (polite scraping){N}\n")


def _print_final_report(events: List[ScrapedEvent]):
    from collections import Counter

    print(f"\n{B}{'━'*55}")
    print(f"  Scraping Complete")
    print(f"{'━'*55}{N}")

    currencies = Counter(e.currency for e in events)
    impacts    = Counter(e.impact   for e in events)
    categories = Counter(e.category for e in events)

    print(f"\n  {B}By Impact:{N}")
    for impact, count in sorted(impacts.items(), key=lambda x: -x[1]):
        col = G if impact == "High" else Y if impact == "Medium" else ""
        print(f"    {col}{impact:<12}{N} {count:>6,}")

    print(f"\n  {B}By Currency:{N}")
    for cur, count in currencies.most_common(8):
        print(f"    {cur:<12} {count:>6,}")

    print(f"\n  {B}Top Categories:{N}")
    for cat, count in categories.most_common(8):
        print(f"    {cat:<20} {count:>6,}")

    if events:
        print(f"\n  {B}Date Range Scraped:{N}")
        print(f"    From: {events[0].timestamp.date()}")
        print(f"    To:   {events[-1].timestamp.date()}")

    print(f"\n  {G}Next step: run the MT5 candle backfill if not done yet:{N}")
    print(f"    python -m backfill.mt5_candle_backfill --years 2")
    print(f"\n  {G}Then build correlations:{N}")
    print(f"    python main.py --mode analyze\n")


# ─────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="ForexFactory Historical Calendar Scraper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python -m backfill.forexfactory_historical
  python -m backfill.forexfactory_historical --months 12
  python -m backfill.forexfactory_historical --months 24 --impact High
  python -m backfill.forexfactory_historical --from-date 2023-01-01
  python -m backfill.forexfactory_historical --dry-run
  python -m backfill.forexfactory_historical --months 6 --no-score
        """
    )
    ap.add_argument("--months",     type=int,   default=6,
                    help="Months of history to scrape (default: 6)")
    ap.add_argument("--from-date",  type=str,   default=None,
                    help="Start date YYYY-MM-DD (overrides --months)")
    ap.add_argument("--impact",     type=str,   default=None,
                    choices=["High","Medium","Low"],
                    help="Only scrape events of this impact level")
    ap.add_argument("--dry-run",    action="store_true",
                    help="Show plan without scraping anything")
    ap.add_argument("--no-score",   action="store_true",
                    help="Skip sentiment scoring after scraping")
    args = ap.parse_args()

    run(
        months          = args.months,
        from_date       = args.from_date,
        impact_filter   = args.impact,
        dry_run         = args.dry_run,
        score_sentiment = not args.no_score,
    )
