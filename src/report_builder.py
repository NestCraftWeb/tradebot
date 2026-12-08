"""Plain-English report formatter and Telegram-safe message splitter."""

from __future__ import annotations

from src.analyzer import MarketAnalysis, StockAnalysis


def _fmt_sign(val: float) -> str:
    return f"+{val:.2f}" if val > 0 else f"{val:.2f}"


def _format_stock_line(s: StockAnalysis) -> str:
    extras: list[str] = []
    if s.rsi_14 is not None:
        extras.append(f"RSI {s.rsi_14:.1f}")
    if s.is_volume_spike and s.volume_ratio is not None:
        pace_tag = " pace" if s.volume_projected else ""
        extras.append(f"Vol {s.volume_ratio:.1f}x{pace_tag}")
    if s.near_52w_high:
        extras.append("Near 52W High")
    elif s.near_52w_low:
        extras.append("Near 52W Low")
    extra_str = f" ({', '.join(extras)})" if extras else ""
    wl_tag = " [WL]" if s.is_watchlist else ""
    return f"- {s.nse_symbol}{wl_tag}: {s.close:,.2f} ({_fmt_sign(s.pct_change)}%){extra_str}"


def build_report(
    analysis: MarketAnalysis,
    ai_summary: str | None = None,
    ai_error: str | None = None,
) -> str:
    """Build a short, simple-English daily or intraday market report."""
    date_label = analysis.data_date.isoformat() if analysis.data_date else "Unknown"
    time_label = analysis.run_timestamp_ist.strftime("%H:%M IST")
    lines: list[str] = []

    if analysis.is_intraday and not analysis.is_holiday_or_closed:
        lines.append(f"INDIAN MARKET INTRADAY SNAPSHOT ({date_label} {time_label})")
        if analysis.intraday_pace_factor > 1.0:
            lines.append(
                f"Note: Live session; volume spikes use {analysis.intraday_pace_factor:.2f}x full-day pace projection."
            )
    else:
        lines.append(f"INDIAN MARKET CLOSE REPORT ({date_label})")

    if analysis.is_holiday_or_closed and analysis.holiday_reason:
        lines.append(f"Notice: {analysis.holiday_reason}")
    lines.append("")

    if ai_summary:
        lines.append("AI SUMMARY")
        lines.append(ai_summary)
        lines.append("")
    elif ai_error:
        lines.append(f"AI Summary: Skipped ({ai_error}). Numbers below:")
        lines.append("")

    # Indices & India VIX
    lines.append("INDICES & VOLATILITY")
    if analysis.indices:
        for idx in analysis.indices:
            unit = "" if idx.is_volatility else " pts"
            lines.append(
                f"- {idx.name}: {idx.close:,.2f} ({_fmt_sign(idx.change)}{unit}, {_fmt_sign(idx.pct_change)}%)"
            )
    else:
        lines.append("- Index data unavailable.")
    lines.append(
        f"- Nifty 50 Breadth: {analysis.advances} Advances | {analysis.declines} Declines | {analysis.unchanged} Unchanged"
    )
    lines.append("")

    # Top Gainers & Losers
    lines.append("TOP 5 GAINERS")
    if analysis.top_gainers:
        lines.extend(_format_stock_line(s) for s in analysis.top_gainers)
    else:
        lines.append("- None")
    lines.append("")

    lines.append("TOP 5 LOSERS")
    if analysis.top_losers:
        lines.extend(_format_stock_line(s) for s in analysis.top_losers)
    else:
        lines.append("- None")
    lines.append("")

    # Custom Watchlist
    if analysis.watchlist_stocks:
        lines.append("CUSTOM WATCHLIST")
        for s in sorted(analysis.watchlist_stocks, key=lambda x: x.pct_change, reverse=True):
            lines.append(_format_stock_line(s))
        lines.append("")

    # Volume Spikes
    vol_label = (
        "VOLUME SPIKES (> 2x 20-day pace)"
        if analysis.intraday_pace_factor > 1.0
        else "VOLUME SPIKES (> 2x 20-day avg)"
    )
    lines.append(vol_label)
    if analysis.volume_spikes:
        for s in analysis.volume_spikes[:10]:
            ratio_txt = f"{s.volume_ratio:.2f}x" if s.volume_ratio is not None else "N/A"
            wl_tag = " [WL]" if s.is_watchlist else ""
            lines.append(f"- {s.nse_symbol}{wl_tag}: {ratio_txt} vol ({_fmt_sign(s.pct_change)}%)")
    else:
        lines.append("- None")
    lines.append("")

    # Technical Signals (SMA Crossovers, RSI extremes & 52W High/Low)
    lines.append("TECHNICAL SIGNALS (20/50/200 DMA, RSI 14 & 52W)")
    if analysis.crossover_stocks:
        for s in analysis.crossover_stocks[:10]:
            wl_tag = " [WL]" if s.is_watchlist else ""
            lines.append(f"- {s.nse_symbol}{wl_tag} ({_fmt_sign(s.pct_change)}%): {', '.join(s.crossovers)}")
    else:
        lines.append("- No new 20/50/200-DMA crossovers")

    if analysis.rsi_overbought:
        ob = ", ".join(f"{s.nse_symbol} ({s.rsi_14:.1f})" for s in analysis.rsi_overbought[:6])
        lines.append(f"- Overbought RSI (>=70): {ob}")
    if analysis.rsi_oversold:
        os_txt = ", ".join(f"{s.nse_symbol} ({s.rsi_14:.1f})" for s in analysis.rsi_oversold[:6])
        lines.append(f"- Oversold RSI (<=30): {os_txt}")
    if analysis.near_52w_highs:
        hi = ", ".join(
            f"{s.nse_symbol} ({s.close:,.2f} vs {s.high_52w:,.2f})"
            for s in analysis.near_52w_highs[:6]
            if s.high_52w is not None
        )
        lines.append(f"- Near 52W High: {hi}")
    if analysis.near_52w_lows:
        lo = ", ".join(
            f"{s.nse_symbol} ({s.close:,.2f} vs {s.low_52w:,.2f})"
            for s in analysis.near_52w_lows[:6]
            if s.low_52w is not None
        )
        lines.append(f"- Near 52W Low: {lo}")
    lines.append("")

    # Sector Performance
    lines.append("SECTOR PERFORMANCE (Avg %)")
    if analysis.sectors:
        for sec in analysis.sectors:
            lines.append(
                f"- {sec.sector}: {_fmt_sign(sec.avg_pct_change)}% "
                f"({sec.advances} up / {sec.declines} down)"
            )
    else:
        lines.append("- Unavailable")
    lines.append("")

    # News on notable movers + general headlines
    lines.append("NEWS ON NOTABLE MOVERS")
    if analysis.mover_news:
        for sym, items in analysis.mover_news.items():
            for item in items[:2]:
                lines.append(f"- {sym}: {item.title} [{item.source}]")
    else:
        lines.append("- No direct mover headlines matched today.")

    if analysis.general_news:
        lines.append("")
        lines.append("TOP MARKET HEADLINES")
        for item in analysis.general_news[:4]:
            lines.append(f"- {item.title} [{item.source}]")
    lines.append("")

    # Data quality & sources footer
    lines.append("DATA & SOURCES")
    lines.append(f"- Market Data: {analysis.data_source} (Date: {date_label})")
    if analysis.active_news_sources:
        lines.append(f"- News Sources Used: {', '.join(analysis.active_news_sources)}")
    if analysis.skipped_news_sources:
        skipped_str = "; ".join(f"{k} ({v})" for k, v in analysis.skipped_news_sources.items())
        lines.append(f"- Skipped/Blocked News Sources: {skipped_str}")
    if analysis.missing_symbols:
        lines.append(f"- Missing Tickers: {', '.join(analysis.missing_symbols)}")
    if analysis.stale_symbols:
        lines.append(f"- Stale Tickers Excluded: {', '.join(analysis.stale_symbols)}")

    return "\n".join(lines).strip()


def format_single_stock_card(stock: StockAnalysis, news_items: list | None = None) -> str:
    """Format a compact mobile-friendly single-stock snapshot for Telegram /stock."""
    sign = "+" if stock.change > 0 else ""
    lines = [
        f"{stock.nse_symbol} — {stock.name}",
        f"Sector: {stock.sector} | Date: {stock.data_date.isoformat()}",
        f"Price: {stock.close:,.2f} ({sign}{stock.change:.2f}, {_fmt_sign(stock.pct_change)}%)",
        f"RSI(14): {stock.rsi_14:.1f}" if stock.rsi_14 is not None else "RSI(14): N/A",
        (
            f"Volume Ratio: {stock.volume_ratio:.2f}x"
            + (" (projected pace)" if stock.volume_projected else "")
            if stock.volume_ratio is not None
            else "Volume Ratio: N/A"
        ),
        (
            f"SMAs: 20D={stock.sma_20 or 'N/A'} | 50D={stock.sma_50 or 'N/A'} | 200D={stock.sma_200 or 'N/A'}"
        ),
        (
            f"52W Range: Low {stock.low_52w:,.2f} | High {stock.high_52w:,.2f}"
            if stock.low_52w is not None and stock.high_52w is not None
            else "52W Range: N/A"
        ),
    ]
    if stock.crossovers:
        lines.append("Crossovers Today: " + ", ".join(stock.crossovers))
    if stock.near_52w_high:
        lines.append("Signal: Near 52-Week High")
    if stock.near_52w_low:
        lines.append("Signal: Near 52-Week Low")
    if news_items:
        lines.append("")
        lines.append("Recent Headlines:")
        for item in news_items[:3]:
            lines.append(f"- {item.title} [{item.source}]")
    return "\n".join(lines)


def split_message(text: str, max_length: int = 4000) -> list[str]:
    """Split a long report into chunks under max_length at clean line boundaries."""
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in text.splitlines():
        while len(line) > max_length:
            if current_lines:
                chunks.append("\n".join(current_lines))
                current_lines = []
                current_len = 0
            chunks.append(line[:max_length])
            line = line[max_length:]

        added = len(line) + (1 if current_lines else 0)
        if current_len + added > max_length and current_lines:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added

    if current_lines:
        chunks.append("\n".join(current_lines))

    return chunks
