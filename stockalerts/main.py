"""Command line entry point.

  python -m stockalerts.main scan        one pass over the watchlist (use from a scheduler)
  python -m stockalerts.main loop        keep scanning every few minutes during market hours
  python -m stockalerts.main outcomes    fill in Outcome columns for open alerts
  python -m stockalerts.main health      check data feed and alert delivery settings
  python -m stockalerts.main debrief     send the end-of-day debrief if it is due and not sent yet
  python -m stockalerts.main debrief-wait     wait until the debrief is due (used by the workflow)
  python -m stockalerts.main debrief-preview  print the debrief for today without sending it
  python -m stockalerts.main debrief-call     phone today's debrief once, at CALL_AT (HH:MM Eastern) or now
  python -m stockalerts.main recap-call       same, but only what to watch next
  python -m stockalerts.main push-test   send one test notification (no call) and list what ntfy accepted lately
  python -m stockalerts.main callbacks   watch today's alert calls and call back the missed ones
  python -m stockalerts.main test-alert  send a sample alert to prove delivery works
  python -m stockalerts.main ratings     rate about 500 stocks 0-100 for day traders and long-term investors
  python -m stockalerts.main voices      list Bland's public voices you can use in call_voices
  python -m stockalerts.main preview     print what a call would say about each stock now (calls nobody)
"""
import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta

from . import alertlog, callbacks, callprefs, data, debrief, movereason, names, notify, outcomes, pricealerts, pullback, ratings, sheets, userprices, userstyle, voices, webpush, wording
from .config import load_config
from .strategy import Alert, evaluate

log = logging.getLogger("stockalerts")


def check_price_alerts(cfg: dict, now, force: bool = False) -> list:
    """Price alerts run all day while the market is open (9:30 AM - 4 PM Eastern)."""
    if not force and (now.weekday() >= 5 or not (data.MARKET_OPEN <= now.time() < data.MARKET_CLOSE)):
        return []

    def price(ticker):
        bars = data.intraday(ticker, "1m", days=1)
        if bars.empty or (not force and not data.is_trading_day(bars, now)):
            return None
        return float(bars["Close"].iloc[-1])

    hits = pricealerts.check(cfg, price, now, lambda title, text, t, p: notify.deliver_message(title, text, t, cfg, p))
    try:  # app users' own "Notify me at" prices (needs the Supabase secrets)
        userprices.check(price, webpush.send, now)
    except Exception as e:
        log.error("app users' price notifications failed: %s", e)
    return hits


def scan(cfg: dict, force: bool = False) -> list[Alert]:
    now = data.now_ny()
    try:
        webpush.prepare()
    except Exception as e:
        log.error("app notifications are not ready: %s", e)
    try:
        check_price_alerts(cfg, now, force)
    except Exception as e:
        log.error("price alerts failed: %s", e)
    ok, why = data.market_window(cfg, now)
    if not ok and not force:
        log.info("Not scanning: %s", why)
        return []

    today = now.strftime("%Y-%m-%d")
    logs = alertlog.open_logs(cfg)
    counts = alertlog.alerted_counts(logs, today)

    swing = cfg["signals"].get("strategy") == "pullback"
    holding = alertlog.open_pullbacks(logs) if swing else set()
    limit = cfg["scan"]["max_alerts_per_ticker_per_day"]
    fired: list[Alert] = []
    for ticker in cfg["watchlist"]:
        if counts.get(ticker, 0) >= limit or ticker in holding:
            continue
        try:
            bars = data.intraday(ticker, cfg["scan"]["intraday_interval"])
            if bars.empty or (not force and not data.is_trading_day(bars, now)):
                continue
            info = data.fundamentals(ticker)
            names.name_for(ticker, info)  # remember the company name for alerts and the app
            if swing:
                alert = pullback.evaluate(ticker, float(bars["Close"].iloc[-1]), data.daily(ticker), info, cfg,
                                          now.replace(tzinfo=None))
            else:
                alert = evaluate(ticker, bars, data.daily(ticker), info, cfg, now=now.replace(tzinfo=None))
        except Exception as e:
            log.warning("%s skipped: %s", ticker, e)
            continue
        if alert is None:
            continue
        sent = notify.deliver(alert, cfg)
        log.info("ALERT %s %s @ %.2f conf %.0f sent via %s", alert.direction, ticker, alert.entry,
                 alert.confidence, sent or "nothing")
        for lg in logs:
            try:
                lg.append(alert, sent)
            except Exception as e:
                log.error("could not log %s to %s: %s", ticker, lg.name, e)
        counts[ticker] = counts.get(ticker, 0) + 1
        fired.append(alert)
    log.info("Scan done: %d tickers, %d alerts", len(cfg["watchlist"]), len(fired))
    try:  # app users who said they day trade: their stocks' alerts and big moves (needs the Supabase secrets)
        notify_day_traders(cfg, fired, now, force)
    except Exception as e:
        log.error("day-trader notifications failed: %s", e)
    return fired


def notify_day_traders(cfg: dict, fired: list, now, force: bool = False) -> int:
    def move(ticker):
        bars = data.intraday(ticker, "5m", days=1)
        if bars.empty or (not force and not data.is_trading_day(bars, now)):
            return None
        return float(bars["Open"].iloc[0]), float(bars["Close"].iloc[-1])
    pct = float((cfg.get("user_alerts") or {}).get("day_move_pct", 3.0))
    return userstyle.on_scan(fired, move, webpush.send, now, pct)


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
            send_debrief(cfg)
            callbacks.follow(cfg, max_minutes=0)
        except Exception as e:
            log.exception("scan failed: %s", e)
        time.sleep(max(30, interval - (time.time() - start)))


def update_outcomes(cfg: dict) -> int:
    now = data.now_ny()
    updated = 0
    bars_cache: dict[str, object] = {}
    for lg in alertlog.open_logs(cfg):
        for i, r in enumerate(lg.records(), start=2):
            if str(r.get("Outcome", "")).strip() not in ("", "Open"):
                continue
            try:
                alert_time = datetime.strptime(str(r["Time (ET)"]), "%Y-%m-%d %H:%M").replace(tzinfo=data.NY)
                t = r["Ticker"]
                if t not in bars_cache:
                    bars_cache[t] = data.intraday(t, "5m", days=30)  # covers a 10-day trade
                bars = bars_cache[t]
                dates = sorted({d for d in bars.index.date if d >= alert_time.date()})
                swing = pullback.is_pullback(r["Setup"])
                max_days = cfg["signals"]["pullback"]["max_days"] if swing else 1
                dates = dates[:max_days]
                after = bars[(bars.index > alert_time) & [d in dates for d in bars.index.date]]
                session_over = len(dates) == max_days and (now.date() > dates[-1] or now.time() >= data.MARKET_CLOSE)
                res = outcomes.resolve(r["Direction"], float(r["Entry"]), float(r["Stop"]),
                                       float(r["Target"]), after, session_over,
                                       f"Closed after {max_days} days" if swing else "Closed at end of day")
            except Exception as e:
                log.warning("outcome for %s row %d skipped: %s", lg.name, i, e)
                continue
            if res.outcome != "Open":
                lg.write_outcome(i, res.outcome, res.exit_price, res.result_pct, res.r_multiple, res.closed_at)
                updated += 1
    log.info("Outcomes updated: %d", updated)
    return updated


def send_debrief(cfg: dict) -> None:
    now = data.now_ny()
    wait = debrief.seconds_until_due(cfg, now)
    if wait != 0:
        log.info("No debrief to send now")
        return
    update_outcomes(cfg)    # so today's alerts show how they ended
    log.info("Debrief sent via %s", debrief.send(cfg, now))
    try:  # each app user's own overview, shaped by their trading style
        userstyle.send_daily(data.daily, webpush.send, now.date())
    except Exception as e:
        log.error("app users' overviews failed: %s", e)


def wait_for_debrief(cfg: dict, max_wait: int = 150 * 60) -> bool:
    """GitHub starts scheduled jobs late, so the job starts early and waits here for the exact time."""
    wait = debrief.seconds_until_due(cfg, data.now_ny())
    due = wait is not None and wait <= max_wait
    if due:
        log.info("Debrief due in %.0f minutes", wait / 60)
        time.sleep(wait)
    set_output("due", due)
    return due


def set_output(name: str, value: bool) -> None:
    """Pass a yes or no on to the next workflow step."""
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"{name}={'true' if value else 'false'}\n")


def preview_debrief(cfg: dict) -> None:
    """Uses the last finished trading day, so it works at any hour."""
    now = data.now_ny()
    done = [day for day, close in debrief.sessions((now - timedelta(days=7)).date(), now.date()) if close <= now]

    def bars_to(ticker):
        bars = data.daily(ticker)
        return bars[bars.index.date <= done[-1]]

    d = debrief.build_live(cfg, done[-1], get_daily=bars_to)
    print(f"{d.title}\n\n{d.text()}\n\nSPOKEN VERSION")
    for how in (wording.PLAIN, wording.FULL):
        print(f"\n{how}: {d.spoken(how=how)}")
    print("\nFOR QUESTIONS ON THE CALL\n" + "\n".join(debrief.stock_facts(d.stocks, d.rated)))


def health(cfg: dict) -> bool:
    problems = []
    try:
        bars = data.intraday("SPY", "5m", days=2)
        if bars.empty:
            problems.append("market data returned no bars for SPY")
    except Exception as e:
        problems.append(f"market data failed: {e}")
    if alertlog.google_configured():
        try:
            sheets.worksheet(cfg)
        except Exception as e:
            problems.append(f"Google Sheet failed: {e}")
    problems += notify.config_problems(cfg)
    try:
        webpush.prepare()
    except Exception as e:
        problems.append(f"app users' notifications failed: {e}")
    if problems:
        print("UNHEALTHY")
        for p in problems:
            print(" -", p)
        return False
    print("HEALTHY: data feed and alert settings OK")
    return True


def test_alert(cfg: dict) -> None:
    a = Alert(time=data.now_ny().strftime("%Y-%m-%d %H:%M"), ticker="TEST", direction="long",
              setup="Opening-range breakout", entry=100.0, stop=98.5, target=103.0, confidence=82,
              technical_score=85, fundamental_score=76, rel_volume=2.0, rsi=61,
              reason="Opening-range breakout: above VWAP, 9 EMA above 21 EMA, MACD momentum rising, "
                     "broke opening-range high, volume 2.0x normal. "
                     "Fundamentals: revenue growing 20%, 25% profit margin. "
                     "Watch: this is a test alert with made-up numbers.")
    sent = notify.deliver(a, cfg)
    print("Sent via:", sent or "nothing (check settings)")


def debrief_call(cfg: dict, recap: bool = False) -> None:
    """Phone today's debrief, or a short recap, at CALL_AT (HH:MM Eastern today) or right away.
    Bland holds the call until then, so a late GitHub start doesn't make it late."""
    now, at = data.now_ny(), None
    if os.environ.get("CALL_AT"):
        at = datetime.combine(now.date(), datetime.strptime(os.environ["CALL_AT"], "%H:%M").time(), data.NY)
        if at <= now:
            raise SystemExit(f"{at:%H:%M} Eastern has already passed; no call placed")
    d = debrief.build_live(cfg, now.date())
    old = os.environ.get("REPLACES_CALL")
    if old:
        notify.cancel_call(old)     # stops here if it fails, so the person never gets both calls
        print("Cancelled the earlier call")
    how = voices.current(cfg, "debrief", callprefs.owner().voice).wording
    spoken = d.spoken(recap, how=how)
    notify.place_call(spoken, d.details(how=how), cfg, kind="debrief", at=at)
    print(f"Call set for {at:%Y-%m-%d %H:%M} ET" if at else "Call placed", "\n", spoken)


def push_test(cfg: dict) -> None:
    """Send one test notification (no call), then list what ntfy has accepted lately."""
    notify.send_push("Stock Alerts test", "If you can see this, phone notifications are working.",
                     click=cfg["debrief"].get("app_url", ""))
    for when, title in notify.recent_pushes():
        print(f"accepted by ntfy {datetime.fromtimestamp(when, data.NY):%Y-%m-%d %H:%M} ET: {title}")


def preview(cfg: dict) -> None:
    for ticker in cfg["watchlist"]:
        try:
            price = float(data.daily(ticker, period="1mo")["Close"].iloc[-1])
        except Exception as e:
            print(f"{ticker}: no price ({e})")
            continue
        move = movereason.explain(ticker, price)
        print(f"{ticker}: {move.plain}\n    in depth: {move.spoken}")
        try:
            for item in data.news(ticker):
                c = item.get("content") or {}
                print(f"    headline seen: {c.get('pubDate')} {c.get('title')}")
        except Exception as e:
            print(f"    headlines unavailable: {e}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="stockalerts")
    p.add_argument("command", choices=["scan", "loop", "outcomes", "health", "debrief", "debrief-wait",
                                       "debrief-preview", "push-test", "debrief-call", "recap-call", "test-alert", "preview", "voices", "callbacks",
                                       "ratings"])
    p.add_argument("--force", action="store_true", help="scan even outside market hours")
    p.add_argument("--config")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)
    try:
        return run(args, cfg)
    finally:    # even if something later failed, a call that went out still gets followed up
        if notify.to_follow:
            set_output("called", True)


def run(args, cfg: dict) -> int:
    if args.command == "scan":
        scan(cfg, force=args.force)
    elif args.command == "loop":
        loop(cfg)
    elif args.command == "outcomes":
        update_outcomes(cfg)
    elif args.command == "health":
        return 0 if health(cfg) else 1
    elif args.command == "debrief":
        send_debrief(cfg)
    elif args.command == "debrief-wait":
        wait_for_debrief(cfg)
    elif args.command == "debrief-preview":
        preview_debrief(cfg)
    elif args.command == "test-alert":
        test_alert(cfg)
    elif args.command in ("debrief-call", "recap-call"):
        debrief_call(cfg, recap=args.command == "recap-call")
    elif args.command == "push-test":
        push_test(cfg)
    elif args.command == "preview":
        preview(cfg)
    elif args.command == "callbacks":
        set_output("waiting", callbacks.follow(cfg))
    elif args.command == "ratings":
        ratings.update(cfg)
    elif args.command == "voices":
        for v in notify.public_voices():
            print(f"{v.get('voice_id') or v.get('id')}  {v.get('name')}: {v.get('description') or ''} {v.get('tags') or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
