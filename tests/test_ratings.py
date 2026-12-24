from datetime import date

import numpy as np
import pandas as pd
import pytest

from stockalerts import analysts, ratings


def prices(vols, days=300):
    idx = pd.bdate_range(end="2026-12-24", periods=days)
    rng = np.random.default_rng(0)
    shock = rng.normal(0, 1, (days, 1))
    close = pd.DataFrame(100 * np.exp(np.cumsum(shock * np.array(vols), axis=0)), idx, [f"S{i}" for i in range(len(vols))])
    return close, close * (1 + np.array(vols)), close * (1 - np.array(vols)), close * 0 + 1e6


def test_jumpy_stocks_rate_high_for_day_and_steady_ones_for_long():
    s = ratings.score(*prices([.005, .01, .02, .04]))
    assert s["day"].tolist() == [0, 33, 67, 100]
    assert s["long"].idxmax() == "S0" and s["long"].min() == 0 and s["long"].max() == 100


def test_new_listings_are_not_rated():
    close, high, low, volume = prices([.01, .02, .03])
    close.iloc[:200, 1] = np.nan
    assert list(ratings.score(close, high, low, volume).index) == ["S0", "S2"]


ROWS = pd.DataFrame(
    [("Big Bank", "Buy", "Hold", "up", 120.0, 100.0), ("Small Shop", "Neutral", "Neutral", "main", 90.0, 95.0),
     ("Third Co", "Sell", "", "init", 60.0, 0.0), ("Big Bank", "Hold", "Hold", "reit", 100.0, 100.0),
     ("Old Firm", "Buy", "", "init", 500.0, 0.0)],
    columns=["Firm", "ToGrade", "FromGrade", "Action", "currentPriceTarget", "priorPriceTarget"],
    index=pd.to_datetime(["2026-12-22 14:00", "2026-12-21 14:00", "2026-12-18 14:00", "2026-11-02 14:00", "2024-01-05 14:00"]))


@pytest.fixture(autouse=True)
def table(monkeypatch):
    monkeypatch.setattr(analysts, "_cache", {"ABC": ROWS, "NONE": pd.DataFrame()})


def test_recent_changes():
    got = analysts.recent_changes("ABC", date(2026, 12, 18))
    assert [(c.firm, c.action) for c in got] == [("Big Bank", "upgrade"), ("Small Shop", "target"), ("Third Co", "start")]
    assert got[0].day == date(2026, 12, 22) and got[0].old_rating == "Hold" and got[0].new_target == 120
    assert got[2].old_target is None
    assert analysts.recent_changes("ABC", date(2026, 11, 1))[-1].action == "keep"
    assert analysts.recent_changes("NONE", date(2026, 1, 1)) == []


def test_summary_counts_each_firms_latest_word_from_the_past_year():
    s = analysts.summary("ABC", 100, date(2026, 12, 24))
    assert s == {"buy": 1, "hold": 1, "sell": 1, "up": 1, "down": 0, "target": 90.0, "upside": -10}
    assert "target" not in analysts.summary("ABC", 100, date(2026, 12, 24), last_split=date(2026, 12, 20))
    assert analysts.summary("NONE", 100, date(2026, 12, 24)) is None
