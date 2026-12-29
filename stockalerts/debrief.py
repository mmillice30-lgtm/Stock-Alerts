"""End-of-day debrief: what happened today, what to look out for, what to prepare for next.

The time comes from config.yaml (debrief.time): "close" means just after the market
closes, otherwise a clock time in debrief.timezone. It goes out once per trading day.
"""
import csv
import json
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import alertlog, callprefs, data, movereason, names, notify, pricealerts, voices, wording
from . import technicals as ta
from .callprefs import CallPrefs
from .config import ROOT

log = logging.getLogger(__name__)
LATEST_PATH = ROOT / "logs" / "debrief.json"       # shown in the web app
SENT_PATH = ROOT / "logs" / "debriefs_sent.csv"    # stops a second debrief on the same day
SETTLE = timedelta(minutes=5)                      # let closing prices settle
LATEST_SEND = time(23, 0)                          # Eastern; keeps it on the same trading day
PUSH_LIMIT = 3000                                  # Apple silently drops notifications over 4 KB in total
INDEXES = [("SPY", "S&P 500"), ("QQQ", "Nasdaq 100"), ("DIA", "Dow")]

# Scheduled US reports that tend to move the whole market: pattern in Yahoo's name -> plain name
BIG_EVENTS = [
    (r"\bfed funds|\bfomc\b|fed.*(rate|minutes)", "Federal Reserve news"),
    (r"\bcore cpi|\bcpi\b", "consumer inflation (CPI)"),
    (r"non-?farm payroll|unemployment rate", "monthly jobs report"),
    (r"\bpce\b.*price|\bpce price", "PCE inflation, the Fed's favorite gauge"),
    (r"\bppi\b", "producer prices (PPI)"),
    (r"^gdp\b", "economic growth (GDP)"),
    (r"^retail sales", "retail sales"),
    (r"initial jobless", "weekly jobless claims"),
    (r"ism .*pmi", "ISM business survey"),
    (r"consumer confidence", "consumer confidence"),
]


# ---- When to send ----

def parse_time(value) -> time | None:
    """'close' -> None. Accepts '4:30 PM', '16:30', '4 pm'. A bare '6:30' means the evening."""
    if value is None or str(value).strip().lower() in ("", "close", "market close"):
        return None
    if isinstance(value, int) and value >= 60:     # YAML reads an unquoted 16:30 as 990 minutes
        value = f"{value // 60}:{value % 60:02d}"
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([ap])?\.?(?:m\.?)?", str(value).strip().lower())
    hour, minute = (int(m[1]), int(m[2] or 0)) if m else (99, 0)
    if hour > 23 or minute > 59 or (m[3] and not 1 <= hour <= 12):
        raise ValueError(f"debrief.time not understood: {value!r}. Use close, or a time like '4:30 PM'")
    if m[3]:
        hour = hour % 12 + (12 if m[3] == "p" else 0)
    elif 1 <= hour < 12:
        hour += 12
    return time(hour, minute)


def sessions(start: date, end: date) -> list[tuple[date, datetime]]:
    """NYSE trading days and their closing times (Eastern), including holidays and early closes."""
    import pandas_market_calendars as mcal
    sched = mcal.get_calendar("NYSE").schedule(start, end)
    return [(day.date(), row["market_close"].tz_convert(data.NY).to_pydatetime()) for day, row in sched.iterrows()]


def due_at(cfg: dict, day: date) -> datetime | None:
    """When the debrief should go out on `day` (Eastern), or None if the market is shut that day."""
    today = sessions(day, day)
    if not today:
        return None
    earliest = today[0][1] + SETTLE
    chosen = parse_time(cfg["debrief"].get("time"))
    if chosen is None:
        return earliest
    local = datetime.combine(day, chosen, ZoneInfo(cfg["debrief"]["timezone"])).astimezone(data.NY)
    return min(max(local, earliest), datetime.combine(day, LATEST_SEND, data.NY))


def already_sent(day: date) -> bool:
    if not SENT_PATH.exists():
        return False
    with open(SENT_PATH, newline="") as f:
        return any(r["Date"] == day.isoformat() for r in csv.DictReader(f))


def seconds_until_due(cfg: dict, now: datetime) -> float | None:
    """0 if it should go out now, None if there is nothing to send today."""
    if not cfg.get("debrief", {}).get("enabled") or already_sent(now.date()):
        return None
    due = due_at(cfg, now.date())
    return None if due is None else max(0.0, (due - now).total_seconds())


# ---- What to say ----

@dataclass
class Item:
    text: str
    ticker: str = ""
    personal: bool = False      # about Millice's own price alerts: sent to the phone, not shown in the public app
    spoken: bool = True         # worth saying out loud on a call
    mood: str = ""              # "up" (celebrate), "down" (alarm) or "" for the opening of a call
    plain: str = ""             # said instead by the easy-to-follow voices: dollar prices only
    full: str = ""              # said instead by the in-depth voices: points and percentages

    def said(self, how: str) -> "Item":
        """This item worded for a call (wording.PLAIN or FULL), or as written when `how` is empty."""
        return replace(self, text={wording.PLAIN: self.plain, wording.FULL: self.full}.get(how) or self.text)


def _name(ticker: str) -> str:
    """Everyday company name: 'Google' for 'Alphabet (Google)'. The ticker if the name is unknown."""
    name = names.name_for(ticker) or ticker
    return name[name.index("(") + 1:-1] if name.endswith(")") else name


def _say_names(item: Item) -> str:
    """Company names are easier to follow by ear than tickers."""
    if not item.ticker or item.ticker == "SPY":
        return item.text
    return re.sub(rf"\b{re.escape(item.ticker)}\b", _name(item.ticker), item.text)


def opening(lead: Item, prefs: CallPrefs) -> str:
    """The first words of a call, after the "Hey, <name>," that notify.place_call adds.
    Bland can't play sound clips, so the voice acts out the celebration or the alarm; the bracketed tags are
    Bland's own voice directions."""
    text = lead.text.removeprefix("Important: ")
    text = text[0].upper() + text[1:]
    if prefs.openings and lead.mood == "up":
        return f"[say excitedly] good news! Woohoo! {text}"
    if prefs.openings and lead.mood == "down":
        return f"[say loudly] heads up! Alert! Alert! [say confidently] {text}"
    return f"[say confidently] {text[0].lower() + text[1:] if text.startswith('Watch ') else text}"


@dataclass
class Debrief:
    day: date
    next_day: date
    today: list[Item] = field(default_factory=list)
    analysts: list[Item] = field(default_factory=list)
    watch: list[Item] = field(default_factory=list)
    prepare: list[Item] = field(default_factory=list)
    stocks: list["Day"] = field(default_factory=list)   # with the ratings, what a call can answer questions from
    rated: dict = field(default_factory=dict)
    lead: Item | None = None    # the one thing that matters most, said first

    @property
    def title(self) -> str:
        return f"Daily debrief: {self.day:%a %b} {self.day.day}"

    @property
    def next_label(self) -> str:
        return "tomorrow" if (self.next_day - self.day).days == 1 else f"{self.next_day:%A}"

    def sections(self, analysts: bool = True):
        return [("What happened today", self.today), ("What analysts said", self.analysts if analysts else []),
                ("Look out for", self.watch), (f"Prepare for {self.next_label}", self.prepare)]

    def text(self, analysts: bool = True, how: str = "") -> str:
        parts = [self.lead.said(how).text] if self.lead else []
        parts += [head.upper() + "\n" + "\n".join(f"- {i.said(how).text}" for i in items)
                 for head, items in self.sections(analysts) if items]
        out = "\n\n".join(parts)
        while len(out.encode()) > PUSH_LIMIT:
            out = out[:out.rindex("\n")]
        return out

    def details(self, analysts: bool = True, how: str = "") -> str:
        """Everything a call can answer questions from: the report plus a line on each watchlist stock."""
        facts = stock_facts(self.stocks, self.rated, analysts, how)
        return "\n\n".join([self.text(analysts, how)] + (["EACH STOCK\n" + "\n".join(facts)] if facts else []))

    def spoken(self, recap: bool = False, prefs: CallPrefs | None = None, how: str = "") -> str:
        """What a call reads out: the most important thing first, then a short summary.
        A recap skips what happened and covers only what's ahead. `how` is the voice's wording."""
        prefs = prefs or callprefs.owner()
        your = "Your" if self.lead else "your"      # with no lead, this follows "Hey, <name>,"
        parts = [f"{your} quick recap for {self.next_label}." if recap else f"{your} market report for {self.day:%A}."]
        if self.lead:
            parts.insert(0, opening(self.lead.said(how), prefs))
        for head, items in self.sections(prefs.analysts)[1 if recap else 0:]:
            lines = [i for i in items if (i.spoken or recap)
                     and not (items is not self.analysts and self.lead and i.ticker and i.ticker == self.lead.ticker)]
            lines = [_say_names(i.said(how)).rstrip(".") for i in lines[:3 if items is self.today else 2]]
            if lines:
                parts.append(f"{head}. " + ". ".join(lines) + ".")
        out = " ".join(parts + ["This is information only, not financial advice."])
        out = re.sub(r" \(RSI \d+\)| \([\d.]+\)", "", out)
        out = re.sub(r"([\d.]+)x its", r"\1 times its", out)
        return re.sub(r"\bMT\b", "Mountain time", out)

    def public_json(self) -> dict:
        top = [("Most important", [self.lead])] if self.lead else []
        return {"date": self.day.isoformat(), "title": self.title, "sections": [
            {"heading": head, "items": [{"text": i.text, "ticker": i.ticker} for i in items if not i.personal]}
            for head, items in top + self.sections()]}


@dataclass
class Day:
    """One stock's trading day, from daily bars."""
    ticker: str
    close: float
    prev: float                 # the close before
    change: float               # percent
    high: float
    low: float
    volume_x: float             # against its 20-day average
    rsi: float
    flags: list[str]


def read_day(ticker: str, bars, day: date) -> Day | None:
    """None when there is no bar for `day`, so stale prices are never reported as today's."""
    if len(bars) < 21 or bars.index[-1].date() != day:
        return None
    close, prev = float(bars["Close"].iloc[-1]), float(bars["Close"].iloc[-2])
    high, low = float(bars["High"].iloc[-1]), float(bars["Low"].iloc[-1])
    avg_vol = float(bars["Volume"].iloc[-21:-1].mean())
    vol_x = float(bars["Volume"].iloc[-1]) / avg_vol if avg_vol else 1.0
    rsi = float(ta.rsi(bars["Close"]).iloc[-1])
    flags = []
    if len(bars) >= 200:
        if high >= bars["High"].iloc[:-1].max():
            flags.append("hit a new 52-week high")
        elif low <= bars["Low"].iloc[:-1].min():
            flags.append("hit a new 52-week low")
    if len(bars) >= 51:
        sma = bars["Close"].rolling(50).mean()
        if close > sma.iloc[-1] and prev <= sma.iloc[-2]:
            flags.append(f"closed back above its 50-day average ({sma.iloc[-1]:.2f})")
        elif close < sma.iloc[-1] and prev >= sma.iloc[-2]:
            flags.append(f"closed below its 50-day average ({sma.iloc[-1]:.2f})")
    if vol_x >= 1.5:
        flags.append(f"traded {vol_x:.1f}x its normal volume")
    if rsi >= 70:
        flags.append(f"looks stretched after its run-up (RSI {rsi:.0f}), so a pullback is more likely")
    elif rsi <= 30:
        flags.append(f"looks oversold (RSI {rsi:.0f}), so a bounce is more likely")
    return Day(ticker, close, prev, (close / prev - 1) * 100, high, low, vol_x, rsi, flags)


def moved(pct: float) -> str:
    return "was flat" if abs(pct) < 0.05 else f"{'rose' if pct > 0 else 'fell'} {abs(pct):.1f}%"


def clock(when: datetime, tz: ZoneInfo) -> str:
    local = when.astimezone(tz)
    zone = {"America/Denver": "MT", "America/New_York": "ET", "America/Chicago": "CT",
            "America/Los_Angeles": "PT"}.get(tz.key, local.strftime("%Z"))
    return f"{local.strftime('%I:%M %p').lstrip('0')} {zone}"


def big_events(rows, day: date, tz: ZoneInfo) -> list[Item]:
    """rows: (name, region, time). Keeps the US reports that matter, one line per kind of report."""
    found: dict[str, datetime] = {}
    for name, region, when in rows:
        if region != "US" or when.astimezone(data.NY).date() != day:
            continue
        for pattern, plain in BIG_EVENTS:
            if re.search(pattern, name, re.I):
                found[plain] = min(when, found.get(plain, when))
                break
    return [Item(f"{plain[0].upper() + plain[1:]} at {clock(when, tz)}, which can move the whole market")
            for plain, when in sorted(found.items(), key=lambda kv: kv[1])][:4]


def alert_results(records: list[dict], day: date) -> list[Item]:
    rows = [r for r in records if str(r["Time (ET)"]).startswith(day.isoformat()) and r["Ticker"] != "TEST"]
    if not rows:
        return [Item("No trade alerts today")]
    items = [Item(f"{len(rows)} trade alert{'s' if len(rows) != 1 else ''} today")]
    for r in rows:
        try:
            result = f" ({float(r['Result %']):+.2f}%)"
        except (TypeError, ValueError):
            result = ""
        outcome = (r["Outcome"] or "Open").lower()
        items.append(Item(f"{r['Ticker']} alert at {float(r['Entry']):.2f}: {outcome}{result}", r["Ticker"],
                          spoken=len(rows) <= 3,
                          plain=f"{r['Ticker']} alert at {wording.dollars(float(r['Entry']))}: {outcome}"))
    return items


def direction(change: float) -> str:
    return "up" if change > 0 else "down"


def analyst_views(ticker: str, changes) -> Item | None:
    """The analyst news worth hearing about one stock: an upgrade, a downgrade, or a price target moved 10% or more.
    changes: see analysts.recent_changes. Repeats of an old view are left out."""
    ratings, targets = [], []
    for c in changes:
        move = (c.new_target / c.old_target - 1) if c.old_target and c.new_target else 0
        if c.action in ("upgrade", "downgrade"):
            to = f" to {c.new_rating}" if c.new_rating else ""
            ratings.append(f"{c.firm} {c.action}d {ticker}{to}")
        elif abs(move) >= 0.1:
            targets.append((abs(move), f"{c.firm} {'raised' if move > 0 else 'cut'} its {ticker} price target "
                                       f"from ${c.old_target:g} to ${c.new_target:g}"))
    lines = ratings + [text for _, text in sorted(targets, reverse=True)]
    if not lines:
        return None
    more = len(lines) - 1
    return Item(lines[0] + (f", and {more} other analyst{'s' * (more > 1)} also changed their view" if more else ""), ticker)


def near_words(name: str, now: float, price: float) -> dict:
    """How calls say that a stock is close to one of the person's price alerts."""
    return {"plain": f"{name} is at {wording.dollars(now)}, close to your {wording.dollars(price)} price alert.",
            "full": f"{name} is at {now:.2f}, {wording.change(now, price)}, from your {price:g} price alert."}


def stock_facts(stocks: list[Day], rated: dict, analysts: bool = True, how: str = "") -> list[str]:
    """One line per stock for questions on a call: today's prices, our ratings and the analysts' views."""
    out = []
    for x in stocks:
        move = wording.moved(x.prev, x.close, how) if how else f"{moved(x.change)} to {x.close:.2f}"
        low, high = (wording.dollars(p) if how == wording.PLAIN else f"{p:.2f}" for p in (x.low, x.high))
        line = f"{_name(x.ticker)} ({x.ticker}): {move}, day's range {low} to {high}"
        if x.rsi == x.rsi:      # not NaN
            line += f", RSI {x.rsi:.0f}"
        r = (rated.get("stocks") or {}).get(x.ticker.replace(".", "-"))
        if r:
            line += f". Ratings: day trading {r['day']}, long term {r['long']}"
            if analysts and (a := r.get("analysts")):
                line += f". Analysts: {a['buy']} say buy, {a['hold']} hold, {a['sell']} sell"
                if "target" in a:
                    line += f", average price target {a['target']:.2f}"
        out.append(line + ".")
    if rated.get("date"):
        out.append(f"Ratings{' and analyst counts' if analysts else ''} use prices through {rated['date']}. Ratings go from 0 to 100, compared "
                   "with other big US stocks. A high day trading rating means bigger price swings are likely. A high long "
                   "term rating means the stock has been steadier. Neither says the price will go up"
                   + (", and in our tests analyst views did not reliably predict it either." if analysts else "."))
    return out


def pick_lead(d: Debrief, market, stocks: list[Day], flagged: list[Day], records, soon, near, vix_level) -> Item:
    """The one thing that matters most right now and why. Says so plainly when nothing is urgent."""
    found: list[tuple[float, Item]] = []

    def add(score, text, ticker="", personal=False, mood="", plain="", full=""):
        found.append((score, Item(f"Important: {text}", ticker, personal=personal, mood=mood,
                                  plain=plain and f"Important: {plain}", full=full and f"Important: {full}")))

    spy = next((x for name, x in market if name == "S&P 500"), None)
    if spy and abs(spy.change) >= 1.5:
        add(60 + abs(spy.change), f"the whole market {moved(spy.change)} today, so most stocks were pulled the same way.",
            mood=direction(spy.change),
            plain=f"the whole market {wording.loosely(spy.change)} today, so most stocks were pulled the same way.")
    if vix_level and vix_level >= 25:
        add(55, f"the VIX fear gauge is high, at {vix_level:.0f}. Expect bigger swings in every stock.")
    big = max(stocks, key=lambda x: abs(x.change))
    if abs(big.change) >= 4:
        name, check = _name(big.ticker), "If you own it, check that one first."
        add(50 + abs(big.change), f"{name} {moved(big.change)} today, to {big.close:.2f}. {check}", big.ticker,
            mood=direction(big.change), **{how: f"{name} {wording.moved(big.prev, big.close, how)} today. {check}"
                                           for how in (wording.PLAIN, wording.FULL)})
    for when, t in soon:
        if d.day < when <= d.next_day:
            add(48, f"{_name(t)} is due to report earnings {d.next_label}. "
                    "The price can jump or drop sharply on the news.", t)
    for ticker, away, price in near:
        if away <= 0.01:
            now = next(x.close for x in stocks if x.ticker == ticker)
            add(47, f"{_name(ticker)} is only {away:.1%} from your {price:g} price alert.", ticker, True,
                **near_words(_name(ticker), now, price))
    for r in records:
        if str(r["Time (ET)"]).startswith(d.day.isoformat()) and r.get("Outcome") in ("Target hit", "Stopped out"):
            what = "hit its target" if r["Outcome"] == "Target hit" else "hit its stop price"
            add(45, f"today's {_name(r['Ticker'])} alert {what}. If you took that trade, check where you stand.",
                r["Ticker"], mood="up" if r["Outcome"] == "Target hit" else "down")
    average = sum(x.change for x in stocks) / len(stocks)
    if abs(average) >= 1:
        add(42, f"your list {moved(average)} on average today.", mood=direction(average),
            plain=f"your list went {direction(average)} overall today.")
    for item in d.prepare:
        if re.search(r"Federal Reserve|CPI|jobs report|PCE", item.text):
            add(40, f"{d.next_label}, {item.text[0].lower() if not item.text.startswith('PCE') else 'P'}{item.text[1:]}.")
            break
    if found:
        return max(found, key=lambda f: f[0])[1]
    # A calm day still opens with something specific; "nothing urgent" first only invites people to hang up
    x = flagged[0] if flagged else big
    when = d.next_label if d.next_label == "tomorrow" else f"on {d.next_label}"
    why = f"and it {x.flags[0]}" if x.flags else "the biggest move on your list"
    watch, rest = f"Watch {_name(x.ticker)} {when}.", f"{why}. Nothing else looks urgent."
    return Item(f"{watch} It {moved(x.change)} today to {x.close:.2f}, {rest}", x.ticker,
                **{how: f"{watch} It {wording.moved(x.prev, x.close, how)} today, {rest}"
                   for how in (wording.PLAIN, wording.FULL)})


def build(cfg: dict, day: date, *, get_daily, get_earnings, get_events, records, rules, reason_for=None,
          get_analysts=None, rated=None) -> Debrief:
    """Put the debrief together. The get_* functions fetch data, so tests can pass fakes."""
    tz = ZoneInfo(cfg["debrief"]["timezone"])
    upcoming = sessions(day + timedelta(days=1), day + timedelta(days=10))
    next_day, next_close = upcoming[0]
    d = Debrief(day, next_day)

    def safe(what, fn, default):
        try:
            return fn()
        except Exception as e:
            log.warning("debrief: %s unavailable: %s", what, e)
            return default

    def read(t):
        return safe(t, lambda: read_day(t, get_daily(t), day), None)

    # Today
    market = [(name, x) for t, name in INDEXES if (x := read(t))]
    stocks = [x for t in cfg["watchlist"] if (x := read(t))]
    if not market or len(stocks) < len(cfg["watchlist"]) / 2:
        raise RuntimeError("not enough of today's prices are available yet")
    d.today.append(Item("Market: " + ", ".join(f"{name} {moved(x.change)}" for name, x in market),
                        plain="Market: " + ", ".join(f"{name} {wording.loosely(x.change)}" for name, x in market)))
    ranked = sorted(stocks, key=lambda x: x.change, reverse=True)
    gainers = [x for x in ranked if x.change >= 0.5][:3]
    losers = [x for x in reversed(ranked) if x.change <= -0.5][:3]
    for x in gainers + losers:
        why = safe(f"{x.ticker} news", lambda: reason_for(x.ticker, x.change), None) if reason_for and abs(x.change) >= 2 else None
        d.today.append(Item(f"{x.ticker} {moved(x.change)} to {x.close:.2f}" + (f". {why}" if why else ""),
                            x.ticker, spoken=x in (gainers[:1] + losers[:1]),
                            plain=f"{x.ticker} {wording.moved(x.prev, x.close, wording.PLAIN)}"
                                  + (f". {wording.plain_news(why)}" if why else ""),
                            full=f"{x.ticker} {wording.moved(x.prev, x.close, wording.FULL)}" + (f". {why}" if why else "")))
    if not gainers and not losers:
        d.today.append(Item("A quiet day: nothing on the watchlist moved more than half a percent",
                            plain="A quiet day: nothing on the watchlist moved much"))
    d.today += alert_results(records, day)

    # What analysts said since the last trading day, biggest movers first
    if get_analysts:
        since = sessions(day - timedelta(days=10), day - timedelta(days=1))[-1][0] + timedelta(days=1)
        for x in sorted(stocks, key=lambda x: abs(x.change), reverse=True):
            changes = safe(f"{x.ticker} analysts", lambda: get_analysts(x.ticker, since), [])
            if view := analyst_views(x.ticker, changes):
                d.analysts.append(view)
        d.analysts = d.analysts[:5]

    # Look out for
    vix_level = None
    vix = safe("VIX", lambda: get_daily("^VIX"), None)
    if vix is not None and len(vix) >= 2 and vix.index[-1].date() == day:
        level, before = float(vix["Close"].iloc[-1]), float(vix["Close"].iloc[-2])
        vix_level = level
        if level >= 20 or level / before >= 1.1:
            d.watch.append(Item(f"Nerves are up: the VIX fear gauge is at {level:.0f} (was {before:.0f}). "
                                "Expect bigger swings"))
    flagged = sorted((x for x in stocks if x.flags), key=lambda x: (len(x.flags), abs(x.change)), reverse=True)
    d.watch += [Item(f"{x.ticker} " + " and ".join(x.flags[:3]), x.ticker) for x in flagged[:5]]
    if not d.watch:
        d.watch.append(Item("No warning signs on the watchlist"))

    # Prepare for the next session
    gap = (next_day - day).days
    if gap > 1 and not (day.weekday() == 4 and gap == 3):
        d.prepare.append(Item(f"The market is closed until {next_day:%A, %B} {next_day.day}"))
    if next_close.time() < data.MARKET_CLOSE:
        d.prepare.append(Item(f"Short day: the market closes early, at {clock(next_close, tz)}"))
    d.prepare += safe("economic calendar", lambda: big_events(get_events(next_day), next_day, tz), [])
    soon = []
    for t in cfg["watchlist"]:
        for when in safe(f"{t} earnings", lambda: get_earnings(t), []):
            if day <= when <= day + timedelta(days=7):
                soon.append((when, t))
                break
    for when, t in sorted(soon):
        if when == day:
            text = f"{t} was due to report earnings today, so it may jump at the open"
        elif when <= next_day:
            text = f"{t} is due to report earnings {d.next_label}. Expect a big move either way"
        else:
            text = f"{t} earnings are coming up on {when:%A}"
        d.prepare.append(Item(text, t))
    prices, near = {x.ticker: x.close for x in stocks}, []
    for rule in rules:
        p = prices.get(rule.ticker)
        if p and not pricealerts.crossed(rule, p) and abs(rule.price / p - 1) <= 0.03:
            near.append((rule.ticker, abs(rule.price / p - 1), rule.price))
            d.prepare.append(Item(f"{rule.ticker} is {abs(rule.price / p - 1):.1%} from your "
                                  f"{rule.price:g} price alert", rule.ticker, personal=True,
                                  **near_words(rule.ticker, p, rule.price)))
    spy = next((x for name, x in market if name == "S&P 500"), None)
    if spy:
        d.prepare.append(Item(f"Market levels: SPY above {spy.high:.2f} (today's high) is a sign of strength, "
                              f"below {spy.low:.2f} (today's low) a sign of weakness", "SPY", spoken=False,
                              plain=f"Market levels: SPY above {wording.dollars(spy.high)} (today's high) is a sign of "
                                    f"strength, below {wording.dollars(spy.low)} (today's low) a sign of weakness"))
    d.stocks, d.rated = stocks, rated or {}
    d.lead = pick_lead(d, market, stocks, flagged, records, soon, near, vix_level)
    return d


# ---- Real data and delivery ----

def _earnings_dates(ticker: str) -> list[date]:
    import yfinance as yf
    return sorted((yf.Ticker(ticker).calendar or {}).get("Earnings Date") or [])


def _economic_events(day: date) -> list[tuple]:
    import pandas as pd
    import yfinance as yf
    cal, rows = yf.Calendars(), []
    for offset in range(0, 500, 100):       # Yahoo returns every country, 100 at a time
        df = cal.get_economic_events_calendar(start=day, end=day + timedelta(days=1), limit=100, offset=offset)
        for name, r in df.iterrows():
            when = pd.Timestamp(r["Event Time"])
            if pd.notna(when):
                rows.append((str(name), r["Region"], (when.tz_localize("UTC") if when.tz is None else when).to_pydatetime()))
        if len(df) < 100:
            break
    log.info("US reports on %s: %s", day, sorted({n for n, region, _ in rows if region == "US"}))
    return rows


def _reason_for(day: date, bars_for):
    """Look up a headline that fits a stock's move, published between the previous close and now."""
    def look(ticker: str, change: float) -> str | None:
        before = [d.date() for d in bars_for(ticker).index if d.date() < day][-1]
        info = data.fundamentals(ticker)
        known_as = movereason.company_names(ticker, info)
        h = movereason.pick_headline(data.news(ticker), ticker, known_as, change,
                                     datetime.combine(before, data.MARKET_CLOSE, data.NY), data.now_ny(),
                                     movereason.group_pattern(info))
        return f"Possible reason, from {h.source}: {h.title}" if h and h.supports_move else None
    return look


def _analyst_changes():
    """The analyst lookup, or None while this version of the app doesn't have one."""
    try:
        from . import analysts
    except ImportError:
        return None
    return analysts.recent_changes


def _rated() -> dict:
    """The latest saved stock ratings, or nothing if they can't be read."""
    try:
        return json.loads((ROOT / "logs" / "ratings.json").read_text())
    except (OSError, ValueError) as e:
        log.warning("debrief: ratings unavailable: %s", e)
        return {}


def build_live(cfg: dict, day: date, get_daily=data.daily) -> Debrief:
    fired = pricealerts.fired_keys()
    return build(cfg, day, get_daily=get_daily, get_earnings=_earnings_dates, get_events=_economic_events,
                 records=alertlog.CsvLog().records(),
                 rules=[r for r in pricealerts.load_rules() if r.key not in fired],
                 reason_for=_reason_for(day, get_daily), get_analysts=_analyst_changes(), rated=_rated())


def send(cfg: dict, now: datetime) -> list[str]:
    """Build today's debrief, publish it to the web app and send it. Raises if nothing got through."""
    d = build_live(cfg, now.date())
    LATEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    LATEST_PATH.write_text(json.dumps(d.public_json(), indent=1) + "\n")
    how = voices.current(cfg, "debrief", callprefs.owner().voice).wording
    sent = notify.deliver_debrief(d.title, d.text(), d.spoken(how=how), cfg, mood=d.lead.mood if d.lead else "",
                                  details=d.details(how=how))
    if not sent:
        raise RuntimeError("the debrief could not be delivered on any channel")
    new = not SENT_PATH.exists()
    with open(SENT_PATH, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["Date", "Sent at (ET)", "Sent via"])
        w.writerow([now.date().isoformat(), now.strftime("%Y-%m-%d %H:%M"), ", ".join(sent)])
    return sent
