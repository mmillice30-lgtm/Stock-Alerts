"""Where alerts are logged.

Always: logs/alerts.csv in the repo (opens in Google Sheets, Excel or Numbers).
Also, when Google credentials are set: a Google Sheet with the same columns.
"""
import csv
import logging
from pathlib import Path

from . import sheets
from .config import ROOT, env
from .pullback import is_pullback

log = logging.getLogger(__name__)
HEADERS = sheets.HEADERS
CSV_PATH = ROOT / "logs" / "alerts.csv"


def _alert_row(a, sent_via):
    return [a.time, a.ticker, a.direction, a.setup, a.entry, a.stop, a.target, a.confidence,
            a.technical_score, a.fundamental_score, a.rel_volume, a.rsi, a.reason,
            ", ".join(sent_via) or "none", "Open", "", "", "", ""]


class CsvLog:
    name = "csv"

    def __init__(self, path: Path = CSV_PATH):
        self.path = Path(path)

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        with open(self.path, newline="") as f:
            return list(csv.DictReader(f))

    def append(self, alert, sent_via) -> None:
        new = not self.path.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(HEADERS)
            w.writerow(_alert_row(alert, sent_via))

    def write_outcome(self, row_number, outcome, exit_price, result_pct, r_multiple, closed_at) -> None:
        recs = self.records()
        r = recs[row_number - 2]
        r.update({"Outcome": outcome, "Exit price": round(exit_price, 2), "Result %": round(result_pct, 2),
                  "R multiple": round(r_multiple, 2), "Closed at": closed_at})
        with open(self.path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=HEADERS)
            w.writeheader()
            w.writerows(recs)


class SheetLog:
    name = "google-sheet"

    def __init__(self, cfg):
        self.ws = sheets.worksheet(cfg)

    def records(self):
        return sheets.rows(self.ws)

    def append(self, alert, sent_via):
        sheets.append_alert(self.ws, alert, sent_via)

    def write_outcome(self, row_number, *args):
        sheets.write_outcome(self.ws, row_number, *args)


def google_configured() -> bool:
    return bool(env("GOOGLE_SERVICE_ACCOUNT_JSON") or env("GOOGLE_SERVICE_ACCOUNT_FILE"))


def open_logs(cfg) -> list:
    logs = [CsvLog()]
    if google_configured():
        try:
            logs.append(SheetLog(cfg))
        except Exception as e:
            log.error("Google Sheet unavailable, logging to CSV only: %s", e)
    return logs


def alerted_counts(logs, date_str: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for lg in logs:
        per: dict[str, int] = {}
        for r in lg.records():
            if str(r.get("Time (ET)", "")).startswith(date_str):
                per[r["Ticker"]] = per.get(r["Ticker"], 0) + 1
        for t, n in per.items():
            counts[t] = max(counts.get(t, 0), n)
    return counts


def open_pullbacks(logs) -> set[str]:
    """Stocks with a 1-10 day trade still running, so the same dip isn't alerted every day."""
    return {r["Ticker"] for lg in logs for r in lg.records()
            if is_pullback(r.get("Setup")) and str(r.get("Outcome", "")).strip() in ("", "Open")}
