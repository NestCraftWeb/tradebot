"""Mobile-first Flask PWA dashboard for Indian stock market analysis (analysis only)."""

from __future__ import annotations

import json
import os
import socket
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request

from src.alerts import extract_alerts
from src.config_loader import load_config
from src.logger import setup_logging
from src.pipeline import PipelineRun, run_analysis_pipeline
from src.telegram_bot import MAIN_KEYBOARD, _send_chat_text, handle_bot_command
from src.telegram_sender import send_telegram_report


def _serialize_run(run: PipelineRun) -> dict[str, Any]:
    a = run.analysis
    return {
        "data_date": a.data_date.isoformat() if a.data_date else None,
        "run_time": a.run_timestamp_ist.strftime("%H:%M IST"),
        "is_intraday": a.is_intraday,
        "intraday_pace_factor": a.intraday_pace_factor,
        "is_holiday_or_closed": a.is_holiday_or_closed,
        "holiday_reason": a.holiday_reason,
        "data_source": a.data_source,
        "ai_summary": run.ai_summary,
        "ai_error": run.ai_error,
        "indices": [
            {
                **asdict(i),
                "data_date": i.data_date.isoformat(),
            }
            for i in a.indices
        ],
        "breadth": {
            "advances": a.advances,
            "declines": a.declines,
            "unchanged": a.unchanged,
        },
        "top_gainers": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.top_gainers
        ],
        "top_losers": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.top_losers
        ],
        "stocks": [
            {**asdict(s), "data_date": s.data_date.isoformat()}
            for s in sorted(a.stocks, key=lambda x: x.pct_change, reverse=True)
        ],
        "watchlist": [
            {**asdict(s), "data_date": s.data_date.isoformat()}
            for s in sorted(a.watchlist_stocks, key=lambda x: x.pct_change, reverse=True)
        ],
        "volume_spikes": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.volume_spikes
        ],
        "crossovers": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.crossover_stocks
        ],
        "rsi_overbought": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.rsi_overbought
        ],
        "rsi_oversold": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.rsi_oversold
        ],
        "near_52w_highs": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.near_52w_highs
        ],
        "near_52w_lows": [
            {**asdict(s), "data_date": s.data_date.isoformat()} for s in a.near_52w_lows
        ],
        "sectors": [asdict(sec) for sec in a.sectors],
        "alerts": [asdict(al) for al in extract_alerts(a)],
        "mover_news": {
            sym: [
                {
                    "title": n.title,
                    "source": n.source,
                    "url": n.url,
                }
                for n in items
            ]
            for sym, items in a.mover_news.items()
        },
        "general_news": [
            {"title": n.title, "source": n.source, "url": n.url}
            for n in a.general_news
        ],
        "active_news_sources": a.active_news_sources,
        "skipped_news_sources": a.skipped_news_sources,
    }


def create_app(base_dir: Path | None = None) -> Flask:
    root = (base_dir or Path(__file__).resolve().parent).resolve()
    app = Flask(
        __name__,
        template_folder=str(root / "templates"),
        static_folder=str(root / "static"),
    )

    state: dict[str, Any] = {"run": None, "fetched_at": 0.0}

    def _get_or_refresh(force: bool = False, with_ai: bool = True) -> PipelineRun:
        cfg = load_config(root)
        ttl = int(cfg.raw.get("web", {}).get("cache_ttl_sec", 120))
        now = time.time()
        cached: PipelineRun | None = state["run"]
        if not force and cached is not None and (now - state["fetched_at"]) < ttl:
            return cached
        run = run_analysis_pipeline(cfg, with_ai=with_ai)
        state["run"] = run
        state["fetched_at"] = now
        return run

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/health")
    def health() -> Any:
        return jsonify({"status": "ok"})

    @app.get("/api/market")
    def get_market() -> Any:
        force = request.args.get("refresh") == "1"
        with_ai = request.args.get("ai", "1") != "0"
        run = _get_or_refresh(force=force, with_ai=with_ai)
        return jsonify(_serialize_run(run))

    @app.post("/api/watchlist")
    def update_watchlist() -> Any:
        payload = request.get_json(silent=True) or {}
        action = str(payload.get("action", "add")).lower()
        nse_sym = str(payload.get("symbol", "")).strip().upper().removesuffix(".NS")
        if not nse_sym or not nse_sym.replace("&", "").replace("-", "").isalnum():
            return jsonify({"error": "Invalid NSE symbol"}), 400

        cfg = load_config(root)
        wl_rel = str(cfg.raw.get("watchlist_file", "watchlist_stocks.json"))
        wl_path = root / wl_rel
        if wl_path.exists():
            with wl_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        else:
            data = {"description": "Editable custom watchlist", "stocks": []}

        stocks_list = data.get("stocks", [])
        if action == "remove":
            data["stocks"] = [s for s in stocks_list if s.get("nse_symbol", "").upper() != nse_sym]
        else:
            if not any(s.get("nse_symbol", "").upper() == nse_sym for s in stocks_list):
                name = str(payload.get("name", "")).strip() or f"{nse_sym} Ltd."
                sector = str(payload.get("sector", "")).strip() or "Custom"
                stocks_list.append(
                    {
                        "symbol": f"{nse_sym}.NS",
                        "nse_symbol": nse_sym,
                        "name": name,
                        "sector": sector,
                    }
                )
                data["stocks"] = stocks_list

        with wl_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)

        state["run"] = None
        run = _get_or_refresh(force=True, with_ai=False)
        return jsonify(_serialize_run(run))

    @app.post("/api/send-telegram")
    def push_telegram() -> Any:
        cfg = load_config(root)
        run = _get_or_refresh(force=False, with_ai=True)
        max_len = int(cfg.raw.get("telegram", {}).get("max_message_length", 4000))
        count = send_telegram_report(
            bot_token=cfg.secrets.telegram_bot_token,
            chat_id=cfg.secrets.telegram_chat_id,
            report_text=run.report_text,
            max_message_length=max_len,
        )
        return jsonify({"ok": True, "messages_sent": count})

    @app.post("/telegram-webhook")
    def telegram_webhook() -> Any:
        expected_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
        if expected_secret:
            got_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if got_secret != expected_secret:
                return jsonify({"ok": False, "error": "Unauthorized"}), 403

        update = request.get_json(silent=True) or {}
        msg = update.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id", ""))
        text = str(msg.get("text") or "").strip()

        cfg = load_config(root)
        allowed_chat = cfg.secrets.telegram_chat_id
        if not text or not allowed_chat or chat_id != allowed_chat:
            return jsonify({"ok": True, "ignored": True})

        max_len = int(cfg.raw.get("telegram", {}).get("max_message_length", 4000))
        reply, updated_run = handle_bot_command(text, cfg, cached_run=state["run"])
        if updated_run is not None:
            state["run"] = updated_run
            state["fetched_at"] = time.time()

        _send_chat_text(
            cfg.secrets.telegram_bot_token,
            chat_id,
            reply,
            max_len=max_len,
            reply_markup=MAIN_KEYBOARD,
        )
        return jsonify({"ok": True})

    return app


def _local_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    cfg = load_config(base)
    log_cfg = cfg.raw.get("logging", {})
    setup_logging(
        log_dir=base / log_cfg.get("dir", "logs"),
        filename=str(log_cfg.get("filename", "tradebot.log")),
        level=str(log_cfg.get("level", "INFO")),
    )
    web_cfg = cfg.raw.get("web", {})
    host = str(web_cfg.get("host", "0.0.0.0"))
    port = int(web_cfg.get("port", 8000))
    lan_ip = _local_lan_ip()
    print(f"Mobile PWA Dashboard running!")
    print(f"  PC Browser : http://127.0.0.1:{port}")
    print(f"  Phone Wi-Fi: http://{lan_ip}:{port}  (Open in Chrome/Safari -> Add to Home Screen)")
    application = create_app(base)
    application.run(host=host, port=port, debug=False)
