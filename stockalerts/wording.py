"""How prices and moves are said on a call.

The easy-to-follow voices use PLAIN wording: dollar prices only ("fell from $130 to $120"), never points or
percentages. The in-depth voices use FULL wording, with both. Notifications and the web app use neither.
"""
import re

PLAIN, FULL = "plain", "full"
# "5%", "5 percent", "200 points", "25 basis points"
NUMBERS = re.compile(r"\d\s*%|\bper ?cent\b|\d[- ](?:basis[- ])?points?\b|\d ?bps\b", re.I)
QUOTED = re.compile(r"(?:Possible reason|In the news), from (.+?): ")


def dollars(price: float) -> str:
    """$130 or $130.25"""
    return f"${price:.2f}".removesuffix(".00")


def change(before: float, now: float) -> str:
    """The size of a move for the in-depth voices. A point is one dollar of share price."""
    return f"{abs(now - before):.2f} points, or {abs(now / before - 1) * 100:.1f}%"


def flat(before: float, now: float) -> bool:
    return abs(now / before - 1) < 0.0005


def moved(before: float, now: float, how: str) -> str:
    """'fell from $130 to $120', or 'fell 10.00 points, or 7.7%, from 130.00 to 120.00'"""
    if flat(before, now):
        return f"was flat at {dollars(now) if how == PLAIN else f'{now:.2f}'}"
    word = "rose" if now > before else "fell"
    if how == PLAIN:
        return f"{word} from {dollars(before)} to {dollars(now)}"
    return f"{word} {change(before, now)}, from {before:.2f} to {now:.2f}"


def loosely(pct: float) -> str:
    """A move of a whole index, which has no dollar price to quote."""
    if abs(pct) < 0.05:
        return "was flat"
    size = " a little" if abs(pct) < 0.5 else " a lot" if abs(pct) >= 1.5 else ""
    return f"{'rose' if pct > 0 else 'fell'}{size}"


def plain_news(quoted: str) -> str:
    """A quoted headline is never reworded, so one with points or percentages in it is only mentioned."""
    m = QUOTED.match(quoted)
    if not (m and NUMBERS.search(quoted)):
        return quoted
    return f"{m[1]} has a story that may explain it" if quoted.startswith("Possible") else f"{m[1]} has a story about it"
