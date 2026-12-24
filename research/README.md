# How the rating was tested (December 2026)

Free data only: Yahoo prices (5-minute bars for 60 days, hourly for about 3 years, daily back to 2003)
and SEC filings, for about 500 current S&P 500 stocks. Costs are included where stated.

## What we found

**The old 0-100 confidence score did not predict winners.** Replaying the live rules on the 15-stock
watchlist, Oct 1 to Dec 24, 2026 (119 trades): 26% reached the target and 59% were stopped out. A 2-to-1
target needs about 33% to break even. The average trade lost 0.09% before costs and 0.13% after 0.02% a side.
Across 500 stocks (6,435 trades), every chart-score band from 60 to 100 hit the target 29-31% of the time.

**No same-day version we tried made money after costs.** We tried wider stops, closer targets, and buying
dips instead of breakouts. Over about 3 years of hourly bars, breakouts in large stocks did no better than
other stocks in 2024-25 and worse in 2026.

**Buying a sharp dip in a long-term uptrend, held 1-10 days, made money after costs in all three periods.** Stop 2.5x and
target 1.5x the average daily range, 0.05% cost a side. The rule was chosen on 2005-2020, then run on 2021-2026.

| | 2005-15 | 2016-20 | 2021-26 (held out) |
|---|---|---|---|
| Dip in an uptrend: made money | 63% | 61% | 60% |
| Dip in an uptrend: average trade after costs | +0.41% | +0.21% | +0.26% |
| 20-day breakout on heavy volume: made money | 58% | 58% | 58% |
| 20-day breakout: average trade after costs | +0.06% | +0.04% | +0.13% |
| Dip vs. holding the average stock for the same days | -0.12% | -0.03% | -0.07% |

Buying dips in *downtrending* stocks averaged more (+0.54% a trade in 2021-26). We did not pick it because that is
where the missing-companies problem below matters most: stocks that kept falling until they left the index
aren't in the data, so that number is probably too good.

## What this does not show

- **It does not beat the market.** The last row: the average stock over the same days did slightly better,
  though that comparison charges the average stock no trading costs. The setup's gains are mostly the market going up.
- It lost money on average in 2008, 2018 and 2022. Losers (-4.5%) are bigger than winners (+3.4%).
- The stock list is today's S&P 500, counted from the day each stock joined. Companies that were later dropped
  are missing, which flatters every result.
- The rating is a base rate, the same for every alert of this kind. Models that tried to rank trades inside the
  setup were close to a coin flip on later data (AUC 0.51-0.52, where 0.50 is chance), so we don't show a ranking.
- The app's company-quality check (at least 50 of 100) is kept as a filter but isn't in these numbers, because
  Yahoo has no history for it. Comparable measures from SEC filings had little predictive power here.
- Past results do not promise future ones.

## Published evidence

- [Technical trading rules worldwide](https://link.springer.com/10.1007/s11408-023-00433-2): most apparent edges
  vanish after trading costs and correcting for trying many rules.
- [Day Trading Skill (Barber and co-authors)](https://faculty.haas.berkeley.edu/odean/papers/day%20traders/Day%20Trading%20Skill%20110523.pdf):
  about 13% of day traders in Taiwan profit after fees in a typical year.
- [Opening-range breakouts in "stocks in play"](https://ideas.repec.org/p/chf/rpseri/rp2498.html): strong results
  picking the 20 most active of 7,000 stocks each day, which a fixed list of large stocks can't copy. A blog
  [replication on five indices](https://www.mql5.com/en/blogs/post/776235) found nothing left after costs.
- [Empirical Asset Pricing via Machine Learning](https://www.nber.org/papers/w25398.pdf): even the best models
  explain well under 1% of large stocks' monthly returns.

## Run it again

`python research/fetch_data.py data` where Yahoo is reachable (a home computer or GitHub Actions), then from the
repo root run `intraday_backtest.py`, `intraday_components.py`, `hourly_components.py`, `daily_factors.py` and
`daily_trades.py` in that order, then the rating tests: `direction_ratings.py`, `direction_ratings_entry.py` and
`shipped_ratings.py`. `analyst_views.py` downloads its own data. Needs `pyarrow` and `scikit-learn` on top of `requirements.txt`.

# The 0-100 ratings (December 2026)

**Ratings that say which stock will go up: rejected.** A day-trading version looked good at first: from the opening
price, its top fifth finished up 51.5% of the time against 47.5% for the bottom fifth in 2021-26. The edge was gone for
anyone buying an hour after the open (2024-26). A one-year version ranked well in 2016-20 and did not in 2021-26.

**Ratings that measure what can be predicted: shipped.** Weights were fitted on 2005-2020. This is 2021-2026:

| Rating | 0-20 | 21-40 | 41-60 | 61-80 | 81-100 |
|---|---|---|---|---|---|
| Day: days the price moved 2%+ from the open | 16% | 24% | 31% | 41% | 63% |
| Long: stocks down 20%+ a year later | 18% | 14% | 11% | 10% | 8% |

- The day rating's top fifth moved more than its bottom fifth on 99% of days tested, down as often as up.
- The long rating's top fifth had fewer big losers than its bottom fifth in all five years tested. The price of
  steadiness: low-rated, jumpier stocks gained *more* on average in this data (part of that is the missing-companies
  problem above).
- Company financials (return on assets and equity, margins, debt, growth) didn't improve the long rating, so they
  aren't in it.
- We looked at 2021-26 results while choosing what to rate, so those years are not a perfectly blind test of the choice.
- Both ratings compare a stock with about 500 others that day. They don't say how risky the whole market is.

**Analyst views: shown next to the ratings, not mixed in.** We tested 171,995 analyst actions on 502 stocks, 2012-2026.
No measure (upgrades and downgrades, average rating, target changes, gap to the target) reliably ranked later returns.
The strongest, the gap to the average target, had a rank correlation of 0.02-0.03 over a month (t = 1.6), which could
be luck. Upgraded stocks beat the average stock by 0.30% over the next month in 2021-26 but lagged it by 0.12% in 2012-20.
A [CFA Institute summary](https://rpc.cfainstitute.org/research/cfa-digest/2016/08/can-analysts-pick-stocks-for-the-long-run-digest-summary)
of published research also reports no reliable drift after analyst changes in 2003-2010.
