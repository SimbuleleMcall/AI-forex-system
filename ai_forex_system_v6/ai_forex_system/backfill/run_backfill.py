"""
backfill/run_backfill.py
Master backfill orchestrator.

Runs both backfill scripts in the correct order:
  1. ForexFactory historical news (oldest to newest)
  2. MT5 historical candles (matching the same date range)
  3. Sentiment scoring on all new events
  4. Correlation building (news → candle matching)
  5. Validation report

This is the ONE command to run to bootstrap the entire system
with historical data instead of waiting months for live collection.

Run:
  python -m backfill.run_backfill
  python -m backfill.run_backfill --months 12 --years 2
  python -m backfill.run_backfill --months 6 --years 1 --quick
  python -m backfill.run_backfill --dry-run

RISKS displayed before execution — you must confirm to proceed.
"""

import sys
import os
import argparse
import logging
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.resolve()))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("logs/backfill_master.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
logger = logging.getLogger(__name__)

G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"
C = "\033[96m"; B = "\033[1m";  N = "\033[0m"


def run(
    months:    int  = 6,
    years:     int  = 2,
    quick:     bool = False,
    dry_run:   bool = False,
    skip_news: bool = False,
    skip_candles: bool = False,
    confirm:   bool = False,
):
    _print_banner()
    _print_risks()

    if not confirm and not dry_run:
        answer = input(f"\n  {B}Have you read the risks above? Type YES to continue: {N}").strip()
        if answer.upper() != "YES":
            print("  Backfill cancelled.")
            return

    print()

    from config.settings import Settings
    from database.db_connection import init_db
    settings = Settings()
    os.makedirs("logs", exist_ok=True)
    init_db(settings.DATABASE_URL)

    start_total = time.time()
    results     = {}

    # ── Step 1: News backfill ─────────────────────────────────
    if not skip_news:
        print(f"\n{B}{'═'*55}")
        print(f"  STEP 1 OF 4 — News Events (ForexFactory)")
        print(f"{'═'*55}{N}\n")

        impact_filter = "High" if quick else None

        try:
            from backfill.forexfactory_historical import run as run_news
            run_news(
                months        = months,
                impact_filter = impact_filter,
                dry_run       = dry_run,
                score_sentiment = False,  # score after candles too
            )
            results["news"] = "ok"
        except Exception as e:
            logger.error(f"News backfill failed: {e}")
            results["news"] = f"failed: {e}"
    else:
        logger.info("Skipping news backfill (--skip-news)")
        results["news"] = "skipped"

    # ── Step 2: Candle backfill ───────────────────────────────
    if not skip_candles:
        print(f"\n{B}{'═'*55}")
        print(f"  STEP 2 OF 4 — Candle Data (MT5)")
        print(f"{'═'*55}{N}\n")

        # Quick mode: only major pairs + H1/M15
        if quick:
            symbols    = ["EURUSD", "GBPUSD", "USDJPY"]
            timeframes = ["H1", "M15"]
        else:
            symbols    = None   # all 5 default pairs
            timeframes = None   # all default timeframes

        try:
            from backfill.mt5_candle_backfill import run as run_candles
            run_candles(
                years      = years,
                symbols    = symbols,
                timeframes = timeframes,
                dry_run    = dry_run,
                validate   = True,
            )
            results["candles"] = "ok"
        except Exception as e:
            logger.error(f"Candle backfill failed: {e}")
            results["candles"] = f"failed: {e}"
    else:
        logger.info("Skipping candle backfill (--skip-candles)")
        results["candles"] = "skipped"

    if dry_run:
        print(f"\n{Y}Dry run complete — no data was stored{N}")
        return

    # ── Step 3: Score all sentiment ───────────────────────────
    print(f"\n{B}{'═'*55}")
    print(f"  STEP 3 OF 4 — Sentiment Scoring")
    print(f"{'═'*55}{N}\n")

    try:
        from scheduler.jobs import score_news
        score_news(settings)
        results["sentiment"] = "ok"
    except Exception as e:
        logger.error(f"Sentiment scoring failed: {e}")
        results["sentiment"] = f"failed: {e}"

    # ── Step 4: Build correlations ────────────────────────────
    print(f"\n{B}{'═'*55}")
    print(f"  STEP 4 OF 4 — Building Correlations")
    print(f"{'═'*55}{N}\n")

    try:
        from scheduler.jobs import build_correlations
        build_correlations(settings)
        results["correlations"] = "ok"
    except Exception as e:
        logger.error(f"Correlation building failed: {e}")
        results["correlations"] = f"failed: {e}"

    # ── Final summary ─────────────────────────────────────────
    elapsed = time.time() - start_total
    _print_completion_report(results, elapsed, settings)


# ─────────────────────────────────────────────────────────────
# Print helpers
# ─────────────────────────────────────────────────────────────

def _print_banner():
    print(f"\n{B}{'═'*55}")
    print(f"  AI Forex System — Historical Data Backfill")
    print(f"{'═'*55}{N}")
    print(f"  Bootstraps the system with historical data so")
    print(f"  you do not have to wait months for live collection.")
    print(f"  Runs ForexFactory scraper + MT5 candle backfill.")


def _print_risks():
    print(f"\n{B}{Y}  ⚠  RISK DISCLOSURE — READ BEFORE PROCEEDING  ⚠{N}")
    print(f"{'─'*55}")
    risks = [
        ("Look-ahead bias",
         "Historical data may include future information if timestamps\n"
         "    are misaligned. The system adds 5-min delays to mitigate this."),

        ("Survivorship bias",
         "ForexFactory archives may be missing extreme volatility events.\n"
         "    Data from flash crashes and crises may be incomplete."),

        ("Regime mismatch",
         "Markets in 2022 behaved differently from 2020 or 2018.\n"
         "    A model trained only on one period may fail in others."),

        ("Overfitting risk",
         "More data = higher risk of the model memorising history.\n"
         "    Always validate with walk-forward testing after backfill."),

        ("Data quality",
         "Free historical data contains errors: wrong timestamps,\n"
         "    missing candles, phantom spikes. Validation runs automatically."),

        ("Scraping ToS",
         "ForexFactory scraping is done politely with 3-6s delays.\n"
         "    Respect their server. Do not reduce the delays."),
    ]
    for i, (title, detail) in enumerate(risks, 1):
        print(f"\n  {Y}{i}. {title}{N}")
        print(f"     {detail}")

    print(f"\n{'─'*55}")
    print(f"  {G}Mitigation built into the system:{N}")
    print(f"    ✓ 5-minute minimum delay after news before first candle")
    print(f"    ✓ Automatic data quality checks (inverted candles, gaps, spikes)")
    print(f"    ✓ Walk-forward backtester proves out-of-sample performance")
    print(f"    ✓ Validation report after every backfill run")


def _print_completion_report(results: dict, elapsed: float, settings):
    print(f"\n{B}{'═'*55}")
    print(f"  Backfill Complete — {elapsed/60:.1f} minutes")
    print(f"{'═'*55}{N}\n")

    for step, status in results.items():
        col = G if status == "ok" else Y if status == "skipped" else R
        icon = "✓" if status == "ok" else "–" if status == "skipped" else "✗"
        print(f"  {col}{icon}{N}  {step:<20} {col}{status}{N}")

    # DB totals
    print()
    try:
        from database.db_connection import get_connection
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM news_events WHERE sentiment_score IS NOT NULL")
                n_scored = cur.fetchone()["n"]
                cur.execute("SELECT COUNT(*) AS n FROM candles")
                n_candles = cur.fetchone()["n"]
                cur.execute("SELECT COUNT(*) AS n FROM correlations")
                n_corr = cur.fetchone()["n"]

        print(f"  {B}Database totals after backfill:{N}")
        print(f"    Scored news events : {G}{n_scored:,}{N}")
        print(f"    Candles stored     : {G}{n_candles:,}{N}")
        print(f"    Correlations built : {G}{n_corr:,}{N}")

        xgb_ready  = n_corr >= 100
        lstm_ready = n_corr >= 200

        print(f"\n  {B}Model readiness:{N}")
        print(f"    XGBoost  (need 100)  : {G + 'READY — train now' if xgb_ready else Y + f'{n_corr}/100'}{N}")
        print(f"    LSTM     (need 200)  : {G + 'READY — train now' if lstm_ready else Y + f'{n_corr}/200'}{N}")

        print(f"\n  {B}Recommended next steps:{N}")
        if xgb_ready:
            print(f"    {G}1. Train XGBoost now:{N}")
            print(f"       python main.py --mode train-xgb")
        if lstm_ready:
            print(f"    {G}2. Train LSTM:{N}")
            print(f"       python main.py --mode train-lstm --epochs 100")
        if xgb_ready:
            print(f"    {G}3. Run walk-forward backtest:{N}")
            print(f"       python -m backtesting.run_walk_forward --months 6")
        if not xgb_ready:
            still_need = 100 - n_corr
            print(f"    {Y}Need {still_need} more correlations before training.{N}")
            print(f"    Run live scheduler for a few weeks then train.")

        print(f"\n    {C}4. Health check:{N}")
        print(f"       python -m scheduler.health_check")

    except Exception as e:
        logger.error(f"Could not read DB totals: {e}")

    print()


# ─────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="AI Forex Historical Data Backfill",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Standard 6-month news + 2-year candle backfill
  python -m backfill.run_backfill

  # Full 12-month news + 3-year candles
  python -m backfill.run_backfill --months 12 --years 3

  # Quick mode: only High-impact events + 3 pairs + 2 timeframes
  python -m backfill.run_backfill --quick

  # Only news (if candles already collected)
  python -m backfill.run_backfill --skip-candles

  # Only candles (if news already collected)
  python -m backfill.run_backfill --skip-news --years 2

  # Preview without fetching
  python -m backfill.run_backfill --dry-run

  # Skip confirmation prompt (for automation)
  python -m backfill.run_backfill --yes
        """
    )
    ap.add_argument("--months",       type=int,  default=6,
                    help="Months of news history (default: 6)")
    ap.add_argument("--years",        type=int,  default=2,
                    help="Years of candle history (default: 2)")
    ap.add_argument("--quick",        action="store_true",
                    help="Fast mode: High-impact only, 3 pairs, 2 timeframes")
    ap.add_argument("--dry-run",      action="store_true",
                    help="Show plan without fetching data")
    ap.add_argument("--skip-news",    action="store_true",
                    help="Skip ForexFactory news scraping")
    ap.add_argument("--skip-candles", action="store_true",
                    help="Skip MT5 candle backfill")
    ap.add_argument("--yes",          action="store_true",
                    help="Skip confirmation prompt")
    args = ap.parse_args()

    run(
        months       = args.months,
        years        = args.years,
        quick        = args.quick,
        dry_run      = args.dry_run,
        skip_news    = args.skip_news,
        skip_candles = args.skip_candles,
        confirm      = args.yes,
    )
