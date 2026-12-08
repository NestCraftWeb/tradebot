"""Unit tests for interactive Telegram mobile bot command handling."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.analyzer import IndexSummary, MarketAnalysis, StockAnalysis
from src.config_loader import AppConfig, SecretsConfig, StockMeta
from src.pipeline import PipelineRun
from src.telegram_bot import handle_bot_command

IST = timezone(timedelta(hours=5, minutes=30))


def _sample_run() -> PipelineRun:
    stock = StockAnalysis(
        "RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Oil Gas & Consumable Fuels",
        date(2026, 12, 8), 1400.0, 1380.0, 20.0, 1.45,
        2_000_000, 1_000_000, 2.0, True, 1370.0, 1350.0, 1300.0, 61.5,
        high_52w=1420.0, low_52w=1150.0, pct_from_52w_high=-1.41, pct_from_52w_low=21.74,
        near_52w_high=True, crossovers=["Price crossed above 20-DMA"],
    )
    wl = StockAnalysis(
        "HAL.NS", "HAL", "Hindustan Aeronautics Ltd.", "Capital Goods",
        date(2026, 12, 8), 4500.0, 4400.0, 100.0, 2.27,
        900_000, 800_000, 1.12, False, 4420.0, 4300.0, 4000.0, 58.0,
        high_52w=4900.0, low_52w=3500.0, is_watchlist=True,
    )
    analysis = MarketAnalysis(
        run_timestamp_ist=datetime.now(IST),
        data_date=date(2026, 12, 8),
        is_holiday_or_closed=False,
        holiday_reason=None,
        data_source="Test",
        indices=[
            IndexSummary("Nifty 50", "^NSEI", 25935.35, 25921.2, 14.15, 0.05, date(2026, 12, 8)),
            IndexSummary("India VIX", "^INDIAVIX", 14.43, 14.1, 0.33, 2.34, date(2026, 12, 8), is_volatility=True),
        ],
        stocks=[stock],
        watchlist_stocks=[wl],
        advances=1,
        declines=0,
    )
    return PipelineRun(analysis=analysis, ai_summary=None, ai_error=None, report_text="REPORT")


def _dummy_cfg() -> AppConfig:
    return AppConfig(
        base_dir=Path("."),
        raw={},
        stocks=[StockMeta("RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy")],
        watchlist=[StockMeta("HAL.NS", "HAL", "Hindustan Aeronautics Ltd.", "Capital Goods", is_watchlist=True)],
        secrets=SecretsConfig("", "", ""),
    )


def test_bot_commands_from_cache() -> None:
    run = _sample_run()
    cfg = _dummy_cfg()

    help_txt, _ = handle_bot_command("/help", cfg, cached_run=run)
    assert "/report" in help_txt
    assert "/stock RELIANCE" in help_txt

    vix_txt, _ = handle_bot_command("/vix", cfg, cached_run=run)
    assert "India VIX: 14.43" in vix_txt

    wl_txt, _ = handle_bot_command("/watchlist", cfg, cached_run=run)
    assert "HAL: 4,500.00" in wl_txt

    stock_txt, _ = handle_bot_command("/stock reliance", cfg, cached_run=run)
    assert "RELIANCE — Reliance Industries Ltd." in stock_txt
    assert "Near 52-Week High" in stock_txt

    alerts_txt, _ = handle_bot_command("/alerts", cfg, cached_run=run)
    assert "RELIANCE" in alerts_txt
