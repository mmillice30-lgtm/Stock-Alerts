"""The 1-10 day setup: buy a sharp dip in a stock that is in a long-term uptrend.

Uses finished daily bars only, so today's half-done bar can't change the signal. The rating is the
share of past trades like this that made money, not a score of how good this one looks: in testing,
nothing we tried could tell the winners from the losers inside the setup. See research/README.md.
"""
from datetime import datetime

import pandas as pd

from . import fundamentals as fa
from . import technicals as ta

SETUP = "Pullback in an uptrend"


def is_pullback(setup: str) -> bool:
    return str(setup) == SETUP


def evaluate(ticker: str, price: float, daily: pd.DataFrame, info: dict, cfg: dict, now: datetime):
    from .strategy import Alert
    p = cfg["signals"]["pullback"]
    done = daily[[d < now.date() for d in daily.index.date]]
    if len(done) < 200 or not price > 0:
        return None
    close = done["Close"]
    last, avg200 = float(close.iloc[-1]), float(close.iloc[-200:].mean())
    rsi2 = float(ta.rsi(close, 2).iloc[-1])
    if last <= avg200 or rsi2 >= p["max_rsi2"]:
        return None
    fund = fa.analyze(info)
    if fund.score < cfg["signals"]["min_fundamental_score"]:
        return None

    atr = float(ta.atr(done).iloc[-1])
    stop, target = price - p["stop_atr"] * atr, price + p["target_atr"] * atr
    if not 0 < stop < price:
        return None
    volume = done["Volume"]
    drop = last / float(close.iloc[-6]) - 1
    tech = (f"{SETUP}: closed {last / avg200 - 1:.0%} above its 200-day average, "
            f"{abs(drop):.1%} {'lower' if drop < 0 else 'higher'} over 5 days, 2-day RSI {rsi2:.0f} (sharp dip)")
    reason = f"{tech}. Fundamentals: {', '.join(fund.reasons[:3]) or 'fundamentals neutral'}."
    if fund.warnings:
        reason += f" Watch: {', '.join(fund.warnings[:2])}."
    return Alert(
        time=now.strftime("%Y-%m-%d %H:%M"), ticker=ticker, direction="long", setup=SETUP,
        entry=round(price, 2), stop=round(stop, 2), target=round(target, 2),
        confidence=float(p["past_win_rate"]), technical_score=float(p["past_win_rate"]),
        fundamental_score=round(fund.score, 1),
        rel_volume=round(float(volume.iloc[-1] / volume.iloc[-21:-1].mean()), 2),
        rsi=round(rsi2, 1), reason=reason,
    )
