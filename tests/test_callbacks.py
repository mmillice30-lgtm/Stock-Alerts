from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from stockalerts import callbacks as cb
from stockalerts import data, notify
from stockalerts.config import load_config

DENVER = cb.ZoneInfo("America/Denver")
START = datetime(2026, 12, 28, 11, 0, tzinfo=DENVER)     # 1:00 PM Eastern, a Monday
ALERT = SimpleNamespace(ticker="NVDA", direction="long", setup="Opening-range breakout", entry=100.0, stop=98.5,
                        target=103.0, time="2026-12-28 13:00")


@pytest.fixture
def cfg():
    return load_config()


@pytest.mark.parametrize("said, hours, minutes", [
    ("in 15 minutes", 11, 15), ("in fifteen minutes", 11, 15), ("in forty-five minutes", 11, 45),
    ("in ninety minutes", 12, 30), ("in half an hour", 11, 30), ("in an hour", 12, 0), ("in an hour and a half", 12, 30),
    ("in two and a half hours", 13, 30), ("in 1 hour and 20 minutes", 12, 20),
    ("at 7:30 PM", 19, 30), ("at 7:30", 19, 30), ("at seven thirty", 19, 30), ("at seven thirty p.m.", 19, 30),
    ("around 2", 14, 0), ("at 11:45", 11, 45), ("at noon", 12, 0), ("nine oh five pm", 21, 5),
])
def test_callback_times(said, hours, minutes):
    assert cb.parse_time(said, START) == START.replace(hour=hours, minute=minutes)


def test_tomorrow_and_nonsense():
    assert cb.parse_time("tomorrow at 8", START) == START.replace(day=29, hour=8)
    assert cb.parse_time("at 8 AM", START) == START.replace(day=29, hour=8)
    assert cb.parse_time("whenever", START) is None
    assert cb.parse_time("get out at 99.48, the goal is 100.38", START) is None


def call(*lines, meta=None, **kw):
    return {"call_id": "c0", "status": "completed", "completed": True, "answered_by": None, "call_length": 1.0,
            "created_at": START.isoformat(), "started_at": START.isoformat(),
            "transcripts": [{"user": w, "text": t} for w, t in lines],
            "metadata": meta or {"heard": "103.00", "n": 0}, **kw}


READ = ("assistant", "NVIDIA looks like a possible buy around 100.00. … The goal is 103.00.")


@pytest.mark.parametrize("record, result", [
    (call(READ, ("user", "Okay, thank you.")), "heard"),
    (call(answered_by="no-answer", status="no-answer"), "missed"),
    (call(status="busy"), "missed"),
    (call(READ, answered_by="voicemail"), "missed"),
    # Bland can miss that a machine answered; the message still reads out every price
    (call(("user", "Sorry, I couldn't reach you. Leave your message at the beep."), READ), "missed"),
    (call(("user", "Record your name and reason for calling"), READ), "missed"),
    # both real calls from December 23
    (call(("assistant", "Hey, quick stock alert. … Meta looks like a possible buy around 100.00. … If it drops-")), "cut off"),
    (call(("user", "Yo"), ("assistant", "Hey, quick stock alert. … Broadcom (AVGO)-"), ("user", "Yo")), "cut off"),
    (call(READ, ("user", "Please don't call me back")), "stop"),
    (call(status="canceled"), "stop"),
])
def test_what_happened_on_the_call(cfg, record, result):
    assert cb.judge(record, cfg).result == result


@pytest.mark.parametrize("lines, minutes", [
    ([READ, ("user", "I'm busy, in 15"), ("assistant", "Okay, I'll call you back in 15 minutes. Goodbye.")], 15),
    ([("user", "Can you call me at 7:30?"), ("assistant", "Sure, I'll call you back then.")], 509),
    ([("assistant", "When should I call you back?"), ("user", "Half an hour.")], 30),
    ([("user", "Can't talk, call me back later")], cb.UNCLEAR_WAIT),
])
def test_person_picks_the_time(cfg, lines, minutes):
    v = cb.judge(call(*lines), cfg)
    assert v.result == "asked"
    assert v.when == START + timedelta(minutes=1 + minutes)      # the call ended a minute in


@pytest.mark.parametrize("said, price", [
    ("The goal is one hundred and three dollars.", "103.00"), ("goal, one oh three", "103.00"),
    ("Get out at one hundred dollars.", "100.00"), ("around a hundred dollars", "100.00"),
    ("Four zero four point one two.", "404.12"),        # from a real report call
    ("three hundred ninety-six dollars and forty-two cents", "396.42"), ("three ninety six forty two", "396.42"),
    ("seven thirty-three point six", "733.60"), ("seven hundred thirty three point six zero", "733.60"),
    ("ninety-eight fifty", "98.50"), ("two hundred five point oh five", "205.05"),
    ("twelve hundred thirty four dollars", "1234.00"), ("one thousand two hundred thirty-four", "1234.00"),
    ("The goal is $103.", "103.00"), ("The goal is 1,234.50.", "1234.50"),
])
def test_prices_in_words_count_as_heard(said, price):
    assert cb.says_price(said, price)


@pytest.mark.parametrize("said, price", [
    ("one hundred three dollars", "100.00"), ("one hundred dollars and five cents", "100.00"),
    ("one hundred three point five", "103.00"), ("two hundred three dollars", "103.00"),
    ("three hundred ninety six", "396.42"), ("three ninety six forty", "396.42"), ("The goal is $103.50", "103.00"),
])
def test_other_prices_do_not(said, price):
    assert not cb.says_price(said, price)


def test_an_alert_repeated_after_being_cut_off_was_heard(cfg):
    lines = [("assistant", "Hey, quick stock-"), ("user", "What?"),
             ("assistant", "Sure. It looks like a buy around one hundred dollars, and the goal is one hundred three dollars.")]
    assert cb.judge(call(*lines), cfg).result == "heard"


def test_waits_for_bland_to_finish_its_record(phone, cfg):
    p = phone([READ])
    p.calls[0]["completed"] = False
    f = cb.Follower(cfg)
    assert f.step(START + timedelta(minutes=2)) and not f.verdicts
    assert not f.step(START + timedelta(minutes=5)) and f.verdicts["c0"].result == "heard"


def test_offering_help_is_not_a_callback(cfg):
    assert cb.judge(call(READ, ("assistant", "Anything else?"), ("user", "What time did it break out?")), cfg).result == "heard"


def bars(*closes, start="2026-12-28 13:01"):
    idx = pd.date_range(start, periods=len(closes), freq="1min", tz="America/New_York")
    c = pd.Series(closes, idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c + .1, "Low": c - .1, "Close": c, "Volume": 1})


def test_update_says_whether_the_trade_is_alive(cfg):
    meta, now = cb.trade_meta(ALERT, "d"), START.astimezone(data.NY) + timedelta(minutes=10)
    up = cb.update(meta, bars(100, 101), now, cfg)
    assert up.alive and "still alive" in up.text and "101.00, up 1.0%" in up.text and "2.50 a share" in up.text
    assert "more to lose" in up.text
    up = cb.update(meta, bars(100, 98, 100), now, cfg)
    assert not up.alive and "hit the stop at 98.50 around 11:02 AM" in up.text    # Denver time
    assert "reached the goal" in cb.update(meta, bars(104), now, cfg).text
    late = now.replace(hour=16, minute=5)
    assert "same-day idea" in cb.update(meta, bars(100), late, cfg).text
    assert "couldn't get a fresh price" in cb.update(meta, None, now, cfg).text
    assert cb.update(cb.price_meta("NVDA", 100, "d", now), bars(99), now, cfg).text.endswith("99.00, down 1.0% since the alert.")


class Phone:
    """A pretend Bland and ntfy. Each placed call plays out the next record in `plays`."""

    def __init__(self, monkeypatch, plays):
        self.now, self.plays, self.calls, self.pushes, self.replies, self.placed = START, plays, [], [], [], []
        monkeypatch.setattr(notify, "list_calls", lambda since: [dict(c) for c in self.calls])
        monkeypatch.setattr(notify, "get_call", lambda cid: next(c for c in self.calls if c["call_id"] == cid))
        monkeypatch.setattr(notify, "place_call", self.place)
        monkeypatch.setattr(notify, "send_push", self.push)
        monkeypatch.setattr(notify, "recent_messages", lambda: self.pushes)
        monkeypatch.setattr(notify, "latest_reply",
                            lambda chain, after: next((r for r in reversed(self.replies) if r[1] >= after), None))

    def place(self, spoken, details, cfg, meta=None, leave_message=True):
        self.placed.append((self.now, spoken, leave_message))
        record = call(*self.plays.pop(0), meta=meta)
        self.calls.append({**record, "call_id": f"c{len(self.calls)}", "started_at": self.now.isoformat(),
                           "created_at": self.now.isoformat()})

    def push(self, title, body, ticker="", click="", tag="", actions=""):
        self.pushes.append({"time": self.now.timestamp(), "title": title, "message": body, "click": click, "actions": actions})

    def run(self, cfg, minutes, prices=bars(100, 101), follower=None):
        f = follower or cb.Follower(cfg, lambda t: prices)
        for _ in range(minutes * 2):
            self.now += timedelta(seconds=30)
            if not f.step(self.now):
                break
        return f


MISS, CUT = [], [("assistant", "Hey, quick-")]


@pytest.fixture
def phone(monkeypatch, cfg):
    def start(*plays):
        p = Phone(monkeypatch, list(plays))
        p.place("alert", "details", cfg, meta=cb.first_call(cb.trade_meta(ALERT, "details"), cfg))
        return p
    return start


def minutes_after(p):
    return [round((t - START).total_seconds() / 60) for t, *_ in p.placed]


def test_missed_call_notifies_then_calls_back_with_fresh_prices(phone, cfg):
    p = phone(MISS, [READ])
    p.run(cfg, 120)
    assert minutes_after(p) == [0, 11]      # 10 minutes after the 1-minute call ended
    assert [m["title"] for m in p.pushes] == ["Missed call: NVDA alert"]
    assert p.pushes[0]["time"] - START.timestamp() <= 120
    assert "still alive" in p.pushes[0]["message"] and "call you at 11:11 AM" in p.pushes[0]["message"]
    assert "Right now it is at $101, up from $100 when" in p.placed[1][1] and p.placed[1][2] is False


def test_gives_up_after_two_missed_callbacks(phone, cfg):
    p = phone(MISS, MISS, MISS)
    p.run(cfg, 300)
    assert minutes_after(p) == [0, 11, 42]
    assert "won't call again" in p.pushes[-1]["message"]


def test_hanging_up_on_a_callback_stops_them(phone, cfg):
    p = phone(CUT, CUT)
    p.run(cfg, 300)
    assert len(p.placed) == 2


def test_calls_at_the_time_they_asked_for_even_if_the_trade_is_over(phone, cfg):
    p = phone([("assistant", "Okay, I'll call you back at 1:30 PM.")], [READ])
    p.run(cfg, 300, prices=bars(98))
    assert p.placed[1][0] == START.replace(hour=13, minute=30)
    assert "like you asked" in p.placed[1][1] and "trade is over" in p.placed[1][1]


def test_dead_trade_gets_a_notification_not_a_call(phone, cfg):
    p = phone(MISS)
    p.run(cfg, 60, prices=bars(98))
    p.run(cfg, 60, prices=bars(98))         # a second run must not repeat it
    assert len(p.placed) == 1
    assert [m["title"] for m in p.pushes] == ["Missed call: NVDA alert", "NVDA trade is over"]


@pytest.mark.parametrize("word, expected", [("ok", [0]), ("0", [0, 5]), ("60", [0, 65])])
def test_notification_buttons(phone, cfg, word, expected):
    p = phone(MISS, [READ])
    f = p.run(cfg, 4)
    p.replies.append((word, p.now + timedelta(minutes=1)))
    p.now += timedelta(minutes=1)
    p.run(cfg, 200, follower=f)
    assert minutes_after(p) == pytest.approx(expected, abs=1)


def test_new_run_picks_up_where_the_last_stopped(phone, cfg):
    p = phone(MISS, [READ])
    for _ in range(60):
        p.run(cfg, 1)       # a fresh follower every minute
    assert len(p.placed) == 2 and len(p.pushes) == 1


def test_slow_call_list_never_causes_a_second_call(phone, cfg):
    p = phone(MISS, [READ])
    f = p.run(cfg, 9)
    first = [dict(c) for c in p.calls]
    notify.list_calls = lambda since: first      # Bland's list hasn't caught up (undone by monkeypatch)
    p.run(cfg, 60, follower=f)
    assert len(p.placed) == 2


def test_other_calls_are_ignored(phone, cfg):
    p = phone([READ])
    p.calls = [call(answered_by="voicemail", meta={"note": "daily report"})]
    p.calls[0]["metadata"] = {}
    assert cb.Follower(cfg).step(START + timedelta(hours=1)) is False
    assert not p.pushes


def test_reply_buttons_and_replies(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "secret-name")
    buttons = notify.reply_buttons("abc123")
    assert buttons.count("http, ") == 3 and "secret-name" not in buttons
    t = START.timestamp()
    seen = [{"time": t - 60, "message": "abc123 ok"}, {"time": t + 5, "message": "other 0"}, {"time": t + 9, "message": "abc123 60"}]
    monkeypatch.setattr(notify, "_messages", lambda topic: seen)
    assert notify.latest_reply("abc123", START) == ("60", START + timedelta(seconds=9))
    assert notify.latest_reply("zzz", START) is None


def test_alert_calls_carry_the_alert(cfg, monkeypatch):
    sent = []

    class R:
        status_code = 200

        def json(self):
            return {"status": "success", "call_id": "x"}
    monkeypatch.setenv("BLAND_API_KEY", "k")
    monkeypatch.setenv("ALERT_PHONE_TO", "+15550001111")
    monkeypatch.setattr(notify.requests, "post", lambda url, json, headers, timeout: sent.append(json) or R())
    monkeypatch.setattr(notify, "to_follow", [])
    meta = cb.first_call(cb.trade_meta(ALERT, "d"), cfg)
    assert notify.place_call("Hi", "d", cfg, meta=meta, leave_message=False) == "x"
    assert sent[0]["metadata"].items() >= meta.items() and sent[0]["voicemail"] == {"action": "hangup"}
    assert "When should I call you back?" in sent[0]["task"]
    assert notify.to_follow == [meta["chain"]]
    notify.place_call("Report", "d", cfg, kind="debrief")
    assert "app" not in sent[1]["metadata"] and "call you back" not in sent[1]["task"]
    cfg["callbacks"]["enabled"] = False
    assert cb.first_call(cb.trade_meta(ALERT, "d"), cfg) is None
