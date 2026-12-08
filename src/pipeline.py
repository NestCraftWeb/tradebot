"""Shared orchestration pipeline for CLI, Telegram bot, and Mobile Web App."""

from __future__ import annotations

from dataclasses import dataclass

from src.ai_summarizer import generate_ai_summary
from src.analyzer import MarketAnalysis, analyze_market
from src.config_loader import AppConfig
from src.data_fetcher import get_data_provider
from src.news_fetcher import fetch_market_news
from src.report_builder import build_report


@dataclass
class PipelineRun:
    """Result of running market data fetch, news fetch, analysis, and optional AI summary."""

    analysis: MarketAnalysis
    ai_summary: str | None
    ai_error: str | None
    report_text: str


def run_analysis_pipeline(
    cfg: AppConfig,
    intraday: bool | None = None,
    with_ai: bool = True,
) -> PipelineRun:
    """Execute full market fetch, analysis, and report building (analysis only)."""
    market_cfg = cfg.raw.get("market", {})
    index_symbols = [str(i["symbol"]) for i in market_cfg.get("indices", [])]
    stock_symbols = [s.symbol for s in cfg.stocks]
    watchlist_symbols = [s.symbol for s in cfg.watchlist]
    all_symbols = list(dict.fromkeys(index_symbols + stock_symbols + watchlist_symbols))
    period = str(market_cfg.get("history_period", "1y"))

    provider = get_data_provider(cfg.raw, secrets=cfg.secrets)
    market_data = provider.fetch_history(all_symbols, period=period)

    tracked_nse = {s.nse_symbol for s in (cfg.stocks + cfg.watchlist)}
    news_result = fetch_market_news(cfg.raw, tracked_nse_symbols=tracked_nse)

    analysis = analyze_market(
        raw_config=cfg.raw,
        stocks_meta=cfg.stocks,
        watchlist_meta=cfg.watchlist,
        market_data=market_data,
        news_result=news_result,
        intraday=intraday,
    )

    ai_summary = None
    ai_error = None
    if with_ai:
        ai_summary, ai_error = generate_ai_summary(
            analysis=analysis,
            raw_config=cfg.raw,
            api_key=cfg.secrets.gemini_api_key,
        )
    else:
        ai_error = "Disabled"

    report_text = build_report(analysis, ai_summary=ai_summary, ai_error=ai_error)
    return PipelineRun(
        analysis=analysis,
        ai_summary=ai_summary,
        ai_error=ai_error,
        report_text=report_text,
    )
