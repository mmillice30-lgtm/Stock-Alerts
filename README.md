# Stock Alerts

Watches a list of US stocks during market hours and sends an alert to your phone
when it finds a trade setup that also passes a fundamental quality check.
Every alert is logged to `logs/alerts.csv` (and optionally a Google Sheet), and
after the close the app fills in whether the trade hit its target, was stopped
out, or ran out of time.

**Alerts are information only. This app never places trades.**

## How it decides

`signals.strategy` in `config.yaml` picks the kind of trade.

**`pullback` (default): 1-10 day trades.** It alerts when all of these are true:

1. The stock closed above its 200-day average (long-term uptrend).
2. It has just dropped sharply (2-day RSI below 10).
3. Its fundamental score is at least 50 of 100: revenue and earnings growth, profit margin, ROE, debt,
   valuation, free cash flow, analyst rating and target.

Entry is the current price, the stop is 2.5x the average daily range below, and the target is 1.5x above.
If neither is hit, the trade closes on the 10th trading day. A stock isn't alerted again while its trade is open.

**The rating is a past win rate:** about 60 of 100 trades like this made money after costs in the 2021-2026
test. It is the same for every alert of this kind, and the setup did not beat simply holding the average stock.
See [research/README.md](research/README.md).

**`daytrade`: the original same-day trades**, scored 0-100 (65% chart, 35% company) from 5-minute bars: VWAP,
9/21 EMA, MACD, RSI, opening-range breakout and volume. In testing this score did not predict winners, and the
trades lost money after costs.

## The 0-100 ratings

The `Stock ratings` job rates about 500 big US stocks each weekday evening and saves `logs/ratings.json` for the app:

- **Day trading: room to move.** High means bigger moves in a day, up or down.
- **Long term: steadiness.** High means the stock less often fell 20% or more over the next year in testing.

The app puts the one for the person's trading style first. Neither rating says the price will go up. Next to them the
app shows what analysts say (`stockalerts/analysts.py`), which is not part of the score. Tests and limits are in
[research/README.md](research/README.md).

All the thresholds and the watchlist are in `config.yaml`.

## Setup

### 1. Phone alerts (free, about 2 minutes)
1. Install the free **ntfy** app ([iPhone](https://apps.apple.com/app/ntfy/id1625396347),
   [Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy)). No account needed.
2. In the app tap **+** and subscribe to a topic name only you know, something long and
   random like `my-alerts-7f3k9q2x`. Anyone who knows the name can read it, so don't
   use anything guessable.
3. Add that same name as the `NTFY_TOPIC` secret (see step 4).

### 1b. Phone calls (Bland AI)
An AI voice calls you, reads the alert, and can explain the reasons if you ask.
Each call also says why: the main chart signals and a company fact for a trade alert, today's
price change, and a recent Yahoo Finance headline when one fits. The headline is quoted with its
source as a possible reason, not a confirmed one. If nothing fits, the call says so.
Add `BLAND_API_KEY` (from https://app.bland.ai, API keys) and `ALERT_PHONE_TO`
(your number with country code, like `+15551234567`) as secrets. Calls use your
Bland credits. Turn off with `call: false` in `config.yaml`.

**Pick who calls you.** Set `call_voice` in `config.yaml`:

| Voice | Best for | What you hear |
|---|---|---|
| `casual` | Casual day traders | A relaxed caller, everyday words, the short version. Dollar prices only: "it fell from $130 to $120" |
| `semi-casual` | In between | A relaxed caller who goes in depth on stock alerts (with points and percentages) and stays casual on the daily debrief (dollar prices only) |
| `professional` | Experienced traders | A formal caller, trading terms, risk/reward, score breakdown and full signals. Points and percentages for every move |

Add your own under `call_voices`, using any voice ID from your Bland account. To hear one first,
run the `Market scan` workflow with `test-alert` and choose the voice (this places a real call).

**Missed calls.** If an alert call goes unanswered, reaches voicemail or gets cut off before the prices
are read, a notification goes out right away and the app calls back about 10 minutes later, then 30 minutes
after that. Each callback says where the price is now and whether the trade is still alive. If the trade
already hit its stop or goal, you get a notification instead of a call. To pick your own time, tell the caller
"call me back in 15 minutes" or "at 7:30", or press and hold the notification for **Got it**, **Call me now**
and **Call in 1 hour**. Hanging up on a callback stops them. Settings are under `callbacks` in `config.yaml`;
each callback uses Bland credits. The `Missed call callbacks` workflow does this, started by `Market scan`.

### 2. Real text messages (optional, paid)
Carrier email-to-text was shut down by AT&T, Verizon and T-Mobile in 2025, so real
texts need a service like Twilio: a few dollars a month plus a phone-number
verification that can take days. Fill in the `TWILIO_*` values and set
`sms: true` in `config.yaml`.

### 3. Email or Google Sheet (optional)
- **Email:** set `SMTP_USER`, `SMTP_PASSWORD` (for Gmail, an
  [App Password](https://myaccount.google.com/apppasswords)) and `ALERT_EMAIL_TO`,
  then set `email: true` in `config.yaml`.
- **Google Sheet:** without it, alerts still go to `logs/alerts.csv`, which you can
  open in Google Sheets with File > Import. To log straight to a Sheet, create a
  Google Cloud service account with the Sheets and Drive APIs on, share a Sheet with
  its email as Editor, and set `GOOGLE_SERVICE_ACCOUNT_JSON` and `SHEET_ID`.

### 4. Run it

**Option A: GitHub Actions (free, nothing to leave running).** Push this folder to
a private GitHub repo and add each value from `.env.example` as a repository
secret (Settings > Secrets and variables > Actions). The `Market scan`
workflow then runs every 5 minutes on weekdays. Use "Run workflow" with
`test-alert` to check your phone gets alerts. GitHub's own scheduler
starts scans 30 to 56 minutes apart, so add a free timer:

1. On GitHub, create a [fine-grained token](https://github.com/settings/personal-access-tokens/new)
   for this repository only, with the repository permission **Actions: Read and write** and nothing else.
2. On [cron-job.org](https://cron-job.org), create a job:
   - URL: `https://api.github.com/repos/OWNER/REPO/actions/workflows/scan.yml/dispatches`
   - Schedule (crontab): `*/5 9-15 * * 1-5`, time zone America/New_York
   - Method: `POST`, body: `{"ref":"main","inputs":{"command":"scan"}}`
   - Headers: `Authorization: Bearer YOUR_TOKEN`, `Accept: application/vnd.github+json`,
     `Content-Type: application/json`

Keep the token out of the code. When it expires, the timer stops and scans fall back to GitHub's pace.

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
| `outcomes` | Mark open alerts in the log as Target hit / Stopped out / Closed at end of day |
| `health` | Check the data feed and alert settings |
| `debrief` | Send the end-of-day debrief if it's due and hasn't gone out today |
| `debrief-preview` | Print the latest trading day's debrief without sending it |
| `debrief-call`, `recap-call` | Phone today's debrief, or just what to watch next, once: at `CALL_AT` (HH:MM Eastern) or right away. Uses Bland credits |
| `push-test` | Send one test notification (no call) and list what ntfy accepted in the last 12 hours |
| `test-alert` | Send a sample alert to check delivery |
| `voices` | List Bland's public voices and their IDs, for adding your own under `call_voices` |
| `preview` | Print what a call would say about each watchlist stock right now, without calling |

## Data
Market data and fundamentals come free from Yahoo Finance via `yfinance`.
Intraday quotes are close to real time but unofficial, and Yahoo can rate-limit.
A paid feed (Polygon, Alpaca, etc.) can be swapped into `stockalerts/data.py` later.

## Tests
`pip install -r requirements-dev.txt && python -m pytest -q`

## Trade log app
`app/` is a free, installable web app (works offline, adds to your phone's home
screen) that shows the alerts from `logs/alerts.csv` and lets anyone mark the prices
they actually got. Trades are saved only on each person's own device. It's served
by GitHub Pages at `https://<user>.github.io/<repo>/app/` once Pages is turned on
(Settings > Pages > Deploy from branch `main`, folder `/ (root)`).

## Price alerts
List prices in `price_alerts.txt`, one per line, like `AAPL above 250` or
`TSLA below 180 optional note`. During market hours the app checks them on every
scan and calls/notifies you when one is crossed. Each line fires once (recorded in
`logs/price_alerts_fired.csv`); change the price to reuse it.

## Daily debrief
After each trading day you get one wrap-up: what the market and your watchlist did and
how the day's alerts ended, what to look out for (new highs and lows, stretched or
oversold stocks, unusual volume), and what to prepare for next (big economic reports,
earnings, early closes and holidays, price alerts that are close to firing).

Set it under `debrief` in `config.yaml`. `time: close` sends it 5 minutes after the
closing bell, including on early-close days. Or pick a time like `"6:30 PM"`, in the
`timezone` you set; anything from the close to 9 PM Mountain works. `send_by` takes any mix of `push`, `call` and
`email`. The latest debrief also shows at the top of the Trade log app. The time applies
to the phone set up in this repo; a separate time for each app user needs accounts.

## Accounts (log in / sign up)
The app supports real accounts through Supabase (free plan). Create a project, run
`supabase/setup.sql` in its SQL Editor, then put the project URL and anon public key
in `app/config.js`. In Supabase > Authentication > URL Configuration, set Site URL to
the app's address. With `config.js` left empty, the app runs without accounts and
saves everything on each device.

People set everything up inside the app: name, phone number, call choices, trading style and
notifications. They never need GitHub or another app. Notifications go straight from the app to the
phone or computer where they tapped "Turn on notifications" (`stockalerts/webpush.py`). The scanner
creates the key pair this needs on its first run with the `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`
secrets, and keeps it in Supabase. On an iPhone or iPad, Apple only allows this once the app is on
the Home Screen. The secrets in this repo only set up the owner's own alerts.
