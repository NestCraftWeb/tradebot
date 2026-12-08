"""Smart market alert extraction and per-day deduplication."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from src.analyzer import MarketAnalysis, StockAnalysis

logger = logging.getLogger("tradebot.alerts")


@dataclass(frozen=True)
class MarketAlert:
    """A single actionable/notable technical alert."""

    alert_id: str
    symbol: str
    category: str
    text: str


def extract_alerts(analysis: MarketAnalysis) -> list[MarketAlert]:
    """Collect technical alerts across Nifty 50 and Custom Watchlist."""
    alerts: list[MarketAlert] = []
    all_stocks: list[StockAnalysis] = analysis.stocks + analysis.watchlist_stocks

    for s in all_stocks:
        tag = " [Watchlist]" if s.is_watchlist else ""
        sign = "+" if s.pct_change > 0 else ""

        for event in s.crossovers:
            key = f"{s.nse_symbol}:cross:{event}"
            alerts.append(
                MarketAlert(
                    alert_id=key,
                    symbol=s.nse_symbol,
                    category="SMA Crossover",
                    text=f"{s.nse_symbol}{tag} ({s.close:,.2f}, {sign}{s.pct_change:.2f}%): {event}",
                )
            )

        if s.is_volume_spike and s.volume_ratio is not None:
            pace_txt = "pace" if s.volume_projected else "avg"
            alerts.append(
                MarketAlert(
                    alert_id=f"{s.nse_symbol}:vol_spike",
                    symbol=s.nse_symbol,
                    category="Volume Spike",
                    text=f"{s.nse_symbol}{tag}: {s.volume_ratio:.2f}x {pace_txt} vol ({sign}{s.pct_change:.2f}%)",
                )
            )

        if s.rsi_14 is not None and s.rsi_14 >= 70:
            alerts.append(
                MarketAlert(
                    alert_id=f"{s.nse_symbol}:rsi_ob",
                    symbol=s.nse_symbol,
                    category="RSI Overbought",
                    text=f"{s.nse_symbol}{tag}: RSI(14) {s.rsi_14:.1f} >= 70 ({sign}{s.pct_change:.2f}%)",
                )
            )
        elif s.rsi_14 is not None and s.rsi_14 <= 30:
            alerts.append(
                MarketAlert(
                    alert_id=f"{s.nse_symbol}:rsi_os",
                    symbol=s.nse_symbol,
                    category="RSI Oversold",
                    text=f"{s.nse_symbol}{tag}: RSI(14) {s.rsi_14:.1f} <= 30 ({sign}{s.pct_change:.2f}%)",
                )
            )

        if s.near_52w_high and s.high_52w is not None and s.pct_from_52w_high is not None:
            alerts.append(
                MarketAlert(
                    alert_id=f"{s.nse_symbol}:near_52w_hi",
                    symbol=s.nse_symbol,
                    category="Near 52W High",
                    text=(
                        f"{s.nse_symbol}{tag}: {s.close:,.2f} near 52W High {s.high_52w:,.2f} "
                        f"({s.pct_from_52w_high:+.2f}%)"
                    ),
                )
            )
        if s.near_52w_low and s.low_52w is not None and s.pct_from_52w_low is not None:
            alerts.append(
                MarketAlert(
                    alert_id=f"{s.nse_symbol}:near_52w_lo",
                    symbol=s.nse_symbol,
                    category="Near 52W Low",
                    text=(
                        f"{s.nse_symbol}{tag}: {s.close:,.2f} near 52W Low {s.low_52w:,.2f} "
                        f"({s.pct_from_52w_low:+.2f}%)"
                    ),
                )
            )

    return alerts


def filter_new_alerts(
    alerts: list[MarketAlert],
    state_file: Path,
    session_date: str,
    mark_sent: bool = True,
) -> list[MarketAlert]:
    """Return alerts not yet sent on session_date, optionally persisting them."""
    sent_ids: set[str] = set()
    if state_file.exists():
        try:
            with state_file.open("r", encoding="utf-8") as fh:
                payload = json.load(fh)
            if payload.get("date") == session_date:
                sent_ids = set(payload.get("sent_ids", []))
        except Exception as exc:
            logger.warning("Could not read alert state file %s: %s", state_file, exc)

    new_alerts = [a for a in alerts if a.alert_id not in sent_ids]

    if mark_sent and new_alerts:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        updated_ids = sorted(sent_ids | {a.alert_id for a in new_alerts})
        with state_file.open("w", encoding="utf-8") as fh:
            json.dump({"date": session_date, "sent_ids": updated_ids}, fh, indent=2)

    return new_alerts


def format_alerts_message(
    analysis: MarketAnalysis,
    alerts: list[MarketAlert],
    only_new: bool = True,
) -> str:
    """Format alerts into a concise Telegram message."""
    date_label = analysis.data_date.isoformat() if analysis.data_date else "Unknown"
    time_label = analysis.run_timestamp_ist.strftime("%H:%M IST")
    header = (
        f"MARKET SIGNALS ALERT ({date_label} {time_label})"
        if only_new
        else f"ACTIVE MARKET SIGNALS ({date_label} {time_label})"
    )
    lines = [header]
    for idx in analysis.indices:
        sign = "+" if idx.change > 0 else ""
        lines.append(f"- {idx.name}: {idx.close:,.2f} ({sign}{idx.pct_change:.2f}%)")
    lines.append("")

    grouped: dict[str, list[MarketAlert]] = {}
    for alert in alerts:
        grouped.setdefault(alert.category, []).append(alert)

    for category, items in grouped.items():
        lines.append(category.upper())
        for item in items[:10]:
            lines.append(f"- {item.text}")
        if len(items) > 10:
            lines.append(f"- ...and {len(items) - 10} more")
        lines.append("")

    return "\n".join(lines).strip()
