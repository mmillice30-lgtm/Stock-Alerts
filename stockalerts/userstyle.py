"""Alerts shaped to each app user's trading style (asked at first login, user_data.style).

Day traders ("day"): during market hours they get a push when one of their stocks
  - gets a scanner alert, or
  - moves a lot since the open (config user_alerts.day_move_pct, default 3%), once per stock per day.
  Their end-of-day overview covers today's range and moves.
Long-term investors ("long"): no pushes during the day. One overview after the close with each
  stock's day, month and trend.
Everyone keeps their own "Notify me at" price alerts (userprices.py), because they set those
themselves. Push only, to each user's ntfy name. Does nothing without the Supabase secrets.
"""
import logging
from datetime import date, datetime

import requests

from .config import env
from .userprices import _headers, configured

log = logging.getLogger(__name__)

DAY, LONG = "day", "long"


def style_of(row: dict) -> str:
    return DAY if row.get("style") == DAY else LONG


def tickers(row: dict) -> list[str]:
    seen = []
    for s in row.get("stocks") or []:
        t = str(s.get("ticker") or "").upper().strip()
        if t and t not in seen:
            seen.append(t)
    return seen


def fetch_users() -> list[dict]:
    url, key = env("SUPABASE_URL").rstrip("/"), env("SUPABASE_SERVICE_KEY")
    r = requests.get(f"{url}/rest/v1/user_data",
                     params={"select": "user_id,stocks,notify_topic,style,digest_sent_on", "notify_topic": "not.is.null"},
                     headers=_headers(key), timeout=30)
    r.raise_for_status()
    return r.json()


def save(user_id: str, fields: dict) -> None:
    url, key = env("SUPABASE_URL").rstrip("/"), env("SUPABASE_SERVICE_KEY")
    r = requests.patch(f"{url}/rest/v1/user_data", params={"user_id": f"eq.{user_id}"},
                       json=fields, headers=_headers(key), timeout=30)
    r.raise_for_status()


def _label(t: str) -> str:
    try:
        from .names import label
        return label(t)
    except Exception:
        return t


def intraday_pushes(rows: list[dict], alerts: list, get_move, today: str, move_pct: float = 3.0):
    """Work out day traders' pushes for this scan.

    alerts: scanner alerts fired this scan (objects with ticker, direction, entry, stop, target).
    get_move(ticker) -> (open, last) for today, or None.
    Returns (pushes, updates): pushes = [(topic, title, body, ticker)], updates = {user_id: stocks}.
    """
    pushes, updates, moves = [], {}, {}
    by_ticker = {a.ticker.upper(): a for a in alerts}
    for row in rows:
        if style_of(row) != DAY or not row.get("notify_topic"):
            continue
        topic, stocks, changed = row["notify_topic"], row.get("stocks") or [], False
        mine = set(tickers(row))
        for t in mine & set(by_ticker):
            a = by_ticker[t]
            word = "buy" if str(a.direction).lower() == "long" else "sell"
            pushes.append((topic, f"Your stock {_label(t)}: possible {word}",
                           f"Around {a.entry:.2f}. Exit if it reaches {a.stop:.2f}. Goal {a.target:.2f}.", t))
        for s in stocks:
            t = str(s.get("ticker") or "").upper()
            if not t or s.get("moveDay") == today:
                continue
            if t not in moves:
                try:
                    moves[t] = get_move(t)
                except Exception as e:
                    log.warning("move for %s unavailable: %s", t, e)
                    moves[t] = None
            m = moves[t]
            if not m or not m[0]:
                continue
            pct = (m[1] / m[0] - 1) * 100
            if abs(pct) < move_pct:
                continue
            word = "up" if pct > 0 else "down"
            pushes.append((topic, f"{_label(t)} is {word} {abs(pct):.1f}% today",
                           f"Your stock {_label(t)} is at {m[1]:.2f}, {word} {abs(pct):.1f}% since the open ({m[0]:.2f}).", t))
            s["moveDay"], changed = today, True
        if changed:
            updates[row["user_id"]] = stocks
    return pushes, updates


def _pct(a, b):
    return (a / b - 1) * 100 if b else 0.0


def overview(row: dict, get_daily, day: date) -> tuple[str, str] | None:
    """The end-of-day overview for one user, shaped by their style. None if nothing to say."""
    lines = []
    for t in tickers(row)[:20]:
        try:
            bars = get_daily(t)
        except Exception as e:
            log.warning("daily bars for %s unavailable: %s", t, e)
            continue
        if bars is None or len(bars) < 2:
            continue
        idx = [d.date() if hasattr(d, "date") else d for d in bars.index]
        if idx[-1] != day:
            continue
        close, prev = float(bars["Close"].iloc[-1]), float(bars["Close"].iloc[-2])
        day_pct = _pct(close, prev)
        if style_of(row) == DAY:
            lo, hi, op = float(bars["Low"].iloc[-1]), float(bars["High"].iloc[-1]), float(bars["Open"].iloc[-1])
            lines.append(f"{_label(t)}: closed {close:.2f} ({day_pct:+.1f}%). Opened {op:.2f}, low {lo:.2f}, high {hi:.2f}.")
        else:
            month = float(bars["Close"].iloc[-22]) if len(bars) >= 22 else float(bars["Close"].iloc[0])
            trend = ""
            if len(bars) >= 50:
                avg50 = float(bars["Close"].iloc[-50:].mean())
                trend = " Above its 50-day average, so the trend is up." if close > avg50 else " Below its 50-day average, so the trend is down."
            lines.append(f"{_label(t)}: {close:.2f}, {day_pct:+.1f}% today, {_pct(close, month):+.1f}% over the past month.{trend}")
    if not lines:
        return None
    title = "Your stocks today" if style_of(row) == DAY else "Your daily stock summary"
    return title, "\n".join(lines)


def send_daily(get_daily, send_push, day: date) -> int:
    """Send each user their end-of-day overview once per trading day. Returns how many were sent."""
    if not configured():
        return 0
    sent = 0
    for row in fetch_users():
        if row.get("digest_sent_on") == day.isoformat() or not tickers(row):
            continue
        msg = overview(row, get_daily, day)
        if not msg:
            continue
        try:
            send_push(row["notify_topic"], msg[0], msg[1], "")
            save(row["user_id"], {"digest_sent_on": day.isoformat()})
            sent += 1
        except Exception as e:
            log.error("user overview failed: %s", e)
    log.info("User overviews sent: %d", sent)
    return sent


def on_scan(alerts: list, get_move, send_push, now: datetime, move_pct: float = 3.0) -> int:
    if not configured():
        return 0
    rows = fetch_users()
    pushes, updates = intraday_pushes(rows, alerts, get_move, now.strftime("%Y-%m-%d"), move_pct)
    for p in pushes:
        try:
            send_push(*p)
        except Exception as e:
            log.error("day-trader push failed: %s", e)
    for uid, stocks in updates.items():
        try:
            save(uid, {"stocks": stocks})
        except Exception as e:
            log.error("could not record move alerts: %s", e)
    return len(pushes)
