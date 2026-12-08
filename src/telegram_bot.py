"""Interactive Telegram mobile bot listener (analysis-only commands)."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from src.alerts import extract_alerts, format_alerts_message
from src.config_loader import AppConfig, load_config
from src.pipeline import PipelineRun, run_analysis_pipeline
from src.report_builder import format_single_stock_card, split_message

logger = logging.getLogger("tradebot.telegram_bot")

MAIN_KEYBOARD = {
    "keyboard": [
        [{"text": "/report"}, {"text": "/alerts"}],
        [{"text": "/vix"}, {"text": "/watchlist"}],
        [{"text": "/help"}],
    ],
    "resize_keyboard": True,
}


def _send_chat_text(
    bot_token: str,
    chat_id: str,
    text: str,
    max_len: int = 4000,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    chunks = split_message(text, max_length=max_len)
    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        prefix = f"[{idx}/{total}]\n" if total > 1 else ""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": f"{prefix}{chunk}",
            "disable_web_page_preview": True,
        }
        if reply_markup and idx == total:
            payload["reply_markup"] = reply_markup
        resp = requests.post(url, json=payload, timeout=15)
        resp.raise_for_status()


def handle_bot_command(
    raw_text: str,
    cfg: AppConfig,
    cached_run: PipelineRun | None = None,
) -> tuple[str, PipelineRun | None]:
    """Process one Telegram bot command and return (reply_text, updated_cache)."""
    cmd_line = raw_text.strip()
    parts = cmd_line.split()
    cmd = parts[0].lower().split("@")[0] if parts else "/help"

    if cmd in {"/start", "/help"}:
        return (
            "Indian Market Analyzer Bot (Analysis Only)\n\n"
            "Commands:\n"
            "/report - Full live/close market report + AI summary\n"
            "/alerts - Active crossovers, RSI extremes, volume spikes & 52W signals\n"
            "/vix - Quick Nifty 50, Bank Nifty & India VIX pulse\n"
            "/watchlist - Your custom watchlist snapshot\n"
            "/stock RELIANCE - Single stock price, RSI, SMAs, 52W & news",
            cached_run,
        )

    if cmd == "/report":
        run = run_analysis_pipeline(cfg, with_ai=True)
        return run.report_text, run

    # For faster sub-commands, refresh data if cache is missing or older than 2 minutes
    run = cached_run
    now_ts = time.time()
    if run is None or (now_ts - run.analysis.run_timestamp_ist.timestamp()) > 120:
        run = run_analysis_pipeline(cfg, with_ai=False)

    analysis = run.analysis

    if cmd == "/vix":
        lines = [
            f"MARKET PULSE ({analysis.data_date} {analysis.run_timestamp_ist.strftime('%H:%M IST')})"
        ]
        for idx in analysis.indices:
            sign = "+" if idx.change > 0 else ""
            lines.append(f"- {idx.name}: {idx.close:,.2f} ({sign}{idx.change:.2f}, {sign}{idx.pct_change:.2f}%)")
        lines.append(f"- Nifty 50 Breadth: {analysis.advances} Up / {analysis.declines} Down")
        return "\n".join(lines), run

    if cmd == "/alerts":
        alerts = extract_alerts(analysis)
        if not alerts:
            return "No active SMA crossovers, >2x volume spikes, RSI extremes, or 52W alerts right now.", run
        return format_alerts_message(analysis, alerts, only_new=False), run

    if cmd == "/watchlist":
        if not analysis.watchlist_stocks:
            return "Your custom watchlist (watchlist_stocks.json) has no active data.", run
        lines = [f"CUSTOM WATCHLIST ({analysis.data_date})"]
        for s in sorted(analysis.watchlist_stocks, key=lambda x: x.pct_change, reverse=True):
            sign = "+" if s.pct_change > 0 else ""
            rsi_txt = f" | RSI {s.rsi_14:.1f}" if s.rsi_14 is not None else ""
            lines.append(f"- {s.nse_symbol}: {s.close:,.2f} ({sign}{s.pct_change:.2f}%){rsi_txt}")
        return "\n".join(lines), run

    if cmd == "/stock":
        if len(parts) < 2:
            return "Usage: /stock SYMBOL (example: /stock RELIANCE or /stock HAL)", run
        query = parts[1].strip().upper().removesuffix(".NS")
        all_stocks = analysis.stocks + analysis.watchlist_stocks
        match = next((s for s in all_stocks if s.nse_symbol.upper() == query), None)
        if not match:
            return (
                f"'{query}' is not in Nifty 50 or watchlist_stocks.json. "
                "Add it to watchlist_stocks.json to track it.",
                run,
            )
        news_items = analysis.mover_news.get(match.nse_symbol, [])
        return format_single_stock_card(match, news_items=news_items), run

    return "Unknown command. Tap /help to see available commands.", run


def run_telegram_bot(cfg: AppConfig) -> None:
    """Long-poll Telegram getUpdates so the user can query the market from mobile."""
    bot_token = cfg.secrets.telegram_bot_token
    allowed_chat_id = cfg.secrets.telegram_chat_id
    if not bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is missing in .env")
    if not allowed_chat_id:
        raise ValueError("TELEGRAM_CHAT_ID is missing in .env")

    max_len = int(cfg.raw.get("telegram", {}).get("max_message_length", 4000))
    updates_url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    offset = 0
    cached_run: PipelineRun | None = None

    logger.info("Telegram interactive mobile bot started (listening for chat_id=%s)...", allowed_chat_id)
    print(f"Telegram mobile bot is listening! Open Telegram and send /report, /alerts, /stock RELIANCE, /vix, or /watchlist.")

    while True:
        try:
            resp = requests.get(
                updates_url,
                params={"timeout": 25, "offset": offset},
                timeout=35,
            )
            resp.raise_for_status()
            payload = resp.json()
            for update in payload.get("result", []):
                offset = max(offset, int(update["update_id"]) + 1)
                msg = update.get("message") or {}
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                text = str(msg.get("text") or "").strip()
                if not text or chat_id != allowed_chat_id:
                    if chat_id and chat_id != allowed_chat_id:
                        logger.warning("Ignored message from unauthorized chat_id=%s", chat_id)
                    continue

                # Reload config on each command so watchlist/config edits take effect immediately
                fresh_cfg = load_config(cfg.base_dir)
                logger.info("Handling Telegram command '%s'", text)
                if text.startswith("/report"):
                    _send_chat_text(bot_token, chat_id, "Fetching market data & building report...", max_len)

                reply, cached_run = handle_bot_command(text, fresh_cfg, cached_run=cached_run)
                _send_chat_text(bot_token, chat_id, reply, max_len=max_len, reply_markup=MAIN_KEYBOARD)
        except KeyboardInterrupt:
            logger.info("Telegram mobile bot stopped by user.")
            break
        except Exception as exc:
            logger.warning("Telegram bot polling error: %s", exc)
            time.sleep(5)
