"""Conventional (fundamental) analysis: scores company quality and valuation 0-100.

Input is a dict of fundamentals in the shape yfinance's Ticker.info returns.
Missing fields count as neutral rather than bad.
"""
from dataclasses import dataclass, field


@dataclass
class FundamentalRead:
    score: float
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _num(info: dict, key: str):
    v = info.get(key)
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def analyze(info: dict) -> FundamentalRead:
    score = 50.0
    reasons: list[str] = []
    warnings: list[str] = []

    def adj(points: float, reason: str):
        nonlocal score
        score += points
        (reasons if points > 0 else warnings).append(reason)

    rev_growth = _num(info, "revenueGrowth")
    if rev_growth is not None:
        if rev_growth >= 0.20:
            adj(12, f"revenue growing {rev_growth:.0%}")
        elif rev_growth >= 0.05:
            adj(6, f"revenue growing {rev_growth:.0%}")
        elif rev_growth < 0:
            adj(-10, f"revenue shrinking {rev_growth:.0%}")

    eps_growth = _num(info, "earningsGrowth")
    if eps_growth is not None:
        if eps_growth >= 0.15:
            adj(8, f"earnings growing {eps_growth:.0%}")
        elif eps_growth < 0:
            adj(-8, f"earnings falling {eps_growth:.0%}")

    margin = _num(info, "profitMargins")
    if margin is not None:
        if margin >= 0.20:
            adj(8, f"{margin:.0%} profit margin")
        elif margin < 0:
            adj(-10, "unprofitable")

    roe = _num(info, "returnOnEquity")
    if roe is not None and roe >= 0.15:
        adj(5, f"ROE {roe:.0%}")

    de = _num(info, "debtToEquity")  # yfinance reports this as a percentage
    if de is not None:
        if de > 200:
            adj(-8, f"high debt (D/E {de / 100:.1f})")
        elif de < 50:
            adj(4, "low debt")

    fpe = _num(info, "forwardPE")
    peg = _num(info, "trailingPegRatio") or _num(info, "pegRatio")
    if peg is not None and peg > 0:
        if peg <= 1.5:
            adj(8, f"reasonable valuation (PEG {peg:.1f})")
        elif peg > 3:
            adj(-6, f"pricey (PEG {peg:.1f})")
    elif fpe is not None:
        if 0 < fpe <= 20:
            adj(6, f"forward P/E {fpe:.0f}")
        elif fpe > 60:
            adj(-6, f"forward P/E {fpe:.0f}")

    fcf = _num(info, "freeCashflow")
    if fcf is not None:
        adj(5 if fcf > 0 else -6, "positive free cash flow" if fcf > 0 else "negative free cash flow")

    rec = _num(info, "recommendationMean")  # 1 = strong buy, 5 = sell
    if rec is not None:
        if rec <= 2.0:
            adj(6, f"analysts rate it a buy ({rec:.1f})")
        elif rec >= 3.5:
            adj(-6, f"analysts lukewarm ({rec:.1f})")

    target = _num(info, "targetMeanPrice")
    price = _num(info, "currentPrice") or _num(info, "regularMarketPrice")
    if target and price:
        upside = target / price - 1
        if upside >= 0.15:
            adj(5, f"{upside:.0%} upside to analyst target")
        elif upside < -0.05:
            adj(-5, "trading above analyst target")

    return FundamentalRead(score=max(0.0, min(100.0, score)), reasons=reasons, warnings=warnings)
