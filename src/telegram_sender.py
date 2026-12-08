"""Telegram Bot API sender with automatic multi-part splitting."""

from __future__ import annotations

import logging

import requests

from src.report_builder import split_message

logger = logging.getLogger("tradebot.telegram_sender")


def send_telegram_report(
    bot_token: str,
    chat_id: str,
    report_text: str,
    max_message_length: int = 4000,
    timeout_sec: int = 15,
) -> int:
    """Send report_text to Telegram, splitting into multiple messages if needed.

    Returns the number of messages sent.
    """
    if not bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is missing in .env")
    if not chat_id:
        raise ValueError(
            "TELEGRAM_CHAT_ID is missing in .env. "
            "Message your bot on Telegram and run with --get-chat-id or set TELEGRAM_CHAT_ID."
        )

    chunks = split_message(report_text, max_length=max_message_length)
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    total = len(chunks)

    for idx, chunk in enumerate(chunks, start=1):
        prefix = f"[{idx}/{total}]\n" if total > 1 else ""
        payload = {
            "chat_id": chat_id,
            "text": f"{prefix}{chunk}",
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=timeout_sec)
        if resp.status_code >= 400:
            raise RuntimeError(f"Telegram API error HTTP {resp.status_code}: {resp.text}")
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API returned not-ok: {data}")

    logger.info("Sent report to Telegram in %d message(s).", total)
    return total


def fetch_latest_chat_id(bot_token: str, timeout_sec: int = 10) -> str | None:
    """Helper to inspect getUpdates and return the most recent chat ID if available."""
    if not bot_token:
        return None
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    resp = requests.get(url, timeout=timeout_sec)
    resp.raise_for_status()
    data = resp.json()
    results = data.get("result", [])
    if not results:
        return None
    for update in reversed(results):
        msg = update.get("message") or update.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            return str(chat["id"])
    return None
