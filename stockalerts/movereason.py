"""Say why a stock may be moving, for the phone calls.

Uses today's price change plus Yahoo Finance headlines (free, through yfinance). A headline is
never proof of a cause, so it is always quoted with its source, and only called a "possible
reason" when it points the same way as the move. With no fitting headline, the call says so.
"""
import logging
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from . import data, wording

log = logging.getLogger(__name__)

MIN_MOVE_PCT = 1.0      # smaller moves are everyday noise, so no headline is offered as their reason
MAX_HEADLINE = 160      # characters read aloud

# Names headlines use when they differ from Yahoo's company name
ALIASES = {"GOOGL": ["Google", "Alphabet"], "GOOG": ["Google", "Alphabet"], "JPM": ["JPMorgan", "JP Morgan"],
           "META": ["Meta"], "AMD": ["AMD"], "AMZN": ["Amazon"], "NVDA": ["Nvidia"]}
# First words that don't identify a company by themselves
GENERIC = {"advanced", "american", "applied", "bank", "capital", "first", "general", "global", "international",
           "national", "new", "the", "united", "us", "u.s.", "western"}
SUFFIX = re.compile(r"[,\s]+(inc|corp|corporation|co|company|ltd|plc|n\.v|s\.a|holdings?|group|& co)\.?$", re.I)
# Tickers that are also everyday capitalised words in headlines
WORD_TICKERS = {"AI", "ALL", "ARE", "CEO", "EV", "IPO", "IT", "NOW", "ON", "SO", "US"}

UP = re.compile(r"\b(jump|surg|soar|ris(?:e|es|ing)\b|rall(?:y|ies)|climb|gain|rebound|pop(?:s|ped)?\b|higher|beats?\b|"
                r"tops?\b|upgrad|record high|raises? (?:its |full-year |annual )?(?:forecast|guidance|outlook|price target)|"
                r"approv|buyback|better-than-expected)", re.I)
DOWN = re.compile(r"\b(fall|fell\b|drop|slid|slump|plung|tumbl|sink|sank\b|declin|lower\b|loses\b|losses\b|selloff|sell-off|"
                  r"miss(?:es|ed)?\b|weak|downgrad|cuts?\b|recall|lawsuit|sued\b|sues\b|probe|investigat|antitrust|"
                  r"layoff|warns?\b|warning|disappoint|delay|halt|worse-than-expected)", re.I)
EVENT = re.compile(r"\b(earnings|results|revenue|sales\b|profit|forecast|guidance|outlook|deliver(?:y|ies)|merger|acqui|"
                   r"takeover|deal\b|dividend|stock split|price target|tariff|(?:new|names|interim|taps) .*ceo\b|ceo (?:steps|to step|resigns|departs)|fda\b|contract|partnership)", re.I)
# Moves over days or months, which say nothing about why the stock is moving today
OLD_MOVE = re.compile(r"\b(\d+|several|two|three|five) (trading )?(days|weeks|months|years)\b|"
                      r"\b(this|past|last) (week|month|year|quarter)\b|\b(ytd|year to date|in 20\d\d)\b", re.I)
THE_STOCK = re.compile(r"\b(the|its) (stock|shares)\b", re.I)
# How headlines name a whole group of stocks, by Yahoo's industry or sector name
GROUPS = [("semiconductor", r"\b(chip(?:maker)?|semiconductor) (stocks|shares|sector)\b"),
          ("software", r"\bsoftware (stocks|shares|sector)\b"),
          ("bank", r"\bbank(?:ing)? (stocks|shares|sector)\b"),
          ("oil", r"\b(oil|energy) (stocks|shares|sector)\b"),
          ("airline", r"\bairline (stocks|shares|sector)\b"),
          ("retail", r"\bretail(?:er)? (stocks|shares|sector)\b"),
          ("technology", r"\btech(?:nology)? (stocks|shares|sector)\b")]


@dataclass
class Headline:
    title: str
    source: str
    summary: str
    supports_move: bool


@dataclass
class MoveReason:
    spoken: str = ""    # read out on the call, with points and percentages
    details: str = ""   # background the voice can use if asked
    plain: str = ""     # read out instead by the easy-to-follow voices: dollar prices only

    def said(self, how: str) -> str:
        return self.plain if how == wording.PLAIN else self.spoken


def company_names(ticker: str, info: dict) -> list[str]:
    """Names to look for in headlines, the best one to say aloud first."""
    names = list(ALIASES.get(ticker, []))
    full = (info.get("shortName") or info.get("longName") or "").strip()
    while SUFFIX.search(full):
        full = SUFFIX.sub("", full).strip(" ,")
    if full:
        first = full.split()[0].strip(",")
        if len(first) >= 4 and first.lower() not in GENERIC:
            names.append(first)
        names.append(full)
    names += [n.capitalize() for n in names if n.isupper() and len(n) > 4]   # NVIDIA is "Nvidia" in headlines
    return list(dict.fromkeys(names))


def _mentions(title: str, ticker: str, names: list[str]) -> bool:
    if any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", title) for n in names):
        return True
    t = re.escape(ticker)
    if re.search(rf"(\$|\(|:\s?){t}\b", title):
        return True
    return len(ticker) > 1 and ticker not in WORD_TICKERS and bool(re.search(rf"(?<![\w.]){t}(?!\w)", title))


def _clean(text, limit: int) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "..."


def group_pattern(info: dict) -> str | None:
    kind = f"{info.get('industry') or ''} {info.get('sector') or ''}".lower()
    return next((pattern for word, pattern in GROUPS if word in kind), None)


def _relevant_sentences(title: str, ticker: str, names: list[str]):
    """The sentences of a headline that are about this company. A quoted remark or question isn't news."""
    named = False
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z‘“'\"])", title):
        mentioned = _mentions(sentence, ticker, names)
        if (mentioned or (named and THE_STOCK.search(sentence))) and sentence[0] not in "‘“'\"" \
                and not sentence.endswith("?"):
            yield sentence
        named = named or mentioned


def pick_headline(items: list[dict], ticker: str, names: list[str], change_pct: float | None,
                  since: datetime, now: datetime, group: str | None = None) -> Headline | None:
    """The best recent headline that names the company, or None. Skips ones that contradict the move.

    On a big move, news of its whole group moving the same way ("Chip stocks sink as...") also counts,
    but a company headline that explains the move wins over it.
    """
    best, best_rank = None, None
    big_move = change_pct is not None and abs(change_pct) >= MIN_MOVE_PCT
    for item in items or []:
        c = item.get("content") or {}
        title, source = _clean(c.get("title"), MAX_HEADLINE), _clean((c.get("provider") or {}).get("displayName"), 40)
        try:
            published = datetime.fromisoformat(str(c.get("pubDate")).replace("Z", "+00:00"))
            in_window = since <= published <= now
        except (TypeError, ValueError):
            continue
        if not (title and source and in_window):
            continue
        for text in _relevant_sentences(title, ticker, names):
            up, down = bool(UP.search(text)), bool(DOWN.search(text))
            one_way = up != down
            if one_way and change_pct and up != (change_pct > 0):
                continue
            if OLD_MOVE.search(text) or not (up or down or EVENT.search(text)):
                continue    # old moves, opinion pieces, lists and the like
            supports = one_way and big_move
            rank = (2 if supports else 0, published)
            if best_rank is None or rank > best_rank:
                best, best_rank = Headline(text, source, _clean(c.get("summary"), 300), supports), rank
        if group and big_move and re.search(group, title, re.I) and not title.endswith("?"):
            up, down, rank = bool(UP.search(title)), bool(DOWN.search(title)), (1, published)
            if up != down and up == (change_pct > 0) and not OLD_MOVE.search(title) \
                    and (best_rank is None or rank > best_rank):
                best, best_rank = Headline(title, source, _clean(c.get("summary"), 300), True), rank
    return best


def describe(name: str, before: float | None, price: float, headline: Headline | None, news_ok: bool) -> MoveReason:
    """before: the last close, or None when it isn't known."""
    parts, details, plain = [], [], []
    if before is not None:
        if wording.flat(before, price):
            parts.append(f"{name} is flat today.")
            plain.append(parts[0])
        else:
            way = "up" if price > before else "down"
            parts.append(f"{name} is {way} {wording.change(before, price)}, today.")
            plain.append(f"{name} {wording.moved(before, price, wording.PLAIN)} today.")
        details.append(f"{parts[0]} The last close was {before:.2f} and it is now {price:.2f}.")
    if headline:
        lead = "Possible reason" if headline.supports_move else "In the news"
        end = "" if headline.title[-1] in ".?!" else "."
        parts.append(f"{lead}, from {headline.source}: {headline.title}{end}")
        news = wording.plain_news(parts[-1])
        plain.append(news if news == parts[-1] else f"{news}.")
        details.append(f'Headline from {headline.source}: "{headline.title}"')
        if headline.summary:
            details.append(f'Article summary: "{headline.summary}"')
        details.append("The headline is not confirmed as the cause of the move.")
    elif news_ok:
        parts.append("I didn't find a clear headline behind the move.")
        plain.append(parts[-1])
        details.append("No clear headline was found, so the cause of the move is unknown.")
    else:
        parts.append("I couldn't check the news.")
        plain.append(parts[-1])
        details.append("The news could not be checked, so the cause of the move is unknown.")
    return MoveReason(" ".join(parts), "\n".join(details), " ".join(plain))


def explain(ticker: str, price: float, now: datetime | None = None) -> MoveReason:
    """Look up today's move and the news. Never raises: a failed lookup must not stop an alert."""
    now = now or data.now_ny()
    try:
        info = data.fundamentals(ticker)
        names = company_names(ticker, info)
        last_close, change, since = None, None, now - timedelta(hours=24)
        try:
            daily = data.daily(ticker, period="1mo")
            before = daily[daily.index.date < now.date()]
            if not before.empty:
                last_close = float(before["Close"].iloc[-1])
                change = (price / last_close - 1) * 100
                since = datetime.combine(before.index[-1].date(), time(16, 0), tzinfo=data.NY)
        except Exception as e:
            log.warning("day change unavailable for %s: %s", ticker, e)
        try:
            headline, news_ok = pick_headline(data.news(ticker), ticker, names, change, since, now,
                                              group_pattern(info)), True
        except Exception as e:
            log.warning("news unavailable for %s: %s", ticker, e)
            headline, news_ok = None, False
        return describe(names[0] if names else ticker, last_close, price, headline, news_ok)
    except Exception as e:
        log.warning("no move reason for %s: %s", ticker, e)
        return MoveReason()


# Chart signals in plain words, without percentages, most telling first. Patterns match the wording in technicals.py.
SIGNALS = [
    (r"[\d.]+% lower over 5 days", "it has dropped over the past five days"),
    (r"above its 200-day average", "its long-term trend is still up"),
    (r"broke opening-range high", "it broke above its opening range"),
    (r"broke opening-range low", "it broke below its opening range"),
    (r"volume ([\d.]+)x normal", r"volume is \1 times normal"),
    (r"above VWAP", "it's above its average price for the day"),
    (r"below VWAP", "it's below its average price for the day"),
    (r"MACD momentum rising", "momentum is rising"),
    (r"MACD momentum falling", "momentum is falling"),
    (r"9 EMA above 21 EMA", "its short-term trend is up"),
    (r"9 EMA below 21 EMA", "its short-term trend is down"),
]


# Company facts that hold a percentage. Patterns match the wording in fundamentals.py.
FACTS = [
    (r"revenue growing", "sales are growing"),
    (r"earnings growing", "profits are growing"),
    (r"profit margin", "it keeps a good share of its sales as profit"),
    (r"ROE", "it earns a good return on its money"),
    (r"upside to analyst target", "analysts expect a higher price"),
]


def plain_signals(reason: str) -> str:
    """Turn an alert's written reason into one spoken sentence: two chart signals and one fundamental."""
    tech, _, rest = reason.partition(" Fundamentals: ")
    said = []
    for pattern, words in SIGNALS:
        m = re.search(pattern, tech)
        if m:
            said.append(m.expand(words))
    said = said[:2]
    fund = rest.split(" Watch: ")[0].rstrip(".").split(", ")[0]
    if fund and fund != "fundamentals neutral":
        fund = next((words for pattern, words in FACTS if re.search(pattern, fund)), re.sub(r" \(.*?\)", "", fund))
        said.append(f"on the company side, {fund}")
    return f"Why this alert: {', and '.join([', '.join(said[:-1]), said[-1]]) if len(said) > 1 else said[0]}." if said else ""
