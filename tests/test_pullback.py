import numpy as np
import pandas as pd
import pytest

from stockalerts import alertlog, notify, pullback, voices
from stockalerts import main as app
from stockalerts.config import load_config

INFO = {"revenueGrowth": 0.25, "profitMargins": 0.25, "returnOnEquity": 0.30}
NOW = pd.Timestamp("2026-12-17 09:50", tz="America/New_York")


def make_daily(last_days, trend=0.001):
    """A long steady trend, then the given daily returns, ending the day before NOW."""
    idx = pd.bdate_range(end="2026-12-16", periods=250, tz="America/New_York")
    rets = np.r_[np.full(250 - len(last_days), trend), last_days]
    close = 100 * np.cumprod(1 + rets)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6}, idx)


DIP = make_daily([-0.01, -0.012, -0.015])


@pytest.fixture
def cfg():
    return load_config()


def check(daily, cfg, info=INFO, price=None):
    price = price or float(daily["Close"].iloc[-1])
    return pullback.evaluate("ABC", price, daily, info, cfg, NOW.replace(tzinfo=None))


def test_dip_in_uptrend_alerts(cfg):
    a = check(DIP, cfg)
    risk, reward = a.entry - a.stop, a.target - a.entry
    assert a.direction == "long" and reward / risk == pytest.approx(1.5 / 2.5, abs=0.01)
    assert a.confidence == cfg["signals"]["pullback"]["past_win_rate"]


def test_no_alert_without_dip_uptrend_or_sound_company(cfg):
    assert check(make_daily([0.001]), cfg) is None
    assert check(make_daily([-0.01, -0.012, -0.015], trend=-0.001), cfg) is None
    assert check(DIP, cfg, info={"revenueGrowth": -0.1, "profitMargins": -0.1}) is None


def test_todays_unfinished_bar_is_ignored(cfg):
    today = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
                         [pd.Timestamp("2026-12-17", tz="America/New_York")])
    price = float(DIP["Close"].iloc[-1])
    assert check(pd.concat([DIP, today]), cfg, price=price) == check(DIP, cfg, price=price)


def test_messages_call_it_a_past_win_rate(cfg):
    a = check(DIP, cfg)
    subject, body, sms = notify.format_alert(a)
    assert "60% won in past tests" in subject and "up to 10 trading days" in body and len(sms) <= 160
    assert "confidence" not in (subject + body + sms).lower()
    for style in ("casual", "semi-casual", "professional"):
        said = voices.trade_opening(a, "", style)
        assert "60 out of 100 trades like this made money" in said and "score" not in said.lower()


def run_scan_and_outcomes(cfg, monkeypatch, tmp_path):
    logs = [alertlog.CsvLog(tmp_path / "alerts.csv")]
    cfg["watchlist"] = ["ABC"]
    price = float(DIP["Close"].iloc[-1])
    clock = {"now": NOW}
    quiet = {"Open": price, "High": price * 1.001, "Low": price * 0.999, "Close": price, "Volume": 1}
    monkeypatch.setattr(alertlog, "open_logs", lambda c: logs)
    monkeypatch.setattr(app.data, "now_ny", lambda: clock["now"].to_pydatetime())
    monkeypatch.setattr(app.data, "daily", lambda t, *a, **k: DIP)
    monkeypatch.setattr(app.data, "fundamentals", lambda t: INFO)
    monkeypatch.setattr(app.notify, "deliver", lambda a, c: ["push"])
    monkeypatch.setattr(app, "check_price_alerts", lambda *a: [])

    def bars(days):
        idx = [d + pd.Timedelta(hours=h) for d in pd.bdate_range("2026-12-17", periods=days, tz=NOW.tz) for h in (9.75, 15)]
        monkeypatch.setattr(app.data, "intraday", lambda t, *a, **k: pd.DataFrame(quiet, idx))
        clock["now"] = idx[-1] + pd.Timedelta(minutes=5)
        return idx
    return logs[0], bars, clock


def test_trade_runs_ten_days_and_is_not_repeated(cfg, monkeypatch, tmp_path):
    log, bars, clock = run_scan_and_outcomes(cfg, monkeypatch, tmp_path)
    bars(1)
    assert len(app.scan(cfg)) == 1
    bars(2)
    assert app.scan(cfg) == []                  # still holding, so no second alert for the same dip
    bars(9)
    clock["now"] += pd.Timedelta(hours=2)
    assert app.update_outcomes(cfg) == 0
    bars(10)
    assert app.update_outcomes(cfg) == 0        # day 10 isn't over yet
    clock["now"] += pd.Timedelta(hours=2)
    assert app.update_outcomes(cfg) == 1
    assert log.records()[0]["Outcome"] == "Closed after 10 days"
    assert alertlog.open_pullbacks([log]) == set()
