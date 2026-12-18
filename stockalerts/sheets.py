"""Log every alert to a Google Sheet and fill in how each trade turned out."""
import json
import logging

from .config import env

log = logging.getLogger(__name__)

HEADERS = [
    "Time (ET)", "Ticker", "Direction", "Setup", "Entry", "Stop", "Target",
    "Confidence", "Technical score", "Fundamental score", "Rel volume", "RSI",
    "Reason", "Sent via", "Outcome", "Exit price", "Result %", "R multiple", "Closed at",
]
OUTCOME_COL = HEADERS.index("Outcome") + 1  # 1-based for gspread


def _client():
    import gspread
    raw = env("GOOGLE_SERVICE_ACCOUNT_JSON")
    path = env("GOOGLE_SERVICE_ACCOUNT_FILE")
    if raw:
        return gspread.service_account_from_dict(json.loads(raw))
    if path:
        return gspread.service_account(filename=path)
    raise RuntimeError("Google Sheets not configured: set GOOGLE_SERVICE_ACCOUNT_JSON or _FILE")


def worksheet(cfg: dict):
    gc = _client()
    sheet_id = env("SHEET_ID")
    sh = gc.open_by_key(sheet_id) if sheet_id else gc.open(cfg["sheet"]["name"])
    name = cfg["sheet"]["worksheet"]
    try:
        ws = sh.worksheet(name)
    except Exception:
        ws = sh.add_worksheet(title=name, rows=1000, cols=len(HEADERS))
    if ws.row_values(1) != HEADERS:
        ws.update(range_name="A1", values=[HEADERS])
        ws.freeze(rows=1)
    return ws


def append_alert(ws, alert, sent_via: list[str]) -> None:
    a = alert
    ws.append_row(
        [a.time, a.ticker, a.direction, a.setup, a.entry, a.stop, a.target, a.confidence,
         a.technical_score, a.fundamental_score, a.rel_volume, a.rsi, a.reason,
         ", ".join(sent_via) or "none", "Open", "", "", "", ""],
        value_input_option="USER_ENTERED",
    )


def rows(ws) -> list[dict]:
    return ws.get_all_records(expected_headers=HEADERS)


def tickers_alerted_on(ws, date_str: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in rows(ws):
        if str(r["Time (ET)"]).startswith(date_str):
            counts[r["Ticker"]] = counts.get(r["Ticker"], 0) + 1
    return counts


def write_outcome(ws, row_number: int, outcome: str, exit_price: float, result_pct: float,
                  r_multiple: float, closed_at: str) -> None:
    ws.update(
        range_name=f"{_col(OUTCOME_COL)}{row_number}",
        values=[[outcome, round(exit_price, 2), round(result_pct, 2), round(r_multiple, 2), closed_at]],
    )


def _col(n: int) -> str:
    s = ""
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s
