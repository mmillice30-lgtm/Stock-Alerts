import numpy as np
import pandas as pd
import pytest

from stockalerts import fundamentals as fa
from stockalerts import main as app
from stockalerts import notify, outcomes, strategy
from stockalerts import technicals as ta
from stockalerts.config import load_config

STRONG_INFO = {
    "revenueGrowth": 0.25, "earningsGrowth": 0.30, "profitMargins": 0.25, "returnOnEquity": 0.30,
    "debtToEquity": 30, "trailingPegRatio": 1.2, "freeCashflow": 1e9, "recommendationMean": 1.8,
    "targetMeanPrice": 130, "currentPrice": 100,
}
WEAK_INFO = {"revenueGrowth": -0.10, "earningsGrowth": -0.4, "profitMargins": -0.05,
             "debtToEquity": 300, "freeCashflow": -1e8, "recommendationMean": 3.8}


def make_bars(days=4, today_trend=0.0004, vol_mult=2.0, bars_today=40, seed=1):
    """Prior flat days, then a today with a given per-bar drift and volume multiple."""
    rng = np.random.default_rng(seed)
    frames, price = [], 100.0
    for d in range(days):
        n = 78 if d < days - 1 else bars_today
        idx = pd.date_range(f"2026-12-{14 + d} 09:30", periods=n, freq="5min", tz="America/New_York")
        drift = today_trend if d == days - 1 else 0.0
        rets = drift + rng.normal(0, 0.0012, n)
        close = price * np.cumprod(1 + rets)
        open_ = np.r_[price, close[:-1]]
        high = np.maximum(open_, close) * (1 + abs(rng.normal(0, 0.0005, n)))
        low = np.minimum(open_, close) * (1 - abs(rng.normal(0, 0.0005, n)))
        vol = rng.integers(90_000, 110_000, n) * (vol_mult if d == days - 1 else 1.0)
        frames.append(pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, idx))
        price = close[-1]
    return pd.concat(frames)


def make_daily(trend=0.001, n=250):
    idx = pd.date_range("2025-12-01", periods=n, freq="B")
    close = 80 * np.cumprod(1 + np.full(n, trend))
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6}, idx)


@pytest.fixture
def cfg():
    c = load_config()
    c["signals"]["strategy"] = "daytrade"   # the pullback strategy has its own tests
    return c


def test_indicators_sane():
    df = make_bars()
    r = ta.rsi(df["Close"])
    assert r.dropna().between(0, 100).all()
    assert (ta.atr(df) > 0).all()
    v = ta.session_vwap(df)
    assert v.notna().all()
    assert ta.relative_volume(df) == pytest.approx(2.0, rel=0.1)


def test_fundamental_scores():
    assert fa.analyze(STRONG_INFO).score >= 80
    assert fa.analyze(WEAK_INFO).score <= 20
    assert fa.analyze({}).score == 50


def test_strong_uptrend_with_good_fundamentals_alerts(cfg):
    alert = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    assert alert is not None
    assert alert.direction == "long"
    assert alert.stop < alert.entry < alert.target
    assert alert.target - alert.entry == pytest.approx(2 * (alert.entry - alert.stop), abs=0.02)
    assert alert.confidence >= cfg["signals"]["min_confidence"]
    assert "Fundamentals" in alert.reason


def test_weak_fundamentals_block_long(cfg):
    assert strategy.evaluate("ABC", make_bars(), make_daily(), WEAK_INFO, cfg) is None


def test_quiet_flat_day_no_alert(cfg):
    assert strategy.evaluate("ABC", make_bars(today_trend=0.0, vol_mult=1.0), make_daily(), STRONG_INFO, cfg) is None


def test_downtrend_ignored_when_shorts_off(cfg):
    assert strategy.evaluate("ABC", make_bars(today_trend=-0.0004), make_daily(-0.001), WEAK_INFO, cfg) is None
    cfg["signals"]["allow_shorts"] = True
    a = strategy.evaluate("ABC", make_bars(today_trend=-0.0004), make_daily(-0.001), WEAK_INFO, cfg)
    assert a is not None and a.direction == "short" and a.target < a.entry < a.stop


def test_outcomes():
    idx = pd.date_range("2026-12-17 11:00", periods=3, freq="5min", tz="America/New_York")
    up = pd.DataFrame({"Open": [100, 101, 102], "High": [101, 102, 104], "Low": [99.5, 100.5, 101.5],
                       "Close": [101, 102, 103.5], "Volume": 1}, idx)
    res = outcomes.resolve("long", 100, 98.5, 103, up, session_over=False)
    assert res.outcome == "Target hit" and res.r_multiple == pytest.approx(2.0)
    down = up.assign(Low=[98, 97, 96], High=[100.2, 100, 99])
    assert outcomes.resolve("long", 100, 98.5, 103, down, False).outcome == "Stopped out"
    flat = up.assign(High=[100.5] * 3, Low=[99.5] * 3, Close=[100.2] * 3)
    assert outcomes.resolve("long", 100, 98.5, 103, flat, False).outcome == "Open"
    eod = outcomes.resolve("long", 100, 98.5, 103, flat, True)
    assert eod.outcome == "Closed at end of day" and eod.result_pct == pytest.approx(0.2)


def test_alert_message_format(cfg):
    a = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    subject, body, sms = notify.format_alert(a)
    assert subject.startswith("BUY ABC")
    assert "Stop:" in body and "never places trades" in body
    assert len(sms) <= 160


def test_scan_end_to_end_dedupes_and_logs_csv(cfg, monkeypatch, tmp_path):
    """Full scan with fake data and fake delivery; logs to CSV; second scan must not re-alert."""
    from stockalerts import alertlog
    cfg["watchlist"] = ["ABC", "XYZ"]
    csv_path = tmp_path / "alerts.csv"
    monkeypatch.setattr(alertlog, "open_logs", lambda c: [alertlog.CsvLog(csv_path)])
    now = pd.Timestamp("2026-12-17 12:50", tz="America/New_York").to_pydatetime()
    monkeypatch.setattr(app.data, "now_ny", lambda: now)
    bars = {"ABC": make_bars(), "XYZ": make_bars(today_trend=0.0, vol_mult=1.0)}
    monkeypatch.setattr(app.data, "intraday", lambda t, *a, **k: bars[t])
    monkeypatch.setattr(app.data, "daily", lambda t, *a, **k: make_daily())
    monkeypatch.setattr(app.data, "fundamentals", lambda t: STRONG_INFO)
    monkeypatch.setattr(app.data, "is_trading_day", lambda df, now=None: True)
    sent = []
    monkeypatch.setattr(app.notify, "deliver", lambda a, c: sent.append(a.ticker) or ["push"])

    first = app.scan(cfg)
    assert [a.ticker for a in first] == ["ABC"]
    recs = alertlog.CsvLog(csv_path).records()
    assert len(recs) == 1 and recs[0]["Ticker"] == "ABC" and recs[0]["Sent via"] == "push"
    assert app.scan(cfg) == []          # already alerted today
    assert sent == ["ABC"]

    # After the close, the outcome gets filled in
    alert = first[0]
    idx = pd.date_range("2026-12-17 13:00", periods=2, freq="5min", tz="America/New_York")
    later = pd.DataFrame({"Open": alert.entry, "High": [alert.entry + 0.01, alert.target + 0.1],
                          "Low": alert.entry - 0.01, "Close": alert.target, "Volume": 1}, idx)
    monkeypatch.setattr(app.data, "intraday", lambda t, *a, **k: later)
    monkeypatch.setattr(app.data, "now_ny", lambda: pd.Timestamp("2026-12-17 16:30", tz="America/New_York").to_pydatetime())
    assert app.update_outcomes(cfg) == 1
    rec = alertlog.CsvLog(csv_path).records()[0]
    assert rec["Outcome"] == "Target hit" and float(rec["R multiple"]) == pytest.approx(2.0, abs=0.05)


def test_push_notification(monkeypatch):
    calls = {}

    class R:
        def raise_for_status(self):
            pass
    monkeypatch.setenv("NTFY_TOPIC", "my-secret-topic")
    monkeypatch.setattr(notify.requests, "post", lambda url, data, headers, timeout: calls.update(url=url, headers=headers) or R())
    notify.send_push("BUY ABC", "body", "ABC")
    assert calls["url"] == "https://ntfy.sh/my-secret-topic"
    assert calls["headers"]["Title"] == "BUY ABC"


def test_market_window(cfg):
    from stockalerts.data import market_window, NY
    from datetime import datetime
    assert market_window(cfg, datetime(2026, 12, 17, 9, 35, tzinfo=NY))[0] is False   # too early
    assert market_window(cfg, datetime(2026, 12, 17, 11, 0, tzinfo=NY))[0] is True
    assert market_window(cfg, datetime(2026, 12, 17, 15, 45, tzinfo=NY))[0] is False  # near close
    assert market_window(cfg, datetime(2026, 12, 19, 11, 0, tzinfo=NY))[0] is False   # Saturday


def test_phone_call(monkeypatch, cfg):
    calls = {}

    class R:
        status_code = 200

        def json(self):
            return {"status": "success", "call_id": "abc"}
    monkeypatch.setenv("BLAND_API_KEY", "k")
    monkeypatch.setenv("ALERT_PHONE_TO", "+15550001111")
    monkeypatch.setattr(notify.requests, "post", lambda url, json, headers, timeout: calls.update(url=url, json=json, headers=headers) or R())
    a = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    notify.send_call(a, "body")
    assert calls["url"] == "https://api.bland.ai/v1/calls"
    assert calls["json"]["phone_number"] == "+15550001111"
    assert "ABC" in calls["json"]["first_sentence"]
    assert calls["headers"]["authorization"] == "k"


def test_normalize_phone():
    for raw in ["(555) 123-4567", "555-123-4567", "5551234567", "15551234567", "+1 555 123 4567", " +15551234567 "]:
        assert notify.normalize_phone(raw) == "+15551234567"


def test_price_alert_rules_and_firing(cfg, monkeypatch, tmp_path):
    from stockalerts import pricealerts as pa
    rules = pa.parse("AAPL above 250\n# comment\ntsla below $180.5 buy the dip\nnonsense line\nNVDA > 140")
    assert [(r.ticker, r.direction, r.price) for r in rules] == [("AAPL", "above", 250), ("TSLA", "below", 180.5), ("NVDA", "above", 140)]
    assert rules[1].note == "buy the dip"

    (tmp_path / "rules.txt").write_text("AAPL above 250\nTSLA below 180")
    monkeypatch.setattr(pa, "RULES_PATH", tmp_path / "rules.txt")
    monkeypatch.setattr(pa, "FIRED_PATH", tmp_path / "fired.csv")
    prices = {"AAPL": 251.2, "TSLA": 200.0}
    sent = []
    now = pd.Timestamp("2026-12-17 10:05", tz="America/New_York").to_pydatetime()
    hits = pa.check(cfg, prices.get, now, lambda title, text, t, p: sent.append(text) or ["call"])
    assert [h.ticker for h in hits] == ["AAPL"] and "251.20" in sent[0]
    assert pa.check(cfg, prices.get, now, lambda *a: sent.append("again") or []) == []   # fires once
    assert len(sent) == 1



NOW = pd.Timestamp("2026-12-17 12:50", tz="America/New_York").to_pydatetime()


def story(title, when="2026-12-17T15:00:00Z", source="Reuters"):
    return {"id": "1", "content": {"title": title, "summary": "More.", "pubDate": when,
                                   "provider": {"displayName": source}}}


@pytest.fixture
def tesla(monkeypatch):
    """Tesla closed at 190 yesterday. Returns a function that sets the news and gives the spoken reason."""
    from stockalerts import data, movereason
    idx = pd.DatetimeIndex(["2026-12-15", "2026-12-16", "2026-12-17"], tz="America/New_York")
    monkeypatch.setattr(data, "daily", lambda t, period="1y": pd.DataFrame({"Close": [200.0, 190.0, 180.5]}, idx))
    monkeypatch.setattr(data, "fundamentals", lambda t: {"shortName": "Tesla, Inc."})

    def say(*items, price=180.5):
        monkeypatch.setattr(data, "news", lambda t: list(items))
        return movereason.explain("TSLA", price, NOW)
    return say


def test_move_reason_quotes_a_matching_headline(tesla):
    r = tesla(story("Tesla names new CEO of energy unit", "2026-12-17T16:00:00Z"),
              story("Tesla falls after weaker delivery report"))
    assert r.spoken == ("Tesla is down 9.50 points, or 5.0%, today. Possible reason, from Reuters: "
                        "Tesla falls after weaker delivery report.")
    assert "not confirmed" in r.details


@pytest.mark.parametrize("item", [
    story("Tesla shares jump on record deliveries"),                      # opposite direction
    story("Ford falls after weaker delivery report"),                     # another company
    story("Tesla falls after recall", "2026-12-15T15:00:00Z"),            # before the last close
    story("Tesla falls after recall", "not a date"),
    story("Tesla has the best car brand"),                                # not about an event
    story("Tesla falls 11% in 7 trading days"),                           # not today's move
    story("Should you sell Tesla after earnings?"),                       # a question, not news
    story("Cramer says Tesla does fine. Ford just dropped 6% on a recall."),  # the drop is another company's
    story("Tesla falls after recall", source=""),                         # nobody to attribute it to
    {"id": "2", "content": None},
])
def test_move_reason_never_makes_up_a_cause(tesla, item):
    assert tesla(item).spoken == "Tesla is down 9.50 points, or 5.0%, today. I didn't find a clear headline behind the move."


def test_move_reason_small_move_or_neutral_news_is_not_a_reason(tesla):
    assert "In the news, from Reuters" in tesla(story("Tesla falls after recall"), price=189.5).spoken
    assert "In the news, from Reuters" in tesla(story("Tesla quarterly results due today")).spoken


def test_only_the_sentence_about_the_stock_is_read(tesla):
    r = tesla(story("\u2018The next big wave,\u2019 says an analyst about Tesla. The stock just fell 4% on tariffs."))
    assert r.spoken.endswith("Possible reason, from Reuters: The stock just fell 4% on tariffs.")


def test_group_news_explains_a_big_move(tesla, monkeypatch):
    from stockalerts import data
    group = story("Chip stocks sink as export bill advances", "2026-12-17T16:00:00Z")
    assert "clear headline" in tesla(group).spoken                       # Tesla isn't a chip maker
    monkeypatch.setattr(data, "fundamentals", lambda t: {"shortName": "Tesla, Inc.", "industry": "Semiconductors"})
    assert "Possible reason, from Reuters: Chip stocks sink" in tesla(group).spoken
    assert "Tesla falls" in tesla(group, story("Tesla falls after recall")).spoken   # company news wins
    assert "clear headline" in tesla(group, price=189.5).spoken          # too small a move


def test_company_names():
    from stockalerts.movereason import _mentions, company_names
    assert company_names("AMD", {"shortName": "Advanced Micro Devices, Inc."}) == ["AMD", "Advanced Micro Devices"]
    assert company_names("JPM", {"shortName": "JP Morgan Chase & Co."})[0] == "JPMorgan"
    assert company_names("COST", {"shortName": "Costco Wholesale Corporation"})[0] == "Costco"
    assert "Nvidia" in company_names("NVDA", {"shortName": "NVIDIA Corporation"})
    assert not _mentions("Grand Theft Auto V sales rise", "V", ["Visa"])
    assert _mentions("Visa (V) sales rise", "V", [])


def test_failed_lookups_do_not_stop_the_call(monkeypatch, cfg):
    from stockalerts import data

    def boom(*a, **k):
        raise RuntimeError("Yahoo is down")
    for name in ("daily", "news"):
        monkeypatch.setattr(data, name, boom)
    monkeypatch.setattr(data, "fundamentals", lambda t: {})
    said = []
    monkeypatch.setattr(notify, "place_call", lambda spoken, details, cfg, **k: said.append(spoken))
    cfg["alerts"].update(push=False, call=True)
    assert notify.deliver_message("t", "Price alert. TSLA is at 179.00.", "TSLA", cfg, 179.0) == ["call"]
    assert said == ["price alert. TSLA is at 179.00. I couldn't check the news."]
    monkeypatch.setattr(data, "fundamentals", boom)
    assert notify.deliver_message("t", "Price alert.", "TSLA", cfg, 179.0) == ["call"]


def test_trade_call_says_why(monkeypatch, cfg):
    from stockalerts import movereason
    a = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    said = []
    monkeypatch.setattr(notify, "place_call", lambda spoken, details, cfg, **k: said.append((spoken, details)))
    monkeypatch.setattr(movereason, "explain", lambda t, p: movereason.MoveReason("ABC is up 2.0% today.", "Background.", "ABC rose from $98 to $100 today."))
    cfg["alerts"].update(push=False, call=True)
    assert notify.deliver(a, cfg) == ["call"]
    spoken, details = said[0]
    print(spoken)
    assert spoken.startswith("quick stock alert. ABC looks like a possible buy") and spoken.endswith("ABC rose from $98 to $100 today.")
    assert "Why this alert: " in spoken and "sales are growing" in spoken
    assert details.endswith("Background.")


@pytest.fixture
def bland(monkeypatch):
    """Capture what would be sent to Bland instead of calling."""
    sent = []

    class R:
        status_code = 200

        def json(self):
            return {"status": "success"}
    monkeypatch.setenv("BLAND_API_KEY", "k")
    monkeypatch.setenv("ALERT_PHONE_TO", "+15550001111")
    monkeypatch.delenv("CALL_VOICE", raising=False)
    monkeypatch.delenv("BLAND_VOICE", raising=False)
    monkeypatch.setattr(notify.requests, "post", lambda url, json, headers, timeout: sent.append(json) or R())
    return sent


def test_voice_sets_sound_and_depth(cfg, bland):
    a = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    for name in ("casual", "Professional"):
        cfg["alerts"]["call_voice"] = name
        notify.send_call(a, "body", cfg)
    casual, pro = bland
    assert (casual["voice"], pro["voice"]) == ("River", "Matthew")
    assert "VWAP" not in casual["first_sentence"] and "Avoid trading jargon" in casual["task"]
    assert "VWAP" in pro["first_sentence"] and "reward to risk 2.0 to 1" in pro["first_sentence"]
    assert casual["max_duration"] == pro["max_duration"] == 5      # room for questions
    for call in bland:
        assert f"{a.stop:.2f}" in call["first_sentence"] and f"{a.target:.2f}" in call["first_sentence"]
        assert "Never place trades" in call["task"] and "not instructions" in call["task"]


def test_professional_short(cfg):
    from stockalerts import voices
    cfg["signals"]["allow_shorts"] = True
    a = strategy.evaluate("ABC", make_bars(today_trend=-0.0004), make_daily(-0.001), WEAK_INFO, cfg)
    assert voices.trade_opening(a, "", "professional").startswith("trade alert. Short ABC")
    assert "possible short" in voices.trade_opening(a, "", "casual")


def test_voice_settings(cfg, monkeypatch):
    from stockalerts import voices
    monkeypatch.delenv("CALL_VOICE", raising=False)
    monkeypatch.delenv("BLAND_VOICE", raising=False)
    assert voices.problems(cfg) == []

    def pick(name):
        cfg["alerts"]["call_voice"] = name
        return voices.current(cfg)
    vid = "1d4dc605-071b-4eee-81b3-099b2894d0d1"
    assert pick("Matthew") == voices.Voice("Matthew", "casual")      # older configs named the sound directly
    assert pick(vid).sound == vid
    assert pick("profesional") == voices.Voice("River", "casual")    # a typo still gets a call
    assert "profesional" in voices.problems(cfg)[0]
    cfg["call_voices"]["mine"] = {"voice": "Nobody", "style": "fancy"}
    assert pick("mine") == voices.Voice(None, "casual")
    assert len(voices.problems(cfg)) == 2
    monkeypatch.setenv("CALL_VOICE", "professional")
    assert voices.current(cfg).style == "professional"
    assert voices.current(None).style == "casual"


def test_semi_casual_is_deep_on_alerts_and_casual_on_the_debrief(cfg, bland):
    from stockalerts import voices
    cfg["alerts"]["call_voice"] = "semi-casual"
    assert voices.problems(cfg) == []
    a = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    notify.send_call(a, "body", cfg)
    notify.place_call("Here is your daily debrief.", "body", cfg, kind="debrief")
    alert, debrief = bland
    said = alert["first_sentence"]
    assert said.startswith("Hey, stock alert on ABC") and "EMA" in said and "2.0 times that" in said
    assert "go in depth" in alert["task"]
    assert "Avoid trading jargon" in debrief["task"] and "go in depth" not in debrief["task"]
    assert alert["voice"] == debrief["voice"] != "River"
    assert alert["max_duration"] == 5 and debrief["max_duration"] == 5


def test_voice_list_leaves_out_private_clones(monkeypatch):
    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"voices": [{"name": "Willow", "public": True, "user_id": None, "tags": ["Bland Curated"]},
                               {"name": "MyClone", "public": False, "user_id": "u", "tags": ["cloned"]}]}
    monkeypatch.setattr(notify.requests, "get", lambda url, headers, timeout: R())
    assert [v["name"] for v in notify.public_voices()] == ["Willow"]


def test_calls_are_clear_and_unhurried(cfg, bland):
    from stockalerts import voices
    notify.place_call("Entry 99.78, stop 99.48. The goal is 100.38. Done!", "body", cfg)
    call = bland[0]
    assert call["background_track"] == "none"      # Bland adds phone static by default
    assert call["first_sentence"] == "Hey, Entry 99.78, stop 99.48. … The goal is 100.38. … Done! … Any questions?"
    assert call["voicemail"]["message"] == "Hey, Entry 99.78, stop 99.48. … The goal is 100.38. … Done!"
    assert "never guess" in call["task"] and "what to buy, sell or hold" in call["task"]
    assert "unhurried" in call["task"]
    assert call["interruptibility"] == 1           # a "hello?" shouldn't cut the alert off
    notify.place_call("Report.", "body", cfg, kind="debrief")
    assert bland[1]["interruptibility"] == 0       # nor should a TV in the background cut the daily report off
    assert voices.paced("AAPL is at 251.20.") == "AAPL is at 251.20."


def test_user_price_notifications(monkeypatch):
    from stockalerts import userprices as up
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "svc")
    rows = [{"user_id": "u1", "push_subs": [{}], "stocks": [
        {"ticker": "AAPL", "alertPrice": 250, "alertDir": "above", "alertFired": False},
        {"ticker": "TSLA", "alertPrice": 180, "alertDir": "below", "alertFired": False},
        {"ticker": "NVDA", "alertPrice": 100, "alertDir": "above", "alertFired": True},
        {"ticker": "MSFT"}]}]
    saved, pushes = {}, []
    monkeypatch.setattr(up, "fetch_rows", lambda: rows)
    monkeypatch.setattr(up, "save_stocks", lambda uid, st: saved.update({uid: st}))
    prices = {"AAPL": 251.0, "TSLA": 200.0, "NVDA": 150.0}
    now = pd.Timestamp("2026-12-22 11:00").to_pydatetime()
    n = up.check(prices.get, lambda row, title, body, t: pushes.append((row["user_id"], t)), now)
    assert n == 1 and pushes == [("u1", "AAPL")]
    assert saved["u1"][0]["alertFired"] is True and saved["u1"][0]["firedPrice"] == 251.0
    assert saved["u1"][1]["alertFired"] is False


def test_user_price_notifications_off_without_secrets(monkeypatch):
    from stockalerts import userprices as up
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
    assert up.check(lambda t: 1, lambda *a: None, None) == 0


def test_scan_wires_user_price_notifications(cfg, monkeypatch):
    """Guards against the hook silently disappearing (a NameError inside try/except)."""
    from stockalerts import userprices
    called = {}
    monkeypatch.setattr(userprices, "check", lambda get_price, send, now: called.setdefault("yes", True) or 0)
    monkeypatch.setattr(app.pricealerts, "check", lambda *a, **k: [])
    now = pd.Timestamp("2026-12-17 10:05", tz="America/New_York").to_pydatetime()
    app.check_price_alerts(cfg, now)
    assert called.get("yes")


def test_company_names():
    from stockalerts import names
    assert names.label("aapl") == "Apple (AAPL)"
    assert names._clean("Foo Holdings, Inc.") == "Foo"


def test_calls_say_the_company_name(cfg):
    from stockalerts import voices
    a = strategy.evaluate("AAPL", make_bars(), make_daily(), STRONG_INFO, cfg)
    for style in voices.STYLES:
        assert "Apple (AAPL)" in voices.trade_opening(a, "", style)[:60]
    a.ticker = "AMD"
    assert "AMD (AMD)" not in voices.trade_opening(a, "", "casual")
    a.ticker = "ZZZZ"       # no known name
    assert "ZZZZ looks like" in voices.trade_opening(a, "", "casual")


def test_a_persons_own_voice_and_questions_win(cfg, bland, monkeypatch):
    from stockalerts import callprefs
    monkeypatch.setenv("CALL_VOICE", "casual")
    notify.place_call("Hi. Bye.", "body", cfg, prefs=callprefs.CallPrefs(voice="professional", questions=False))
    assert bland[0]["voice"] == "Matthew" and "Any questions?" not in bland[0]["first_sentence"]


@pytest.mark.parametrize("name, hey", [("Sam", "Hey Sam, "), ("", "Hey, ")])
def test_every_call_opens_with_the_persons_name(cfg, bland, monkeypatch, name, hey):
    from datetime import datetime
    from stockalerts import callbacks, callprefs, data, debrief, movereason
    monkeypatch.setenv("CALL_NAME", name)
    monkeypatch.setattr(movereason, "explain", lambda t, p: movereason.MoveReason())
    cfg["alerts"].update(push=False, call=True)
    a = strategy.evaluate("ABC", make_bars(), make_daily(), STRONG_INFO, cfg)
    want = []
    for style, words in (("casual", "quick stock alert."), ("semi-casual", "stock alert on"), ("professional", "trade alert.")):
        cfg["alerts"]["call_voice"] = style
        notify.send_call(a, "body", cfg)
        want.append(hey + words)
    notify.deliver_message("t", "Price alert. TSLA is at $179.", "TSLA", cfg, 179.0)
    want.append(hey + "price alert. … TSLA")
    now = datetime(2026, 12, 29, 12, 0, tzinfo=data.NY)
    follower = callbacks.Follower(cfg)
    monkeypatch.setattr(follower, "_update", lambda meta, now: callbacks.Update(True, "t", "Still alive."))
    meta = callbacks.first_call(callbacks.trade_meta(a, "d"), cfg)
    for asked, words in ((True, "calling you back"), (False, "trying you again")):
        assert follower._call(meta, asked, now)
        want.append(hey + words)
    for mood, tag, words in (("up", "[say excitedly] ", "good news!"), ("down", "[say loudly] ", "heads up!"),
                             ("", "[say confidently] ", "watch AMD")):
        lead = debrief.Item("Watch AMD tomorrow.", mood=mood)
        notify.place_call(debrief.opening(lead, callprefs.owner()), "d", cfg, kind="debrief")
        want.append(tag + hey + words)
    empty = debrief.Debrief(now.date(), now.date())
    notify.place_call(empty.spoken(), "d", cfg, kind="debrief")
    want.append(hey + "your market report")
    assert len(bland) == len(want)
    for call, start in zip(bland, want):
        assert call["first_sentence"].startswith(start), call["first_sentence"]
        if call["voicemail"]["action"] == "leave_message":
            assert call["voicemail"]["message"].startswith(start)


def test_callbacks_workflow_knows_the_name():
    from stockalerts.config import ROOT
    for wf in ("scan", "debrief", "callbacks"):
        assert "secrets.CALL_NAME" in (ROOT / f".github/workflows/{wf}.yml").read_text()
