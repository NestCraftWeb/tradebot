"""Unit tests for post-close market calculations, edge cases, and news matching."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.analyzer import analyze_market, compute_rsi, compute_sma_series, detect_latest_crossovers
from src.config_loader import StockMeta
from src.data_fetcher import MarketDataResult
from src.news_fetcher import NewsFetchResult, NewsItem

IST = timezone(timedelta(hours=5, minutes=30))


def _make_ohlcv(closes: list[float], volumes: list[float] | None = None, end_date: str = "2026-12-08") -> pd.DataFrame:
    dates = pd.bdate_range(end=end_date, periods=len(closes))
    vols = volumes if volumes is not None else [1_000_000.0] * len(closes)
    return pd.DataFrame(
        {
            "Open": closes,
            "High": [c * 1.01 for c in closes],
            "Low": [c * 0.99 for c in closes],
            "Close": closes,
            "Volume": vols,
        },
        index=dates,
    )


def _base_config() -> dict:
    return {
        "market": {
            "indices": [
                {"name": "Nifty 50", "symbol": "^NSEI"},
                {"name": "Bank Nifty", "symbol": "^NSEBANK"},
            ]
        },
        "analysis": {
            "top_movers_count": 5,
            "volume_avg_window": 20,
            "volume_spike_multiplier": 2.0,
            "rsi_period": 14,
            "rsi_overbought": 70,
            "rsi_oversold": 30,
        },
    }


def test_rsi_monotone_up_and_down() -> None:
    up = pd.Series([100 + i for i in range(20)], dtype=float)
    down = pd.Series([120 - i for i in range(20)], dtype=float)
    short = pd.Series([100.0] * 10, dtype=float)

    assert compute_rsi(up, 14) == 100.0
    assert compute_rsi(down, 14) == 0.0
    assert compute_rsi(short, 14) is None


def test_rsi_known_oscillation_in_range() -> None:
    prices = pd.Series(
        [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08,
         45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64]
    )
    rsi = compute_rsi(prices, 14)
    assert rsi is not None
    assert 50.0 < rsi < 70.0


def test_detect_latest_crossovers_20_50_and_price_sma() -> None:
    # Build 60 days where price stays flat at 100 for 58 days, drops, then jumps on day 60
    closes_list = [100.0] * 55 + [90.0, 90.0, 90.0, 90.0, 115.0]
    closes = pd.Series(closes_list, dtype=float)
    s20 = compute_sma_series(closes, 20)
    s50 = compute_sma_series(closes, 50)
    s200 = compute_sma_series(closes, 200)

    events = detect_latest_crossovers(closes, s20, s50, s200)
    assert "Price crossed above 20-DMA" in events
    assert "Price crossed above 50-DMA" in events


def test_detect_golden_cross_50_over_200() -> None:
    # 210 days: flat low then sharp rally so SMA50 crosses SMA200 only on the final bar
    closes_list = [100.0] * 160 + [90.0] * 40 + [130.0] * 9 + [350.0]
    closes = pd.Series(closes_list, dtype=float)
    s20 = compute_sma_series(closes, 20)
    s50 = compute_sma_series(closes, 50)
    s200 = compute_sma_series(closes, 200)

    events = detect_latest_crossovers(closes, s20, s50, s200)
    assert "50/200 Golden Cross (Bullish)" in events


def test_analyze_market_movers_volume_spike_sector_and_news() -> None:
    stocks = [
        StockMeta("RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy"),
        StockMeta("INFY.NS", "INFY", "Infosys Ltd.", "IT"),
        StockMeta("TCS.NS", "TCS", "Tata Consultancy Services Ltd.", "IT"),
        StockMeta("HDFCBANK.NS", "HDFCBANK", "HDFC Bank Ltd.", "Financials"),
        StockMeta("BEL.NS", "BEL", "Bharat Electronics Ltd.", "Capital Goods"),
        StockMeta("STALE.NS", "STALE", "Stale Corp Ltd.", "Other"),
    ]

    # 25 days for each symbol
    frames = {
        "^NSEI": _make_ohlcv([24000.0] * 24 + [24240.0]),
        "^NSEBANK": _make_ohlcv([52000.0] * 24 + [51740.0]),
        "RELIANCE.NS": _make_ohlcv([1300.0] * 24 + [1365.0], [1_000_000.0] * 24 + [2_500_000.0]),  # +5%, 2.5x vol
        "INFY.NS": _make_ohlcv([1500.0] * 24 + [1530.0]),  # +2%
        "TCS.NS": _make_ohlcv([4000.0] * 24 + [3960.0]),   # -1%
        "HDFCBANK.NS": _make_ohlcv([1700.0] * 24 + [1666.0]),  # -2%
        "BEL.NS": _make_ohlcv([300.0] * 24 + [300.0]),     # 0%
        "STALE.NS": _make_ohlcv([100.0] * 25, end_date="2026-12-04"),  # stale date
    }
    market_data = MarketDataResult(frames=frames, missing_symbols=[], source_name="TestFeed")

    news_res = NewsFetchResult(
        items=[
            NewsItem(
                title="Reliance expands green energy capacity",
                source="ET Markets",
                summary="Reliance Industries announced expansion.",
            ),
            NewsItem(
                title="Nifty falls below 24300 earlier in session",  # Must NOT match BEL!
                source="LiveMint",
                summary="Market volatility noted.",
            ),
        ],
        active_sources=["ET Markets", "LiveMint"],
        skipped_sources={"NSE Corporate Announcements": "Blocked by NSE (HTTP 403)"},
    )

    now_ist = datetime(2026, 12, 8, 16, 30, tzinfo=IST)
    result = analyze_market(_base_config(), stocks, market_data, news_res, now_ist=now_ist)

    assert result.is_holiday_or_closed is False
    assert result.advances == 2
    assert result.declines == 2
    assert result.unchanged == 1
    assert len(result.stale_symbols) == 1
    assert "STALE" in result.stale_symbols[0]

    assert result.indices[0].pct_change == pytest.approx(1.0)
    assert result.indices[1].pct_change == pytest.approx(-0.5)

    assert result.top_gainers[0].nse_symbol == "RELIANCE"
    assert result.top_losers[0].nse_symbol == "HDFCBANK"

    assert len(result.volume_spikes) == 1
    assert result.volume_spikes[0].nse_symbol == "RELIANCE"
    assert result.volume_spikes[0].volume_ratio == pytest.approx(2.5)

    assert "RELIANCE" in result.mover_news
    assert "BEL" not in result.mover_news  # 'below' must not false-match 'BEL'
    assert result.skipped_news_sources == {"NSE Corporate Announcements": "Blocked by NSE (HTTP 403)"}

    sector_map = {s.sector: s for s in result.sectors}
    assert sector_map["Energy"].avg_pct_change == pytest.approx(5.0)
    assert sector_map["IT"].avg_pct_change == pytest.approx(0.5)  # (+2% and -1%) / 2


def test_holiday_detection_on_weekday_with_old_data() -> None:
    stocks = [StockMeta("RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy")]
    frames = {
        "^NSEI": _make_ohlcv([24000.0] * 24 + [24100.0], end_date="2026-12-07"),
        "RELIANCE.NS": _make_ohlcv([1300.0] * 24 + [1310.0], end_date="2026-12-07"),
    }
    market_data = MarketDataResult(frames=frames)
    news_res = NewsFetchResult()

    now_ist = datetime(2026, 12, 8, 16, 30, tzinfo=IST)  # Tuesday, latest data Monday
    result = analyze_market(_base_config(), stocks, market_data, news_res, now_ist=now_ist)

    assert result.is_holiday_or_closed is True
    assert result.holiday_reason is not None
    assert "holiday" in result.holiday_reason.lower()


def test_intraday_volume_pace_52w_and_watchlist() -> None:
    stocks = [
        StockMeta("RELIANCE.NS", "RELIANCE", "Reliance Industries Ltd.", "Energy"),
    ]
    watchlist = [
        StockMeta("HAL.NS", "HAL", "Hindustan Aeronautics Ltd.", "Capital Goods", is_watchlist=True),
    ]
    # 25 trading days: RELIANCE near 52W high (1400), partial volume 800k * 3.0 pace = 2.4M (>2x 1M avg)
    frames = {
        "^NSEI": _make_ohlcv([24000.0] * 24 + [24120.0]),
        "^INDIAVIX": _make_ohlcv([14.0] * 24 + [14.7]),
        "RELIANCE.NS": _make_ohlcv([1350.0] * 24 + [1395.0], [1_000_000.0] * 24 + [800_000.0]),
        "HAL.NS": _make_ohlcv([4000.0] * 24 + [4120.0], [1_000_000.0] * 24 + [300_000.0]),
    }
    cfg = _base_config()
    cfg["market"]["indices"].append({"name": "India VIX", "symbol": "^INDIAVIX", "is_volatility": True})
    cfg["market"]["intraday"] = {
        "market_open": "09:15",
        "market_close": "15:30",
        "total_minutes": 375,
        "min_elapsed_minutes": 15,
    }
    cfg["analysis"]["near_52w_pct"] = 2.0

    # 11:20 IST = 125 mins elapsed => pace factor = 375 / 125 = 3.0
    now_ist = datetime(2026, 12, 8, 11, 20, tzinfo=IST)
    result = analyze_market(
        cfg,
        stocks,
        MarketDataResult(frames=frames),
        NewsFetchResult(),
        watchlist_meta=watchlist,
        now_ist=now_ist,
    )

    assert result.is_intraday is True
    assert result.intraday_pace_factor == pytest.approx(3.0)
    assert result.advances == 1  # HAL must NOT inflate Nifty 50 breadth
    assert len(result.watchlist_stocks) == 1
    assert result.watchlist_stocks[0].nse_symbol == "HAL"
    assert len(result.volume_spikes) == 1
    assert result.volume_spikes[0].volume_ratio == pytest.approx(2.4)
    assert result.stocks[0].near_52w_high is True
    assert any(i.is_volatility and i.name == "India VIX" for i in result.indices)
