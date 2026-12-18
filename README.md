# Stock Alerts

Watches a list of US stocks during market hours and emails or texts you when it
finds a day-trade setup that also passes a fundamental quality check. Every
alert is logged to a Google Sheet, and after the close the app fills in whether
the trade hit its target, was stopped out, or closed flat.

**Alerts are information only. This app never places trades.**

## How it decides

Every 5 minutes (9:45 AM to 3:30 PM Eastern) it looks at each stock:

1. **Technical (day-trading) score, 0-100**, from 5-minute bars: price vs. VWAP,
   9/21 EMA trend and crossovers, MACD momentum, RSI (strong but not overbought),
   opening-range breakout, relative volume vs. the same time on prior days, and
   the daily trend (50/200-day averages). Stretched moves far from VWAP and
   overbought RSI are penalised so it doesn't chase.
2. **Fundamental score, 0-100**: revenue and earnings growth, profit margin, ROE,
   debt, valuation (PEG or forward P/E), free cash flow, analyst rating and
   upside to the analyst target.
3. **Confidence** = 65% technical + 35% fundamental. It alerts only when
   confidence is at least 70, fundamentals are at least 50, and volume is at
   least 1.3x normal. One alert per stock per day.
4. **Entry / stop / target**: entry is the current price, stop is 1.5x the
   5-minute ATR below (tightened to just under VWAP when that's closer), and the
   target is 2x the risk.

All the thresholds and the watchlist are in `config.yaml`.

## Setup (about 20 minutes)

### 1. Email
With Gmail: turn on 2-Step Verification, then create an App Password at
https://myaccount.google.com/apppasswords. Use that as `SMTP_PASSWORD`.

### 2. Text (optional)
- **Free:** set `SMS_GATEWAY_ADDRESS` to your carrier's email-to-text address
  (for example `5551234567@vtext.com` for Verizon or `@tmomail.net` for
  T-Mobile). Not every carrier still supports this.
- **Reliable, paid (~$1-2/month plus about a cent per text):** a Twilio number.
  Fill in the `TWILIO_*` values. Then set `sms: true` in `config.yaml`.

### 3. Google Sheet
1. In Google Cloud Console, create a project, enable the **Google Sheets API**
   and **Google Drive API**, and create a **service account**. Download its JSON key.
2. Create a Google Sheet named "Stock Alerts Log" and share it (Editor) with the
   service account's email (ends in `iam.gserviceaccount.com`).
3. Put the Sheet's ID (from its URL) in `SHEET_ID`. The app adds the header row itself.

### 4. Run it

**Option A: GitHub Actions (free, nothing to leave running).** Push this folder to
a private GitHub repo and add each value from `.env.example` as a repository
secret (Settings > Secrets and variables > Actions). For
`GOOGLE_SERVICE_ACCOUNT_JSON`, paste the whole key file. The `Market scan`
workflow then runs every 5 minutes on weekdays. Use "Run workflow" with
`test-alert` to check delivery. Note GitHub's scheduler can run a few minutes late
at busy times.

**Option B: your own computer or a small server.**
```
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env    # then fill it in
python -m stockalerts.main health
python -m stockalerts.main test-alert
python -m stockalerts.main loop      # leave running during market hours
```

## Commands
| Command | What it does |
|---|---|
| `scan` | One pass over the watchlist (add `--force` to run outside market hours) |
| `loop` | Scan every few minutes; fills in outcomes after the close |
| `outcomes` | Mark open alerts as Target hit / Stopped out / Closed at end of day |
| `health` | Check the data feed, the Sheet and alert settings |
| `test-alert` | Send a sample alert and log it to the Sheet |

## Data
Market data and fundamentals come free from Yahoo Finance via `yfinance`.
Intraday quotes are close to real time but unofficial, and Yahoo can rate-limit.
A paid feed (Polygon, Alpaca, etc.) can be swapped into `stockalerts/data.py` later.

## Tests
`pip install -r requirements-dev.txt && python -m pytest -q`
