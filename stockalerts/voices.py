"""Call voices: each one sets how the caller sounds and how deep the explanation goes.

Voices are listed under call_voices in config.yaml, and alerts.call_voice picks one. A style is
"casual" (everyday words, short) or "professional" (trading terms, full detail).
"""
import logging
import re
from dataclasses import dataclass

from . import movereason
from .config import env

log = logging.getLogger(__name__)

BUILT_IN = {"matthew": "Matthew", "river": "River", "karen": "Karen"}   # Bland's named voices
VOICE_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)

STYLES = {
    "casual": (
        "You are a friendly, relaxed caller talking to a casual day trader, like a friend who knows stocks. "
        "Use everyday words and short sentences. Give the short version first and only go deeper if asked. "
        "Avoid trading jargon; if you must use a term, say what it means in a few words. "
        "Keep the call under two minutes. "
    ),
    "professional": (
        "You are a formal, precise caller briefing an experienced professional trader. "
        "Use standard trading terminology without defining it. When asked, explain in depth: the setup, "
        "VWAP, EMA, MACD, RSI and relative volume readings, the risk and reward, the fundamentals, and "
        "what would invalidate the trade, using only figures in the details. "
        "Keep the call under four minutes. "
    ),
}
MAX_MINUTES = {"casual": 3, "professional": 5}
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


def _sound(value) -> str | None:
    """A voice Bland will accept, or None. Bland refuses the whole call when the voice is unknown."""
    value = str(value or "").strip()
    return value if VOICE_ID.fullmatch(value) else BUILT_IN.get(value.lower())


def _resolve(cfg: dict | None) -> tuple[Voice, list[str]]:
    cfg = cfg or {}
    problems = []
    choices = {str(k).lower(): v or {} for k, v in (cfg.get("call_voices") or {}).items()}
    picked = str(env("CALL_VOICE") or (cfg.get("alerts") or {}).get("call_voice") or DEFAULT_STYLE).strip()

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
    return Voice(env("BLAND_VOICE") or _sound(entry.get("voice")), style), problems


def current(cfg: dict | None) -> Voice:
    """The chosen voice. A bad setting falls back rather than losing the call."""
    voice, problems = _resolve(cfg)
    for p in problems:
        log.warning("%s", p)
    return voice


def problems(cfg: dict | None) -> list[str]:
    return _resolve(cfg)[1]


def trade_opening(a, move_spoken: str, style: str) -> str:
    """What the caller says first about a trade alert."""
    text = _professional(a) if style == "professional" else _casual(a)
    return " ".join(p for p in (*text, move_spoken) if p)


def _casual(a) -> list[str]:
    if a.direction == "long":
        idea, stop = "looks like a possible buy", "drops to"
    else:
        idea, stop = "looks like it could fall, so it's a possible short", "climbs to"
    return [
        f"Hey, quick stock alert. {a.ticker} {idea} around {a.entry:.2f}.",
        f"If it {stop} {a.stop:.2f}, that's the point to get out. The goal is {a.target:.2f}.",
        f"The app scores this one {a.confidence:.0f} out of 100.",
        movereason.spoken_signals(a.reason),
    ]


def _professional(a) -> list[str]:
    risk = abs(a.entry - a.stop)
    ratio = f", reward to risk {abs(a.target - a.entry) / risk:.1f} to 1" if risk else ""
    tech, _, fund = a.reason.partition(" Fundamentals: ")
    tech = tech.removeprefix(f"{a.setup}: ")
    extra = [] if "RSI" in tech else [f"RSI {a.rsi:.0f}"]
    if "x normal" not in tech:
        extra.append(f"relative volume {a.rel_volume:.1f}")
    tech = ", ".join([tech.rstrip("."), *extra]).replace("x normal", " times normal")
    return [
        f"Trade alert. {a.direction.capitalize()} {a.ticker}, {a.setup}.",
        f"Entry {a.entry:.2f}, stop {a.stop:.2f}, target {a.target:.2f}.",
        f"Risk is {risk:.2f} per share, {risk / a.entry:.1%}{ratio}.",
        f"Confidence {a.confidence:.0f}: technical {a.technical_score:.0f}, fundamental {a.fundamental_score:.0f}.",
        f"Technicals: {tech}.",
        f"Fundamentals: {fund}" if fund else "",
    ]
