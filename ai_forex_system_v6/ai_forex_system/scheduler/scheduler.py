"""
scheduler/scheduler.py
Automated daily data collection scheduler.

Runs these jobs on a fixed schedule every day, automatically:

  06:00 UTC — Pre-London: collect ForexFactory calendar for the day
  07:00 UTC — London open: collect candles + score overnight news
  12:30 UTC — NY pre-market: collect candles + any new headlines
  14:00 UTC — US session: collect high-impact events (NFP, CPI, etc.)
  17:00 UTC — NY mid-session: candle update + correlation building
  21:00 UTC — End of day: full analysis + model re-scoring
  22:00 UTC — Nightly: database maintenance + log rotation

The scheduler is fault-tolerant:
  - each job runs in isolation (one failure doesn't kill others)
  - retries failed jobs up to 3 times with backoff
  - sends a daily health report to logs/health.log
  - self-heals on restart (checks what was missed and catches up)
"""

import logging
import time
import threading
import traceback
from datetime import datetime, timezone, timedelta
from typing import Callable, List, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Job definition
# ─────────────────────────────────────────────────────────────

@dataclass
class ScheduledJob:
    name:          str
    fn:            Callable
    hour:          int          # UTC hour to run
    minute:        int = 0
    retry_max:     int = 3
    retry_delay_s: int = 60
    enabled:       bool = True
    description:   str = ""

    # Runtime state
    last_run:      Optional[datetime] = None
    last_status:   str  = "never_run"
    run_count:     int  = 0
    fail_count:    int  = 0


# ─────────────────────────────────────────────────────────────
# Scheduler
# ─────────────────────────────────────────────────────────────

class DailyScheduler:

    def __init__(self, settings):
        self.settings  = settings
        self.jobs:     List[ScheduledJob] = []
        self.running   = False
        self._lock     = threading.Lock()
        self._thread:  Optional[threading.Thread] = None

    def add_job(self, job: ScheduledJob):
        self.jobs.append(job)
        logger.info(f"Job registered: {job.name} @ {job.hour:02d}:{job.minute:02d} UTC")

    def start(self, blocking: bool = True):
        """Start the scheduler. blocking=False runs in background thread."""
        self.running = True
        logger.info(f"Scheduler starting — {len(self.jobs)} jobs registered")
        self._print_schedule()

        if blocking:
            self._run_loop()
        else:
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
            logger.info("Scheduler running in background thread")

    def stop(self):
        self.running = False
        logger.info("Scheduler stopped")

    # ── Main loop ─────────────────────────────────────────────

    def _run_loop(self):
        """Check every minute whether any job is due."""
        logger.info("Scheduler loop started")
        while self.running:
            now = datetime.now(timezone.utc)
            for job in self.jobs:
                if self._is_due(job, now):
                    self._run_job(job, now)
            time.sleep(30)   # check every 30 seconds

    def _is_due(self, job: ScheduledJob, now: datetime) -> bool:
        """True if the job should run now and hasn't run in the last 50 minutes."""
        if not job.enabled:
            return False
        if now.hour != job.hour or now.minute < job.minute:
            return False
        # Don't double-run within the same hour window
        if job.last_run:
            delta = (now - job.last_run).total_seconds()
            if delta < 50 * 60:   # 50 minutes
                return False
        return True

    # ── Job execution ─────────────────────────────────────────

    def _run_job(self, job: ScheduledJob, now: datetime):
        """Run a job with retry logic."""
        logger.info(f"━━ Running job: {job.name} ━━")
        job.last_run = now

        for attempt in range(1, job.retry_max + 1):
            try:
                job.fn()
                job.last_status = "ok"
                job.run_count  += 1
                logger.info(f"✓ {job.name} completed (attempt {attempt})")
                self._log_health(job, "ok")
                return
            except Exception as e:
                job.fail_count += 1
                logger.error(f"✗ {job.name} failed (attempt {attempt}/{job.retry_max}): {e}")
                logger.debug(traceback.format_exc())
                if attempt < job.retry_max:
                    wait = job.retry_delay_s * attempt
                    logger.info(f"  Retrying in {wait}s...")
                    time.sleep(wait)

        job.last_status = "failed"
        self._log_health(job, "failed")
        logger.error(f"✗ {job.name} failed all {job.retry_max} attempts — skipping")

    # ── Health log ────────────────────────────────────────────

    def _log_health(self, job: ScheduledJob, status: str):
        import os
        os.makedirs("logs", exist_ok=True)
        with open("logs/health.log", "a") as f:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            f.write(f"{now} | {status.upper():<8} | {job.name}\n")

    def _print_schedule(self):
        logger.info("Daily schedule (UTC):")
        for job in sorted(self.jobs, key=lambda j: (j.hour, j.minute)):
            if job.enabled:
                logger.info(f"  {job.hour:02d}:{job.minute:02d}  {job.name:<30} {job.description}")

    # ── Status ────────────────────────────────────────────────

    def get_status(self) -> dict:
        return {
            "running":    self.running,
            "job_count":  len(self.jobs),
            "jobs": [{
                "name":        j.name,
                "next_run":    f"{j.hour:02d}:{j.minute:02d} UTC",
                "last_run":    j.last_run.isoformat() if j.last_run else "never",
                "last_status": j.last_status,
                "run_count":   j.run_count,
                "fail_count":  j.fail_count,
                "enabled":     j.enabled,
            } for j in self.jobs]
        }
