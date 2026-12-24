"""Work out how an alert played out from the bars after it fired."""
from dataclasses import dataclass

import pandas as pd


@dataclass
class Outcome:
    outcome: str        # "Target hit", "Stopped out", "Closed at end of day", "Closed after 10 days" or "Open"
    exit_price: float
    result_pct: float
    r_multiple: float
    closed_at: str


def resolve(direction: str, entry: float, stop: float, target: float,
            bars_after: pd.DataFrame, session_over: bool, time_up: str = "Closed at end of day") -> Outcome:
    """Walk bars after the alert. If a bar touches both stop and target, assume the stop (conservative)."""
    risk = abs(entry - stop) or 1e-9
    sign = 1 if direction == "long" else -1

    def make(label, price, ts):
        pct = sign * (price / entry - 1) * 100
        r = sign * (price - entry) / risk
        return Outcome(label, float(price), pct, r, ts.strftime("%Y-%m-%d %H:%M") if ts is not None else "")

    for ts, bar in bars_after.iterrows():
        hit_stop = bar["Low"] <= stop if direction == "long" else bar["High"] >= stop
        hit_target = bar["High"] >= target if direction == "long" else bar["Low"] <= target
        if hit_stop:
            return make("Stopped out", stop, ts)
        if hit_target:
            return make("Target hit", target, ts)

    if session_over and not bars_after.empty:
        return make(time_up, float(bars_after["Close"].iloc[-1]), bars_after.index[-1])
    return Outcome("Open", float("nan"), 0.0, 0.0, "")
