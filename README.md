# Indian Stock Market Post-Close Analyzer & Telegram Reporter

A Windows Python tool that analyses the Indian stock market after close using free tools (`yfinance`, RSS feeds, NSE announcements, and Gemini AI) and sends a daily summary report to your Telegram.

> **Analysis Only:** This project never places trades and contains no order-execution code.

---

## What It Does

1. **Fetches Market Data (`src/data_fetcher.py`)**
   - Pulls daily OHLCV history for **Nifty 50 (`^NSEI`)**, **Bank Nifty (`^NSEBANK`)**, **India VIX (`^INDIAVIX`)**, all **50 Nifty 50 `.NS` constituents** (`nifty50_stocks.json`), and your **Custom Watchlist** (`watchlist_stocks.json`).
   - Built behind the `MarketDataProvider` interface so you can swap `yfinance` for **Angel One SmartAPI** later without changing analysis or reporting code.

2. **Fetches Market News (`src/news_fetcher.py`)**
   - Reads Indian financial RSS feeds (Economic Times, LiveMint, Moneycontrol, Business Standard) and NSE corporate announcements.
   - If any source blocks access (e.g., HTTP 403), it logs a warning, skips that source, and lists it at the bottom of your report.

3. **Calculates Market Metrics in Python (`src/analyzer.py`)**
   - Index close, point change, `%` change, and **India VIX**
   - Nifty 50 advances vs declines breadth, top 5 gainers, and top 5 losers
   - Volume spikes (`> 2x` the prior 20-day average — or **projected full-day volume pace** during live market hours!)
   - Latest-day `20 / 50 / 200`-day SMA crossovers, `RSI(14)` overbought/oversold signals, and **52-week High/Low** proximity alerts
   - Sector performance (`avg %` and up/down count) and news matched to notable movers
   - Automatic detection of weekends, market holidays, missing symbols, and stale stock data

4. **Mobile Access (Works on Android & iOS!)**
   - **Interactive Telegram Bot (`main.py --bot`)**: Query `/report`, `/alerts`, `/vix`, `/watchlist`, or `/stock RELIANCE` anytime from your phone's Telegram app.
   - **Installable Mobile Web App / PWA (`web_app.py`)**: Open `http://<your-pc-ip>:8000` on your phone browser and tap **Add to Home Screen** to use it like a native mobile app.

5. **AI Summary (`src/ai_summarizer.py`)**
   - Uses Google's free-tier Gemini API (`gemini-3.8-flash` by default in `config.yaml`).
   - Explains only the calculated data and supplied news.
   - If Gemini is busy or fails, the app still sends the full calculated numbers report.

5. **Telegram Delivery (`src/telegram_sender.py` & `src/report_builder.py`)**
   - Formats the report in short, plain English with the data date and sources.
   - Automatically splits long reports into multiple Telegram messages under the 4096-character limit.

---

## Folder Structure

```text
e:\tradebot\
├── .env                  # Your private API keys (gitignored - never commit)
├── .env.example          # Template for .env
├── .gitignore
├── config.yaml           # Editable settings (AI model, thresholds, RSS feeds)
├── nifty50_stocks.json   # Editable list of Nifty 50 .NS stocks & sectors
├── requirements.txt      # Python packages
├── main.py               # Main script (--dry-run, --no-ai, --get-chat-id)
├── run_daily.bat         # Helper batch file for Windows Task Scheduler
├── src\
│   ├── ai_summarizer.py
│   ├── analyzer.py
│   ├── config_loader.py
│   ├── data_fetcher.py
│   ├── logger.py
│   ├── news_fetcher.py
│   ├── report_builder.py
│   └── telegram_sender.py
├── tests\
│   ├── test_analyzer.py
│   └── test_report.py
└── logs\                 # Rotating daily log files (tradebot.log)
```

---

## Setup Guide (Step by Step)

### 1. Python Virtual Environment
If you ever set this up on a new PC:
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Configure `.env` (Your Secret Keys)
Copy `.env.example` to `.env` and fill in:
```env
GEMINI_API_KEY=your_gemini_api_key
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
TELEGRAM_CHAT_ID=your_telegram_chat_id
```

#### How to get your Telegram Chat ID
1. Open your bot in Telegram and tap **Start** (or send `/start`).
2. Run:
   ```powershell
   .\.venv\Scripts\python.exe main.py --get-chat-id
   ```
3. Copy the printed Chat ID into `TELEGRAM_CHAT_ID=` inside `.env`.

---

## Running Manually & Mobile Modes

- **Dry run (prints report to console without sending to Telegram):**
  ```powershell
  .\.venv\Scripts\python.exe main.py --dry-run
  ```
- **Intraday snapshot (auto-detected during 9:15 AM–3:30 PM IST, or force with `--intraday`):**
  ```powershell
  .\.venv\Scripts\python.exe main.py --intraday --dry-run
  ```
- **Smart alert-only check (sends Telegram only when new signals trigger today):**
  ```powershell
  .\.venv\Scripts\python.exe main.py --alerts-only
  ```
- **Interactive Telegram mobile bot (double-click `run_telegram_bot.bat`):**
  ```powershell
  .\.venv\Scripts\python.exe main.py --bot
  ```
  Then message `/report`, `/alerts`, `/vix`, `/watchlist`, or `/stock RELIANCE` from your phone.
- **Mobile Web App / Installable PWA (double-click `run_mobile_app.bat`):**
  ```powershell
  .\.venv\Scripts\python.exe web_app.py
  ```
  Open the printed `http://<your-pc-ip>:8000` URL on your phone browser (same Wi-Fi or Tailscale) and choose **Add to Home Screen**.
- **Run unit tests:**
  ```powershell
  .\.venv\Scripts\pytest.exe -v
  ```

---

## Editing Stocks or Settings

- **Change stocks:** Edit `nifty50_stocks.json` (each entry has `symbol`, `nse_symbol`, `name`, `sector`).
- **Change Gemini model or thresholds:** Edit `config.yaml` (e.g., `ai.model`, `analysis.volume_spike_multiplier`, `news.rss_feeds`).

---

## Switching to Angel One SmartAPI Later

1. Open `src/data_fetcher.py`.
2. Implement `AngelOneSmartAPIProvider.fetch_history(self, symbols, period)` returning a `MarketDataResult` with one `pandas.DataFrame` (`Open, High, Low, Close, Volume`) per symbol.
3. Add your Angel One credentials to `.env` (never hardcode them).
4. Change `data_provider: angelone` in `config.yaml`.

---

## Windows Task Scheduler (4:30 PM IST Weekdays)

Make sure your Windows clock timezone is set to **(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi**.

To schedule via PowerShell / `schtasks`:
```powershell
schtasks /Create /TN "TradebotDailyMarketReport" /TR "e:\tradebot\run_daily.bat" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 16:30 /F
```
To test the scheduled task immediately:
```powershell
schtasks /Run /TN "TradebotDailyMarketReport"
```
To remove it:
```powershell
schtasks /Delete /TN "TradebotDailyMarketReport" /F
```

---

## Solo Mobile Setup (Run Without Your PC via GitHub + Free Cloud)

### A. Free Daily 4:30 PM IST Reports via GitHub Actions
Included in `.github/workflows/`:
- `daily_report.yml` — Runs automatically at **4:30 PM IST (11:00 UTC) Mon–Fri**, plus manual tap-to-run from the GitHub Mobile app (`Actions` tab).
- `intraday_alerts.yml` — Run manually from the GitHub Mobile app anytime (or uncomment its `schedule:` block for hourly weekday checks).

**Steps:**
1. Create a **private** repository on GitHub and push this folder (`.env` is gitignored so your local keys stay private).
2. In your GitHub repo go to **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `GEMINI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. That's it — GitHub runs the analysis and messages your Telegram even when your PC is off.

### B. 24/7 Mobile PWA + Telegram Bot via Free Cloud Hosting (Render / Docker)
Included `Dockerfile`, `Procfile`, and `/telegram-webhook` route in `web_app.py`:
1. Connect your private GitHub repo to a free web service (e.g. Render) using the `Dockerfile` or `Procfile`.
2. Add `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (and optional `TELEGRAM_WEBHOOK_SECRET`) as environment variables.
3. Open your cloud URL on your phone → **Add to Home Screen** for the standalone mobile app, and set Telegram's webhook once so `/report`, `/stock`, `/alerts`, `/vix`, and `/watchlist` work 24/7 without your PC.

