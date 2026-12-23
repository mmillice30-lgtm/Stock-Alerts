"""Price notifications for app users (the "Notify me at" price in My stocks).

Needs two GitHub secrets: SUPABASE_URL and SUPABASE_SERVICE_KEY (the secret key, sb_secret_..., or the legacy service_role key,
which can read every user's row, so it must stay a secret and never go in the app).
Each user's notification goes to their own ntfy name (user_data.notify_topic).
Without the secrets this does nothing.
"""
import logging
from datetime import datetime

import requests

from .config import env

log = logging.getLogger(__name__)


def _headers(key: str) -> dict:
    # New Supabase secret keys (sb_secret_...) go only in the apikey header; they aren't JWTs.
    # The legacy service_role key is a JWT and also needs the Authorization header.
    h = {"apikey": key, "Content-Type": "application/json"}
    if not key.startswith("sb_"):
        h["Authorization"] = f"Bearer {key}"
    return h


def configured() -> bool:
    return bool(env("SUPABASE_URL") and env("SUPABASE_SERVICE_KEY"))


def fetch_rows() -> list[dict]:
    url, key = env("SUPABASE_URL").rstrip("/"), env("SUPABASE_SERVICE_KEY")
    r = requests.get(f"{url}/rest/v1/user_data", params={"select": "user_id,stocks,notify_topic", "notify_topic": "not.is.null"},
                     headers=_headers(key), timeout=30)
    r.raise_for_status()
    return r.json()


def save_stocks(user_id: str, stocks: list) -> None:
    url, key = env("SUPABASE_URL").rstrip("/"), env("SUPABASE_SERVICE_KEY")
    r = requests.patch(f"{url}/rest/v1/user_data", params={"user_id": f"eq.{user_id}"},
                       json={"stocks": stocks}, headers=_headers(key), timeout=30)
    r.raise_for_status()


def pending(stocks: list) -> list[dict]:
    return [s for s in stocks or [] if s.get("alertPrice") is not None and not s.get("alertFired") and s.get("ticker")]


def crossed(stock: dict, price: float) -> bool:
    target = float(stock["alertPrice"])
    return price <= target if stock.get("alertDir") == "below" else price >= target


def check(get_price, send_push, now: datetime) -> int:
    """get_price(ticker) -> float|None; send_push(topic, title, body, ticker). Returns notifications sent."""
    if not configured():
        return 0
    sent, cache = 0, {}
    for row in fetch_rows():
        topic, stocks, changed = row.get("notify_topic"), row.get("stocks") or [], False
        for s in pending(stocks):
            t = s["ticker"].upper()
            if t not in cache:
                try:
                    cache[t] = get_price(t)
                except Exception as e:
                    log.warning("price for %s unavailable: %s", t, e)
                    cache[t] = None
            price = cache[t]
            if price is None or not crossed(s, price):
                continue
            word = "below" if s.get("alertDir") == "below" else "above"
            try:
                from .names import label
                send_push(topic, f"{label(t)} {word} {float(s['alertPrice']):g}",
                          f"{label(t)} is at {price:.2f}, {word} your {float(s['alertPrice']):g} price.", t)
            except Exception as e:
                log.error("user price notification failed for %s: %s", t, e)
                continue
            s.update({"alertFired": True, "firedPrice": round(price, 2), "firedAt": now.strftime("%Y-%m-%d %H:%M")})
            changed, sent = True, sent + 1
        if changed:
            try:
                save_stocks(row["user_id"], stocks)
            except Exception as e:
                log.error("could not mark price alerts as sent: %s", e)
    if sent:
        log.info("User price notifications sent: %d", sent)
    return sent
