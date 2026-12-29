"""Call voices: each one sets how the caller sounds and how deep the explanation goes.

Voices are listed under call_voices in config.yaml, and alerts.call_voice picks one. A style is
"casual" (everyday words, short), "professional" (trading terms, full detail) or "semi-casual"
(relaxed but in depth on stock alerts, and casual on the daily debrief). Casual calls give plain dollar
prices; the in-depth ones add points and percentages (see wording.py).
"""
import logging
import re
from dataclasses import dataclass

from . import movereason, names, wording
from .config import env
from .pullback import is_pullback
from .wording import dollars

log = logging.getLogger(__name__)

BUILT_IN = {"matthew": "Matthew", "river": "River", "karen": "Karen"}   # Bland's named voices
VOICE_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)

DOLLARS_ONLY = (
    "Never say points, percent or percentages, even when the details have them. For a price move, say the two "
    "dollar prices, like: it fell from $130 to $120. For anything else, use words, like: sales are growing fast. "
    "If they ask for the percentage themselves, you can give it. "
)
POINTS_AND_PERCENT = (
    "When you say how far a price moved, give both the points and the percentage where the details have them. "
    "A point is one dollar of share price. "
)

STYLES = {
    "casual": (
        "You are a friendly, relaxed caller talking to a casual day trader, like a friend who knows stocks. "
        "Use everyday words and short sentences. Give the short version first and only go deeper if asked. "
        "Avoid trading jargon; if you must use a term, say what it means in a few words. "
        + DOLLARS_ONLY +
        "Keep your own part under two minutes, but stay for their questions. "
    ),
    "semi-casual": (
        "You are a friendly, relaxed caller who gives a day trader the full picture on a stock alert. "
        "Talk like a knowledgeable friend, but go in depth: the setup, the chart readings, the risk and "
        "reward, the company's numbers, and what would show the idea is wrong, using only figures in the "
        "details. Trading terms are fine; explain each in a few words the first time. "
        + POINTS_AND_PERCENT +
        "Keep the call under four minutes. "
    ),
    "professional": (
        "You are a formal, precise caller briefing an experienced professional trader. "
        "Use standard trading terminology without defining it. When asked, explain in depth: the setup, "
        "VWAP, EMA, MACD, RSI and relative volume readings, the risk and reward, the fundamentals, and "
        "what would invalidate the trade, using only figures in the details. "
        + POINTS_AND_PERCENT +
        "Keep the call under four minutes. "
    ),
}
MAX_MINUTES = {"casual": 5, "semi-casual": 5, "professional": 5}     # leaves room for questions
# Styles that change with the kind of call: semi-casual saves the depth for stock alerts
BY_KIND = {("semi-casual", "debrief"): "casual"}
DEFAULT_STYLE = "casual"


@dataclass
class Voice:
    sound: str | None   # Bland voice name or ID; None leaves it to Bland
    style: str

    @property
    def instructions(self) -> str:
        return STYLES[self.style]

    @property
    def max_minutes(self) -> int:
        return MAX_MINUTES[self.style]

    @property
    def wording(self) -> str:
        return wording.PLAIN if self.style == "casual" else wording.FULL


def _sound(value) -> str | None:
    """A voice Bland will accept, or None. Bland refuses the whole call when the voice is unknown."""
    value = str(value or "").strip()
    return value if VOICE_ID.fullmatch(value) else BUILT_IN.get(value.lower())


def _resolve(cfg: dict | None, pick: str | None = None) -> tuple[Voice, list[str]]:
    cfg = cfg or {}
    problems = []
    choices = {str(k).lower(): v or {} for k, v in (cfg.get("call_voices") or {}).items()}
    picked = str(pick or env("CALL_VOICE") or (cfg.get("alerts") or {}).get("call_voice") or DEFAULT_STYLE).strip()

    if picked.lower() in choices:
        entry = choices[picked.lower()]
    elif _sound(picked):
        entry = {"voice": picked}       # a Bland voice named directly
    else:
        if picked.lower() != DEFAULT_STYLE:
            problems.append(f"call voice {picked!r} is not one of: {', '.join(choices) or 'none set'}")
        entry = choices.get(DEFAULT_STYLE, {})

    style = str(entry.get("style") or DEFAULT_STYLE).lower()
    if style not in STYLES:
        problems.append(f"call style {style!r} is not one of: {', '.join(STYLES)}")
        style = DEFAULT_STYLE
    if entry.get("voice") and not _sound(entry["voice"]):
        problems.append(f"{entry['voice']!r} is not a Bland voice name or ID")
    return Voice((not pick and env("BLAND_VOICE")) or _sound(entry.get("voice")), style), problems


def current(cfg: dict | None, kind: str = "alert", pick: str | None = None) -> Voice:
    """The chosen voice for this kind of call ("alert" or "debrief"). `pick` is one person's own choice. A bad setting falls back
    rather than losing the call."""
    voice, problems = _resolve(cfg, pick)
    for p in problems:
        log.warning("%s", p)
    voice.style = BY_KIND.get((voice.style, kind), voice.style)
    return voice


def problems(cfg: dict | None) -> list[str]:
    return _resolve(cfg)[1]


def paced(text: str, slow: bool = False) -> str:
    """Slow the reading down with a longer pause after each sentence. Bland has no speed setting.
    `slow` also pauses after every comma and colon."""
    text = re.sub(r"(?<=[.!?]) (?=[A-Z])", " … ", text)
    return re.sub(r"(?<=[,;:]) (?!…)", " … ", text) if slow else text


def trade_opening(a, move_spoken: str, style: str) -> str:
    """What the caller says first about a trade alert, right after "Hey, <name>," (added by notify.place_call)."""
    text = {"casual": _casual, "semi-casual": _semi_casual, "professional": _professional}[style](a)
    return " ".join(p for p in (*text, move_spoken) if p)


def _who(a) -> str:
    """Company name with its ticker, or one of them when they're the same (AMD) or the name is unknown."""
    name = names.name_for(a.ticker)
    return a.ticker if name.upper() == a.ticker.upper() else names.label(a.ticker)


def _rating(a) -> str:
    """For 1-10 day trades the rating is a past win rate, so say it as one."""
    if not is_pullback(a.setup):
        return ""
    return (f"In past tests, about {a.confidence:.0f} out of 100 trades like this made money. "
            "The plan is to hold it for up to 10 trading days.")


def _casual(a) -> list[str]:
    if a.direction == "long":
        idea, stop = "looks like a possible buy", "drops to"
    else:
        idea, stop = "looks like it could fall, so it's a possible short", "climbs to"
    return [
        f"quick stock alert. {_who(a)} {idea} around {dollars(a.entry)}.",
        f"If it {stop} {dollars(a.stop)}, that's when to get out. The goal is {dollars(a.target)}.",
        _rating(a) or f"The app scores this one {a.confidence:.0f} out of 100.",
        movereason.plain_signals(a.reason),
    ]


def _readings(a) -> tuple[str, str]:
    """Every chart signal, and the company facts, worded to be read aloud."""
    tech, _, fund = a.reason.partition(" Fundamentals: ")
    tech = tech.removeprefix(f"{a.setup}: ")
    extra = [] if "RSI" in tech else [f"RSI {a.rsi:.0f}"]
    if "x normal" not in tech:
        extra.append(f"relative volume {a.rel_volume:.1f}")
    return ", ".join([tech.rstrip("."), *extra]).replace("x normal", " times normal"), fund


def _semi_casual(a) -> list[str]:
    risk = abs(a.entry - a.stop)
    idea, stop = ("possible buy", "drops to") if a.direction == "long" else ("possible short", "climbs to")
    reward = f", for a goal of about {abs(a.target - a.entry) / risk:.1f} times that" if risk else ""
    tech, fund = _readings(a)
    tech = tech.replace("VWAP", "VWAP, the day's average price", 1)
    return [
        f"stock alert on {_who(a)}, and here's the full picture. It's a {idea}, on this setup: {a.setup}.",
        f"Entry is around {a.entry:.2f}. If it {stop} {a.stop:.2f}, that's the point to get out. The goal is {a.target:.2f}.",
        f"You'd be risking {risk:.2f} points a share, or {risk / a.entry:.1%}{reward}.",
        _rating(a) or f"The app scores it {a.confidence:.0f} out of 100: {a.technical_score:.0f} for the chart "
        f"and {a.fundamental_score:.0f} for the company.",
        f"On the chart: {tech}.",
        f"On the company side: {fund}" if fund else "",
    ]


def _professional(a) -> list[str]:
    risk = abs(a.entry - a.stop)
    ratio = f", reward to risk {abs(a.target - a.entry) / risk:.1f} to 1" if risk else ""
    tech, fund = _readings(a)
    return [
        f"trade alert. {a.direction.capitalize()} {_who(a)}, {a.setup}.",
        f"Entry {a.entry:.2f}, stop {a.stop:.2f}, target {a.target:.2f}.",
        f"Risk is {risk:.2f} points per share, {risk / a.entry:.1%}{ratio}.",
        _rating(a) or f"Confidence {a.confidence:.0f}: technical {a.technical_score:.0f}, fundamental {a.fundamental_score:.0f}.",
        f"Technicals: {tech}.",
        f"Fundamentals: {fund}" if fund else "",
    ]
