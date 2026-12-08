"""Pure-Python post-close & intraday market analysis engine (strictly analysis, no trading)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

import pandas as pd

from src.config_loader import StockMeta
from src.data_fetcher import MarketDataResult
from src.news_fetcher import NewsFetchResult, NewsItem

logger = logging.getLogger("tradebot.analyzer")

IST = timezone(timedelta(hours=5, minutes=30))

AMBIGUOUS_GROUP_PREFIXES = {
    "adani",
    "tata",
    "bajaj",
    "hdfc",
    "sbi",
    "jio",
    "jsw",
    "apollo",
    "max",
    "shriram",
}

GENERIC_COMPANY_WORDS = {
    "ltd",
    "limited",
    "india",
    "industries",
    "enterprises",
    "enterprise",
    "services",
    "company",
    "corporation",
    "corp",
    "bank",
    "financial",
    "motors",
    "consumer",
    "products",
    "technologies",
    "institute",
    "healthcare",
    "life",
    "insurance",
    "power",
    "oil",
    "gas",
    "steel",
    "cement",
    "labs",
    "laboratories",
    "pharmaceutical",
    "special",
    "economic",
    "zone",
    "and",
    "the",
    "of",
}


@dataclass(frozen=True)
class IndexSummary:
    """Daily/intraday summary for a benchmark or volatility index."""

    name: str
    symbol: str
    close: float
    prev_close: float
    change: float
    pct_change: float
    data_date: date
    is_volatility: bool = False


@dataclass(frozen=True)
class StockAnalysis:
    """Calculated technical and daily/intraday metrics for a single equity."""

    symbol: str
    nse_symbol: str
    name: str
    sector: str
    data_date: date
    close: float
    prev_close: float
    change: float
    pct_change: float
    volume: float
    avg_volume_20d: float | None
    volume_ratio: float | None
    is_volume_spike: bool
    sma_20: float | None
    sma_50: float | None
    sma_200: float | None
    rsi_14: float | None
    high_52w: float | None = None
    low_52w: float | None = None
    pct_from_52w_high: float | None = None
    pct_from_52w_low: float | None = None
    near_52w_high: bool = False
    near_52w_low: bool = False
    is_watchlist: bool = False
    volume_projected: bool = False
    crossovers: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SectorSummary:
    """Aggregated daily performance for a sector."""

    sector: str
    stock_count: int
    avg_pct_change: float
    advances: int
    declines: int
    best_symbol: str
    best_pct: float
    worst_symbol: str
    worst_pct: float


@dataclass
class MarketAnalysis:
    """Complete post-close or intraday analysis output."""

    run_timestamp_ist: datetime
    data_date: date | None
    is_holiday_or_closed: bool
    holiday_reason: str | None
    data_source: str
    is_intraday: bool = False
    intraday_pace_factor: float = 1.0
    indices: list[IndexSummary] = field(default_factory=list)
    stocks: list[StockAnalysis] = field(default_factory=list)
    watchlist_stocks: list[StockAnalysis] = field(default_factory=list)
    top_gainers: list[StockAnalysis] = field(default_factory=list)
    top_losers: list[StockAnalysis] = field(default_factory=list)
    advances: int = 0
    declines: int = 0
    unchanged: int = 0
    volume_spikes: list[StockAnalysis] = field(default_factory=list)
    crossover_stocks: list[StockAnalysis] = field(default_factory=list)
    rsi_overbought: list[StockAnalysis] = field(default_factory=list)
    rsi_oversold: list[StockAnalysis] = field(default_factory=list)
    near_52w_highs: list[StockAnalysis] = field(default_factory=list)
    near_52w_lows: list[StockAnalysis] = field(default_factory=list)
    sectors: list[SectorSummary] = field(default_factory=list)
    mover_news: dict[str, list[NewsItem]] = field(default_factory=dict)
    general_news: list[NewsItem] = field(default_factory=list)
    active_news_sources: list[str] = field(default_factory=list)
    skipped_news_sources: dict[str, str] = field(default_factory=dict)
    missing_symbols: list[str] = field(default_factory=list)
    stale_symbols: list[str] = field(default_factory=list)


def compute_rsi(closes: pd.Series, period: int = 14) -> float | None:
    """Compute Wilder's RSI(period) for the latest bar, or None if insufficient data."""
    series = pd.to_numeric(closes, errors="coerce").dropna()
    if len(series) < period + 1:
        return None

    delta = series.diff()
    gains = delta.clip(lower=0.0)
    losses = -delta.clip(upper=0.0)

    avg_gain = gains.iloc[1 : period + 1].mean()
    avg_loss = losses.iloc[1 : period + 1].mean()

    for idx in range(period + 1, len(series)):
        avg_gain = ((avg_gain * (period - 1)) + gains.iloc[idx]) / period
        avg_loss = ((avg_loss * (period - 1)) + losses.iloc[idx]) / period

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    rs = avg_gain / avg_loss
    return round(float(100.0 - (100.0 / (1.0 + rs))), 2)


def compute_sma_series(closes: pd.Series, window: int) -> pd.Series:
    """Compute Simple Moving Average series."""
    return pd.to_numeric(closes, errors="coerce").rolling(window=window, min_periods=window).mean()


def detect_latest_crossovers(
    closes: pd.Series,
    sma_20_s: pd.Series,
    sma_50_s: pd.Series,
    sma_200_s: pd.Series,
) -> list[str]:
    """Detect crossovers that occurred on the latest trading day."""
    if len(closes) < 2:
        return []

    events: list[str] = []

    def _crossed(fast: pd.Series, slow: pd.Series, up_label: str, down_label: str) -> None:
        if len(fast) < 2 or len(slow) < 2:
            return
        f_prev, f_curr = fast.iloc[-2], fast.iloc[-1]
        s_prev, s_curr = slow.iloc[-2], slow.iloc[-1]
        if pd.isna(f_prev) or pd.isna(f_curr) or pd.isna(s_prev) or pd.isna(s_curr):
            return
        if f_prev <= s_prev and f_curr > s_curr:
            events.append(up_label)
        elif f_prev >= s_prev and f_curr < s_curr:
            events.append(down_label)

    _crossed(sma_50_s, sma_200_s, "50/200 Golden Cross (Bullish)", "50/200 Death Cross (Bearish)")
    _crossed(sma_20_s, sma_50_s, "20/50 Bullish Cross", "20/50 Bearish Cross")
    _crossed(closes, sma_200_s, "Price crossed above 200-DMA", "Price crossed below 200-DMA")
    _crossed(closes, sma_50_s, "Price crossed above 50-DMA", "Price crossed below 50-DMA")
    _crossed(closes, sma_20_s, "Price crossed above 20-DMA", "Price crossed below 20-DMA")

    return events


def is_market_open_ist(now_ist: datetime, intraday_cfg: dict[str, Any] | None = None) -> bool:
    """Return True if now_ist falls inside NSE weekday trading hours."""
    if now_ist.weekday() >= 5:
        return False
    cfg = intraday_cfg or {}
    open_h, open_m = (int(x) for x in str(cfg.get("market_open", "09:15")).split(":"))
    close_h, close_m = (int(x) for x in str(cfg.get("market_close", "15:30")).split(":"))
    t = now_ist.time()
    return time(open_h, open_m) <= t < time(close_h, close_m)


def compute_intraday_pace_factor(
    now_ist: datetime,
    intraday_cfg: dict[str, Any] | None = None,
) -> float:
    """Return multiplier projecting partial-day volume to full-day volume."""
    cfg = intraday_cfg or {}
    open_h, open_m = (int(x) for x in str(cfg.get("market_open", "09:15")).split(":"))
    total_minutes = float(cfg.get("total_minutes", 375))
    min_elapsed = float(cfg.get("min_elapsed_minutes", 15))

    open_dt = now_ist.replace(hour=open_h, minute=open_m, second=0, microsecond=0)
    elapsed = (now_ist - open_dt).total_seconds() / 60.0
    elapsed = max(elapsed, min_elapsed)
    elapsed = min(elapsed, total_minutes)
    return round(total_minutes / elapsed, 3)


def _company_keywords(meta: StockMeta) -> list[str]:
    """Extract distinctive company phrases/tokens for accurate news matching."""
    cleaned = re.sub(r"[^A-Za-z0-9&\s-]", " ", meta.name)
    short_name = re.sub(
        r"\b(Ltd|Limited|India|Corporation|Corp|Company|Co)\b\.?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    short_name = " ".join(short_name.split()).strip()
    phrases: list[str] = []
    if len(short_name) >= 4:
        phrases.append(short_name)

    tokens = [t.strip() for t in short_name.split() if len(t.strip()) >= 4]
    distinctive = [t for t in tokens if t.lower() not in GENERIC_COMPANY_WORDS]
    if len(distinctive) == 1 and distinctive[0].lower() not in AMBIGUOUS_GROUP_PREFIXES:
        phrases.append(distinctive[0])
    elif len(distinctive) >= 2:
        phrases.append(f"{distinctive[0]} {distinctive[1]}")
    return list(dict.fromkeys(phrases))


def _match_news_to_movers(
    movers: list[StockAnalysis],
    stock_meta_map: dict[str, StockMeta],
    news_items: list[NewsItem],
) -> tuple[dict[str, list[NewsItem]], list[NewsItem]]:
    """Match fetched news items to notable movers and collect general headlines."""
    mover_news: dict[str, list[NewsItem]] = {}
    matched_titles: set[str] = set()

    for stock in movers:
        meta = stock_meta_map.get(stock.symbol)
        keywords = _company_keywords(meta) if meta else []
        sym_pattern = re.compile(rf"\b{re.escape(stock.nse_symbol)}\b", re.IGNORECASE)
        kw_patterns = [re.compile(rf"\b{re.escape(kw)}\b", re.IGNORECASE) for kw in keywords]

        matches: list[NewsItem] = []
        for item in news_items:
            if item.symbol and item.symbol.upper() == stock.nse_symbol.upper():
                matches.append(item)
                matched_titles.add(item.title)
                continue

            haystack = f"{item.title} {item.summary}"
            if sym_pattern.search(item.title):
                matches.append(item)
                matched_titles.add(item.title)
                continue

            if kw_patterns and any(pat.search(haystack) for pat in kw_patterns):
                matches.append(item)
                matched_titles.add(item.title)

        if matches:
            mover_news[stock.nse_symbol] = matches[:3]

    general_news: list[NewsItem] = []
    seen_general: set[str] = set()
    for item in news_items:
        if item.title in matched_titles or item.title in seen_general:
            continue
        seen_general.add(item.title)
        general_news.append(item)
        if len(general_news) >= 6:
            break

    return mover_news, general_news


def _analyze_stock_group(
    metas: list[StockMeta],
    market_data: MarketDataResult,
    ref_date: date | None,
    vol_window: int,
    vol_mult: float,
    rsi_period: int,
    near_52w_pct: float,
    pace_factor: float,
    use_projected_volume: bool,
) -> tuple[list[StockAnalysis], list[str], list[str]]:
    """Analyze a list of StockMeta entries against fetched OHLCV frames."""
    analyzed: list[StockAnalysis] = []
    stale: list[str] = []
    missing: list[str] = []
    missing_set = set(market_data.missing_symbols)

    for meta in metas:
        if meta.symbol in missing_set:
            missing.append(meta.nse_symbol)
            continue
        df = market_data.frames.get(meta.symbol)
        if df is None or len(df) < 2:
            missing.append(meta.nse_symbol)
            continue

        latest_dt = df.index[-1].date()
        if ref_date is not None and latest_dt < ref_date:
            stale.append(f"{meta.nse_symbol} ({latest_dt.isoformat()})")
            continue

        closes = pd.to_numeric(df["Close"], errors="coerce").dropna()
        highs = pd.to_numeric(df["High"], errors="coerce").dropna()
        lows = pd.to_numeric(df["Low"], errors="coerce").dropna()
        volumes = pd.to_numeric(df["Volume"], errors="coerce").fillna(0.0)
        if len(closes) < 2:
            missing.append(meta.nse_symbol)
            continue

        close_val = float(closes.iloc[-1])
        prev_val = float(closes.iloc[-2])
        chg = close_val - prev_val
        pct = (chg / prev_val * 100.0) if prev_val else 0.0

        latest_vol = float(volumes.iloc[-1])
        effective_vol = latest_vol * pace_factor if use_projected_volume else latest_vol
        prior_vols = volumes.iloc[-(vol_window + 1) : -1]
        if len(prior_vols) >= vol_window:
            avg_vol = float(prior_vols.mean())
            vol_ratio = (effective_vol / avg_vol) if avg_vol > 0 else None
        else:
            avg_vol = None
            vol_ratio = None
        is_vol_spike = vol_ratio is not None and vol_ratio >= vol_mult

        sma_20_s = compute_sma_series(closes, 20)
        sma_50_s = compute_sma_series(closes, 50)
        sma_200_s = compute_sma_series(closes, 200)

        sma_20 = round(float(sma_20_s.iloc[-1]), 2) if not pd.isna(sma_20_s.iloc[-1]) else None
        sma_50 = round(float(sma_50_s.iloc[-1]), 2) if not pd.isna(sma_50_s.iloc[-1]) else None
        sma_200 = round(float(sma_200_s.iloc[-1]), 2) if not pd.isna(sma_200_s.iloc[-1]) else None
        rsi_val = compute_rsi(closes, period=rsi_period)
        crossovers = detect_latest_crossovers(closes, sma_20_s, sma_50_s, sma_200_s)

        high_52w = round(float(highs.tail(252).max()), 2) if not highs.empty else None
        low_52w = round(float(lows.tail(252).min()), 2) if not lows.empty else None
        pct_from_hi = (
            round(((close_val - high_52w) / high_52w) * 100.0, 2)
            if high_52w and high_52w > 0
            else None
        )
        pct_from_lo = (
            round(((close_val - low_52w) / low_52w) * 100.0, 2)
            if low_52w and low_52w > 0
            else None
        )
        near_hi = bool(high_52w and close_val >= high_52w * (1.0 - near_52w_pct / 100.0))
        near_lo = bool(low_52w and close_val <= low_52w * (1.0 + near_52w_pct / 100.0))

        analyzed.append(
            StockAnalysis(
                symbol=meta.symbol,
                nse_symbol=meta.nse_symbol,
                name=meta.name,
                sector=meta.sector,
                data_date=latest_dt,
                close=round(close_val, 2),
                prev_close=round(prev_val, 2),
                change=round(chg, 2),
                pct_change=round(pct, 2),
                volume=latest_vol,
                avg_volume_20d=round(avg_vol, 0) if avg_vol is not None else None,
                volume_ratio=round(vol_ratio, 2) if vol_ratio is not None else None,
                is_volume_spike=is_vol_spike,
                sma_20=sma_20,
                sma_50=sma_50,
                sma_200=sma_200,
                rsi_14=rsi_val,
                high_52w=high_52w,
                low_52w=low_52w,
                pct_from_52w_high=pct_from_hi,
                pct_from_52w_low=pct_from_lo,
                near_52w_high=near_hi,
                near_52w_low=near_lo,
                is_watchlist=meta.is_watchlist,
                volume_projected=use_projected_volume,
                crossovers=crossovers,
            )
        )

    return analyzed, missing, stale


def analyze_market(
    raw_config: dict[str, Any],
    stocks_meta: list[StockMeta],
    market_data: MarketDataResult,
    news_result: NewsFetchResult,
    watchlist_meta: list[StockMeta] | None = None,
    intraday: bool | None = None,
    now_ist: datetime | None = None,
) -> MarketAnalysis:
    """Run full post-close or intraday analysis on fetched OHLCV frames and news."""
    current_ist = now_ist or datetime.now(IST)
    today_date = current_ist.date()

    market_cfg = raw_config.get("market", {})
    intraday_cfg = market_cfg.get("intraday", {})
    analysis_cfg = raw_config.get("analysis", {})
    top_n = int(analysis_cfg.get("top_movers_count", 5))
    vol_window = int(analysis_cfg.get("volume_avg_window", 20))
    vol_mult = float(analysis_cfg.get("volume_spike_multiplier", 2.0))
    rsi_period = int(analysis_cfg.get("rsi_period", 14))
    rsi_ob = float(analysis_cfg.get("rsi_overbought", 70))
    rsi_os = float(analysis_cfg.get("rsi_oversold", 30))
    near_52w_pct = float(analysis_cfg.get("near_52w_pct", 2.0))

    # 1. Analyze benchmark & volatility indices
    indices_summary: list[IndexSummary] = []
    for idx_cfg in market_cfg.get("indices", []):
        name = str(idx_cfg["name"])
        sym = str(idx_cfg["symbol"])
        is_vol = bool(idx_cfg.get("is_volatility", False))
        df = market_data.frames.get(sym)
        if df is None or len(df) < 2:
            logger.warning("Insufficient index data for %s (%s)", name, sym)
            continue
        latest_dt = df.index[-1].date()
        close_val = float(df["Close"].iloc[-1])
        prev_val = float(df["Close"].iloc[-2])
        chg = close_val - prev_val
        pct = (chg / prev_val * 100.0) if prev_val else 0.0
        indices_summary.append(
            IndexSummary(
                name=name,
                symbol=sym,
                close=round(close_val, 2),
                prev_close=round(prev_val, 2),
                change=round(chg, 2),
                pct_change=round(pct, 2),
                data_date=latest_dt,
                is_volatility=is_vol,
            )
        )

    # Determine reference trading date from primary non-volatility index
    primary_indices = [i for i in indices_summary if not i.is_volatility]
    ref_date: date | None = primary_indices[0].data_date if primary_indices else None
    if ref_date is None:
        stock_dates = [
            df.index[-1].date()
            for meta in stocks_meta
            if (df := market_data.frames.get(meta.symbol)) is not None and not df.empty
        ]
        if stock_dates:
            ref_date = max(stock_dates)

    # Detect weekend / market holiday
    is_holiday = False
    holiday_reason: str | None = None
    if today_date.weekday() >= 5:
        is_holiday = True
        holiday_reason = f"Weekend ({today_date.strftime('%A')}); showing last session {ref_date}"
    elif ref_date is not None and ref_date < today_date:
        is_holiday = True
        holiday_reason = (
            f"No trading session data for {today_date.isoformat()} "
            f"(likely NSE market holiday); showing last session {ref_date.isoformat()}"
        )

    # Intraday detection & volume pace projection
    market_open_now = is_market_open_ist(current_ist, intraday_cfg)
    active_intraday = bool(intraday) if intraday is not None else market_open_now
    use_projected_vol = bool(active_intraday and not is_holiday and market_open_now)
    pace_factor = compute_intraday_pace_factor(current_ist, intraday_cfg) if use_projected_vol else 1.0

    # 2. Analyze Nifty 50 and optional Custom Watchlist
    analyzed_stocks, missing_n50, stale_n50 = _analyze_stock_group(
        metas=stocks_meta,
        market_data=market_data,
        ref_date=ref_date,
        vol_window=vol_window,
        vol_mult=vol_mult,
        rsi_period=rsi_period,
        near_52w_pct=near_52w_pct,
        pace_factor=pace_factor,
        use_projected_volume=use_projected_vol,
    )

    wl_metas = watchlist_meta or []
    nifty_syms = {m.symbol for m in stocks_meta}
    unique_wl = [m for m in wl_metas if m.symbol not in nifty_syms]
    analyzed_wl, missing_wl, stale_wl = _analyze_stock_group(
        metas=unique_wl,
        market_data=market_data,
        ref_date=ref_date,
        vol_window=vol_window,
        vol_mult=vol_mult,
        rsi_period=rsi_period,
        near_52w_pct=near_52w_pct,
        pace_factor=pace_factor,
        use_projected_volume=use_projected_vol,
    )

    missing_symbols = missing_n50 + missing_wl
    stale_symbols = stale_n50 + stale_wl

    # 3. Nifty 50 breadth & rankings
    advances = sum(1 for s in analyzed_stocks if s.pct_change > 0)
    declines = sum(1 for s in analyzed_stocks if s.pct_change < 0)
    unchanged = sum(1 for s in analyzed_stocks if s.pct_change == 0)

    sorted_desc = sorted(analyzed_stocks, key=lambda s: s.pct_change, reverse=True)
    sorted_asc = sorted(analyzed_stocks, key=lambda s: s.pct_change)

    top_gainers = [s for s in sorted_desc if s.pct_change > 0][:top_n]
    if not top_gainers:
        top_gainers = sorted_desc[:top_n]

    top_losers = [s for s in sorted_asc if s.pct_change < 0][:top_n]
    if not top_losers:
        top_losers = sorted_asc[:top_n]

    all_tracked = analyzed_stocks + analyzed_wl

    volume_spikes = sorted(
        [s for s in all_tracked if s.is_volume_spike],
        key=lambda s: s.volume_ratio or 0.0,
        reverse=True,
    )
    crossover_stocks = [s for s in all_tracked if s.crossovers]
    rsi_overbought = sorted(
        [s for s in all_tracked if s.rsi_14 is not None and s.rsi_14 >= rsi_ob],
        key=lambda s: s.rsi_14 or 0.0,
        reverse=True,
    )
    rsi_oversold = sorted(
        [s for s in all_tracked if s.rsi_14 is not None and s.rsi_14 <= rsi_os],
        key=lambda s: s.rsi_14 or 100.0,
    )
    near_52w_highs = sorted(
        [s for s in all_tracked if s.near_52w_high],
        key=lambda s: s.pct_from_52w_high if s.pct_from_52w_high is not None else -999.0,
        reverse=True,
    )
    near_52w_lows = sorted(
        [s for s in all_tracked if s.near_52w_low],
        key=lambda s: s.pct_from_52w_low if s.pct_from_52w_low is not None else 999.0,
    )

    # 4. Sector performance (Nifty 50)
    sector_buckets: dict[str, list[StockAnalysis]] = {}
    for s in analyzed_stocks:
        sector_buckets.setdefault(s.sector, []).append(s)

    sectors: list[SectorSummary] = []
    for sec_name, items in sector_buckets.items():
        avg_pct = sum(i.pct_change for i in items) / len(items)
        sec_adv = sum(1 for i in items if i.pct_change > 0)
        sec_dec = sum(1 for i in items if i.pct_change < 0)
        best = max(items, key=lambda i: i.pct_change)
        worst = min(items, key=lambda i: i.pct_change)
        sectors.append(
            SectorSummary(
                sector=sec_name,
                stock_count=len(items),
                avg_pct_change=round(avg_pct, 2),
                advances=sec_adv,
                declines=sec_dec,
                best_symbol=best.nse_symbol,
                best_pct=best.pct_change,
                worst_symbol=worst.nse_symbol,
                worst_pct=worst.pct_change,
            )
        )
    sectors.sort(key=lambda sec: sec.avg_pct_change, reverse=True)

    # 5. Match news to notable movers & watchlist movers
    notable_map: dict[str, StockAnalysis] = {}
    for s in top_gainers + top_losers + volume_spikes + analyzed_wl:
        notable_map[s.symbol] = s
    meta_map = {m.symbol: m for m in (stocks_meta + unique_wl)}
    mover_news, general_news = _match_news_to_movers(
        list(notable_map.values()),
        meta_map,
        news_result.items,
    )

    return MarketAnalysis(
        run_timestamp_ist=current_ist,
        data_date=ref_date,
        is_holiday_or_closed=is_holiday,
        holiday_reason=holiday_reason,
        data_source=market_data.source_name,
        is_intraday=active_intraday,
        intraday_pace_factor=pace_factor,
        indices=indices_summary,
        stocks=analyzed_stocks,
        watchlist_stocks=analyzed_wl,
        top_gainers=top_gainers,
        top_losers=top_losers,
        advances=advances,
        declines=declines,
        unchanged=unchanged,
        volume_spikes=volume_spikes,
        crossover_stocks=crossover_stocks,
        rsi_overbought=rsi_overbought,
        rsi_oversold=rsi_oversold,
        near_52w_highs=near_52w_highs,
        near_52w_lows=near_52w_lows,
        sectors=sectors,
        mover_news=mover_news,
        general_news=general_news,
        active_news_sources=news_result.active_sources,
        skipped_news_sources=news_result.skipped_sources,
        missing_symbols=missing_symbols,
        stale_symbols=stale_symbols,
    )
