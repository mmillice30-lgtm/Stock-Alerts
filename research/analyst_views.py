"""Does what analysts say predict anything? Run where Yahoo is reachable. Prints a summary.

Every analyst action is only used from the next trading day's open, so nothing is known early.
"""
import io
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests
import yfinance as yf

LIST = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
GRADE = {**dict.fromkeys(["strong buy", "conviction buy", "top pick"], 2),
         **dict.fromkeys(["buy", "outperform", "overweight", "positive", "accumulate", "add", "sector outperform",
                          "market outperform", "long-term buy"], 1),
         **dict.fromkeys(["hold", "neutral", "equal-weight", "equal weight", "market perform", "sector perform",
                          "in-line", "peer perform", "perform", "sector weight", "mixed", "fair value"], 0),
         **dict.fromkeys(["underperform", "underweight", "sell", "reduce", "negative", "sector underperform",
                          "strong sell", "market underperform"], -1)}
sp = pd.read_csv(io.StringIO(requests.get(LIST, timeout=30).text))
sp["t"] = sp.Symbol.str.replace(".", "-")
tickers = sorted(sp.t)


def grades(t):
    for wait in (2, 15, 40):
        try:
            d = yf.Ticker(t).get_upgrades_downgrades()
            return d.reset_index().assign(t=t) if d is not None and len(d) else None
        except Exception as e:
            err = e
            time.sleep(wait)
    print("no analyst data", t, err)


with ThreadPoolExecutor(4) as ex:
    G = pd.concat([g for g in ex.map(grades, tickers) if g is not None])
print("COLUMNS", list(G.columns))
print("ACTIONS", G.Action.value_counts().to_dict())
G["day"] = pd.to_datetime(G.GradeDate, utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None).dt.normalize()
print("HISTORY", G.t.nunique(), "stocks,", len(G), "actions, per year", G.day.dt.year.value_counts().sort_index().to_dict())

px = []
for i in range(0, len(tickers), 60):
    px.append(yf.download(tickers[i:i + 60], start="2011-01-01", auto_adjust=False, actions=True, progress=False))
P = pd.concat(px, axis=1)
C = P["Adj Close"].dropna(how="all")
O = (P["Open"] * P["Adj Close"] / P["Close"]).reindex(C.index)
close = P["Close"].reindex(C.index)
split = P["Stock Splits"].reindex(C.index).replace(0, np.nan).fillna(1.0)
as_quoted = close * (split[::-1].cumprod()[::-1] / split)      # undo later splits, to compare with old targets
added = pd.to_datetime(sp.set_index("t")["Date added"], errors="coerce").reindex(C.columns)
member = pd.DataFrame(C.index.values[:, None] >= added.values[None, :], C.index, C.columns) & C.notna()
print("PRICES", C.shape, C.index[0].date(), C.index[-1].date())
PERIODS = (("2012-20", "2012", "2020"), ("2021-26", "2021", "2026"))
fwd = {h: (C.shift(-h) / O.shift(-1) - 1).where(member) for h in (1, 5, 21, 63, 252)}   # entry: next day's open
exc = {h: f.sub(f.mean(axis=1), axis=0) for h, f in fwd.items()}

G = G[G.t.isin(C.columns)].copy()
pos = C.index.searchsorted(G.day)            # the action's own trading day
G = G[pos < len(C)].assign(i=pos[pos < len(C)], j=lambda x: C.columns.get_indexer(x.t))
G["g"] = G.ToGrade.str.lower().str.strip().map(GRADE)
print("GRADES NOT RECOGNISED", G[G.g.isna()].ToGrade.value_counts().head(12).to_dict())


def panel(rows, values):
    a = np.zeros(C.shape)
    np.add.at(a, (rows.i.values, rows.j.values), values)
    return pd.DataFrame(a, C.index, C.columns)


print("\nEVENTS: average return vs the average stock, bought at the next day's open")
for name, act in (("upgrade", "up"), ("downgrade", "down"), ("new coverage", "init")):
    ev = panel(G[G.Action == act], 1.0) > 0
    for per, a, b in PERIODS:
        out = []
        for h, e in exc.items():
            x = e.where(ev).loc[a:b]
            m = x.stack()
            by_month = m.groupby(m.index.get_level_values(0).to_period("Q" if h > 60 else "M")).mean()
            out.append(f"{h}d {m.mean() * 1e4:+.0f}bp t={by_month.mean() / by_month.std() * len(by_month) ** .5:+.1f}")
        print(f"  {name:13}{per} n={int(ev.loc[a:b].values.sum()):6}", " | ".join(out))

F = {}
F["net upgrades 90d"] = panel(G[G.Action == "up"], 1.0).rolling(63).sum() - panel(G[G.Action == "down"], 1.0).rolling(63).sum()
known = G[G.g.notna()].sort_values("day")
F["average rating"] = panel(known, known.g.values).rolling(126).sum() / panel(known, 1.0).rolling(126).sum().replace(0, np.nan)
if {"currentPriceTarget", "priorPriceTarget"} <= set(G.columns):
    T = G[(G.currentPriceTarget > 0)]
    print("PRICE TARGETS per year", T.day.dt.year.value_counts().sort_index().to_dict())
    R = T[(T.priorPriceTarget > 0)]
    chg = np.log(R.currentPriceTarget / R.priorPriceTarget).clip(-.5, .5)
    F["target changes 90d"] = panel(R, chg.values).rolling(63).sum() / panel(R, 1.0).rolling(63).sum().replace(0, np.nan)
    up = np.log(T.currentPriceTarget.values / as_quoted.values[T.i.values, T.j.values])
    ok = np.isfinite(up) & (abs(up) < 1.5)
    F["upside to target"] = panel(T[ok], np.log(T.currentPriceTarget.values[ok])).rolling(63).sum() / panel(T[ok], 1.0).rolling(63).sum().replace(0, np.nan) - np.log(as_quoted)

print("\nRATINGS: stocks split in 5 groups by each analyst measure, low to high")
for name, f in F.items():
    f = f.where(member)
    for h in (21, 252):
        for per, a, b in PERIODS:
            fs, y = f.loc[a:b].iloc[::21], fwd[h].loc[a:b].iloc[::21]
            r = fs.rank(axis=1, pct=True, method="average").where(y.notna())
            r = r[(r.notna().sum(axis=1) > 100)]
            if len(r) < 6:
                continue
            y = y.loc[r.index]
            ic = r.corrwith(y.rank(axis=1), axis=1)
            q = np.ceil(r * 5).clip(1, 5)
            won = [round(100 * float((y.where(q == k).stack().dropna() > 0).mean())) for k in range(1, 6)]
            big = [round(100 * float((y.where(q == k).stack().dropna() < -.2).mean())) for k in range(1, 6)]
            ex = [round(100 * float(exc[h].loc[r.index].where(q == k).stack().mean()), 1) for k in range(1, 6)]
            print(f"  {name:19}{h:4}d {per} months={len(r):3} rank corr {ic.mean():+.3f} "
                  f"t={ic.mean() / ic.std() * (len(r) / max(1, h / 21)) ** .5:+.1f} | made money % {won} | "
                  f"lost 20%+ {big} | vs average stock % {ex}")
