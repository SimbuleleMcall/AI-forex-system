"""
backfill/mt5_candle_backfill.py
Pulls years of historical OHLCV candle data from MT5 in one shot
and stores everything into the database.

On a fresh system this replaces months of waiting for daily collection.
MT5 brokers typically carry 2–10 years of history depending on timeframe.

Run:
  python -m backfill.mt5_candle_backfill
  python -m backfill.mt5_candle_backfill --years 3
  python -m backfill.mt5_candle_backfill --years 5 --symbols EURUSD GBPUSD
  python -m backfill.mt5_candle_backfill --years 2 --timeframes H1 M15 M5

Windows: MT5 must be open and logged in before running this.
Linux:   MT5 must be running via Wine (bash ~/launch_mt5.sh) before running.

Time estimate on i3 + 8GB:
  2 years, 5 symbols, H1+M15+M5 = approx 8-15 minutes
  5 years, 5 symbols, H1+M15+M5 = approx 20-35 minutes
"""

import sys
import os
import logging
import argparse
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Dict, Optional

sys.path.insert(0, str(Path(__file__).parent.parent.resolve()))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("logs/backfill_candles.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
logger = logging.getLogger(__name__)

# ── Color helpers ─────────────────────────────────────────────
G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"
C = "\033[96m"; B = "\033[1m";  N = "\033[0m"

# ── Default config ────────────────────────────────────────────
DEFAULT_SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"]
DEFAULT_TIMEFRAMES = ["H4", "H1", "M15", "M5", "M1"]

# MT5 max bars per request (broker-dependent, 50000 is safe)
MAX_BARS_PER_REQUEST = 50_000


def run(
    years:      int   = 2,
    symbols:    List[str] = None,
    timeframes: List[str] = None,
    dry_run:    bool  = False,
    validate:   bool  = True,
):
    from config.settings import Settings
    from database.db_connection import init_db, get_connection

    settings   = Settings()
    symbols    = symbols    or DEFAULT_SYMBOLS
    timeframes = timeframes or DEFAULT_TIMEFRAMES

    os.makedirs("logs", exist_ok=True)
    init_db(settings.DATABASE_URL)

    start_date = datetime.now(timezone.utc) - timedelta(days=365 * years)
    end_date   = datetime.now(timezone.utc)

    _print_plan(symbols, timeframes, years, start_date, dry_run)

    if dry_run:
        logger.info("Dry run — no data fetched")
        return

    # ── Connect to MT5 ────────────────────────────────────────
    connector = _connect_mt5(settings)
    if connector is None:
        _use_synthetic_fallback(settings, symbols, timeframes, start_date, end_date)
        return

    # ── Backfill each symbol × timeframe ─────────────────────
    summary = {}
    total_start = time.time()

    for symbol in symbols:
        summary[symbol] = {}
        for tf in timeframes:
            logger.info(f"\n{B}━━ {symbol} {tf} ━━{N}")
            result = _backfill_one(
                connector, settings, symbol, tf,
                start_date, end_date
            )
            summary[symbol][tf] = result
            # Small pause between requests to respect broker rate limits
            time.sleep(0.5)

    connector.disconnect()

    # ── Validation ────────────────────────────────────────────
    if validate:
        _validate_data(symbols, timeframes)

    # ── Final report ──────────────────────────────────────────
    _print_summary(summary, time.time() - total_start)


# ─────────────────────────────────────────────────────────────
# Core backfill logic
# ─────────────────────────────────────────────────────────────

def _backfill_one(
    connector,
    settings,
    symbol:     str,
    timeframe:  str,
    start_date: datetime,
    end_date:   datetime,
) -> Dict:
    """
    Pull all historical candles for one symbol/timeframe combination.
    Fetches in chunks to handle broker limits and show progress.
    """
    mt5 = connector.get_mt5()
    tf  = connector.resolve_timeframe(timeframe)

    if mt5 is None or tf is None:
        return _synthetic_one(settings, symbol, timeframe, start_date, end_date)

    # ── Enable symbol ─────────────────────────────────────────
    if not mt5.symbol_select(symbol, True):
        logger.warning(f"  Symbol {symbol} not available on this broker — skipping")
        return {"status": "unavailable", "candles": 0}

    # ── Calculate how many bars we need ───────────────────────
    tf_minutes = _tf_minutes(timeframe)
    total_minutes = (end_date - start_date).total_seconds() / 60
    expected_bars = int(total_minutes / tf_minutes * 0.72)  # 72% for market hours
    logger.info(f"  Requesting ~{expected_bars:,} bars from {start_date.date()} to {end_date.date()}")

    # ── Fetch in chunks from oldest to newest ─────────────────
    all_candles = []
    chunk_start = start_date
    chunk_num   = 0
    errors      = 0

    while chunk_start < end_date:
        chunk_end = min(chunk_start + timedelta(days=_chunk_days(timeframe)), end_date)
        chunk_num += 1

        try:
            rates = mt5.copy_rates_range(symbol, tf, chunk_start, chunk_end)

            if rates is None or len(rates) == 0:
                chunk_start = chunk_end
                continue

            import pandas as pd
            df = pd.DataFrame(rates)
            df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)

            candles = df[["time","open","high","low","close","tick_volume"]].rename(
                columns={"tick_volume": "volume"}
            ).to_dict("records")

            all_candles.extend(candles)

            _progress_bar(
                chunk_num,
                max(1, int((end_date - start_date).days / _chunk_days(timeframe))),
                f"{symbol} {timeframe}: {len(all_candles):,} candles"
            )

        except Exception as e:
            errors += 1
            logger.warning(f"  Chunk {chunk_num} error: {e}")
            if errors > 5:
                logger.error("  Too many errors — stopping this symbol/timeframe")
                break

        chunk_start = chunk_end
        time.sleep(0.1)  # respect broker rate limits

    print()  # newline after progress bar

    if not all_candles:
        logger.warning(f"  No candles retrieved for {symbol} {timeframe}")
        return {"status": "empty", "candles": 0}

    # ── Remove duplicates ─────────────────────────────────────
    seen     = set()
    unique   = []
    for c in all_candles:
        key = str(c["time"])
        if key not in seen:
            seen.add(key)
            unique.append(c)

    unique.sort(key=lambda x: x["time"])

    # ── Data quality check ────────────────────────────────────
    issues = _quality_check(unique, symbol, timeframe)
    if issues:
        logger.warning(f"  Data quality issues found: {issues}")

    # ── Store to DB ───────────────────────────────────────────
    stored = _store_candles(unique, symbol, timeframe)
    logger.info(f"  {G}✓{N} {symbol} {timeframe}: {stored:,} candles stored "
                f"({len(all_candles) - stored} duplicates skipped)")

    return {
        "status":   "ok",
        "candles":  stored,
        "from":     str(unique[0]["time"].date() if unique else "?"),
        "to":       str(unique[-1]["time"].date() if unique else "?"),
        "issues":   issues,
    }


# ─────────────────────────────────────────────────────────────
# Database storage
# ─────────────────────────────────────────────────────────────

def _store_candles(candles: list, symbol: str, timeframe: str) -> int:
    """Store candles to DB in batches. Returns count of new candles stored."""
    from database.db_connection import get_connection

    sql = """
    INSERT INTO candles (symbol, timeframe, time, open, high, low, close, volume)
    VALUES (%(symbol)s, %(timeframe)s, %(time)s, %(open)s, %(high)s,
            %(low)s, %(close)s, %(volume)s)
    ON CONFLICT (symbol, timeframe, time) DO NOTHING
    """

    batch_size = 5000
    stored     = 0

    for i in range(0, len(candles), batch_size):
        batch = candles[i: i + batch_size]
        rows  = [{**c, "symbol": symbol, "timeframe": timeframe} for c in batch]
        try:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.executemany(sql, rows)
            stored += len(batch)
        except Exception as e:
            logger.error(f"  DB store error (batch {i//batch_size}): {e}")

    return stored


# ─────────────────────────────────────────────────────────────
# Data quality checks
# ─────────────────────────────────────────────────────────────

def _quality_check(candles: list, symbol: str, timeframe: str) -> list:
    """
    Run basic sanity checks on historical data.
    Returns list of issue descriptions.
    """
    issues = []

    if not candles:
        return ["no candles"]

    # Check for inverted high/low
    inverted = sum(1 for c in candles if c["high"] < c["low"])
    if inverted > 0:
        issues.append(f"{inverted} candles with high < low (corrupted data)")

    # Check for zero prices
    zero_prices = sum(1 for c in candles
                      if c["open"] <= 0 or c["close"] <= 0)
    if zero_prices > 0:
        issues.append(f"{zero_prices} candles with zero/negative prices")

    # Check for phantom spikes (high > 3× normal range)
    import statistics
    ranges = [c["high"] - c["low"] for c in candles if c["high"] > c["low"]]
    if ranges:
        median_range = statistics.median(ranges)
        spikes = sum(1 for r in ranges if r > median_range * 10)
        if spikes > 0:
            issues.append(f"{spikes} potential phantom price spikes")

    # Check for large gaps (missing data)
    tf_mins  = _tf_minutes(timeframe)
    max_gap  = tf_mins * 60 * 5   # allow 5× the timeframe as a gap
    gaps     = 0
    for i in range(1, len(candles)):
        prev = candles[i-1]["time"]
        curr = candles[i]["time"]
        diff = (curr - prev).total_seconds()
        # Skip weekends (Friday close to Monday open ≈ 60h)
        if diff > max_gap and diff < 60 * 3600:
            gaps += 1

    if gaps > 10:
        issues.append(f"{gaps} unexpected data gaps (possible missing candles)")

    # Check coverage
    first = candles[0]["time"]
    last  = candles[-1]["time"]
    expected_days = (last - first).days * 5 / 7   # weekdays only
    expected_bars = expected_days * 24 * 60 / tf_mins
    coverage      = len(candles) / max(expected_bars, 1)

    if coverage < 0.70:
        issues.append(f"Only {coverage:.0%} expected bars present — gaps in data")

    return issues


# ─────────────────────────────────────────────────────────────
# Validation after backfill
# ─────────────────────────────────────────────────────────────

def _validate_data(symbols: list, timeframes: list):
    """Query the DB and print a validation summary."""
    from database.db_connection import get_connection

    print(f"\n{B}{'━'*55}")
    print(f"  Data Validation Report")
    print(f"{'━'*55}{N}")
    print(f"  {'Symbol':<10} {'TF':<6} {'Candles':>10} {'From':<14} {'To':<14}")
    print(f"  {'─'*54}")

    total = 0
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                for sym in symbols:
                    for tf in timeframes:
                        cur.execute("""
                            SELECT COUNT(*) AS n,
                                   MIN(time) AS earliest,
                                   MAX(time) AS latest
                            FROM candles
                            WHERE symbol=%s AND timeframe=%s
                        """, (sym, tf))
                        row = cur.fetchone()
                        n   = row["n"] or 0
                        frm = row["earliest"].strftime("%Y-%m-%d") if row["earliest"] else "—"
                        to  = row["latest"].strftime("%Y-%m-%d")   if row["latest"]   else "—"
                        col = G if n > 1000 else Y if n > 100 else R
                        print(f"  {sym:<10} {tf:<6} {col}{n:>10,}{N} {frm:<14} {to:<14}")
                        total += n

        print(f"\n  {G}Total candles in database: {total:,}{N}")
    except Exception as e:
        logger.error(f"Validation query failed: {e}")


# ─────────────────────────────────────────────────────────────
# Synthetic fallback (when MT5 not available)
# ─────────────────────────────────────────────────────────────

def _use_synthetic_fallback(settings, symbols, timeframes, start, end):
    """Generate synthetic candles when MT5 is unavailable (dev/test mode)."""
    logger.warning(f"\n{Y}MT5 unavailable — generating synthetic candles for testing{N}")
    logger.warning("These are random-walk prices. Replace with real data when MT5 connects.\n")

    from market_data.candle_fetcher import CandleFetcher
    from market_data.mt5_connector import MT5Connector

    connector = MT5Connector(settings)  # won't connect, returns mock
    fetcher   = CandleFetcher(connector)

    for symbol in symbols:
        for tf in timeframes:
            candles = fetcher.fetch(symbol, tf, count=5000)
            logger.info(f"  Synthetic: {symbol} {tf} — {len(candles)} candles")


def _connect_mt5(settings):
    """Try to connect to MT5. Returns connector or None."""
    try:
        from market_data.mt5_connector import MT5Connector
        connector = MT5Connector(settings)
        if connector.connect():
            return connector
        else:
            logger.warning(f"{Y}MT5 connection failed — falling back to synthetic data{N}")
            logger.warning("To use real data: open MetaTrader5, log in, then re-run this script.")
            return None
    except Exception as e:
        logger.warning(f"MT5 import/connect error: {e}")
        return None


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def _tf_minutes(timeframe: str) -> int:
    return {"M1":1,"M5":5,"M15":15,"M30":30,"H1":60,"H4":240,"D1":1440}.get(timeframe, 60)

def _chunk_days(timeframe: str) -> int:
    """How many days to fetch per request (smaller for lower timeframes)."""
    return {"M1":7,"M5":30,"M15":60,"M30":90,"H1":180,"H4":365,"D1":365*3}.get(timeframe, 90)

def _progress_bar(current: int, total: int, label: str = "", width: int = 30):
    pct    = min(current / max(total, 1), 1.0)
    filled = int(width * pct)
    bar    = "█" * filled + "░" * (width - filled)
    print(f"\r  [{bar}] {pct:.0%}  {label}    ", end="", flush=True)

def _print_plan(symbols, timeframes, years, start_date, dry_run):
    print(f"\n{B}{'━'*55}")
    print(f"  MT5 Historical Candle Backfill")
    print(f"{'━'*55}{N}")
    print(f"  Symbols    : {', '.join(symbols)}")
    print(f"  Timeframes : {', '.join(timeframes)}")
    print(f"  Period     : {years} year(s) from {start_date.date()}")
    print(f"  Mode       : {'DRY RUN' if dry_run else 'LIVE'}\n")

def _print_summary(summary: dict, elapsed: float):
    print(f"\n{B}{'━'*55}")
    print(f"  Backfill Complete — {elapsed/60:.1f} minutes")
    print(f"{'━'*55}{N}")
    total = 0
    for symbol, tfs in summary.items():
        for tf, result in tfs.items():
            n   = result.get("candles", 0)
            st  = result.get("status", "?")
            frm = result.get("from", "?")
            to  = result.get("to",   "?")
            col = G if st == "ok" else Y if st == "unavailable" else R
            print(f"  {symbol:<8} {tf:<6} {col}{n:>8,}{N} candles  {frm} → {to}")
            total += n
    print(f"\n  {G}{B}Total stored: {total:,} candles{N}")
    print(f"  Run health check: python -m scheduler.health_check\n")

def _synthetic_one(settings, symbol, timeframe, start, end):
    from market_data.candle_fetcher import CandleFetcher
    from market_data.mt5_connector import MT5Connector
    connector = MT5Connector(settings)
    fetcher   = CandleFetcher(connector)
    candles   = fetcher.fetch(symbol, timeframe, count=2000)
    return {"status": "synthetic", "candles": len(candles)}


# ─────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="MT5 Historical Candle Backfill",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python -m backfill.mt5_candle_backfill
  python -m backfill.mt5_candle_backfill --years 3
  python -m backfill.mt5_candle_backfill --years 5 --symbols EURUSD GBPUSD USDJPY
  python -m backfill.mt5_candle_backfill --years 2 --timeframes H1 M15
  python -m backfill.mt5_candle_backfill --dry-run
        """
    )
    ap.add_argument("--years",      type=int,   default=2,
                    help="Years of history to pull (default: 2)")
    ap.add_argument("--symbols",    nargs="+",  default=None,
                    help="Symbols to backfill (default: all 5 major pairs)")
    ap.add_argument("--timeframes", nargs="+",  default=None,
                    help="Timeframes to backfill (default: H4 H1 M15 M5 M1)")
    ap.add_argument("--dry-run",    action="store_true",
                    help="Show plan without fetching any data")
    ap.add_argument("--no-validate",action="store_true",
                    help="Skip validation report after backfill")
    args = ap.parse_args()

    run(
        years      = args.years,
        symbols    = args.symbols,
        timeframes = args.timeframes,
        dry_run    = args.dry_run,
        validate   = not args.no_validate,
    )
