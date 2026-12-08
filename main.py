"""Entry point for the Indian stock market analyzer, alert runner, and mobile bot."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.alerts import extract_alerts, filter_new_alerts, format_alerts_message
from src.config_loader import load_config
from src.logger import setup_logging
from src.pipeline import run_analysis_pipeline
from src.report_builder import split_message
from src.telegram_bot import run_telegram_bot
from src.telegram_sender import fetch_latest_chat_id, send_telegram_report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Analyze Indian stock market and send reports/alerts to Telegram (analysis only)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run full fetch, analysis, AI summary, and formatting without sending Telegram messages.",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Skip the Gemini AI summary and output calculated numbers only.",
    )
    parser.add_argument(
        "--intraday",
        action="store_true",
        help="Force intraday mode with elapsed-minute volume pace projection.",
    )
    parser.add_argument(
        "--alerts-only",
        action="store_true",
        help="Send Telegram message only if new technical/52W/volume alerts triggered today.",
    )
    parser.add_argument(
        "--bot",
        action="store_true",
        help="Run interactive Telegram mobile bot (/report, /alerts, /stock, /vix, /watchlist).",
    )
    parser.add_argument(
        "--get-chat-id",
        action="store_true",
        help="Check Telegram bot updates for your chat ID and exit.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    base_dir = Path(__file__).resolve().parent
    cfg = load_config(base_dir)

    log_cfg = cfg.raw.get("logging", {})
    logger = setup_logging(
        log_dir=base_dir / log_cfg.get("dir", "logs"),
        filename=str(log_cfg.get("filename", "tradebot.log")),
        level=str(log_cfg.get("level", "INFO")),
        max_bytes=int(log_cfg.get("max_bytes", 2_097_152)),
        backup_count=int(log_cfg.get("backup_count", 5)),
    )

    if args.get_chat_id:
        chat_id = fetch_latest_chat_id(cfg.secrets.telegram_bot_token)
        if chat_id:
            print(f"Found Telegram Chat ID: {chat_id}")
            return 0
        print("No chat messages found yet. Open your bot in Telegram, send /start, and run --get-chat-id again.")
        return 1

    if args.bot:
        run_telegram_bot(cfg)
        return 0

    intraday_flag: bool | None = True if args.intraday else None
    with_ai = not args.no_ai and not args.alerts_only

    logger.info(
        "Starting Indian market analysis (dry_run=%s, intraday=%s, alerts_only=%s)...",
        args.dry_run,
        intraday_flag,
        args.alerts_only,
    )

    run = run_analysis_pipeline(cfg, intraday=intraday_flag, with_ai=with_ai)
    max_len = int(cfg.raw.get("telegram", {}).get("max_message_length", 4000))

    if args.alerts_only:
        analysis = run.analysis
        if analysis.is_holiday_or_closed:
            logger.info("Market closed/holiday (%s); skipping intraday alerts.", analysis.holiday_reason)
            if args.dry_run:
                print(f"No alerts sent: {analysis.holiday_reason}")
            return 0

        alerts = extract_alerts(analysis)
        state_rel = cfg.raw.get("alerts", {}).get("state_file", "logs/alerts_sent.json")
        session_date = analysis.data_date.isoformat() if analysis.data_date else "unknown"
        new_alerts = filter_new_alerts(
            alerts,
            state_file=base_dir / state_rel,
            session_date=session_date,
            mark_sent=not args.dry_run,
        )
        if not new_alerts:
            logger.info("No new alerts to send.")
            if args.dry_run:
                print("No new alerts triggered.")
            return 0

        alert_msg = format_alerts_message(analysis, new_alerts, only_new=True)
        if args.dry_run:
            print(alert_msg)
            return 0

        sent = send_telegram_report(
            bot_token=cfg.secrets.telegram_bot_token,
            chat_id=cfg.secrets.telegram_chat_id,
            report_text=alert_msg,
            max_message_length=max_len,
        )
        logger.info("Sent %d new alert(s) in %d Telegram message(s).", len(new_alerts), sent)
        return 0

    chunks = split_message(run.report_text, max_length=max_len)
    if args.dry_run:
        logger.info("Dry run complete (%d chunk(s), %d total chars).", len(chunks), len(run.report_text))
        print("=" * 60)
        for i, chunk in enumerate(chunks, start=1):
            if len(chunks) > 1:
                print(f"--- [Chunk {i}/{len(chunks)}] ---")
            print(chunk)
        print("=" * 60)
        return 0

    try:
        sent = send_telegram_report(
            bot_token=cfg.secrets.telegram_bot_token,
            chat_id=cfg.secrets.telegram_chat_id,
            report_text=run.report_text,
            max_message_length=max_len,
        )
        logger.info("Report sent successfully (%d Telegram message(s)).", sent)
        return 0
    except Exception as exc:
        logger.exception("Failed to send Telegram report: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
