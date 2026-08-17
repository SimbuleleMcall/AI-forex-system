"""
scheduler/jobs.py
Defines every scheduled data collection job.

Each job is one focused task. They are wired into the scheduler
in run_scheduler.py with their UTC times.

Schedule overview:
  06:00  collect_calendar       — ForexFactory calendar for today
  07:00  collect_candles_london — H1/M15 candles at London open
  07:30  score_news             — sentiment score new headlines
  12:30  collect_candles_ny     — candles before NY session
  13:00  collect_headlines      — NewsAPI fresh headlines
  14:30  collect_high_impact    — focused on US high-impact window
  17:00  build_correlations     — match news to candle reactions
  20:00  collect_candles_eod    — end of day candle snapshot
  21:00  run_analysis           — full sentiment + correlation pass
  22:00  db_maintenance         — vacuum, log rotation, health report
  00:00  midnight_snapshot      — daily summary stats to DB
"""

import logging
import os
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Job functions
# ─────────────────────────────────────────────────────────────

def collect_calendar(settings):
    """
    Scrape ForexFactory economic calendar for today.
    Runs early morning before London open so we know what events are coming.
    """
    from news_collector.forex_factory import ForexFactoryCollector
    collector = ForexFactoryCollector(settings)
    events    = collector.collect()
    logger.info(f"[Calendar] {len(events)} events collected from ForexFactory")

    # Log today's high-impact events
    high_impact = [e for e in events if e.get("impact") == "High"]
    if high_impact:
        logger.info(f"[Calendar] HIGH IMPACT today ({len(high_impact)} events):")
        for e in high_impact:
            t = e.get("timestamp")
            ts = t.strftime("%H:%M UTC") if t and hasattr(t, "strftime") else "?"
            logger.info(f"  {ts}  {e.get('currency','?')}  {e.get('headline','?')}")
    else:
        logger.info("[Calendar] No high-impact events today")


def collect_candles_session(settings, session_label: str, timeframes=None, count=500):
    """
    Fetch candles for all configured symbols at a given session open.
    """
    from market_data.mt5_connector import MT5Connector
    from market_data.candle_fetcher import CandleFetcher

    if timeframes is None:
        timeframes = settings.TIMEFRAMES

    connector = MT5Connector(settings)
    fetcher   = CandleFetcher(connector)
    connected = connector.connect()

    total = 0
    for symbol in settings.SYMBOLS:
        for tf in timeframes:
            try:
                candles = fetcher.fetch(symbol, tf, count=count)
                total  += len(candles)
            except Exception as e:
                logger.error(f"[{session_label}] Candle fetch failed {symbol} {tf}: {e}")

    if connected:
        connector.disconnect()

    logger.info(f"[{session_label}] {total} candles stored across "
                f"{len(settings.SYMBOLS)} symbols")


def collect_headlines(settings):
    """
    Pull fresh forex headlines from NewsAPI.
    """
    if not settings.NEWS_API_KEY:
        logger.info("[Headlines] NEWS_API_KEY not set — skipping")
        return

    from news_collector.news_api import NewsAPICollector
    collector = NewsAPICollector(settings)
    articles  = collector.collect(hours_back=6)
    logger.info(f"[Headlines] {len(articles)} new articles from NewsAPI")


def score_news(settings):
    """
    Run FinBERT sentiment scoring on all unscored headlines.
    """
    from sentiment_engine.finbert_model import SentimentEngine
    from database.db_connection import get_connection

    engine = SentimentEngine(settings)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, headline FROM news_events
                WHERE sentiment_score IS NULL
                ORDER BY timestamp DESC
                LIMIT 200
            """)
            rows = cur.fetchall()

    if not rows:
        logger.info("[Sentiment] No unscored headlines")
        return

    logger.info(f"[Sentiment] Scoring {len(rows)} headlines...")
    scored = 0
    for row in rows:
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
        except Exception as e:
            logger.error(f"[Sentiment] Score failed for id={row['id']}: {e}")

    logger.info(f"[Sentiment] {scored}/{len(rows)} headlines scored")


def build_correlations(settings):
    """
    For each scored event that has no correlation yet,
    find the candles that followed and measure the reaction.
    """
    from correlation.aligner import TimestampAligner
    from correlation.candle_patterns import CandlePatternDetector
    from database.db_connection import get_connection

    aligner  = TimestampAligner(settings)
    detector = CandlePatternDetector()

    events = aligner.get_unanalyzed_events()
    if not events:
        logger.info("[Correlations] Nothing to correlate")
        return

    logger.info(f"[Correlations] Building correlations for {len(events)} events...")
    done = 0
    for event in events:
        try:
            for symbol in settings.SYMBOLS[:3]:   # top 3 pairs per event
                candles  = aligner.get_candles_after_event(event, symbol=symbol)
                if not candles:
                    continue
                patterns = detector.detect(candles)
                sent     = {
                    "direction":      event.get("sentiment_dir",   "Neutral"),
                    "sentiment_score":event.get("sentiment_score", 0),
                }
                aligner.store_correlation(event, sent, candles, patterns, symbol=symbol)
            done += 1
        except Exception as e:
            logger.error(f"[Correlations] Event {event.get('id')} failed: {e}")

    logger.info(f"[Correlations] {done}/{len(events)} events correlated")


def run_full_analysis(settings):
    """
    End-of-day comprehensive pass:
    score all news + build all missing correlations.
    """
    logger.info("[EOD Analysis] Starting end-of-day analysis pass")
    score_news(settings)
    build_correlations(settings)

    # Count DB totals for the health report
    from database.db_connection import get_connection
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM news_events")
            n_events = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) AS n FROM candles")
            n_candles = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) AS n FROM correlations")
            n_corr = cur.fetchone()["n"]
            cur.execute("""
                SELECT COUNT(*) AS n FROM news_events
                WHERE timestamp::date = CURRENT_DATE
            """)
            n_today = cur.fetchone()["n"]

    logger.info(
        f"[EOD Analysis] DB totals — "
        f"events: {n_events} | candles: {n_candles:,} | "
        f"correlations: {n_corr} | today: {n_today}"
    )


def db_maintenance(settings):
    """
    Nightly database housekeeping:
    - VACUUM ANALYZE (reclaim space, update query planner stats)
    - Rotate old log files
    - Write daily health summary
    """
    from database.db_connection import get_connection
    import glob

    # DB vacuum
    try:
        import psycopg2
        conn = psycopg2.connect(settings.DATABASE_URL)
        conn.set_isolation_level(0)   # AUTOCOMMIT required for VACUUM
        with conn.cursor() as cur:
            cur.execute("VACUUM ANALYZE news_events")
            cur.execute("VACUUM ANALYZE candles")
            cur.execute("VACUUM ANALYZE correlations")
        conn.close()
        logger.info("[Maintenance] VACUUM ANALYZE complete")
    except Exception as e:
        logger.warning(f"[Maintenance] VACUUM failed (non-fatal): {e}")

    # Log rotation — keep last 7 days
    try:
        log_files = sorted(glob.glob("logs/*.log"))
        if len(log_files) > 50:
            for old in log_files[:-50]:
                os.remove(old)
                logger.debug(f"[Maintenance] Removed old log: {old}")
    except Exception as e:
        logger.warning(f"[Maintenance] Log rotation failed: {e}")

    # Daily health summary
    _write_daily_summary(settings)


def midnight_snapshot(settings):
    """
    Write a daily snapshot record to the database for trend tracking.
    """
    try:
        from database.db_connection import get_connection
        with get_connection() as conn:
            with conn.cursor() as cur:
                # Store daily stats (extend schema if you want a dedicated table)
                cur.execute("""
                    SELECT
                        COUNT(*)                        AS total_events,
                        AVG(ABS(sentiment_score))       AS avg_sentiment_strength,
                        COUNT(*) FILTER (
                            WHERE sentiment_dir = 'Bullish') AS bullish_count,
                        COUNT(*) FILTER (
                            WHERE sentiment_dir = 'Bearish') AS bearish_count
                    FROM news_events
                    WHERE timestamp::date = CURRENT_DATE
                      AND sentiment_score IS NOT NULL
                """)
                row = cur.fetchone()
                logger.info(
                    f"[Snapshot] Today: {row['total_events']} events | "
                    f"Bullish: {row['bullish_count']} | "
                    f"Bearish: {row['bearish_count']} | "
                    f"Avg strength: {(row['avg_sentiment_strength'] or 0):.2f}"
                )
    except Exception as e:
        logger.error(f"[Snapshot] Failed: {e}")


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def _write_daily_summary(settings):
    """Write a human-readable daily summary to logs/daily_summary.log."""
    try:
        from database.db_connection import get_connection
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT
                        COUNT(*)                   AS events_today,
                        COUNT(*) FILTER (
                            WHERE impact = 'High') AS high_impact_today,
                        COUNT(*) FILTER (
                            WHERE sentiment_score IS NOT NULL) AS scored_today
                    FROM news_events
                    WHERE timestamp::date = CURRENT_DATE
                """)
                r = cur.fetchone()

                cur.execute("SELECT COUNT(*) AS n FROM correlations")
                total_corr = cur.fetchone()["n"]

                cur.execute("SELECT COUNT(*) AS n FROM candles")
                total_candles = cur.fetchone()["n"]

        now = datetime.now(timezone.utc)
        summary = (
            f"\n{'═'*50}\n"
            f"  Daily Summary — {now.strftime('%Y-%m-%d')} UTC\n"
            f"{'═'*50}\n"
            f"  Events collected today : {r['events_today']}\n"
            f"  High-impact today      : {r['high_impact_today']}\n"
            f"  Scored today           : {r['scored_today']}\n"
            f"  Total correlations     : {total_corr:,}\n"
            f"  Total candles          : {total_candles:,}\n"
            f"{'═'*50}\n"
        )

        os.makedirs("logs", exist_ok=True)
        with open("logs/daily_summary.log", "a") as f:
            f.write(summary)
        logger.info(summary.strip())

    except Exception as e:
        logger.error(f"[Summary] Failed: {e}")
