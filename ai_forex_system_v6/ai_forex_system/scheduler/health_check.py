"""
scheduler/health_check.py
Shows a live health dashboard for the scheduler in your terminal.

Run:
  python -m scheduler.health_check          # one-time report
  python -m scheduler.health_check --watch  # refresh every 30s
"""

import sys
import os
import time
import argparse
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"
C = "\033[96m"; B = "\033[1m";  N = "\033[0m"
DIM = "\033[2m"


def check():
    os.system("clear")
    now = datetime.now(timezone.utc)
    print(f"\n{B}{'━'*58}")
    print(f"  AI Forex Scheduler Health Check")
    print(f"  {now.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print(f"{'━'*58}{N}\n")

    # ── Scheduler process ─────────────────────────────────────
    print(f"{B}Scheduler Process{N}")
    pid_file = "logs/scheduler.pid"
    if os.path.exists(pid_file):
        with open(pid_file) as f:
            pid = f.read().strip()
        # Check if PID is alive
        try:
            os.kill(int(pid), 0)
            print(f"  {G}● RUNNING{N}  (PID {pid})")
        except (ProcessLookupError, ValueError):
            print(f"  {R}● STOPPED{N}  (stale PID file)")
    else:
        # Try systemctl
        import subprocess
        r = subprocess.run(["systemctl", "is-active", "ai_forex"],
                           capture_output=True, text=True)
        if r.stdout.strip() == "active":
            print(f"  {G}● RUNNING{N}  (systemd service)")
        else:
            print(f"  {R}● NOT RUNNING{N}")
            print(f"  {DIM}Start: sudo systemctl start ai_forex{N}")
            print(f"  {DIM}  or:  python -m scheduler.run_scheduler{N}")

    # ── Database stats ────────────────────────────────────────
    print(f"\n{B}Database{N}")
    try:
        from config.settings import Settings
        from database.db_connection import init_db, get_connection

        settings = Settings()
        init_db(settings.DATABASE_URL)

        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM news_events")
                n_events = cur.fetchone()["n"]

                cur.execute("""
                    SELECT COUNT(*) AS n FROM news_events
                    WHERE timestamp >= NOW() - INTERVAL '24 hours'
                """)
                n_24h = cur.fetchone()["n"]

                cur.execute("""
                    SELECT COUNT(*) AS n FROM news_events
                    WHERE sentiment_score IS NULL
                """)
                n_unscored = cur.fetchone()["n"]

                cur.execute("SELECT COUNT(*) AS n FROM candles")
                n_candles = cur.fetchone()["n"]

                cur.execute("SELECT COUNT(*) AS n FROM correlations")
                n_corr = cur.fetchone()["n"]

                cur.execute("""
                    SELECT MAX(timestamp) AS t FROM news_events
                """)
                last_event = cur.fetchone()["t"]

                cur.execute("""
                    SELECT MAX(time) AS t FROM candles
                    WHERE symbol = 'EURUSD' AND timeframe = 'H1'
                """)
                last_candle = cur.fetchone()["t"]

        score_col = G if n_unscored == 0 else Y if n_unscored < 20 else R
        print(f"  News events total     {n_events:>10,}")
        print(f"  Events last 24h       {n_24h:>10,}")
        print(f"  Unscored headlines    {score_col}{n_unscored:>10,}{N}")
        print(f"  Candles stored        {n_candles:>10,}")
        print(f"  Correlations built    {n_corr:>10,}")

        if last_event:
            age = (now.replace(tzinfo=None) - last_event.replace(tzinfo=None)).total_seconds() / 3600
            age_col = G if age < 4 else Y if age < 12 else R
            print(f"  Last news event       {age_col}{last_event.strftime('%Y-%m-%d %H:%M UTC')}{N}  "
                  f"({age_col}{age:.1f}h ago{N})")

        if last_candle:
            age = (now.replace(tzinfo=None) - last_candle.replace(tzinfo=None)).total_seconds() / 3600
            age_col = G if age < 2 else Y if age < 8 else R
            print(f"  Last candle (EURUSD)  {age_col}{last_candle.strftime('%Y-%m-%d %H:%M UTC')}{N}  "
                  f"({age_col}{age:.1f}h ago{N})")

        # Model readiness
        print(f"\n{B}Model Readiness{N}")
        min_for_xgb  = 100
        min_for_lstm = 200
        xgb_ready  = n_corr >= min_for_xgb
        lstm_ready = n_corr >= min_for_lstm

        xgb_bar  = _progress_bar(n_corr, min_for_xgb)
        lstm_bar = _progress_bar(n_corr, min_for_lstm)

        xc = G if xgb_ready  else Y
        lc = G if lstm_ready else Y

        print(f"  XGBoost  (need {min_for_xgb} corr)  {xgb_bar} "
              f"{xc}{'READY' if xgb_ready else f'{n_corr}/{min_for_xgb}'}{N}")
        print(f"  LSTM     (need {min_for_lstm} corr) {lstm_bar} "
              f"{lc}{'READY' if lstm_ready else f'{n_corr}/{min_for_lstm}'}{N}")

        if not xgb_ready:
            days_est = max(1, (min_for_xgb - n_corr) // max(n_24h, 1))
            print(f"\n  {DIM}Estimated time to XGBoost training: ~{days_est} day(s){N}")

    except Exception as e:
        print(f"  {R}Database unavailable: {e}{N}")
        print(f"  {DIM}Check PostgreSQL: sudo systemctl status postgresql{N}")

    # ── Recent health log ─────────────────────────────────────
    print(f"\n{B}Recent Job Activity{N}")
    try:
        with open("logs/health.log") as f:
            lines = f.readlines()
        recent = lines[-10:]
        for line in recent:
            line = line.strip()
            if "OK" in line:
                print(f"  {G}{line}{N}")
            elif "FAILED" in line:
                print(f"  {R}{line}{N}")
            else:
                print(f"  {DIM}{line}{N}")
    except FileNotFoundError:
        print(f"  {DIM}No health log yet — scheduler hasn't run any jobs{N}")

    # ── Today's schedule ──────────────────────────────────────
    print(f"\n{B}Upcoming Jobs Today (UTC){N}")
    _show_upcoming_jobs(now)

    print()


def _progress_bar(current: int, total: int, width: int = 20) -> str:
    pct   = min(current / total, 1.0)
    filled= int(width * pct)
    bar   = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {pct:.0%}"


def _show_upcoming_jobs(now):
    schedule = [
        ( 6,  0, "collect_calendar"),
        ( 7,  5, "candles_london_open"),
        ( 7, 30, "score_news_morning"),
        ( 8,  0, "headlines_morning"),
        (12, 30, "candles_ny_premarket"),
        (13,  0, "headlines_midday"),
        (14, 30, "candles_us_session"),
        (15,  0, "score_news_afternoon"),
        (17,  0, "build_correlations"),
        (20,  0, "candles_eod"),
        (21,  0, "full_analysis_eod"),
        (22,  0, "db_maintenance"),
        ( 0,  5, "midnight_snapshot"),
    ]
    current_mins = now.hour * 60 + now.minute
    shown = 0
    for h, m, name in schedule:
        job_mins = h * 60 + m
        diff_mins = job_mins - current_mins
        if diff_mins < 0:
            diff_mins += 1440   # next day
        if diff_mins <= 360:    # show next 6 hours
            if diff_mins < 5:
                col = G + B
                eta = "NOW"
            elif diff_mins < 60:
                col = Y
                eta = f"in {diff_mins}m"
            else:
                col = DIM
                eta = f"in {diff_mins//60}h {diff_mins%60}m"
            print(f"  {h:02d}:{m:02d}  {name:<35} {col}{eta}{N}")
            shown += 1
    if shown == 0:
        print(f"  {DIM}No jobs in next 6 hours{N}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", action="store_true",
                    help="Refresh every 30 seconds")
    args = ap.parse_args()

    if args.watch:
        while True:
            check()
            print(f"\n  {DIM}Refreshing in 30s — Ctrl+C to stop{N}")
            time.sleep(30)
    else:
        check()
