"""Command line entry point.

  python -m stockalerts.main scan        one pass over the watchlist (use from a scheduler)
  python -m stockalerts.main loop        keep scanning every few minutes during market hours
  python -m stockalerts.main outcomes    fill in Outcome columns for open alerts
  python -m stockalerts.main health      check data feed, Sheet and alert delivery config
  python -m stockalerts.main test-alert  send a sample alert and log it, to prove setup works
"""
import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from . import data, notify, outcomes, sheets
from .config import ROOT, load_config
from .strategy import Alert, evaluate

log = logging.getLogger("stockalerts")
STATE = ROOT / "state" / "alerts_today.json"


def _load_state(today: str) -> dict[str, int]:
    try:
        s = json.loads(STATE.read_text())
        return s["counts"] if s.get("date") == today else {}
    except Exception:
        return {}


def _save_state(today: str, counts: dict[str, int]) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"date": today, "counts": counts}))


def _open_sheet(cfg):
    try:
        return sheets.worksheet(cfg)
    except Exception as e:
        log.error("Google Sheet unavailable, alerts will still be sent: %s", e)
        return None


def scan(cfg: dict, force: bool = False) -> list[Alert]:
    now = data.now_ny()
    ok, why = data.market_window(cfg, now)
    if not ok and not force:
        log.info("Not scanning: %s", why)
        return []

    today = now.strftime("%Y-%m-%d")
    ws = _open_sheet(cfg)
    counts = _load_state(today)
    if ws is not None:
        for t, n in sheets.tickers_alerted_on(ws, today).items():
            counts[t] = max(counts.get(t, 0), n)

    limit = cfg["scan"]["max_alerts_per_ticker_per_day"]
    fired: list[Alert] = []
    for ticker in cfg["watchlist"]:
        if counts.get(ticker, 0) >= limit:
            continue
        try:
            bars = data.intraday(ticker, cfg["scan"]["intraday_interval"])
            if bars.empty or (not force and not data.is_trading_day(bars, now)):
                continue
            alert = evaluate(ticker, bars, data.daily(ticker), data.fundamentals(ticker), cfg,
                             now=now.replace(tzinfo=None))
        except Exception as e:
            log.warning("%s skipped: %s", ticker, e)
            continue
        if alert is None:
            continue
        sent = notify.deliver(alert, cfg)
        log.info("ALERT %s %s @ %.2f conf %.0f sent via %s", alert.direction, ticker, alert.entry,
                 alert.confidence, sent or "nothing")
        if ws is not None:
            try:
                sheets.append_alert(ws, alert, sent)
            except Exception as e:
                log.error("could not log %s to Sheet: %s", ticker, e)
        counts[ticker] = counts.get(ticker, 0) + 1
        fired.append(alert)
    _save_state(today, counts)
    log.info("Scan done: %d tickers, %d alerts", len(cfg["watchlist"]), len(fired))
    return fired


def loop(cfg: dict) -> None:
    interval = cfg["scan"]["interval_minutes"] * 60
    last_outcome_day = None
    log.info("Watching %d tickers every %d min. Ctrl+C to stop.", len(cfg["watchlist"]), interval // 60)
    while True:
        start = time.time()
        try:
            scan(cfg)
            now = data.now_ny()
            if now.hour >= 16 and now.weekday() < 5 and last_outcome_day != now.date():
                update_outcomes(cfg)
                last_outcome_day = now.date()
        except Exception as e:
            log.exception("scan failed: %s", e)
        time.sleep(max(30, interval - (time.time() - start)))


def update_outcomes(cfg: dict) -> int:
    ws = sheets.worksheet(cfg)
    now = data.now_ny()
    updated = 0
    for i, r in enumerate(sheets.rows(ws), start=2):
        if str(r.get("Outcome", "")).strip() not in ("", "Open"):
            continue
        try:
            alert_time = datetime.strptime(str(r["Time (ET)"]), "%Y-%m-%d %H:%M").replace(tzinfo=data.NY)
            bars = data.intraday(r["Ticker"], "5m", days=7)
            day = bars[bars.index.date == alert_time.date()]
            after = day[day.index > alert_time]
            session_over = now.date() > alert_time.date() or now.time() >= data.MARKET_CLOSE
            res = outcomes.resolve(r["Direction"], float(r["Entry"]), float(r["Stop"]),
                                   float(r["Target"]), after, session_over)
        except Exception as e:
            log.warning("outcome for row %d skipped: %s", i, e)
            continue
        if res.outcome != "Open":
            sheets.write_outcome(ws, i, res.outcome, res.exit_price, res.result_pct, res.r_multiple, res.closed_at)
            updated += 1
    log.info("Outcomes updated: %d", updated)
    return updated


def health(cfg: dict) -> bool:
    problems = []
    try:
        bars = data.intraday("SPY", "5m", days=2)
        if bars.empty:
            problems.append("market data returned no bars for SPY")
    except Exception as e:
        problems.append(f"market data failed: {e}")
    try:
        sheets.worksheet(cfg)
    except Exception as e:
        problems.append(f"Google Sheet failed: {e}")
    from .config import env
    if cfg["alerts"].get("email") and not (env("SMTP_USER") and env("SMTP_PASSWORD")):
        problems.append("email alerts on but SMTP_USER / SMTP_PASSWORD not set")
    if cfg["alerts"].get("sms") and not (env("TWILIO_ACCOUNT_SID") or env("SMS_GATEWAY_ADDRESS")):
        problems.append("text alerts on but no Twilio or SMS gateway settings")
    if problems:
        print("UNHEALTHY")
        for p in problems:
            print(" -", p)
        return False
    print("HEALTHY: data feed, Google Sheet and alert settings all OK")
    return True


def test_alert(cfg: dict) -> None:
    a = Alert(time=data.now_ny().strftime("%Y-%m-%d %H:%M"), ticker="TEST", direction="long",
              setup="Setup test", entry=100.0, stop=98.5, target=103.0, confidence=99,
              technical_score=99, fundamental_score=99, rel_volume=2.0, rsi=60,
              reason="This is a test alert to confirm delivery and Sheet logging work.")
    sent = notify.deliver(a, cfg)
    print("Sent via:", sent or "nothing (check settings)")
    ws = _open_sheet(cfg)
    if ws is not None:
        sheets.append_alert(ws, a, sent)
        print("Logged to Google Sheet")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="stockalerts")
    p.add_argument("command", choices=["scan", "loop", "outcomes", "health", "test-alert"])
    p.add_argument("--force", action="store_true", help="scan even outside market hours")
    p.add_argument("--config")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)
    if args.command == "scan":
        scan(cfg, force=args.force)
    elif args.command == "loop":
        loop(cfg)
    elif args.command == "outcomes":
        update_outcomes(cfg)
    elif args.command == "health":
        return 0 if health(cfg) else 1
    elif args.command == "test-alert":
        test_alert(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
