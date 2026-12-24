"""Two 0-100 ratings for about 500 big US stocks, saved to logs/ratings.json for the web app.

  day   How much room the stock usually has to move in a day. High = bigger moves, up OR down.
  long  How steady the stock has been. High = less often down 20% or more a year later.

Each number is a rank: 80 means higher than 80% of the stocks rated that day. Neither one says the price
will go up. We tested ratings that try to say that, and they did not hold up. The weights below were fitted
on 2005-2020 and then checked on 2021-2026. See research/README.md.
"""
import io
import json
import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests

from . import analysts, data
from .config import ROOT

log = logging.getLogger(__name__)
PATH = ROOT / "logs" / "ratings.json"
LIST = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
DAY_WEIGHTS = {"range14": .301, "range5": .208, "range60": .276, "range1": .150, "volume": .135}
LONG_WEIGHTS = {"momentum": .060, "near_high": .182, "above200": .055, "low_vol": .288, "low_max": .194}
# What happened to stocks rated 0-20, 20-40, ... 80-100, in 2021-2026
TEST = {"day": {"what": "% of days the price moved 2% or more from the open", "bands": [16, 24, 31, 41, 63]},
        "long": {"what": "% of stocks down 20% or more a year later", "bands": [18, 14, 11, 10, 8]}}
MIN_DAYS = 253


def score(close: pd.DataFrame, high: pd.DataFrame, low: pd.DataFrame, volume: pd.DataFrame) -> pd.DataFrame:
    """Ratings as of the last row. Prices must be adjusted for splits and dividends; one column per stock."""
    enough = close.notna().sum() >= MIN_DAYS
    keep = close.columns[enough & close.iloc[-1].notna()]
    close, high, low, volume = (x[keep] for x in (close, high, low, volume))
    prev = close.shift(1)
    spread = (np.maximum(high, prev) - np.minimum(low, prev)) / prev

    def ln(x):
        return np.log(x.clip(lower=1e-4))
    day = {"range14": ln(spread.iloc[-14:].mean()), "range5": ln(spread.iloc[-5:].mean()),
           "range60": ln(spread.iloc[-60:].mean()), "range1": ln(spread.iloc[-1]),
           "volume": ln(volume.iloc[-1] / volume.iloc[-20:].mean())}
    ret = close.pct_change(fill_method=None)
    long = {"momentum": close.iloc[-22] / close.iloc[-253] - 1, "near_high": close.iloc[-1] / high.iloc[-252:].max(),
            "above200": close.iloc[-1] / close.iloc[-200:].mean(), "low_vol": -ret.iloc[-60:].std(),
            "low_max": -ret.iloc[-21:].max()}
    raw = pd.DataFrame({"day": sum(w * day[k] for k, w in DAY_WEIGHTS.items()),
                        "long": sum(w * long[k].rank(pct=True) for k, w in LONG_WEIGHTS.items())}).dropna()
    return ((raw.rank() - 1) / max(1, len(raw) - 1) * 100).round().astype(int)


def _prices(tickers: list[str]):
    import yfinance as yf
    parts = [yf.download(tickers[i:i + 60], period="2y", auto_adjust=False, actions=True, progress=False)
             for i in range(0, len(tickers), 60)]
    p = pd.concat(parts, axis=1)
    p = p[p["Close"].notna().mean(axis=1) > .5]
    k = p["Adj Close"] / p["Close"]
    splits = {t: s[s > 0].index[-1].date() for t, s in p["Stock Splits"].items() if (s > 0).any()}
    return p["Adj Close"], p["High"] * k, p["Low"] * k, p["Volume"], p["Close"].iloc[-1], splits


def _analysts(ticker: str, price: float, today, last_split):
    try:
        return analysts.summary(ticker, price, today, last_split)
    except Exception as e:
        log.warning("analyst views for %s unavailable: %s", ticker, e)
        return None


def update(cfg: dict) -> int:
    listed = pd.read_csv(io.StringIO(requests.get(LIST, timeout=30).text))["Symbol"].str.replace(".", "-")
    tickers = sorted(set(listed) | set(cfg["watchlist"]))
    close, high, low, volume, price, splits = _prices(tickers)
    today = data.now_ny().date()
    if close.index[-1].date() == today and data.now_ny().time() < data.MARKET_CLOSE:   # today's bar isn't finished
        close, high, low, volume = (x.iloc[:-1] for x in (close, high, low, volume))
    s = score(close, high, low, volume)
    if len(s) < 400:
        raise RuntimeError(f"only {len(s)} stocks had enough prices, so the old ratings stay")
    with ThreadPoolExecutor(4) as ex:
        said = dict(zip(s.index, ex.map(lambda t: _analysts(t, float(price[t]), today, splits.get(t)), s.index)))
    out = {"date": close.index[-1].date().isoformat(), "count": len(s), "watchlist": cfg["watchlist"], "test": TEST,
           "stocks": {t: {"day": int(r.day), "long": int(r.long), **({"analysts": said[t]} if said[t] else {})}
                      for t, r in s.iterrows()}}
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    log.info("Rated %d stocks, %d with analyst views", len(s), sum(bool(v) for v in said.values()))
    return len(s)
