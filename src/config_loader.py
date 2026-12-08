"""Configuration, environment variable, and stock universe loader."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


@dataclass(frozen=True)
class StockMeta:
    """Metadata for a single tracked equity."""

    symbol: str
    nse_symbol: str
    name: str
    sector: str
    isin: str = ""
    is_watchlist: bool = False


@dataclass(frozen=True)
class SecretsConfig:
    """API credentials loaded exclusively from environment / .env."""

    gemini_api_key: str
    telegram_bot_token: str
    telegram_chat_id: str
    angelone_api_key: str = ""
    angelone_client_id: str = ""
    angelone_pin: str = ""
    angelone_totp_secret: str = ""


@dataclass(frozen=True)
class AppConfig:
    """Full application configuration."""

    base_dir: Path
    raw: dict[str, Any]
    stocks: list[StockMeta]
    watchlist: list[StockMeta]
    secrets: SecretsConfig


def _load_stock_list(path: Path, is_watchlist: bool = False) -> list[StockMeta]:
    with path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    items: list[StockMeta] = []
    for item in payload.get("stocks", []):
        items.append(
            StockMeta(
                symbol=item["symbol"],
                nse_symbol=item["nse_symbol"],
                name=item["name"],
                sector=item.get("sector", "Other"),
                isin=item.get("isin", ""),
                is_watchlist=is_watchlist,
            )
        )
    return items


def load_config(base_dir: Path | None = None) -> AppConfig:
    """Load .env secrets, config.yaml settings, Nifty 50 list, and optional watchlist."""
    root = (base_dir or Path(__file__).resolve().parent.parent).resolve()
    load_dotenv(root / ".env", override=False)

    config_path = root / "config.yaml"
    if not config_path.exists():
        raise FileNotFoundError(f"Missing config file: {config_path}")

    with config_path.open("r", encoding="utf-8") as fh:
        raw_cfg: dict[str, Any] = yaml.safe_load(fh) or {}

    stocks_rel = raw_cfg.get("stocks_file", "nifty50_stocks.json")
    stocks_path = root / stocks_rel
    if not stocks_path.exists():
        raise FileNotFoundError(f"Missing stocks config file: {stocks_path}")

    stocks = _load_stock_list(stocks_path, is_watchlist=False)
    if not stocks:
        raise ValueError(f"No stocks defined in {stocks_path}")

    watchlist: list[StockMeta] = []
    watchlist_rel = raw_cfg.get("watchlist_file")
    if watchlist_rel:
        watchlist_path = root / str(watchlist_rel)
        if watchlist_path.exists():
            watchlist = _load_stock_list(watchlist_path, is_watchlist=True)

    secrets = SecretsConfig(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
        angelone_api_key=os.getenv("ANGELONE_API_KEY", "").strip(),
        angelone_client_id=os.getenv("ANGELONE_CLIENT_ID", "").strip(),
        angelone_pin=os.getenv("ANGELONE_PIN", "").strip(),
        angelone_totp_secret=os.getenv("ANGELONE_TOTP_SECRET", "").strip(),
    )

    return AppConfig(
        base_dir=root,
        raw=raw_cfg,
        stocks=stocks,
        watchlist=watchlist,
        secrets=secrets,
    )
