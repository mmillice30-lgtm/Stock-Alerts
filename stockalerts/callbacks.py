"""Call back when an alert call was missed, or at the time the person asked for.

Nothing is stored here: every alert call carries its alert as Bland metadata, so Bland's call list says
which alerts still need a callback. A run that dies can be replaced by a new one at any point, and what
was said on a call never reaches the public logs.

An alert call counts as missed when it went unanswered, reached voicemail, or was cut off before the
prices were read out.
"""
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import data, names, notify, outcomes, voices, wording
from .pullback import is_pullback

log = logging.getLogger(__name__)
APP = "stock-alerts"
DEFAULTS = {"enabled": True, "wait_minutes": [10, 30], "max_callbacks": 4, "timezone": "America/Denver"}
UNCLEAR_WAIT = 15               # minutes, when they ask for a callback but the time isn't clear
TOO_LATE = timedelta(hours=1)   # a callback this overdue (say the workflow was down) is dropped
LOOK_BACK = timedelta(hours=36)
GIVE_UP = timedelta(hours=2)    # stop waiting for a call that never finishes, or that keeps failing here
ENDED = ("completed", "failed", "busy", "no-answer", "canceled", "unknown")


def settings(cfg: dict | None) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("callbacks") or {})}


def _tz(cfg) -> ZoneInfo:
    return ZoneInfo(settings(cfg)["timezone"])


def clock(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


# ---------- what an alert call carries ----------

def trade_meta(a, details: str) -> dict:
    return {"kind": "trade", "ticker": a.ticker, "direction": a.direction, "setup": a.setup, "entry": a.entry,
            "stop": a.stop, "target": a.target, "alert_time": a.time, "heard": f"{a.target:.2f}", "details": details}


def price_meta(ticker: str, price: float, details: str, now: datetime | None = None) -> dict:
    return {"kind": "price", "ticker": ticker, "entry": price, "heard": f"{price:.2f}", "details": details,
            "alert_time": (now or data.now_ny()).strftime("%Y-%m-%d %H:%M")}


def first_call(meta: dict, cfg: dict | None) -> dict | None:
    """Metadata for a new alert call, or None when callbacks are off."""
    if not settings(cfg)["enabled"]:
        return None
    return {"app": APP, "chain": uuid.uuid4().hex[:12], "n": 0, "misses": 0, **meta}


def offer(cfg: dict | None, now: datetime | None = None) -> str:
    """Instructions that let the person pick a callback time."""
    now = (now or data.now_ny()).astimezone(_tz(cfg))
    return (
        "If they say they are busy, can't talk, or want a call later, stop reading the alert right away. "
        "If they gave no time, ask: When should I call you back? "
        "Then confirm in exactly these words, with their time: \"Okay, I'll call you back in 15 minutes.\" or "
        "\"Okay, I'll call you back at 7:30 PM.\" Then say goodbye and end the call. "
        f"It is now {clock(now)} on {now:%A} where they are. Never offer a callback they didn't ask for. "
    )


# ---------- what happened on a call ----------

UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
ONES = list(UNITS)
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
MACHINE = re.compile(r"leave (?:me )?(?:a|your) (?:message|name)|at the (?:tone|beep)|after the (?:tone|beep)|voice ?mail"
                     r"|record your (?:message|name)|reason for calling", re.I)
PROMISED = re.compile(r"\b(?:i'll|i will|we'll|we will) (?:call|ring|try) you\b|\bcalling you back\b", re.I)
WHEN = re.compile(r"\bwhen\b.*\bcall you\b|\bwhat time\b", re.I)
WANTS = re.compile(r"\bcall (?:me )?(?:back|later|again)\b|\bcall me (?:in|at|around|tomorrow)\b", re.I)
REFUSES = re.compile(r"\b(?:don't|do not|dont|stop|quit|no need to|never) (?:call|calling|ring)", re.I)


def _digits(text: str) -> str:
    """'seven thirty' -> '7 30', 'forty five' -> '45', 'nine oh five' -> '9 05'."""
    text = text.lower().replace("’", "'").replace("p.m", "pm").replace("a.m", "am")
    text = re.sub(r"\b(" + "|".join(TENS) + r")[ -](" + "|".join(list(UNITS)[1:10]) + r")\b",
                  lambda m: str(TENS[m[1]] + UNITS[m[2]]), text)
    text = re.sub(r"\b(?:oh|o)[ -](" + "|".join(list(UNITS)[1:10]) + r")\b", lambda m: f"0{UNITS[m[1]]}", text)
    words = {**UNITS, **TENS}
    return re.sub(r"\b(" + "|".join(words) + r")\b", lambda m: str(words[m[1]]), text)


def parse_time(text: str, now: datetime) -> datetime | None:
    """'in 15 minutes', 'in half an hour', 'at 7:30' or 'tomorrow at eight AM', counted from `now`, which
    must be in the person's own time zone. Without AM or PM it is the next time the clock shows that."""
    t = _digits(text)
    if re.search(r"\bhalf (?:an |a )?hour\b", t) and not re.search(r"\bhour and\b", t):
        return now + timedelta(minutes=30)
    m = re.search(r"\b(\d+|an?|a couple(?: of)?)( and a half)? hours?( and a half)?(?:(?: and)? (\d+) min)?", t)
    if m:
        hours = 1 if m[1] in ("a", "an") else 2 if m[1].startswith("a couple") else int(m[1])
        return now + timedelta(hours=hours, minutes=(30 if m[2] or m[3] else 0) + int(m[4] or 0))
    m = re.search(r"\b(\d+)(?: more)? min", t)
    if m:
        return now + timedelta(minutes=int(m[1]))

    if re.search(r"\bnoon\b", t):
        hour, minute, half = 12, 0, "pm"
    else:
        m = (re.search(r"\b(1[0-2]|0?[1-9])(?:[: ]([0-5]\d))? ?(am|pm)\b", t)
             or re.search(r"\b(1[0-2]|0?[1-9])[: ]([0-5]\d)(?![\d.])()", t)
             or re.search(r"\b(?:at|around|by|until) (1[0-2]|0?[1-9])()(?![\d.:]*\d)()", t))
        if not m:
            return None
        hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
    base = now.replace(second=0, microsecond=0)
    options = [base.replace(hour=hour % 12 + (12 if h == "pm" else 0), minute=minute)
               for h in ([half] if half else ["am", "pm"])]
    if "tomorrow" in t:
        return options[0] + timedelta(days=1)       # no AM or PM: a morning call is the safer guess
    return min(o if o > now else o + timedelta(days=1) for o in options)


def _words(n: int) -> str:
    """396 -> 'three hundred ninety six'."""
    if n >= 1000:
        return f"{_words(n // 1000)} thousand {_words(n % 1000) if n % 1000 else ''}".strip()
    if n >= 100:
        return f"{_words(n // 100)} hundred {_words(n % 100) if n % 100 else ''}".strip()
    if n < 20:
        return ONES[n]
    return f"{ {v: k for k, v in TENS.items()}[n // 10 * 10]} {ONES[n % 10] if n % 10 else ''}".strip()


def _pair(n: int) -> list[str]:
    """Two digits as people read them inside a longer number: 5 -> 'oh five', 96 -> 'ninety six'."""
    if n >= 10:
        return [_words(n)]
    return ["hundred"] if n == 0 else [f"{zero} {ONES[n]}" for zero in ("oh", "o", "zero")]


def _spoken_prices(price: str) -> tuple[list[str], list[str]]:
    """Ways to say the dollars, and ways to say the cents after them, of a price like '396.42'."""
    dollars, _, cents = price.partition(".")
    d, c = int(dollars), int(cents or 0)
    whole = [_words(d), " ".join(ONES[int(x)] for x in dollars)]
    if d >= 100:        # three ninety six, twelve thirty four, twelve hundred thirty four
        whole += [f"{_words(d // 100)} {end}" for end in _pair(d % 100)]
        if d >= 1000 and d % 100:
            whole.append(f"{_words(d // 100)} hundred {_words(d % 100)}")
    if d < 1000 and 100 <= d < 200:
        whole.append("a" + _words(d).removeprefix("one"))
    if not c:
        return whole, ["", " point zero zero", " point zero", " point oh oh"]
    digits = " ".join(ONES[int(x)] for x in f"{c:02d}")
    part = [f" point {digits}", f" point {_words(c)}", f" {_words(c)} cents"] + [f"{sep} {p}" for p in _pair(c) for sep in ("", " point")]
    if c % 10 == 0:
        part.append(f" point {ONES[c // 10]}")
    return whole, part


def says_price(said: str, price: str) -> bool:
    """Was this price said? Bland writes the scripted opening as we sent it ("103.00", or "$103" from the
    casual voice), but anything the voice says on its own comes out in words ("one hundred three dollars")."""
    figure = re.escape(price.removesuffix(".00"))
    if re.search(rf"(?<![\d.]){figure}(?:\.00)?(?!\.?\d)", said.replace(",", "")):
        return True
    text = " ".join(w for w in re.findall(r"[a-z]+", said.lower()) if w != "and")
    whole, cents = _spoken_prices(price)
    number = "|".join([*UNITS, *TENS, "hundred", "thousand", "point", "oh"])
    return any(re.search(rf"(?<!\S){w}(?: dollars?)?{c}(?!(?: dollars?)? (?:{number})\b)(?!\S)", text)
               for w in whole for c in cents)


@dataclass
class Verdict:
    result: str                     # "heard", "missed", "cut off", "asked" or "stop"
    when: datetime | None = None    # for "asked"


def _asked(lines: list[tuple[str, str]], ended: datetime) -> datetime | None:
    """The callback time agreed on the call, if there was one."""
    for i in reversed(range(len(lines))):
        who, text = lines[i]
        promised = who == "assistant" and PROMISED.search(text)
        wants = who == "user" and WANTS.search(text)
        # asked when to call, and they answered but hung up before it was confirmed
        answered = who == "user" and i and lines[i - 1][0] == "assistant" and WHEN.search(lines[i - 1][1])
        if promised:
            # the time may be in the promise, only in what the person said, or just before the promise
            tries = [text[promised.start():]] + [t for w, t in reversed(lines[:i]) if w == "user"][:2] + [text]
        elif wants or answered:
            tries = [text]
        else:
            continue
        for part in tries:
            if when := parse_time(part, ended):
                return when
        return ended + timedelta(minutes=UNCLEAR_WAIT)
    return None


def _time(value) -> datetime | None:
    if not value:
        return None
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def ended_at(call: dict, tz) -> datetime:
    start = _time(call.get("started_at")) or _time(call["created_at"])
    return (start + timedelta(minutes=float(call.get("call_length") or 0))).astimezone(tz)


def judge(call: dict, cfg: dict | None = None) -> Verdict:
    """What happened on a finished call. `call` is Bland's call details, with its metadata."""
    if call.get("status") == "canceled":
        return Verdict("stop")
    lines = [(t.get("user"), (t.get("text") or "").replace("’", "'")) for t in call.get("transcripts") or []]
    theirs = " ".join(t for who, t in lines if who == "user")
    if call.get("answered_by") in ("voicemail", "no-answer") or call.get("status") in ("no-answer", "busy", "failed"):
        return Verdict("missed")
    if MACHINE.search(theirs):      # voicemail or call screening that Bland took for a person
        return Verdict("missed")
    if not lines:
        return Verdict("missed")
    if REFUSES.search(theirs):
        return Verdict("stop")
    if when := _asked(lines, ended_at(call, _tz(cfg))):
        return Verdict("asked", when)
    said = " ".join(t for who, t in lines if who == "assistant")
    heard = says_price(said, call["metadata"]["heard"])
    return Verdict("heard" if heard else "cut off")


# ---------- where the alert stands now ----------

@dataclass
class Update:
    alive: bool
    text: str       # for a notification
    spoken: str     # for a call, worded to fit the voice


def update(meta: dict, bars, now: datetime, cfg: dict | None = None) -> Update:
    """Fresh prices for an alert, in words. `bars` are minute bars, or None when prices can't be had."""
    alive, text = _standing(meta, bars, now, cfg)
    return Update(alive, text, _standing(meta, bars, now, cfg, voices.current(cfg).wording)[1])


def _standing(meta: dict, bars, now: datetime, cfg: dict | None, how: str = "") -> tuple[bool, str]:
    """Whether the alert still stands, and the words for it. `how` is a wording for calls, or "" for a notification."""
    def cost(price: float) -> str:
        return wording.dollars(price) if how == wording.PLAIN else f"{price:.2f}"

    tz = _tz(cfg)
    who = names.label(meta["ticker"])
    entry = meta["entry"]
    trade = meta["kind"] == "trade"
    plan = f" The alert was at {cost(entry)}, with a stop at {cost(meta['stop'])} and a goal of {cost(meta['target'])}." if trade \
        else f" It was at {cost(entry)} when the alert went out."
    if meta["ticker"] == "TEST":
        return True, "This is only a test, with made-up numbers." + plan
    if bars is None or bars.empty:
        return True, f"I couldn't get a fresh price for {who}, so check it before you do anything." + plan

    price, last = float(bars["Close"].iloc[-1]), bars.index[-1]
    way = "up" if price > entry else "down"
    if wording.flat(entry, price):
        since = "right where it was since the alert"
    elif how == wording.PLAIN:
        since = f"{way} from {cost(entry)} when the alert went out"
    elif how == wording.FULL:
        since = f"{way} {wording.change(entry, price)}, since the alert"
    else:
        since = f"{way} {abs(price / entry - 1):.1%} since the alert"
    closed = now.time() >= data.MARKET_CLOSE or now.date() != last.date()
    spot = f"{'It closed' if closed else 'Right now it is'} at {cost(price)}, {since}."
    if not trade:
        return True, f"{who}: {spot}"

    alert_time = datetime.strptime(meta["alert_time"], "%Y-%m-%d %H:%M").replace(tzinfo=data.NY)
    after = bars[bars.index > alert_time]
    res = outcomes.resolve(meta["direction"], entry, meta["stop"], meta["target"], after, False)
    if res.outcome != "Open":
        at = clock(datetime.strptime(res.closed_at, "%Y-%m-%d %H:%M").replace(tzinfo=data.NY).astimezone(tz))
        what = (f"hit the stop at {cost(meta['stop'])}" if res.outcome == "Stopped out"
                else f"already reached the goal of {cost(meta['target'])}")
        return False, f"The {who} trade is over. It {what} around {at}. {spot}"
    if closed and not is_pullback(meta["setup"]):
        return False, f"The {who} trade is over. It was a same-day idea and the market has closed. {spot}"

    risk, room = abs(price - meta["stop"]), abs(meta["target"] - price)
    unit = " points" if how == wording.FULL else ""
    left = f"From here it is {cost(risk)}{unit} a share to the stop and {cost(room)} to the goal."
    if room < risk:
        left += " So there is now more to lose than to gain compared with the plan."
    return True, (f"The {who} trade is still alive. {spot} The stop is still {cost(meta['stop'])} "
                  f"and the goal is still {cost(meta['target'])}. {left}")


# ---------- the follow-up itself ----------

def _link(meta: dict, about: str) -> str:
    """Where tapping a notification goes. The part after # changes nothing there, but marks which call it was about."""
    return f"https://finance.yahoo.com/quote/{meta['ticker']}#{meta['chain']}-{meta['n']}-{about}"


class Follower:
    """Works through the alert calls Bland knows about. Each step() returns True while a callback may be due."""

    def __init__(self, cfg: dict, bars=None):
        self.cfg, self.set, self.tz = cfg, settings(cfg), _tz(cfg)
        self.bars = bars or (lambda ticker: data.intraday(ticker, "1m", days=5))
        self.verdicts: dict[str, Verdict] = {}
        self.told: set[str] = set()     # calls whose miss has been handled
        self.done: set[str] = set()     # calls already followed by a callback; Bland's list can lag behind

    def step(self, now: datetime) -> bool:
        latest: dict[str, dict] = {}
        for call in notify.list_calls(now - LOOK_BACK):
            meta = call.get("metadata") or {}
            if meta.get("app") == APP and (meta["chain"] not in latest or meta["n"] > latest[meta["chain"]]["metadata"]["n"]):
                latest[meta["chain"]] = call
        open_ = False
        for call in latest.values():
            try:
                open_ = self._follow(call, now) or open_
            except Exception as e:
                # keep the public log free of what was said or answered
                log.error("callback for %s failed: %s", call["metadata"].get("ticker"), type(e).__name__)
                open_ = open_ or now - _time(call["created_at"]) < GIVE_UP
        return open_

    def _follow(self, call: dict, now: datetime) -> bool:
        cid, meta = call["call_id"], call["metadata"]
        if cid in self.done:
            return False
        if not call.get("completed") and call.get("status") not in ENDED:
            return now - _time(call["created_at"]) < GIVE_UP
        if cid not in self.verdicts:
            # right after a call, Bland says "completed" while it is still filling in the rest
            settle = 30 if call.get("completed") or call.get("status") != "completed" else 180
            if now - ended_at(call, self.tz) < timedelta(seconds=settle):
                return True     # Bland is still working out who answered
            call = {**notify.get_call(cid), "metadata": meta}
            self.verdicts[cid] = judge(call, self.cfg)
            log.info("%s call: %s", meta["ticker"], self.verdicts[cid].result)
        v, ended = self.verdicts[cid], ended_at(call, self.tz)
        if v.result in ("heard", "stop") or (v.result == "cut off" and meta["n"] > 0):
            return self._close(cid)     # hanging up on a callback means they don't want another

        asked = v.result == "asked"
        waits = self.set["wait_minutes"]
        due = v.when if asked else (ended + timedelta(minutes=waits[meta["misses"]])
                                    if meta["misses"] < len(waits) else None)
        if meta["n"] >= self.set["max_callbacks"]:
            due = None
        if cid not in self.told and now - ended < TOO_LATE:
            self._tell(meta, v, due, ended, now)
        self.told.add(cid)

        reply = notify.latest_reply(meta["chain"], ended)
        if reply:
            word, at = reply
            if word == "ok":
                return self._close(cid)
            due, asked = at + timedelta(minutes=int(word)), True
        if due is None:
            # a button can still ask for a call for a while, unless this alert has used up its calls
            return meta["n"] < self.set["max_callbacks"] and now - ended < TOO_LATE or self._close(cid)
        if now < due:
            return True
        if self._pushed(meta, "end"):
            return self._close(cid)     # an earlier run already wrapped this one up
        self._close(cid)        # before dialing, so a failure can never ring the phone twice
        if now - due > TOO_LATE:
            log.warning("%s callback is too late, skipped", meta["ticker"])
            return False
        return self._call(meta, asked, now)

    def _close(self, cid: str) -> bool:
        self.done.add(cid)
        return False

    def _pushed(self, meta: dict, about: str) -> bool:
        """Did this or an earlier run already send that notification?"""
        try:
            return any(m.get("click") == _link(meta, about) for m in notify.recent_messages())
        except Exception as e:
            log.warning("could not read recent notifications: %s", type(e).__name__)
            return False

    def _update(self, meta: dict, now: datetime) -> Update:
        bars = None
        if meta["ticker"] != "TEST":
            try:
                bars = self.bars(meta["ticker"])
            except Exception as e:
                log.warning("no fresh price for %s: %s", meta["ticker"], type(e).__name__)
        return update(meta, bars, now.astimezone(data.NY), self.cfg)

    def _tell(self, meta: dict, v: Verdict, due: datetime | None, ended: datetime, now: datetime) -> None:
        """The notification that goes out the moment a call is missed."""
        if v.result == "asked":
            title = f"Calling you back about {meta['ticker']}"
        else:
            title = f"{'Missed call' if v.result == 'missed' else 'Call cut off'}: {meta['ticker']} alert"
        if self._pushed(meta, "miss"):
            return
        day = "" if due is None or due.date() == now.astimezone(self.tz).date() else f" on {due:%A}"
        plan = f"I'll call you at {clock(due)}{day}." if due else "I won't call again about this one."
        try:
            notify.send_push(title, f"{self._update(meta, now).text}\n\n{plan}", click=_link(meta, "miss"),
                             tag="telephone_receiver",
                             actions=notify.reply_buttons(meta["chain"], call=meta["n"] < self.set["max_callbacks"]))
        except Exception as e:
            log.error("missed-call notification failed: %s", type(e).__name__)

    def _call(self, meta: dict, asked: bool, now: datetime) -> bool:
        up = self._update(meta, now)
        if not up.alive and not asked:      # not worth a ring they didn't ask for
            notify.send_push(f"{meta['ticker']} trade is over", up.text + "\n\nNo callback needed.",
                             click=_link(meta, "end"))
            return False
        nxt = {**meta, "n": meta["n"] + 1, "misses": 0 if asked else meta["misses"] + 1}
        opening = "Hey, calling you back like you asked." if asked else "Hey, trying you again about an alert you missed."
        try:
            notify.place_call(f"{opening} {up.spoken}", f"WHERE IT STANDS NOW\n{up.spoken}\n\nTHE ORIGINAL ALERT\n{meta['details']}",
                              self.cfg, meta=nxt, leave_message=False)
        except Exception as e:
            log.error("callback for %s could not be placed: %s", meta["ticker"], type(e).__name__)
            notify.send_push(f"Could not call you back about {meta['ticker']}", up.text, click=_link(meta, "end"))
            return False
        log.info("%s callback placed", meta["ticker"])
        return True


def follow(cfg: dict, max_minutes: float = 300, poll_seconds: int = 30) -> bool:
    """Watch until every alert is dealt with. Returns True if time ran out with callbacks still waiting."""
    f, stop, failures = Follower(cfg), time.monotonic() + max_minutes * 60, 0
    while True:
        try:
            waiting, failures = f.step(data.now_ny()), 0
        except Exception as e:      # Bland unreachable: try again shortly
            failures += 1
            log.warning("could not check calls: %s", type(e).__name__)
            if failures >= 20:
                raise
            waiting = True
        if not waiting:
            return False
        if time.monotonic() >= stop:
            return True
        time.sleep(poll_seconds)
