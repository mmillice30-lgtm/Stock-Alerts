"""Combine fundamental and technical reads into a trade alert with entry/stop/target."""
from dataclasses import dataclass, asdict
from datetime import datetime

from . import fundamentals as fa
from . import technicals as ta


@dataclass
class Alert:
    time: str
    ticker: str
    direction: str
    setup: str
    entry: float
    stop: float
    target: float
    confidence: float
    technical_score: float
    fundamental_score: float
    rel_volume: float
    rsi: float
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def risk_per_share(self) -> float:
        return abs(self.entry - self.stop)


def combine(tech_score: float, fund_score: float, direction: str) -> float:
    """Confidence = 65% technical (timing) + 35% fundamental (quality).

    For shorts, weak fundamentals help, so the fundamental score is inverted.
    """
    f = fund_score if direction == "long" else 100 - fund_score
    return round(0.65 * tech_score + 0.35 * f, 1)


def evaluate(ticker: str, intraday, daily, info: dict, cfg: dict, now: datetime | None = None) -> Alert | None:
    sig = cfg["signals"]
    tech = ta.analyze(intraday, daily)
    fund = fa.analyze(info)

    if tech.direction == "none":
        return None
    if tech.direction == "short" and not sig.get("allow_shorts", False):
        return None
    if tech.rel_volume < sig["min_relative_volume"]:
        return None
    if tech.direction == "long" and fund.score < sig["min_fundamental_score"]:
        return None

    confidence = combine(tech.score, fund.score, tech.direction)
    if confidence < sig["min_confidence"]:
        return None

    risk = max(tech.atr * sig["atr_stop_multiple"], tech.price * 0.003)
    if tech.direction == "long":
        # Stop under VWAP when VWAP is a tighter, logical level
        stop = tech.price - risk
        if tech.vwap < tech.price and tech.price - tech.vwap < risk:
            stop = max(stop, tech.vwap - 0.25 * tech.atr)
        target = tech.price + sig["reward_risk"] * (tech.price - stop)
    else:
        stop = tech.price + risk
        if tech.vwap > tech.price and tech.vwap - tech.price < risk:
            stop = min(stop, tech.vwap + 0.25 * tech.atr)
        target = tech.price - sig["reward_risk"] * (stop - tech.price)

    tech_part = ", ".join(r for r in tech.reasons[:5])
    fund_part = ", ".join(fund.reasons[:3]) or "fundamentals neutral"
    reason = f"{tech.setup}: {tech_part}. Fundamentals: {fund_part}."
    if fund.warnings:
        reason += f" Watch: {', '.join(fund.warnings[:2])}."

    return Alert(
        time=(now or datetime.now()).strftime("%Y-%m-%d %H:%M"),
        ticker=ticker,
        direction=tech.direction,
        setup=tech.setup,
        entry=round(tech.price, 2),
        stop=round(stop, 2),
        target=round(target, 2),
        confidence=confidence,
        technical_score=round(tech.score, 1),
        fundamental_score=round(fund.score, 1),
        rel_volume=round(tech.rel_volume, 2),
        rsi=round(tech.rsi, 1),
        reason=reason,
    )
