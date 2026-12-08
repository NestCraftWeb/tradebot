"""Unit tests for report formatting, message splitting, and AI fallback."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.ai_summarizer import generate_ai_summary
from src.alerts import extract_alerts, filter_new_alerts, format_alerts_message
from src.analyzer import IndexSummary, MarketAnalysis, StockAnalysis
from src.report_builder import build_report, split_message

IST = timezone(timedelta(hours=5, minutes=30))


def test_split_message_respects_max_length() -> None:
    lines = [f"Line {i:03d}: " + ("X" * 90) for i in range(60)]
    big_text = "\n".join(lines)
    chunks = split_message(big_text, max_length=1000)

    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)
    assert "\n".join(chunks) == big_text


def test_build_report_falls_back_cleanly_when_ai_fails() -> None:
    analysis = MarketAnalysis(
        run_timestamp_ist=datetime(2026, 12, 8, 16, 30, tzinfo=IST),
        data_date=date(2026, 12, 8),
        is_holiday_or_closed=False,
        holiday_reason=None,
        data_source="Yahoo Finance (yfinance)",
        indices=[
            IndexSummary("Nifty 50", "^NSEI", 24500.0, 24300.0, 200.0, 0.82, date(2026, 12, 8)),
        ],
        top_gainers=[
            StockAnalysis(
                "RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy",
                date(2026, 12, 8), 1350.0, 1300.0, 50.0, 3.85,
                2_000_000, 1_000_000, 2.0, True, 1310.0, 1290.0, 1250.0, 62.5, []
            )
        ],
        advances=30,
        declines=20,
        active_news_sources=["ET Markets"],
        skipped_news_sources={"NSE Corporate Announcements": "Blocked (HTTP 403)"},
    )

    summary, err = generate_ai_summary(analysis, {"ai": {"enabled": True}}, api_key="")
    assert summary is None
    assert err is not None

    report = build_report(analysis, ai_summary=summary, ai_error=err)
    assert "INDIAN MARKET CLOSE REPORT (2026-12-08)" in report
    assert "Nifty 50: 24,500.00" in report
    assert "RELIANCE: 1,350.00 (+3.85%)" in report
    assert "Skipped/Blocked News Sources: NSE Corporate Announcements (Blocked (HTTP 403))" in report


def test_alerts_extraction_and_daily_dedup(tmp_path: Path) -> None:
    stock = StockAnalysis(
        "RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy",
        date(2026, 12, 8), 1400.0, 1350.0, 50.0, 3.70,
        2_500_000, 1_000_000, 2.5, True, 1360.0, 1320.0, 1280.0, 72.5,
        high_52w=1410.0, low_52w=1100.0, pct_from_52w_high=-0.71, pct_from_52w_low=27.27,
        near_52w_high=True, crossovers=["Price crossed above 20-DMA"],
    )
    analysis = MarketAnalysis(
        run_timestamp_ist=datetime(2026, 12, 8, 12, 0, tzinfo=IST),
        data_date=date(2026, 12, 8),
        is_holiday_or_closed=False,
        holiday_reason=None,
        data_source="Test",
        stocks=[stock],
    )
    alerts = extract_alerts(analysis)
    assert len(alerts) == 4  # crossover + vol_spike + rsi_ob + near_52w_hi

    state_file = tmp_path / "alerts_sent.json"
    first = filter_new_alerts(alerts, state_file, "2026-12-08", mark_sent=True)
    second = filter_new_alerts(alerts, state_file, "2026-12-08", mark_sent=True)
    next_day = filter_new_alerts(alerts, state_file, "2026-12-09", mark_sent=False)

    assert len(first) == 4
    assert len(second) == 0
    assert len(next_day) == 4
    msg = format_alerts_message(analysis, first)
    assert "MARKET SIGNALS ALERT" in msg
    assert "RELIANCE" in msg
