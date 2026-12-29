from datetime import date

import pandas as pd

from stockalerts import userstyle
from stockalerts.strategy import Alert


def _alert(t):
    return Alert(time="", ticker=t, direction="long", setup="", entry=100, stop=98, target=104,
                 confidence=70, technical_score=70, fundamental_score=70, rel_volume=1.5, rsi=60, reason="")


ROWS = [
    {"user_id": "d", "push_subs": [{}], "style": "day", "stocks": [{"ticker": "AAPL"}, {"ticker": "NVDA"}]},
    {"user_id": "l", "push_subs": [{}], "style": "long", "stocks": [{"ticker": "AAPL"}]},
]


def test_day_traders_get_alerts_and_big_moves_long_term_get_nothing_intraday():
    moves = {"AAPL": (100.0, 101.0), "NVDA": (100.0, 95.5)}
    pushes, updates = userstyle.intraday_pushes(ROWS, [_alert("AAPL")], moves.get, "2026-12-23", 3.0)
    people = {p[0]["user_id"] for p in pushes}
    assert people == {"d"}
    titles = [p[1] for p in pushes]
    assert any("possible buy" in t for t in titles) and any("down 4.5%" in t for t in titles)
    assert updates["d"][1]["moveDay"] == "2026-12-23"


def test_big_move_only_once_a_day():
    rows = [{"user_id": "d", "push_subs": [{}], "style": "day", "stocks": [{"ticker": "NVDA", "moveDay": "2026-12-23"}]}]
    pushes, _ = userstyle.intraday_pushes(rows, [], lambda t: (100.0, 90.0), "2026-12-23")
    assert pushes == []


def test_overview_depends_on_style():
    idx = pd.date_range(end="2026-12-23", periods=60, freq="D")
    bars = pd.DataFrame({"Open": 100.0, "High": 106.0, "Low": 99.0, "Close": [100.0] * 59 + [105.0]}, index=idx)
    day = userstyle.overview(ROWS[0], lambda t: bars, date(2026, 12, 23))
    long = userstyle.overview(ROWS[1], lambda t: bars, date(2026, 12, 23))
    assert "high 106.00" in day[1] and "+5.0%" in day[1]
    assert "past month" in long[1] and "trend is up" in long[1]


def test_unset_style_counts_as_long_term():
    assert userstyle.style_of({}) == "long"
