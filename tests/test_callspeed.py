from datetime import datetime, timedelta, timezone

import pytest

from stockalerts import callprefs, callspeed as cs, notify, voices

T0 = datetime(2026, 12, 29, 18, 0, tzinfo=timezone.utc)
SLOWER = [("user", "Can you slow that down?"), ("assistant", "Okay, I'll talk slower from now on.")]
FASTER = [("user", "Go back to normal speed"), ("assistant", "Okay, I'll talk at normal speed from now on.")]
NOTHING = [("assistant", "Hey, quick stock alert. … Any questions?"), ("user", "Nope")]


@pytest.mark.parametrize("who, text, speed", [
    ("user", "Hey, can you slow that down?", "slow"), ("user", "Slow down", "slow"), ("user", "Whoa, slow down a bit", "slow"),
    ("user", "Could you talk a little slower please", "slow"), ("user", "speak more slowly", "slow"),
    ("user", "I need you to slow it down", "slow"), ("user", "You're talking way too fast", "slow"),
    ("user", "Can you speed it back up?", "normal"), ("user", "talk faster", "normal"), ("user", "That's too slow", "normal"),
    ("assistant", "Okay, I’ll talk slower from now on.", "slow"),
    ("assistant", "Okay, I'll talk at normal speed from now on.", "normal"),
    # talk about stocks is not a request
    ("user", "Is their growth going to slow down?", None), ("user", "Will the market slow down tomorrow?", None),
    ("user", "Is it growing too fast?", None), ("user", "Did sales speed up?", None),
    ("user", "You don't have to slow down", None), ("user", "No, don't slow down", None),
    ("assistant", "Sales growth slowed down this quarter.", None), ("user", "Nope", None),
])
def test_what_counts_as_asking(who, text, speed):
    assert cs.asked({"transcripts": [{"user": who, "text": text}]}) == speed


class Bland:
    """Bland's call list. Each call carries the metadata the app chose for it."""

    def __init__(self, monkeypatch):
        self.calls, self.said, self.read, self.down = [], {}, [], False
        monkeypatch.setattr(notify, "list_calls", self.list)
        monkeypatch.setattr(notify, "get_call", self.get)

    def list(self, since, to=None):
        if self.down:
            raise OSError("down")
        return [dict(c) for c in reversed(self.calls)]

    def get(self, call_id):
        self.read.append(call_id)
        return {"transcripts": [{"user": w, "text": t} for w, t in self.said[call_id]]}

    def place(self, minute, lines=NOTHING, setting="normal", finished=True):
        now = T0 + timedelta(minutes=minute)
        speed, meta = cs.choose(setting, "+15550001111", now)
        cid = f"c{len(self.calls)}"
        self.said[cid] = lines
        self.calls.append({"call_id": cid, "created_at": now.isoformat(), "started_at": now.isoformat(),
                           "completed": finished, "call_length": 1.0 if finished else None, "metadata": meta})
        return speed


@pytest.fixture
def bland(monkeypatch):
    return Bland(monkeypatch)


def test_a_request_sticks_until_they_change_it(bland):
    assert bland.place(0, SLOWER) == "normal"
    assert bland.place(10) == "slow"
    assert bland.place(20, FASTER) == "slow"
    assert bland.place(30) == "normal"
    assert bland.place(40) == "normal"
    assert bland.read == ["c0", "c1", "c2", "c3"]       # each transcript is read once


def test_calls_placed_together_do_not_lose_the_request(bland):
    bland.place(0, SLOWER, finished=False)
    bland.place(0.1)                                    # placed before anyone could ask
    assert bland.place(5) == "normal"                   # the first call is still going
    bland.calls[0].update(completed=True, call_length=4.5)
    assert bland.place(10) == "slow"
    assert bland.place(20) == "slow"


def test_a_call_that_just_ended_is_read_later(bland):
    bland.place(0, SLOWER)
    assert bland.place(1.1) == "normal"
    assert bland.place(10) == "slow"


def test_the_latest_request_wins(bland):
    bland.place(0, SLOWER, finished=False)
    bland.place(1, FASTER, finished=False)
    for c in bland.calls:
        c.update(completed=True, call_length=1.0)
    assert bland.place(10) == "normal"


def test_changing_the_saved_setting_beats_an_old_request(bland):
    bland.place(0, FASTER, setting="slow")
    assert bland.place(10, setting="slow") == "normal"
    assert bland.place(20, setting="normal") == "normal"
    assert bland.place(30, setting="slow") == "slow"
    assert bland.place(40, setting="slow") == "slow"


def test_a_failed_lookup_keeps_the_call_and_the_memory(bland):
    bland.place(0, SLOWER)
    bland.down = True
    assert bland.place(10) == "normal"      # no metadata on this one
    bland.down = False
    assert bland.place(20) == "slow"


@pytest.mark.parametrize("setting", ["normal", "slow"])
def test_what_is_sent_to_bland(cfg_calls, setting):
    cfg, sent = cfg_calls
    cfg["alerts"]["call_speed"] = setting
    notify.place_call("quick stock alert. NVIDIA, up 2%, is at $1,234.50.", "d", cfg)
    p, slow = sent[0], setting == "slow"
    assert p["first_sentence"].startswith("Hey, … quick" if slow else "Hey, quick")
    assert "$1,234.50" in p["first_sentence"]
    assert (cs.SLOWLY in p["task"]) == slow and cs.OFFER in p["task"]
    assert p["metadata"]["speed"] == setting and p["max_duration"] == (7 if slow else 5)


def test_a_persons_own_choice_beats_the_config(cfg_calls):
    cfg, sent = cfg_calls
    notify.place_call("hi", "d", cfg, prefs=callprefs.read({"speed": "slow"}))
    assert sent[0]["metadata"]["speed"] == "slow"
    assert callprefs.read({"speed": ["x"]}).speed is None and callprefs.read({"speed": "warp"}).speed is None


@pytest.fixture
def cfg_calls(monkeypatch):
    from stockalerts.config import load_config

    class R:
        status_code = 200

        def json(self):
            return {"status": "success", "call_id": "x"}
    sent = []
    monkeypatch.setenv("BLAND_API_KEY", "k")
    monkeypatch.setenv("ALERT_PHONE_TO", "+15550001111")
    monkeypatch.delenv("CALL_NAME", raising=False)
    monkeypatch.setattr(notify.requests, "post", lambda url, json, headers, timeout: sent.append(json) or R())
    return load_config(), sent


def test_slow_reading_pauses_more():
    assert voices.paced("Hi, Sam. It rose, a lot.", slow=True) == "Hi, … Sam. … It rose, … a lot."
