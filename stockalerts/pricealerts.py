"""Price alerts: call and notify when a stock crosses a price you set.

Rules live in price_alerts.txt at the repo root, one per line:

    AAPL above 250
    TSLA below 180.50   optional note after the price

Each rule fires once. To use it again, change the price (or delete and re-add the line).
Fired rules are recorded in logs/price_alerts_fired.csv.
"""
import csv
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import ROOT

log = logging.getLogger(__name__)
RULES_PATH = ROOT / "price_alerts.txt"
FIRED_PATH = ROOT / "logs" / "price_alerts_fired.csv"
LINE = re.compile(r"^\s*([A-Za-z.\-^]{1,10})\s+(above|below|>=|<=|>|<)\s+\$?([0-9]+(?:\.[0-9]+)?)\s*(.*)$", re.I)


@dataclass
class Rule:
    ticker: str
    direction: str  # "above" or "below"
    price: float
    note: str

    @property
    def key(self) -> str:
        return f"{self.ticker} {self.direction} {self.price:g}"


def parse(text: str) -> list[Rule]:
    rules = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = LINE.match(line)
        if not m:
            log.warning("price alert line not understood: %r", raw)
            continue
        t, d, p, note = m.groups()
        d = "above" if d.lower() in ("above", ">", ">=") else "below"
        rules.append(Rule(t.upper(), d, float(p), note.strip()))
    return rules


def load_rules(path: Path | None = None) -> list[Rule]:
    path = path or RULES_PATH
    return parse(path.read_text()) if path.exists() else []


def fired_keys(path: Path | None = None) -> set[str]:
    path = path or FIRED_PATH
    if not path.exists():
        return set()
    with open(path, newline="") as f:
        return {r["Rule"] for r in csv.DictReader(f)}


def record(rule: Rule, price: float, sent: list[str], when: str, path: Path | None = None) -> None:
    path = path or FIRED_PATH
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["Time (ET)", "Rule", "Price", "Sent via"])
        w.writerow([when, rule.key, round(price, 2), ", ".join(sent) or "none"])


def crossed(rule: Rule, price: float) -> bool:
    return price >= rule.price if rule.direction == "above" else price <= rule.price


def check(cfg: dict, get_price, now: datetime, deliver) -> list[Rule]:
    """Check every unfired rule. get_price(ticker) -> float; deliver(title, text, ticker, price) -> channels."""
    done = fired_keys()
    hits = []
    for rule in load_rules():
        if rule.key in done:
            continue
        try:
            price = get_price(rule.ticker)
        except Exception as e:
            log.warning("price for %s unavailable: %s", rule.ticker, e)
            continue
        if price is None or not crossed(rule, price):
            continue
        word = "above" if rule.direction == "above" else "below"
        from .names import label
        from .wording import dollars
        text = (f"Price alert. {label(rule.ticker)} is at {dollars(price)}, {word} your {dollars(rule.price)} level."
                + (f" Your note: {rule.note}." if rule.note else ""))
        sent = deliver(f"{rule.ticker} {word} {rule.price:g}", text, rule.ticker, price)
        record(rule, price, sent, now.strftime("%Y-%m-%d %H:%M"))
        log.info("PRICE ALERT %s at %.2f sent via %s", rule.key, price, sent)
        hits.append(rule)
        done.add(rule.key)
    return hits
