"""
monitor/run_monitor.py
Starts the position monitor in a background thread alongside the main pipeline.

Run standalone:
  python -m monitor.run_monitor

Or it is launched automatically by:
  python main.py --mode monitor
"""

import logging
import threading
import signal
import sys
import os

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("logs/monitor.log"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def run(config_overrides: dict = None):
    from config.settings import Settings
    from database.db_connection import init_db
    from market_data.mt5_connector import MT5Connector
    from monitor.position_monitor import PositionMonitor, MonitorConfig

    settings  = Settings()
    init_db(settings.DATABASE_URL)
    connector = MT5Connector(settings)
    connector.connect()

    cfg_kwargs = config_overrides or {}
    config     = MonitorConfig(**cfg_kwargs)
    monitor    = PositionMonitor(connector, settings, config)

    # Graceful shutdown on Ctrl+C or SIGTERM
    def shutdown(sig, frame):
        logger.info("Shutdown signal received")
        monitor.stop()
        connector.disconnect()
        sys.exit(0)

    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    logger.info("=" * 50)
    logger.info("  AI Forex Position Monitor")
    logger.info("=" * 50)
    logger.info(f"  Breakeven trigger : {config.breakeven_trigger_pips}p")
    logger.info(f"  Trail trigger     : {config.trail_trigger_pips}p")
    logger.info(f"  Trail distance    : {config.trail_distance_pips}p")
    logger.info(f"  Partial close     : {config.partial_close_pips}p ({config.partial_close_pct:.0%})")
    logger.info(f"  Max daily loss    : {config.max_daily_loss_pips}p")
    logger.info(f"  Max consec losses : {config.max_consecutive_losses}")
    logger.info(f"  Pause duration    : {config.pause_duration_minutes}m")
    logger.info("=" * 50)

    monitor.start()   # blocks here


def run_in_thread(config_overrides: dict = None) -> threading.Thread:
    """Start monitor in background — returns the thread."""
    t = threading.Thread(target=run, args=(config_overrides,), daemon=True)
    t.start()
    logger.info("Monitor thread started")
    return t


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--be-trigger",    type=float, default=15.0)
    ap.add_argument("--trail-trigger", type=float, default=20.0)
    ap.add_argument("--trail-dist",    type=float, default=12.0)
    ap.add_argument("--partial-pips",  type=float, default=30.0)
    ap.add_argument("--max-loss",      type=float, default=80.0)
    ap.add_argument("--max-consec",    type=int,   default=4)
    ap.add_argument("--pause-mins",    type=int,   default=120)
    ap.add_argument("--poll",          type=int,   default=30)
    args = ap.parse_args()

    run({
        "breakeven_trigger_pips":  args.be_trigger,
        "trail_trigger_pips":      args.trail_trigger,
        "trail_distance_pips":     args.trail_dist,
        "partial_close_pips":      args.partial_pips,
        "max_daily_loss_pips":     args.max_loss,
        "max_consecutive_losses":  args.max_consec,
        "pause_duration_minutes":  args.pause_mins,
        "poll_interval_seconds":   args.poll,
    })
