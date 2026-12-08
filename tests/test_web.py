"""Unit tests for the Mobile PWA Flask web application."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.analyzer import IndexSummary, MarketAnalysis, StockAnalysis
from src.config_loader import AppConfig, SecretsConfig, StockMeta
from src.pipeline import PipelineRun
import web_app

IST = timezone(timedelta(hours=5, minutes=30))


def test_web_app_routes_and_health(monkeypatch, tmp_path: Path) -> None:
    sample_stock = StockAnalysis(
        "RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy",
        date(2026, 12, 8), 1400.0, 1380.0, 20.0, 1.45,
        2_000_000, 1_000_000, 2.0, True, 1370.0, 1350.0, 1300.0, 60.0,
    )
    sample_run = PipelineRun(
        analysis=MarketAnalysis(
            run_timestamp_ist=datetime(2026, 12, 8, 16, 30, tzinfo=IST),
            data_date=date(2026, 12, 8),
            is_holiday_or_closed=False,
            holiday_reason=None,
            data_source="Test",
            indices=[IndexSummary("Nifty 50", "^NSEI", 25935.35, 25921.2, 14.15, 0.05, date(2026, 12, 8))],
            stocks=[sample_stock],
            top_gainers=[sample_stock],
        ),
        ai_summary="Market edged higher.",
        ai_error=None,
        report_text="REPORT",
    )
    monkeypatch.setattr(web_app, "run_analysis_pipeline", lambda cfg, with_ai=True: sample_run)

    app = web_app.create_app(Path("e:/tradebot"))
    client = app.test_client()

    assert client.get("/api/health").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/static/manifest.json").status_code == 200

    res = client.get("/api/market")
    assert res.status_code == 200
    payload = res.get_json()
    assert payload["data_date"] == "2026-12-08"
    assert payload["top_gainers"][0]["nse_symbol"] == "RELIANCE"
    assert payload["ai_summary"] == "Market edged higher."


def test_telegram_webhook_auth_and_command(monkeypatch) -> None:
    sent_messages: list[tuple[str, str]] = []

    monkeypatch.setattr(
        web_app,
        "load_config",
        lambda root: AppConfig(
            base_dir=root,
            raw={"telegram": {"max_message_length": 4000}},
            stocks=[],
            watchlist=[],
            secrets=SecretsConfig("gkey", "tbot", "12345"),
        ),
    )
    monkeypatch.setattr(
        web_app,
        "_send_chat_text",
        lambda token, cid, text, max_len=4000, reply_markup=None: sent_messages.append((cid, text)),
    )

    app = web_app.create_app(Path("e:/tradebot"))
    client = app.test_client()

    # Unauthorized chat ID must be ignored silently
    res_other = client.post("/telegram-webhook", json={"message": {"chat": {"id": 99999}, "text": "/help"}})
    assert res_other.status_code == 200
    assert res_other.get_json()["ignored"] is True
    assert len(sent_messages) == 0

    # Authorized chat ID executes command and replies
    res_ok = client.post("/telegram-webhook", json={"message": {"chat": {"id": 12345}, "text": "/help"}})
    assert res_ok.status_code == 200
    assert res_ok.get_json()["ok"] is True
    assert len(sent_messages) == 1
    assert "/report" in sent_messages[0][1]
