"""Day-trading technical indicators and setup detection on intraday bars.

All functions take a pandas DataFrame with columns Open, High, Low, Close, Volume
indexed by timestamp (one trading session or several).
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    # No losses in the window means RSI 100; no movement at all means neutral 50
    out = out.where(loss != 0, 100.0)
    return out.where((gain != 0) | (loss != 0), 50.0)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["Close"].shift()
    tr = pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev_close).abs(), (df["Low"] - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def session_vwap(df: pd.DataFrame) -> pd.Series:
    """VWAP that resets each trading day."""
    typical = (df["High"] + df["Low"] + df["Close"]) / 3
    day = df.index.normalize() if isinstance(df.index, pd.DatetimeIndex) else 0
    pv = (typical * df["Volume"]).groupby(day).cumsum()
    vol = df["Volume"].groupby(day).cumsum()
    return pv / vol.replace(0, np.nan)


def relative_volume(df: pd.DataFrame) -> float:
    """Today's cumulative volume vs. the average of prior days at the same bar count."""
    if not isinstance(df.index, pd.DatetimeIndex):
        return 1.0
    days = df.groupby(df.index.normalize())
    keys = list(days.groups.keys())
    if len(keys) < 2:
        return 1.0
    today = days.get_group(keys[-1])
    n = len(today)
    prior = [days.get_group(k)["Volume"].iloc[:n].sum() for k in keys[:-1]]
    prior = [p for p in prior if p > 0]
    if not prior:
        return 1.0
    return float(today["Volume"].sum() / np.mean(prior))


@dataclass
class TechnicalRead:
    score: float                      # 0-100, higher = stronger long setup
    direction: str                    # "long", "short" or "none"
    setup: str                        # name of the pattern that fired
    price: float
    atr: float
    vwap: float
    rsi: float
    rel_volume: float
    reasons: list[str] = field(default_factory=list)


def analyze(df: pd.DataFrame, daily: pd.DataFrame | None = None) -> TechnicalRead:
    """Score the latest bar for a day-trade long (or short) setup."""
    close = df["Close"]
    price = float(close.iloc[-1])
    vwap = session_vwap(df)
    e9, e21 = ema(close, 9), ema(close, 21)
    r = rsi(close)
    m_line, m_sig, m_hist = macd(close)
    a = atr(df)
    rvol = relative_volume(df)

    today_mask = df.index.normalize() == df.index[-1].normalize() if isinstance(df.index, pd.DatetimeIndex) else slice(None)
    today = df[today_mask]
    # Opening range = first 30 minutes (6 x 5m bars) of today
    opening = today.iloc[:6] if len(today) >= 6 else today
    or_high, or_low = float(opening["High"].max()), float(opening["Low"].min())

    long_pts, short_pts = 0.0, 0.0
    long_reasons, short_reasons = [], []

    def add(cond, pts, reason, side="long"):
        nonlocal long_pts, short_pts
        if cond:
            if side == "long":
                long_pts += pts
                long_reasons.append(reason)
            else:
                short_pts += pts
                short_reasons.append(reason)

    v = float(vwap.iloc[-1]) if not np.isnan(vwap.iloc[-1]) else price
    rv = float(r.iloc[-1])

    add(price > v, 15, "above VWAP")
    add(e9.iloc[-1] > e21.iloc[-1], 15, "9 EMA above 21 EMA")
    add(e9.iloc[-1] > e21.iloc[-1] and e9.iloc[-2] <= e21.iloc[-2], 10, "fresh 9/21 EMA cross up")
    add(m_hist.iloc[-1] > 0 and m_hist.iloc[-1] > m_hist.iloc[-2], 10, "MACD momentum rising")
    add(50 <= rv <= 75, 15, f"RSI {rv:.0f} strong but not overbought")
    add(len(today) > 6 and price > or_high, 15, "broke opening-range high")
    add(rvol >= 1.5, 10, f"volume {rvol:.1f}x normal")
    add(rvol >= 2.5, 5, "heavy volume")

    add(price < v, 15, "below VWAP", "short")
    add(e9.iloc[-1] < e21.iloc[-1], 15, "9 EMA below 21 EMA", "short")
    add(e9.iloc[-1] < e21.iloc[-1] and e9.iloc[-2] >= e21.iloc[-2], 10, "fresh 9/21 EMA cross down", "short")
    add(m_hist.iloc[-1] < 0 and m_hist.iloc[-1] < m_hist.iloc[-2], 10, "MACD momentum falling", "short")
    add(25 <= rv <= 50, 15, f"RSI {rv:.0f} weak but not oversold", "short")
    add(len(today) > 6 and price < or_low, 15, "broke opening-range low", "short")
    add(rvol >= 1.5, 10, f"volume {rvol:.1f}x normal", "short")
    add(rvol >= 2.5, 5, "heavy volume", "short")

    # Daily trend filter: trade with the bigger trend
    if daily is not None and len(daily) >= 50:
        dclose = daily["Close"]
        sma50 = dclose.rolling(50).mean().iloc[-1]
        sma200 = dclose.rolling(200).mean().iloc[-1] if len(daily) >= 200 else np.nan
        uptrend = price > sma50 and (np.isnan(sma200) or sma50 > sma200)
        downtrend = price < sma50 and (np.isnan(sma200) or sma50 < sma200)
        add(uptrend, 5, "daily uptrend (above 50-day)")
        add(downtrend, 5, "daily downtrend (below 50-day)", "short")
        # Penalise trading against the daily trend
        if downtrend:
            long_pts -= 15
        if uptrend:
            short_pts -= 15

    # Overbought / oversold and overextension: chasing a stretched move is a poor entry
    if rv > 80:
        long_pts -= 10
        long_reasons.append(f"(RSI {rv:.0f} overbought)")
    if rv < 20:
        short_pts -= 10
        short_reasons.append(f"(RSI {rv:.0f} oversold)")
    cur_atr = float(a.iloc[-1])
    if cur_atr > 0 and (price - v) / cur_atr > 4:
        long_pts -= 15
        long_reasons.append("(extended far above VWAP)")
    if cur_atr > 0 and (v - price) / cur_atr > 4:
        short_pts -= 15
        short_reasons.append("(extended far below VWAP)")

    if long_pts >= short_pts and long_pts > 0:
        direction, pts, reasons = "long", long_pts, long_reasons
        setup = "Opening-range breakout" if "broke opening-range high" in reasons else "VWAP trend continuation"
    elif short_pts > 0:
        direction, pts, reasons = "short", short_pts, short_reasons
        setup = "Opening-range breakdown" if "broke opening-range low" in reasons else "VWAP trend breakdown"
    else:
        direction, pts, reasons, setup = "none", 0.0, [], "none"

    return TechnicalRead(
        score=float(max(0.0, min(100.0, pts))),
        direction=direction,
        setup=setup,
        price=price,
        atr=cur_atr,
        vwap=v,
        rsi=rv,
        rel_volume=rvol,
        reasons=reasons,
    )
