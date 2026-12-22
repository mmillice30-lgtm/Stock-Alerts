"""Market data from Yahoo Finance via yfinance (free, roughly real time for US stocks)."""
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pandas as pd

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
MARKET_OPEN, MARKET_CLOSE = time(9, 30), time(16, 0)

_info_cache: dict[str, dict] = {}


def now_ny() -> datetime:
    return datetime.now(NY)


def market_window(cfg: dict, now: datetime | None = None) -> tuple[bool, str]:
    """Is it a time when we should look for new alerts? Returns (ok, why_not)."""
    now = now or now_ny()
    if now.weekday() >= 5:
        return False, "weekend"
    t = now.time()
    if t < MARKET_OPEN or t >= MARKET_CLOSE:
        return False, "market closed"
    minutes_open = (now.hour * 60 + now.minute) - (9 * 60 + 30)
    minutes_left = (16 * 60) - (now.hour * 60 + now.minute)
    if minutes_open < cfg["scan"]["skip_first_minutes"]:
        return False, "too soon after the open"
    if minutes_left < cfg["scan"]["stop_new_alerts_minutes_before_close"]:
        return False, "too close to the close"
    return True, ""


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    if df.index.tz is not None:
        df.index = df.index.tz_convert(NY)
    return df


def intraday(ticker: str, interval: str = "5m", days: int = 5) -> pd.DataFrame:
    import yfinance as yf
    df = yf.Ticker(ticker).history(period=f"{days}d", interval=interval, prepost=False, auto_adjust=False)
    return _clean(df)


def daily(ticker: str, period: str = "1y") -> pd.DataFrame:
    import yfinance as yf
    return _clean(yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False))


def fundamentals(ticker: str) -> dict:
    """Company fundamentals (cached for the life of the process)."""
    if ticker in _info_cache:
        return _info_cache[ticker]
    import yfinance as yf
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception as e:  # Yahoo occasionally rate-limits .info
        log.warning("fundamentals unavailable for %s: %s", ticker, e)
        info = {}
    _info_cache[ticker] = info
    return info


def news(ticker: str, count: int = 20) -> list[dict]:
    """Recent Yahoo Finance headlines for a ticker (free), newest first."""
    import yfinance as yf
    return yf.Ticker(ticker).get_news(count=count) or []


def is_trading_day(df: pd.DataFrame, now: datetime | None = None) -> bool:
    """Holidays: if the newest bar is not from today, the market is closed today."""
    now = now or now_ny()
    return not df.empty and df.index[-1].date() == now.date()
