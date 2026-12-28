"""The easy-to-follow voices never say points or percentages; the in-depth ones say both."""
import pytest

from stockalerts import callbacks, debrief, movereason, notify, strategy, voices, wording
from stockalerts.config import load_config
from tests.test_app import STRONG_INFO, make_bars, make_daily
from tests.test_callbacks import ALERT, START, bars as minute_bars, call
from tests.test_debrief import DAILY, bars, make

HEADLINE = movereason.Headline("Nvidia falls 8% on tariffs", "Reuters", "", True)


@pytest.fixture
def placed(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "place_call", lambda spoken, details, *a, **k: out.append((spoken, details)))
    return out


def config(voice, **alerts):
    cfg = load_config()
    cfg["alerts"].update(call_voice=voice, push=False, call=True, **alerts)
    return cfg


@pytest.mark.parametrize("price, said", [(130, "$130"), (130.5, "$130.50"), (99.999, "$100"), (100.25, "$100.25")])
def test_dollars(price, said):
    assert wording.dollars(price) == said


def test_a_move_in_both_wordings():
    assert wording.moved(130, 120, wording.PLAIN) == "fell from $130 to $120"
    assert wording.moved(130, 120, wording.FULL) == "fell 10.00 points, or 7.7%, from 130.00 to 120.00"
    assert wording.moved(120, 120.01, wording.PLAIN) == "was flat at $120.01"


@pytest.mark.parametrize("voice, full", [("casual", False), ("semi-casual", True), ("professional", True)])
def test_alert_calls(placed, voice, full):
    cfg = config(voice)
    alert = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    notify.send_call(alert, "body", cfg, movereason.describe("Nvidia", 130, 120, HEADLINE, True))
    spoken = placed[0][0]
    if full:
        assert "down 10.00 points, or 7.7%, today" in spoken and "falls 8%" in spoken and "points" in spoken.split("Nvidia")[0]
    else:
        assert "Nvidia fell from $130 to $120 today. Reuters has a story that may explain it." in spoken
        assert not wording.NUMBERS.search(spoken)


@pytest.mark.parametrize("fact", ["revenue growing 20%", "earnings growing 15%", "25% profit margin", "ROE 30%",
                                  "16% upside to analyst target", "reasonable valuation (PEG 1.2)", "low debt"])
def test_plain_signals_have_no_percentages(fact):
    said = movereason.plain_signals(f"Dip: closed 9% above its 200-day average, 4.1% lower over 5 days. Fundamentals: {fact}.")
    assert "dropped over the past five days" in said and "on the company side, " in said
    assert not wording.NUMBERS.search(said) and "(" not in said


@pytest.mark.parametrize("voice, words", [("casual", "at $99, down from $100 when the alert went out"),
                                          ("professional", "at 99.00, down 1.00 points, or 1.0%, since the alert")])
def test_callbacks(voice, words):
    up = callbacks.update(callbacks.trade_meta(ALERT, "d"), minute_bars(99), START, config(voice))
    assert words in up.spoken and "down 1.0% since the alert" in up.text
    assert bool(wording.NUMBERS.search(up.spoken)) == (voice == "professional")


@pytest.mark.parametrize("line, result", [
    ("The goal is $103.", "heard"), ("The goal is 103.00.", "heard"), ("It is at $103.50 now", "cut off"),
    ("It is at $1,103", "cut off"), ("The goal", "cut off")])
def test_a_round_dollar_price_counts_as_heard(line, result):
    assert callbacks.judge(call(("assistant", line)), config("casual")).result == result


def report(**kw):
    cfg = config("casual")
    cfg["watchlist"] = ["UPP", "DWN", "FLT"]
    rule = type("Rule", (), {"ticker": "DWN", "price": 95.0, "direction": "below", "key": "k"})
    records = [{"Time (ET)": "2026-12-22 10:00", "Ticker": "UPP", "Entry": 100, "Outcome": "Target hit", "Result %": 3.0}]
    return make(cfg, rules=[rule], records=records, reason_for=lambda t, c: "Possible reason, from Reuters: Stock moves 5%", **kw)


@pytest.mark.parametrize("daily", [
    DAILY,
    {**DAILY, "SPY": bars(-0.03)},                                          # the whole market leads
    {**DAILY, "UPP": bars(0.0), "DWN": bars(0.0)},                          # calm day
    {**DAILY, "UPP": bars(0.02), "DWN": bars(0.02), "FLT": bars(0.02)},     # the list's average leads
])
def test_daily_report(daily):
    d = report(daily=daily)
    for recap in (False, True):
        assert not wording.NUMBERS.search(d.spoken(recap, how=wording.PLAIN))
    assert not wording.NUMBERS.search(d.details(how=wording.PLAIN))
    assert "points" not in d.text()     # notifications and the web app stay as they were


def test_daily_report_moves():
    d = report()
    assert "UPP rose from $100 to $105 today" in d.spoken(how=wording.PLAIN)
    assert "points, or 5.0%, from" in d.spoken(how=wording.FULL)
    assert "UPP (UPP): rose 5.00 points" in d.details(how=wording.FULL)
    calm = make(config("casual") | {"watchlist": ["FLT", "SML"]}, daily={**DAILY, "SML": bars(0.01)})
    assert "watch SML tomorrow. It rose from $100 to $101 today" in calm.spoken(how=wording.PLAIN)
    assert "It rose 1.00 points, or 1.0%, from 100.00 to 101.00 today" in calm.spoken(how=wording.FULL)


@pytest.mark.parametrize("voice, plain", [("casual", True), ("semi-casual", True), ("professional", False)])
def test_daily_call_follows_the_voice(voice, plain):
    v = voices.current(config(voice), "debrief")
    assert (v.wording == wording.PLAIN) == plain
    assert ("Never say points" in v.instructions) == plain and ("give both the points" in v.instructions) != plain
