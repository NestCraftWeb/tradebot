"""Financial RSS and NSE corporate announcements fetcher.

Handles blocked endpoints (e.g., HTTP 401/403 from NSE anti-bot protection)
gracefully by recording the skipped source so the report informs the user
and continues without failing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
import requests

logger = logging.getLogger("tradebot.news_fetcher")

IST = timezone(timedelta(hours=5, minutes=30))

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/xml, application/rss+xml, application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass(frozen=True)
class NewsItem:
    """Normalized news or corporate announcement record."""

    title: str
    source: str
    published_at: datetime | None = None
    url: str = ""
    summary: str = ""
    symbol: str = ""


@dataclass
class NewsFetchResult:
    """Aggregated news fetch result with active and skipped/blocked sources."""

    items: list[NewsItem] = field(default_factory=list)
    active_sources: list[str] = field(default_factory=list)
    skipped_sources: dict[str, str] = field(default_factory=dict)


def _parse_entry_datetime(entry: Any) -> datetime | None:
    """Parse an RSS entry timestamp into timezone-aware IST datetime when available."""
    for key in ("published", "updated"):
        raw_val = getattr(entry, key, None) or entry.get(key)
        if not raw_val:
            continue
        try:
            dt = parsedate_to_datetime(str(raw_val))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(IST)
        except (TypeError, ValueError):
            pass

    parsed_struct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if parsed_struct:
        try:
            dt = datetime(*parsed_struct[:6], tzinfo=timezone.utc)
            return dt.astimezone(IST)
        except (TypeError, ValueError):
            return None
    return None


def _parse_nse_datetime(raw_val: str | None) -> datetime | None:
    """Parse NSE announcement timestamp strings such as '08-Dec-2026 16:15:10'."""
    if not raw_val:
        return None
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw_val.strip(), fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def _fetch_rss_feed(
    name: str,
    url: str,
    timeout_sec: int,
    max_items: int,
    cutoff_dt: datetime,
) -> tuple[list[NewsItem], str | None]:
    """Fetch and parse a single RSS feed. Returns (items, error_reason_if_skipped)."""
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout_sec)
        if resp.status_code in (401, 403, 429):
            return [], f"Blocked (HTTP {resp.status_code})"
        if resp.status_code >= 400:
            return [], f"HTTP {resp.status_code}"

        parsed = feedparser.parse(resp.content)
        if getattr(parsed, "bozo", False) and not getattr(parsed, "entries", None):
            return [], f"Invalid RSS payload ({getattr(parsed, 'bozo_exception', 'parse error')})"

        items: list[NewsItem] = []
        for entry in parsed.entries[: max_items * 2]:
            title = str(entry.get("title", "")).strip()
            if not title:
                continue
            pub_dt = _parse_entry_datetime(entry)
            if pub_dt is not None and pub_dt < cutoff_dt:
                continue
            summary = str(entry.get("summary", "") or entry.get("description", "")).strip()
            link = str(entry.get("link", "")).strip()
            items.append(
                NewsItem(
                    title=title,
                    source=name,
                    published_at=pub_dt,
                    url=link,
                    summary=summary[:300],
                )
            )
            if len(items) >= max_items:
                break

        return items, None
    except requests.Timeout:
        return [], f"Timed out after {timeout_sec}s"
    except requests.RequestException as exc:
        return [], f"Network error: {exc.__class__.__name__}"
    except Exception as exc:
        return [], f"Unexpected error: {exc}"


def _fetch_nse_announcements(
    cfg: dict[str, Any],
    tracked_nse_symbols: set[str],
    timeout_sec: int,
    max_items: int,
    cutoff_dt: datetime,
) -> tuple[list[NewsItem], str | None]:
    """Fetch equity corporate announcements from NSE India, handling blocks cleanly."""
    name = str(cfg.get("name", "NSE Corporate Announcements"))
    home_url = str(cfg.get("home_url", "https://www.nseindia.com"))
    api_url = str(
        cfg.get("api_url", "https://www.nseindia.com/api/corporate-announcements?index=equities")
    )

    session = requests.Session()
    headers = {
        **DEFAULT_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Referer": home_url + "/",
    }

    try:
        home_resp = session.get(home_url, headers=headers, timeout=timeout_sec)
        if home_resp.status_code in (401, 403, 429):
            return [], f"Blocked by NSE (HTTP {home_resp.status_code})"

        api_resp = session.get(api_url, headers=headers, timeout=timeout_sec)
        if api_resp.status_code in (401, 403, 429):
            return [], f"Blocked by NSE API (HTTP {api_resp.status_code})"
        if api_resp.status_code >= 400:
            return [], f"NSE API HTTP {api_resp.status_code}"

        payload = api_resp.json()
        if not isinstance(payload, list):
            return [], "Unexpected NSE announcements response format"

        items: list[NewsItem] = []
        for row in payload:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol", "")).strip().upper()
            if tracked_nse_symbols and sym not in tracked_nse_symbols:
                continue

            desc = str(row.get("desc", "") or row.get("attchmntText", "")).strip()
            comp = str(row.get("sm_name", "") or sym).strip()
            if not desc:
                continue

            pub_dt = _parse_nse_datetime(row.get("an_dt") or row.get("sort_date"))
            if pub_dt is not None and pub_dt < cutoff_dt:
                continue

            items.append(
                NewsItem(
                    title=f"{sym}: {desc}",
                    source=name,
                    published_at=pub_dt,
                    url=str(row.get("attchmntFile", "")).strip(),
                    summary=f"{comp} - {desc}"[:300],
                    symbol=sym,
                )
            )
            if len(items) >= max_items:
                break

        return items, None
    except requests.Timeout:
        return [], f"Timed out after {timeout_sec}s"
    except requests.RequestException as exc:
        return [], f"Network error: {exc.__class__.__name__}"
    except ValueError:
        return [], "Blocked or non-JSON response from NSE"
    except Exception as exc:
        return [], f"Unexpected error: {exc}"


def fetch_market_news(
    raw_config: dict[str, Any],
    tracked_nse_symbols: set[str] | None = None,
) -> NewsFetchResult:
    """Fetch news from configured RSS feeds and NSE announcements."""
    news_cfg = raw_config.get("news", {})
    timeout_sec = int(news_cfg.get("request_timeout_sec", 12))
    max_items = int(news_cfg.get("max_items_per_source", 15))
    lookback_hours = int(news_cfg.get("lookback_hours", 48))
    cutoff_dt = datetime.now(IST) - timedelta(hours=lookback_hours)

    result = NewsFetchResult()

    for feed in news_cfg.get("rss_feeds", []):
        name = str(feed.get("name", "RSS Feed"))
        url = str(feed.get("url", "")).strip()
        if not url:
            continue
        items, err = _fetch_rss_feed(name, url, timeout_sec, max_items, cutoff_dt)
        if err:
            logger.warning("Skipping news source '%s': %s", name, err)
            result.skipped_sources[name] = err
        else:
            logger.info("Fetched %d items from '%s'.", len(items), name)
            result.active_sources.append(name)
            result.items.extend(items)

    nse_cfg = news_cfg.get("nse_announcements", {})
    if nse_cfg.get("enabled", True):
        nse_name = str(nse_cfg.get("name", "NSE Corporate Announcements"))
        items, err = _fetch_nse_announcements(
            nse_cfg,
            tracked_nse_symbols or set(),
            timeout_sec,
            max_items,
            cutoff_dt,
        )
        if err:
            logger.warning("Skipping news source '%s': %s", nse_name, err)
            result.skipped_sources[nse_name] = err
        else:
            logger.info("Fetched %d items from '%s'.", len(items), nse_name)
            result.active_sources.append(nse_name)
            result.items.extend(items)

    return result
