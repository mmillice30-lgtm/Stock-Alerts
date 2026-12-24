"""Download free history for the rating backtest. Runs on GitHub Actions (Yahoo is reachable there).

Writes parquet files to the folder given as the first argument.
"""
import io
import json
import sys
import time
from pathlib import Path

import pandas as pd
import requests
import yaml
import yfinance as yf

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
CONSTITUENTS = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
SEC_HEADERS = {"User-Agent": "stock-rating-research research@example.com"}
CONCEPTS = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "GrossProfit",
            "CostOfRevenue", "CostOfGoodsAndServicesSold", "NetIncomeLoss", "OperatingIncomeLoss", "Assets",
            "StockholdersEquity", "Liabilities", "NetCashProvidedByUsedInOperatingActivities",
            "PaymentsToAcquirePropertyPlantAndEquipment"]


def bars(tickers, period, interval, name):
    parts = []
    for i in range(0, len(tickers), 40):
        chunk = tickers[i:i + 40]
        for attempt in range(3):
            try:
                df = yf.download(chunk, period=period, interval=interval, group_by="ticker", auto_adjust=False,
                                 prepost=False, progress=False, threads=True)
                break
            except Exception as e:
                print(name, "retry", e)
                time.sleep(20)
        else:
            continue
        for t in chunk:
            if t in df.columns.get_level_values(0):
                d = df[t].dropna(subset=["Close"]).copy()
                if len(d):
                    d["ticker"] = t
                    d.index.name = "ts"
                    parts.append(d.reset_index())
        time.sleep(1)
    out = pd.concat(parts)
    out.to_parquet(OUT / f"{name}.parquet", index=False)
    print(name, out.ticker.nunique(), "tickers", len(out), "bars", out.ts.min(), out.ts.max())


def sec_facts(tickers):
    r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=SEC_HEADERS, timeout=30)
    print("SEC ticker list", r.status_code)
    if r.status_code != 200:
        return
    cik = {v["ticker"]: v["cik_str"] for v in r.json().values()}
    rows = []
    for t in tickers:
        if t not in cik:
            continue
        r = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik[t]:010d}.json",
                         headers=SEC_HEADERS, timeout=60)
        time.sleep(0.15)
        if r.status_code != 200:
            continue
        gaap = r.json().get("facts", {}).get("us-gaap", {})
        for c in CONCEPTS:
            for f in gaap.get(c, {}).get("units", {}).get("USD", []):
                if f.get("form", "")[:4] in ("10-K", "10-Q"):
                    rows.append((t, c, f.get("start"), f["end"], f["val"], f["form"], f["filed"]))
    df = pd.DataFrame(rows, columns=["ticker", "concept", "start", "end", "val", "form", "filed"])
    df.to_parquet(OUT / "sec.parquet", index=False)
    print("SEC", df.ticker.nunique(), "tickers", len(df), "facts")


sp = pd.read_csv(io.StringIO(requests.get(CONSTITUENTS, timeout=30).text))
sp.to_csv(OUT / "constituents.csv", index=False)
watch = yaml.safe_load(open("config.yaml"))["watchlist"]
tickers = sorted(set(sp["Symbol"].str.replace(".", "-")) | set(watch))
market = ["SPY", "QQQ", "^VIX"]
bars(tickers + market, "60d", "5m", "m5")
bars(tickers + market, "730d", "1h", "h1")
bars(tickers + market, "max", "1d", "d1")
info = {}
for t in watch:
    try:
        info[t] = yf.Ticker(t).info
    except Exception as e:
        print("info", t, e)
json.dump(info, open(OUT / "info.json", "w"), default=str)
sec_facts(tickers)
