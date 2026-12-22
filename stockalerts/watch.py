"""Keep scanning through the trading day inside one GitHub Actions job.

GitHub starts "every 5 minutes" schedules 35-50 minutes apart, so one job stays up and does the
timing itself. Every pass pulls the repo and runs the scan in a new process, so merged code,
settings and price alerts take effect on the next pass, and every new alert is saved right away.
"""
import logging
import subprocess
import sys
import time
from datetime import datetime, timedelta

from . import data, debrief
from .config import ROOT

log = logging.getLogger(__name__)
EARLY = timedelta(minutes=60)      # start waiting this long before the open; earlier runs just exit
MAX_RUN = timedelta(minutes=330)   # GitHub stops a job at 6 hours; the next queued run takes over
SCAN_TIMEOUT = 280


def session(now: datetime) -> tuple[datetime, datetime] | None:
    """Today's opening and closing time, or None when the market is shut all day."""
    today = debrief.sessions(now.date(), now.date())
    if not today:
        return None
    return datetime.combine(now.date(), data.MARKET_OPEN, data.NY), today[0][1]


def next_tick(now: datetime, start: datetime, step: timedelta) -> datetime:
    """The next multiple of `step` after the open. A slow scan skips a tick, never doubles up."""
    return start + ((now - start) // step + 1) * step


def _git(*args) -> bool:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        log.warning("git %s failed: %s", args[0], r.stderr.strip()[-300:])
    return r.returncode == 0


def pull() -> bool:
    if _git("pull", "--rebase", "--autostash"):
        return True
    _git("rebase", "--abort")
    return False


def save_logs() -> bool:
    """Commit new log rows. If a push fails, the commit stays here and goes out on a later pass."""
    _git("add", "logs")
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode:
        _git("commit", "-m", "Update alert log")
    ahead = subprocess.run(["git", "rev-list", "--count", "@{u}..HEAD"], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()
    if ahead in ("", "0"):
        return True
    for _ in range(3):
        if pull() and _git("push"):
            return True
        time.sleep(3)
    return False


def one_pass() -> None:
    pull()
    try:
        subprocess.run([sys.executable, "-m", "stockalerts.main", "scan"], cwd=ROOT,
                       timeout=SCAN_TIMEOUT, check=True)
    except subprocess.SubprocessError as e:
        log.error("scan failed, trying again next pass: %s", e)
    finally:
        save_logs()


def run(cfg: dict, now=data.now_ny, sleep=time.sleep, scan=one_pass) -> int:
    """Scan on schedule until the close. Returns how many scans ran."""
    started = now()
    hours = session(started)
    if hours is None or started >= hours[1] or started < hours[0] - EARLY:
        log.info("Nothing to watch now")
        return 0
    start, close = hours
    step = timedelta(minutes=cfg["scan"]["interval_minutes"])
    if started < start:
        log.info("Waiting for the open")
        sleep((start - started).total_seconds())
    passes = 0
    while now() < close and now() - started < MAX_RUN:
        scan()
        passes += 1
        wake = next_tick(now(), start, step)
        if wake >= close:
            break
        sleep(max(0, (wake - now()).total_seconds()))
    log.info("Stopped after %d scans", passes)
    return passes
