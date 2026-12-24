"""What professional analysts say about a stock, from Yahoo Finance (free).

This reports opinions. research/README.md has our test of whether they predict anything.
"""
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

ACTIONS = {"up": "upgrade", "down": "downgrade", "init": "start"}
_BUY = {"strong buy", "conviction buy", "top pick", "buy", "outperform", "overweight", "positive", "accumulate",
        "add", "sector outperform", "market outperform", "long-term buy", "moderate buy", "outperformer", "sector outperformer"}
_HOLD = {"hold", "neutral", "equal-weight", "equal weight", "market perform", "sector perform", "in-line",
         "peer perform", "perform", "sector weight", "mixed", "fair value", "market weight", "average", "sector performer"}
_SELL = {"underperform", "underweight", "sell", "reduce", "negative", "sector underperform", "strong sell",
         "market underperform"}
_cache: dict[str, pd.DataFrame] = {}


@dataclass
class Change:
    day: date
    firm: str
    action: str                # "upgrade", "downgrade", "start", "target" or "keep"
    old_rating: str
    new_rating: str
    old_target: float | None
    new_target: float | None


def _table(ticker: str) -> pd.DataFrame:
    if ticker not in _cache:
        import yfinance as yf
        d = yf.Ticker(ticker).get_upgrades_downgrades()
        _cache[ticker] = pd.DataFrame() if d is None else d
    return _cache[ticker]


def _target(v) -> float | None:
    try:
        return float(v) if float(v) > 0 else None      # Yahoo uses 0 for "no target"
    except (TypeError, ValueError):
        return None


def recent_changes(ticker: str, since: date) -> list[Change]:
    """Rating and price target changes on or after `since`, newest first. Raises if the data can't be loaded."""
    out = []
    for ts, r in _table(ticker).iterrows():
        when = pd.Timestamp(ts)
        day = (when if when.tzinfo else when.tz_localize("UTC")).tz_convert("America/New_York").date()
        if day < since:
            continue
        old, new = _target(r.get("priorPriceTarget")), _target(r.get("currentPriceTarget"))
        action = ACTIONS.get(r.get("Action")) or ("target" if old and new and old != new else "keep")
        out.append(Change(day, str(r.get("Firm") or ""), action, str(r.get("FromGrade") or ""),
                          str(r.get("ToGrade") or ""), old, new))
    return sorted(out, key=lambda c: c.day, reverse=True)


def view(rating: str) -> str | None:
    """Every firm has its own words, so put them in three groups."""
    r = rating.strip().lower()
    return "buy" if r in _BUY else "hold" if r in _HOLD else "sell" if r in _SELL else None


def summary(ticker: str, price: float, today: date, last_split: date | None = None) -> dict | None:
    """Each firm's latest word from the past year: how many say buy, hold or sell, and the average
    target from the past 120 days."""
    count, targets, seen = {"buy": 0, "hold": 0, "sell": 0}, [], set()
    changes = recent_changes(ticker, today - timedelta(days=365))
    for c in changes:
        if c.firm in seen:
            continue
        seen.add(c.firm)
        if view(c.new_rating):
            count[view(c.new_rating)] += 1
        # Old targets lag the price, and targets from before a split are off
        if c.new_target and (today - c.day).days <= 120 and not (last_split and c.day < last_split):
            targets.append(c.new_target)
    if not sum(count.values()):
        return None
    moves = [c for c in changes if c.action in ("upgrade", "downgrade") and (today - c.day).days <= 90]
    out = {**count, "up": sum(c.action == "upgrade" for c in moves), "down": sum(c.action == "downgrade" for c in moves)}
    if len(targets) >= 3 and price > 0:
        out["target"] = round(sum(targets) / len(targets), 2)
        out["upside"] = round((out["target"] / price - 1) * 100)
    return out
