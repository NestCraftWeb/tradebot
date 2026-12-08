"""Gemini AI market summary generator with graceful fallback to numbers-only."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from google import genai
from google.genai import types

from src.analyzer import MarketAnalysis

logger = logging.getLogger("tradebot.ai_summarizer")


def _build_facts_payload(analysis: MarketAnalysis) -> str:
    """Serialize only calculated numbers and fetched news for the AI prompt."""
    payload = {
        "data_date": analysis.data_date.isoformat() if analysis.data_date else None,
        "mode": "intraday" if analysis.is_intraday else "post_close",
        "is_holiday_or_closed": analysis.is_holiday_or_closed,
        "holiday_reason": analysis.holiday_reason,
        "indices": [
            {
                "name": idx.name,
                "close": idx.close,
                "change": idx.change,
                "pct_change": idx.pct_change,
                "is_volatility": idx.is_volatility,
            }
            for idx in analysis.indices
        ],
        "breadth": {
            "advances": analysis.advances,
            "declines": analysis.declines,
            "unchanged": analysis.unchanged,
        },
        "top_gainers": [
            {
                "symbol": s.nse_symbol,
                "close": s.close,
                "pct_change": s.pct_change,
                "rsi_14": s.rsi_14,
                "volume_ratio": s.volume_ratio,
                "crossovers": s.crossovers,
            }
            for s in analysis.top_gainers
        ],
        "top_losers": [
            {
                "symbol": s.nse_symbol,
                "close": s.close,
                "pct_change": s.pct_change,
                "rsi_14": s.rsi_14,
                "volume_ratio": s.volume_ratio,
                "crossovers": s.crossovers,
            }
            for s in analysis.top_losers
        ],
        "volume_spikes_above_2x": [
            {
                "symbol": s.nse_symbol,
                "pct_change": s.pct_change,
                "volume_ratio": s.volume_ratio,
                "projected": s.volume_projected,
            }
            for s in analysis.volume_spikes[:10]
        ],
        "sma_crossovers": [
            {
                "symbol": s.nse_symbol,
                "pct_change": s.pct_change,
                "events": s.crossovers,
            }
            for s in analysis.crossover_stocks[:10]
        ],
        "rsi_overbought": [
            {"symbol": s.nse_symbol, "rsi_14": s.rsi_14} for s in analysis.rsi_overbought[:8]
        ],
        "rsi_oversold": [
            {"symbol": s.nse_symbol, "rsi_14": s.rsi_14} for s in analysis.rsi_oversold[:8]
        ],
        "near_52w_high": [
            {"symbol": s.nse_symbol, "close": s.close, "high_52w": s.high_52w}
            for s in analysis.near_52w_highs[:6]
        ],
        "near_52w_low": [
            {"symbol": s.nse_symbol, "close": s.close, "low_52w": s.low_52w}
            for s in analysis.near_52w_lows[:6]
        ],
        "watchlist": [
            {"symbol": s.nse_symbol, "close": s.close, "pct_change": s.pct_change, "rsi_14": s.rsi_14}
            for s in analysis.watchlist_stocks
        ],
        "sectors": [
            {
                "sector": sec.sector,
                "avg_pct_change": sec.avg_pct_change,
                "advances": sec.advances,
                "declines": sec.declines,
            }
            for sec in analysis.sectors
        ],
        "mover_news": {
            sym: [{"title": n.title, "source": n.source} for n in items]
            for sym, items in analysis.mover_news.items()
        },
        "general_headlines": [
            {"title": n.title, "source": n.source} for n in analysis.general_news[:6]
        ],
    }
    return json.dumps(payload, indent=2)


def generate_ai_summary(
    analysis: MarketAnalysis,
    raw_config: dict[str, Any],
    api_key: str,
) -> tuple[str | None, str | None]:
    """Generate a short plain-English summary via Gemini.

    Returns (summary_text, error_reason). Never raises on API errors so the
    caller can still send the calculated numbers report.
    """
    ai_cfg = raw_config.get("ai", {})
    if not ai_cfg.get("enabled", True):
        return None, "AI summary disabled in config.yaml"

    if not api_key:
        logger.warning("GEMINI_API_KEY is missing; skipping AI summary.")
        return None, "GEMINI_API_KEY not set in .env"

    model = str(ai_cfg.get("model", "gemini-3.8-flash")).strip()
    temperature = float(ai_cfg.get("temperature", 0.3))
    max_tokens = int(ai_cfg.get("max_output_tokens", 900))
    allow_advice = bool(ai_cfg.get("allow_buy_sell_advice", True))

    advice_rule = (
        "You may include brief, cautious buy/sell/watch ideas grounded strictly in the provided "
        "RSI, moving average crossovers, volume spikes, and news (label them clearly as ideas, not guarantees)."
        if allow_advice
        else "Do NOT give buy, sell, hold, or price-target advice."
    )

    system_instruction = (
        "You write short, simple English post-close Indian stock market summaries.\n"
        "STRICT RULES:\n"
        "1. Explain ONLY the calculated numbers and supplied news in the JSON below.\n"
        "2. NEVER invent numbers, percentages, prices, news events, or causes.\n"
        "3. If no news is linked to a mover, say no specific headline was found rather than guessing.\n"
        f"4. {advice_rule}\n"
        "5. Keep it concise (5-8 short bullet points or 2 short paragraphs) in plain text."
    )

    facts_json = _build_facts_payload(analysis)
    prompt = f"{system_instruction}\n\nMARKET_DATA_JSON:\n{facts_json}"

    last_exc: Exception | None = None
    client = genai.Client(api_key=api_key)
    for attempt in range(1, 4):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=temperature,
                    max_output_tokens=max_tokens,
                ),
            )
            text = (getattr(response, "text", None) or "").strip()
            if not text:
                return None, f"Gemini ({model}) returned an empty response"
            logger.info("Generated AI summary using model '%s' (%d chars).", model, len(text))
            return text, None
        except Exception as exc:
            last_exc = exc
            err_str = str(exc)
            is_transient = any(code in err_str for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
            if is_transient and attempt < 3:
                wait_sec = 2 * attempt
                logger.warning(
                    "Gemini transient error on attempt %d/3 (%s); retrying in %ds...",
                    attempt,
                    exc.__class__.__name__,
                    wait_sec,
                )
                time.sleep(wait_sec)
                continue
            break

    logger.warning("Gemini summary failed (%s): %s", model, last_exc)
    msg = str(last_exc)
    if len(msg) > 180:
        msg = msg[:177] + "..."
    return None, f"{last_exc.__class__.__name__}: {msg}"
