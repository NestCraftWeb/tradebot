"""Pluggable market data fetching layer.

Designed behind the MarketDataProvider interface so yfinance can later be
replaced with Angel One SmartAPI (or another broker/feed) without touching
the analysis or reporting modules.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
import yfinance as yf

logger = logging.getLogger("tradebot.data_fetcher")

REQUIRED_OHLCV_COLUMNS = ("Open", "High", "Low", "Close", "Volume")


@dataclass
class MarketDataResult:
    """Normalized historical OHLCV output from any market data provider."""

    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    missing_symbols: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    source_name: str = "Yahoo Finance (yfinance)"


class MarketDataProvider(ABC):
    """Abstract base class for market data providers."""

    source_name: str = "Unknown"

    @abstractmethod
    def fetch_history(
        self,
        symbols: list[str],
        period: str = "1y",
    ) -> MarketDataResult:
        """Fetch daily OHLCV history for the given symbols."""


def _normalize_ohlcv_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize a single ticker's OHLCV DataFrame to clean daily rows."""
    if df is None or df.empty:
        return pd.DataFrame(columns=list(REQUIRED_OHLCV_COLUMNS))

    clean = df.copy()
    if isinstance(clean.columns, pd.MultiIndex):
        clean.columns = [col[0] for col in clean.columns]

    missing_cols = [c for c in REQUIRED_OHLCV_COLUMNS if c not in clean.columns]
    if missing_cols:
        return pd.DataFrame(columns=list(REQUIRED_OHLCV_COLUMNS))

    clean = clean[list(REQUIRED_OHLCV_COLUMNS)].copy()
    clean = clean.dropna(subset=["Close"])
    if clean.empty:
        return pd.DataFrame(columns=list(REQUIRED_OHLCV_COLUMNS))

    idx = pd.to_datetime(clean.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    clean.index = idx.normalize()
    clean = clean[~clean.index.duplicated(keep="last")].sort_index()
    clean["Volume"] = pd.to_numeric(clean["Volume"], errors="coerce").fillna(0.0)
    return clean


class YFinanceProvider(MarketDataProvider):
    """Market data provider backed by Yahoo Finance via yfinance."""

    source_name = "Yahoo Finance (yfinance)"

    def fetch_history(
        self,
        symbols: list[str],
        period: str = "1y",
    ) -> MarketDataResult:
        result = MarketDataResult(source_name=self.source_name)
        unique_symbols = list(dict.fromkeys(symbols))
        if not unique_symbols:
            return result

        logger.info("Fetching %d symbols from yfinance (period=%s)...", len(unique_symbols), period)

        try:
            raw = yf.download(
                tickers=unique_symbols,
                period=period,
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=True,
            )
        except Exception as exc:
            logger.exception("Batch yfinance download failed: %s", exc)
            for sym in unique_symbols:
                result.missing_symbols.append(sym)
                result.errors[sym] = str(exc)
            return result

        if raw is None or raw.empty:
            logger.warning("yfinance returned an empty DataFrame for batch download.")
            result.missing_symbols.extend(unique_symbols)
            return result

        if len(unique_symbols) == 1 and not isinstance(raw.columns, pd.MultiIndex):
            sym = unique_symbols[0]
            norm = _normalize_ohlcv_frame(raw)
            if norm.empty:
                result.missing_symbols.append(sym)
            else:
                result.frames[sym] = norm
            return result

        top_level = set(raw.columns.get_level_values(0)) if isinstance(raw.columns, pd.MultiIndex) else set()
        for sym in unique_symbols:
            if sym not in top_level:
                result.missing_symbols.append(sym)
                result.errors[sym] = "No data returned by yfinance"
                continue
            try:
                norm = _normalize_ohlcv_frame(raw[sym])
                if norm.empty:
                    result.missing_symbols.append(sym)
                    result.errors[sym] = "Empty OHLCV series"
                else:
                    result.frames[sym] = norm
            except Exception as exc:
                result.missing_symbols.append(sym)
                result.errors[sym] = str(exc)

        logger.info(
            "Fetched %d/%d symbols successfully (%d missing).",
            len(result.frames),
            len(unique_symbols),
            len(result.missing_symbols),
        )
        return result


class AngelOneSmartAPIProvider(MarketDataProvider):
    """Adapter skeleton for future Angel One SmartAPI market-data integration.

    Analysis-only: intended strictly for historical/intraday candle reads
    via SmartConnect.getCandleData (never order placement).
    """

    source_name = "Angel One SmartAPI"

    def __init__(
        self,
        api_key: str = "",
        client_id: str = "",
        pin: str = "",
        totp_secret: str = "",
    ) -> None:
        self.api_key = api_key
        self.client_id = client_id
        self.pin = pin
        self.totp_secret = totp_secret

    def fetch_history(
        self,
        symbols: list[str],
        period: str = "1y",
    ) -> MarketDataResult:
        missing_creds = [
            name
            for name, val in (
                ("ANGELONE_API_KEY", self.api_key),
                ("ANGELONE_CLIENT_ID", self.client_id),
                ("ANGELONE_PIN", self.pin),
                ("ANGELONE_TOTP_SECRET", self.totp_secret),
            )
            if not val
        ]
        if missing_creds:
            raise RuntimeError(
                "Angel One SmartAPI credentials missing in .env: " + ", ".join(missing_creds)
            )
        raise NotImplementedError(
            "AngelOneSmartAPIProvider candle mapping is ready to implement with smartapi-python "
            "using SmartConnect.getCandleData (set data_provider: yfinance in config.yaml until then)."
        )


def get_data_provider(raw_config: dict[str, Any], secrets: Any | None = None) -> MarketDataProvider:
    """Factory returning the configured MarketDataProvider."""
    provider_name = str(raw_config.get("data_provider", "yfinance")).strip().lower()
    if provider_name == "yfinance":
        return YFinanceProvider()
    if provider_name in {"angelone", "angel_one", "smartapi"}:
        return AngelOneSmartAPIProvider(
            api_key=getattr(secrets, "angelone_api_key", ""),
            client_id=getattr(secrets, "angelone_client_id", ""),
            pin=getattr(secrets, "angelone_pin", ""),
            totp_secret=getattr(secrets, "angelone_totp_secret", ""),
        )
    raise ValueError(f"Unsupported data_provider in config.yaml: {provider_name}")
