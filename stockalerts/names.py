"""Company names for tickers, so alerts say "Apple (AAPL)" instead of just "AAPL".

Built-in names cover popular stocks. Others are looked up from Yahoo (shortName) and
saved to logs/names.json, which the app also reads.
"""
import json
import logging
import re

from .config import ROOT

log = logging.getLogger(__name__)
NAMES_PATH = ROOT / "logs" / "names.json"

BUILTIN = {
    "AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "Nvidia", "AMZN": "Amazon", "GOOGL": "Alphabet (Google)",
    "GOOG": "Alphabet (Google)", "META": "Meta (Facebook)", "AMD": "AMD", "TSLA": "Tesla", "JPM": "JPMorgan Chase",
    "V": "Visa", "MA": "Mastercard", "COST": "Costco", "AVGO": "Broadcom", "CRM": "Salesforce", "NFLX": "Netflix",
    "UBER": "Uber", "INTC": "Intel", "ORCL": "Oracle", "ADBE": "Adobe", "IBM": "IBM", "QCOM": "Qualcomm",
    "CSCO": "Cisco", "PYPL": "PayPal", "SHOP": "Shopify", "SQ": "Block (Square)", "XYZ": "Block (Square)",
    "PLTR": "Palantir", "SNOW": "Snowflake", "COIN": "Coinbase", "HOOD": "Robinhood", "SOFI": "SoFi",
    "ABNB": "Airbnb", "DIS": "Disney", "NKE": "Nike", "SBUX": "Starbucks", "MCD": "McDonald's", "KO": "Coca-Cola",
    "PEP": "PepsiCo", "WMT": "Walmart", "TGT": "Target", "HD": "Home Depot", "LOW": "Lowe's", "BA": "Boeing",
    "GE": "GE Aerospace", "F": "Ford", "GM": "General Motors", "RIVN": "Rivian", "LCID": "Lucid", "XOM": "Exxon Mobil",
    "CVX": "Chevron", "BAC": "Bank of America", "WFC": "Wells Fargo", "C": "Citigroup", "GS": "Goldman Sachs",
    "MS": "Morgan Stanley", "BRK-B": "Berkshire Hathaway", "BRK.B": "Berkshire Hathaway", "JNJ": "Johnson & Johnson",
    "PFE": "Pfizer", "MRK": "Merck", "LLY": "Eli Lilly", "ABBV": "AbbVie", "UNH": "UnitedHealth", "CVS": "CVS Health",
    "T": "AT&T", "VZ": "Verizon", "TMUS": "T-Mobile", "SPY": "S&P 500 ETF", "QQQ": "Nasdaq 100 ETF",
    "DIA": "Dow Jones ETF", "IWM": "Russell 2000 ETF", "MU": "Micron", "ARM": "Arm Holdings", "SMCI": "Super Micro Computer",
    "TSM": "TSMC", "ASML": "ASML", "BABA": "Alibaba", "SNAP": "Snap", "PINS": "Pinterest", "RBLX": "Roblox",
    "SPOT": "Spotify", "DKNG": "DraftKings", "GME": "GameStop", "AMC": "AMC Entertainment", "MSTR": "MicroStrategy",
    "NOW": "ServiceNow", "PANW": "Palo Alto Networks", "CRWD": "CrowdStrike", "DELL": "Dell", "HPQ": "HP",
    "TXN": "Texas Instruments", "LMT": "Lockheed Martin", "RTX": "RTX (Raytheon)", "CAT": "Caterpillar", "DE": "Deere",
    "UPS": "UPS", "FDX": "FedEx", "DAL": "Delta Air Lines", "UAL": "United Airlines", "AAL": "American Airlines",
    "CMG": "Chipotle", "LULU": "Lululemon", "ETSY": "Etsy", "EBAY": "eBay", "ZM": "Zoom", "DOCU": "DocuSign",
}

_CLEAN = re.compile(r",?\s+(Inc\.?|Incorporated|Corporation|Corp\.?|Co\.?|Ltd\.?|plc|N\.V\.|Holdings?|Class [A-C])$", re.I)


def _clean(name: str) -> str:
    name = (name or "").strip()
    for _ in range(3):
        name = _CLEAN.sub("", name).strip()
    return name


def _saved() -> dict:
    try:
        return json.loads(NAMES_PATH.read_text())
    except Exception:
        return {}


def name_for(ticker: str, info: dict | None = None) -> str:
    t = ticker.upper()
    if t in BUILTIN:
        return BUILTIN[t]
    saved = _saved()
    if t in saved:
        return saved[t]
    found = _clean((info or {}).get("shortName") or (info or {}).get("longName") or "")
    if found:
        saved[t] = found
        try:
            NAMES_PATH.parent.mkdir(parents=True, exist_ok=True)
            NAMES_PATH.write_text(json.dumps(saved, indent=0, sort_keys=True))
        except Exception as e:
            log.warning("could not save name for %s: %s", t, e)
        return found
    return ""


def label(ticker: str, info: dict | None = None) -> str:
    """'Apple (AAPL)', or just 'AAPL' if the name is unknown."""
    n = name_for(ticker, info)
    return f"{n} ({ticker.upper()})" if n else ticker.upper()
