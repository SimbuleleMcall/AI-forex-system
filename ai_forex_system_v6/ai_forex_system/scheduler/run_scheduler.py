"""
scheduler/run_scheduler.py  (v2 — Windows + Linux + weekly training)
"""
import sys, os, logging, argparse
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.resolve()))

Path("logs").mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("logs/scheduler.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)


def train_models_if_ready(settings):
    """Sunday 03:00 UTC — train XGBoost + LSTM if enough data."""
    if datetime.now(timezone.utc).weekday() != 6:
        logger.info("[Training] Not Sunday — skipping"); return

    try:
        from database.db_connection import get_connection
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM correlations")
                n = cur.fetchone()["n"]
    except Exception as e:
        logger.error(f"[Training] DB check: {e}"); return

    logger.info(f"[Training] {n} correlations available")

    if n >= 100:
        try:
            from prediction.train_model import train
            train(settings)
        except Exception as e:
            logger.error(f"[Training] XGBoost: {e}")

    if n >= 200:
        try:
            from lstm.train_lstm import run as train_lstm
            train_lstm(epochs=100, hidden=64, layers=2)
        except Exception as e:
            logger.error(f"[Training] LSTM: {e}")

    if n < 100:
        logger.info(f"[Training] Need {100-n} more correlations for XGBoost — skipping")


def build_scheduler(settings):
    from scheduler.scheduler import DailyScheduler, ScheduledJob
    from scheduler.jobs import (
        collect_calendar, collect_candles_session,
        collect_headlines, score_news, build_correlations,
        run_full_analysis, db_maintenance, midnight_snapshot,
    )

    sched = DailyScheduler(settings)
    for job in [
        ScheduledJob("collect_calendar",     partial(collect_calendar, settings),
                     6, 0,  description="ForexFactory calendar"),
        ScheduledJob("candles_london_open",  partial(collect_candles_session, settings,
                     "London", ["M5","M15","H1"], 300),
                     7, 5,  description="Candles at London open"),
        ScheduledJob("score_news_morning",   partial(score_news, settings),
                     7, 30, description="Score overnight headlines"),
        ScheduledJob("headlines_morning",    partial(collect_headlines, settings),
                     8, 0,  description="NewsAPI — London"),
        ScheduledJob("candles_ny_premarket", partial(collect_candles_session, settings,
                     "NY_pre", ["M5","M15","H1"], 200),
                     12, 30, description="Candles before NY"),
        ScheduledJob("headlines_midday",     partial(collect_headlines, settings),
                     13, 0,  description="NewsAPI — midday"),
        ScheduledJob("candles_us_session",   partial(collect_candles_session, settings,
                     "US", ["M1","M5","M15","H1"], 300),
                     14, 30, description="US high-impact candles"),
        ScheduledJob("score_news_afternoon", partial(score_news, settings),
                     15, 0,  description="Score US headlines"),
        ScheduledJob("build_correlations",   partial(build_correlations, settings),
                     17, 0,  description="News → candle correlations"),
        ScheduledJob("candles_eod",          partial(collect_candles_session, settings,
                     "EOD", ["H1","H4"], 100),
                     20, 0,  description="End-of-day snapshot"),
        ScheduledJob("full_analysis_eod",    partial(run_full_analysis, settings),
                     21, 0,  description="Full analysis pass"),
        ScheduledJob("db_maintenance",       partial(db_maintenance, settings),
                     22, 0,  description="VACUUM + log rotation"),
        ScheduledJob("midnight_snapshot",    partial(midnight_snapshot, settings),
                     0,  5,  description="Daily DB snapshot"),
        ScheduledJob("train_models_weekly",  partial(train_models_if_ready, settings),
                     3,  0,  description="Weekly training (Sundays only)"),
    ]:
        sched.add_job(job)
    return sched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--run-now", type=str, default=None)
    args = ap.parse_args()

    for d in ["logs","models","checkpoints","data"]:
        Path(d).mkdir(exist_ok=True)

    from config.settings import Settings
    from database.db_connection import init_db
    settings = Settings()
    init_db(settings.DATABASE_URL)
    sched = build_scheduler(settings)

    if args.dry_run:
        print("\nSchedule (UTC):")
        for j in sorted(sched.jobs, key=lambda j: (j.hour, j.minute)):
            print(f"  {j.hour:02d}:{j.minute:02d}  {j.name:<35} {j.description}")
        return

    if args.run_now:
        job = next((j for j in sched.jobs if j.name == args.run_now), None)
        if job:
            logger.info(f"Running: {job.name}")
            job.fn()
        else:
            logger.error(f"Unknown job '{args.run_now}'. "
                         f"Options: {[j.name for j in sched.jobs]}")
        return

    from utils.platform import PidFile, register_shutdown_handler
    pid = PidFile("scheduler")
    pid.write()

    def shutdown(sig, frame):
        logger.info("Shutdown received"); sched.stop(); pid.delete(); sys.exit(0)

    register_shutdown_handler(shutdown)

    import platform as _platform
    now = datetime.now(timezone.utc)
    logger.info("=" * 55)
    logger.info("  AI Forex Scheduler")
    logger.info(f"  OS: {_platform.system()} {_platform.release()}")
    logger.info(f"  Started: {now.strftime('%Y-%m-%d %H:%M UTC')}")
    logger.info(f"  PID: {os.getpid()} | Jobs: {len(sched.jobs)}")
    logger.info("=" * 55)

    sched.start(blocking=True)


if __name__ == "__main__":
    main()
