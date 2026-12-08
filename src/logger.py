"""Logging configuration with rotating file and console handlers."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logging(
    log_dir: Path,
    filename: str = "tradebot.log",
    level: str = "INFO",
    max_bytes: int = 2_097_152,
    backup_count: int = 5,
) -> logging.Logger:
    """Configure root logger for the application with file rotation and console output."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / filename

    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger = logging.getLogger("tradebot")
    logger.setLevel(numeric_level)
    logger.propagate = False

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger
