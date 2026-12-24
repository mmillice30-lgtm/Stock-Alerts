from datetime import date, datetime, time, timedelta, timezone

import pandas as pd
import pytest

from stockalerts import data, debrief, notify
from stockalerts import main as app
from stockalerts import pricealerts as pa
from stockalerts.config import load_config

DAY = date(2026, 12, 22)


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    monkeypatch.setattr(debrief, "LATEST_PATH", tmp_path / "debrief.json")
    monkeypatch.setattr(debrief, "SENT_PATH", tmp_path / "sent.csv")
    c = load_config()
    c["watchlist"] = ["UPP", "DWN", "FLT"]
    c["debrief"].update(time="close", timezone="America/Denver", send_by=["push"], enabled=True)
    return c


def bars(change=0.0, vol=1.0, end=DAY, n=60):
    idx = pd.date_range(end=pd.Timestamp(end, tz="America/New_York"), periods=n, freq="B")
    close = [100 + (i % 2) * 0.1 for i in range(n - 1)]
    close.append(close[-1] * (1 + change))
    df = pd.DataFrame({"Open": close, "High": [c + 0.5 for c in close], "Low": [c - 0.5 for c in close],
                       "Close": close, "Volume": 1e6}, idx)
    df.iloc[-1, df.columns.get_loc("Volume")] = 1e6 * vol
    return df


DAILY = {"SPY": bars(0.01), "QQQ": bars(0.02), "DIA": bars(-0.005), "^VIX": bars(0.0) * 0.15,
         "UPP": bars(0.05, vol=2.5), "DWN": bars(-0.04), "FLT": bars(0.0)}


def make(cfg, day=DAY, daily=DAILY, **kw):
    args = dict(get_daily=daily.__getitem__, get_earnings=lambda t: [], get_events=lambda d: [], records=[], rules=[])
    return debrief.build(cfg, day, **{**args, **kw})


def et(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=data.NY)


@pytest.mark.parametrize("raw,want", [
    ("close", None), (None, None), ("4:30 PM", time(16, 30)), ("16:30", time(16, 30)), (990, time(16, 30)),
    ("6:30", time(18, 30)), ("7 pm", time(19, 0)), ("12:15 PM", time(12, 15)), ("8:00 AM", time(8, 0))])
def test_parse_time(raw, want):
    assert debrief.parse_time(raw) == want


@pytest.mark.parametrize("raw", ["later", "25:00", "13 PM", "4:75"])
def test_parse_time_rejects_nonsense(raw):
    with pytest.raises(ValueError):
        debrief.parse_time(raw)


def test_due_time(cfg):
    assert debrief.due_at(cfg, DAY) == et(2026, 12, 22, 16, 5)
    assert debrief.due_at(cfg, date(2026, 12, 24)) == et(2026, 12, 24, 13, 5)     # early close
    assert debrief.due_at(cfg, date(2026, 12, 25)) is None                        # holiday
    cfg["debrief"]["time"] = "6:30 PM"
    assert debrief.due_at(cfg, DAY) == et(2026, 12, 22, 20, 30)                   # Denver -> Eastern
    cfg["debrief"]["time"] = "8:00 AM"
    assert debrief.due_at(cfg, DAY) == et(2026, 12, 22, 16, 5)                    # never before the close
    cfg["debrief"]["time"] = "11:30 PM"
    assert debrief.due_at(cfg, DAY) == et(2026, 12, 22, 23, 0)


def test_content(cfg):
    records = [{"Time (ET)": "2026-12-22 11:00", "Ticker": "UPP", "Entry": "101", "Outcome": "Target hit", "Result %": "1.5"},
               {"Time (ET)": "2026-12-21 11:00", "Ticker": "OLD", "Entry": "50", "Outcome": "Stopped out", "Result %": "-1"}]
    events = [("CPI MM, SA", "US", datetime(2026, 12, 23, 13, 30, tzinfo=timezone.utc)),
              ("Core CPI YY, NSA", "US", datetime(2026, 12, 23, 13, 30, tzinfo=timezone.utc)),
              ("CPI YY", "GB", datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc))]
    d = make(cfg, records=records, get_events=lambda day: events, rules=pa.parse("FLT above 101\nFLT above 150"),
             get_earnings=lambda t: [date(2026, 12, 23)] if t == "DWN" else [],
             reason_for=lambda t, change: "It beat forecasts" if t == "UPP" else None)
    text = d.text()
    assert "S&P 500 rose 1.0%" in text and "Dow fell 0.5%" in text
    assert "UPP rose 5.0%" in text and "It beat forecasts" in text and "DWN fell 4.0%" in text
    assert "UPP alert at 101.00: target hit (+1.50%)" in text and "OLD" not in text
    assert "2.5x its normal volume" in text
    assert text.count("CPI") == 1 and "6:30 AM MT" in text
    assert "DWN is due to report earnings tomorrow" in text
    assert "your 101 price alert" in text and "150" not in text
    assert "price alert" not in str(d.public_json())      # personal items stay out of the public app
    assert "PREPARE FOR TOMORROW" in text


def test_short_days_and_holidays(cfg):
    wed = {t: bars(end=date(2026, 12, 23)) for t in DAILY}
    assert "Short day: the market closes early, at 11:00 AM MT" in make(cfg, date(2026, 12, 23), wed).text()
    thu = {t: bars(end=date(2026, 12, 24)) for t in DAILY}
    text = make(cfg, date(2026, 12, 24), thu).text()
    assert "closed until Monday, December 28" in text and "PREPARE FOR MONDAY" in text


def test_stale_prices_are_not_reported(cfg):
    old = {t: bars(0.05, end=date(2026, 12, 21)) for t in DAILY}
    with pytest.raises(RuntimeError):
        make(cfg, daily=old)


def test_missing_extras_do_not_stop_it(cfg):
    def boom(*a):
        raise OSError("down")
    assert "UPP rose" in make(cfg, get_earnings=boom, get_events=boom, reason_for=boom).text()


def test_sends_once_per_day_and_retries_after_failure(cfg, monkeypatch):
    now, out = [et(2026, 12, 22, 16, 0)], []
    monkeypatch.setattr(data, "now_ny", lambda: now[0])
    monkeypatch.setattr(app, "update_outcomes", lambda c: 0)
    monkeypatch.setattr(debrief, "build_live", lambda c, day: make(c, day))
    monkeypatch.setattr(notify, "send_push", lambda *a, **k: out.append(a))
    app.send_debrief(cfg)
    assert out == []                                       # not due yet
    now[0] += timedelta(minutes=6)

    def fail(*a, **k):
        raise OSError("ntfy down")
    with monkeypatch.context() as m:
        m.setattr(notify, "send_push", fail)
        with pytest.raises(RuntimeError):
            app.send_debrief(cfg)
    app.send_debrief(cfg)
    app.send_debrief(cfg)
    assert len(out) == 1 and debrief.LATEST_PATH.exists()


def test_wait(cfg, monkeypatch, tmp_path):
    slept = []
    monkeypatch.setattr(app.time, "sleep", slept.append)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setattr(data, "now_ny", lambda: et(2026, 12, 22, 15, 35))
    assert app.wait_for_debrief(cfg) and slept == [1800]
    monkeypatch.setattr(data, "now_ny", lambda: et(2026, 12, 22, 11, 20))
    assert not app.wait_for_debrief(cfg)
    assert (tmp_path / "out").read_text() == "due=true\ndue=false\n"


def test_push_length_limit(cfg):
    d = make(cfg)
    d.today += [debrief.Item("x" * 300)] * 30
    assert len(d.text().encode()) <= debrief.PUSH_LIMIT


def test_call_reads_the_debrief(cfg, monkeypatch):
    calls = []
    cfg["debrief"]["send_by"] = ["push", "call"]
    monkeypatch.setattr(notify, "send_push", lambda *a, **k: None)
    monkeypatch.setattr(notify, "place_call", lambda spoken, details, c, kind: calls.append((spoken, kind)))
    d = make(cfg)
    assert notify.deliver_debrief(d.title, d.text(), d.spoken(), cfg) == ["push", "call"]
    spoken, kind = calls[0]
    assert kind == "debrief" and "report for Tuesday" in spoken and "Dow fell 0.5%" in spoken


def test_reason_can_come_from_group_news(monkeypatch):
    monkeypatch.setattr(data, "now_ny", lambda: et(2026, 12, 22, 16, 5))
    monkeypatch.setattr(data, "fundamentals", lambda t: {"shortName": "Upp Inc", "industry": "Semiconductors"})
    monkeypatch.setattr(data, "news", lambda t: [{"content": {
        "title": "Chip stocks sink as orders slow", "pubDate": "2026-12-22T17:00:00Z", "provider": {"displayName": "Wire"}}}])
    look = debrief._reason_for(DAY, lambda t: bars())
    assert look("UPP", -3.0) == "Possible reason, from Wire: Chip stocks sink as orders slow"
    assert look("UPP", 3.0) is None


def test_recent_pushes(monkeypatch):
    class R:
        text = '{"event":"open","time":1}\n{"event":"message","time":2,"title":"Daily debrief","message":"x"}\n'

        def raise_for_status(self):
            pass
    monkeypatch.setenv("NTFY_TOPIC", "t")
    monkeypatch.setattr(notify.requests, "get", lambda url, params, timeout: R())
    assert notify.recent_pushes() == [(2, "Daily debrief")]


def test_extra_call_is_held_until_the_chosen_time(cfg, monkeypatch):
    sent = []

    class R:
        status_code = 200

        def json(self):
            return {"status": "success"}
    monkeypatch.setenv("BLAND_API_KEY", "k")
    monkeypatch.setenv("ALERT_PHONE_TO", "+15550001111")
    monkeypatch.setenv("CALL_AT", "17:00")
    monkeypatch.setattr(notify.requests, "post", lambda url, json, headers, timeout: sent.append(json) or R())
    monkeypatch.setattr(data, "now_ny", lambda: et(2026, 12, 22, 16, 30))
    monkeypatch.setattr(debrief, "build_live", lambda c, day: make(c, day))
    app.debrief_call(cfg, recap=True)
    assert sent[0]["start_time"] == "2026-12-22 17:00:00 -05:00"
    assert "recap" in sent[0]["first_sentence"] and "What happened today" not in sent[0]["first_sentence"]
    monkeypatch.setenv("CALL_AT", "16:00")
    with pytest.raises(SystemExit):
        app.debrief_call(cfg)
    assert len(sent) == 1


def test_call_opens_with_what_matters_most(cfg):
    said = make(cfg).spoken()       # UPP is up 5%, the biggest move
    assert said.index("UPP rose 5.0%") < said.index("S&P 500")
    calm = {**DAILY, "UPP": bars(0.01), "DWN": bars(-0.01)}
    quiet = make(cfg, daily=calm).spoken()
    assert quiet.startswith("[say confidently] Hey, watch ") and " tomorrow. It " in quiet
    assert "Nothing else looks urgent" in quiet and "Important" not in quiet
    due = make(cfg, daily=calm, get_earnings=lambda t: [date(2026, 12, 23)] if t == "FLT" else [])
    assert "FLT is due to report earnings tomorrow" in due.spoken()
    result = [{"Time (ET)": "2026-12-22 11:00", "Ticker": "FLT", "Entry": "101", "Outcome": "Stopped out", "Result %": "-1"}]
    assert "FLT alert hit its stop price" in make(cfg, daily=calm, records=result).spoken()


def test_personal_lead_stays_out_of_the_public_app(cfg):
    calm = {**DAILY, "UPP": bars(0.01), "DWN": bars(-0.01)}
    d = make(cfg, daily=calm, rules=pa.parse("FLT above 100.5"))
    assert "from your 100.5 price alert" in d.lead.text
    assert "price alert" not in str(d.public_json())


def test_replacement_is_not_placed_unless_the_old_call_was_cancelled(cfg, monkeypatch):
    placed, answer = [], [{"data": None, "errors": [{"message": "Call not found"}]}]

    class R:
        status_code = 200

        @property
        def text(self):
            return str(answer[0])

        def json(self):
            return answer[0]
    monkeypatch.setenv("REPLACES_CALL", "old-id")
    monkeypatch.setattr(notify.requests, "post", lambda url, **k: R())
    monkeypatch.setattr(notify, "place_call", lambda *a, **k: placed.append(a))
    monkeypatch.setattr(data, "now_ny", lambda: et(2026, 12, 22, 16, 30))
    monkeypatch.setattr(debrief, "build_live", lambda c, day: make(c, day))
    with pytest.raises(RuntimeError):
        app.debrief_call(cfg)
    assert placed == []
    answer[0] = {"data": {"message": "Stopped call successfully."}, "errors": None}
    app.debrief_call(cfg)
    assert len(placed) == 1


def test_opening_celebrates_or_warns_and_uses_the_name(cfg, monkeypatch):
    monkeypatch.setenv("CALL_NAME", "Sam")
    calm = {**DAILY, "UPP": bars(0.01), "DWN": bars(-0.01)}
    assert make(cfg).spoken().startswith("[say excitedly] Woohoo! Sam, good news! UPP rose 5.0%")
    crash = {**calm, "DWN": bars(-0.06)}
    assert make(cfg, daily=crash).spoken().startswith("[say loudly] Alert! Alert! Sam, heads up.")
    assert make(cfg, daily=calm).spoken().startswith("[say confidently] Sam, watch ")
    assert "[say" not in make(cfg).text()


def test_analyst_news_is_in_the_report_only_when_it_matters(cfg):
    from types import SimpleNamespace as NS

    def change(firm, action, old=None, new=None, rating="Buy"):
        return NS(day=DAY, firm=firm, action=action, old_rating="Hold", new_rating=rating, old_target=old, new_target=new)
    asked = []
    views = {"UPP": [change("Big Bank", "target", 100, 125), change("Acme", "upgrade")],
             "DWN": [change("Acme", "target", 100, 80)], "FLT": [change("Acme", "keep", 100, 102)]}

    def get(ticker, since):
        asked.append(since)
        return views[ticker]
    d = make(cfg, get_analysts=get)
    assert [i.text for i in d.analysts] == ["Acme upgraded UPP to Buy, and 1 other analyst also changed their view",
                                            "Acme cut its DWN price target from $100 to $80"]
    assert set(asked) == {DAY}
    assert "What analysts said. Acme upgraded UPP to Buy" in d.spoken()

    def broken(ticker, since):
        raise RuntimeError("down")
    assert "analysts" not in make(cfg, get_analysts=broken).spoken()


def test_calls_can_answer_questions_about_each_stock(cfg):
    rated = {"date": "2026-12-21", "stocks": {"UPP": {"day": 60, "long": 40, "analysts": {
        "buy": 9, "hold": 2, "sell": 1, "target": 120.0}}, "DWN": {"day": 10, "long": 90}}}
    d = make(cfg, rated=rated)
    said = d.details()
    assert said.startswith(d.text())
    assert "Ratings: day trading 60, long term 40. Analysts: 9 say buy, 2 hold, 1 sell, average price target 120.00." in said
    assert "through 2026-12-21" in said and "Neither says the price will go up" in said
    assert "EACH STOCK" not in d.text()
    assert "FLT" in make(cfg).details() and "Ratings" not in make(cfg).details()


def test_each_person_chooses_how_their_call_sounds(cfg, monkeypatch):
    from stockalerts import callprefs
    monkeypatch.setenv("CALL_NAME", "Owner")
    quiet = callprefs.read({"name": "Ana", "voice": "Professional", "openings": False, "analysts": False,
                            "questions": False}, cfg["call_voices"])
    assert quiet == callprefs.CallPrefs("Ana", "professional", False, False, False)
    d = make(cfg, rated={"date": "2026-12-21", "stocks": {"UPP": {"day": 1, "long": 2, "analysts": {
        "buy": 9, "hold": 2, "sell": 1}}}},
        get_analysts=lambda t, since: [__import__("types").SimpleNamespace(
            firm="Acme", action="upgrade", new_rating="Buy", old_target=None, new_target=None)])
    assert "What analysts said" in d.spoken() and "Owner, good news" in d.spoken()
    said = d.spoken(prefs=quiet)
    assert "Ana, " in said and "Owner" not in said and "Woohoo" not in said and "nalyst" not in said
    assert "9 say buy" in d.details() and "nalyst" not in d.details(analysts=False)


def test_bad_call_choices_fall_back():
    from stockalerts import callprefs
    assert callprefs.read(None) == callprefs.read({"voice": "robot", "questions": "no", "name": 7}) == callprefs.CallPrefs()
    assert callprefs.clean_name("[say loudly] O'Neil-Ray 2! " + "x" * 50) == ("say loudly O'Neil-Ray " + "x" * 50)[:30]
    assert callprefs.clean_name("José") == "José"
