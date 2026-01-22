"""
utils.py

Shared helpers used across Canvas, Notion, and Google Calendar sync.

Key responsibilities:
- Load environment variables (via python-dotenv)
- Provide consistent logging (console + logs/sync.log)
- Provide helpers:
  - strip HTML to text
  - compute the sync date window
  - parse/normalize ISO datetimes
  - parse booleans from env (DRY_RUN, etc.)
"""

from __future__ import annotations

import html
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv


LOG_DIR = Path("logs")
LOG_FILE = LOG_DIR / "sync.log"


def load_env() -> None:
    """
    Load environment variables from .env (if present).

    We call this early in entrypoints so local dev works without exporting vars.
    """
    try:
        load_dotenv()
    except PermissionError:
        # In some sandboxed environments, reading dotfiles may be blocked.
        # The program can still run if variables are provided via the process env.
        pass


def env_str(name: str, default: Optional[str] = None) -> Optional[str]:
    val = os.getenv(name)
    if val is None:
        return default
    val = val.strip()
    return val if val != "" else default


def env_int(name: str, default: int) -> int:
    val = env_str(name)
    if val is None:
        return default
    try:
        return int(val)
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    """
    Parse booleans from environment variables.
    Accepts: true/false, 1/0, yes/no, y/n (case-insensitive).
    """
    val = env_str(name)
    if val is None:
        return default
    val = val.lower()
    if val in {"1", "true", "yes", "y", "on"}:
        return True
    if val in {"0", "false", "no", "n", "off"}:
        return False
    return default


def setup_logger(debug: bool = False) -> logging.Logger:
    """
    Configure a logger that writes both to console and logs/sync.log.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("workspace_automation")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False

    # Avoid duplicate handlers if setup_logger() is called twice.
    if logger.handlers:
        return logger

    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler()
    console.setLevel(logging.DEBUG if debug else logging.INFO)
    console.setFormatter(fmt)

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(fmt)

    logger.addHandler(console)
    logger.addHandler(file_handler)
    return logger


_TAG_RE = re.compile(r"<[^>]+>")


def strip_html_to_text(value: str) -> str:
    """
    Best-effort HTML → plain text.
    Canvas descriptions often contain HTML; Notion rich_text is nicer without tags.
    """
    if not value:
        return ""
    text = html.unescape(value)
    text = _TAG_RE.sub("", text)
    # normalize whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


@dataclass(frozen=True)
class DateWindow:
    start: datetime
    end: datetime


def now_in_timezone(tz_name: str) -> datetime:
    """
    Return current time in requested timezone.

    We avoid extra dependencies (pytz) by using the standard library's zoneinfo.
    """
    try:
        from zoneinfo import ZoneInfo  # py3.9+

        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        # Fallback to UTC if timezone isn't available.
        return datetime.now(timezone.utc)


def compute_date_window(
    *,
    tz_name: str,
    include_past_days: int,
    lookahead_days: int,
) -> DateWindow:
    """
    Compute the inclusive window:
    [now - INCLUDE_PAST_DAYS, now + SYNC_LOOKAHEAD_DAYS]
    """
    now = now_in_timezone(tz_name)
    start = now - timedelta(days=include_past_days)
    end = now + timedelta(days=lookahead_days)
    return DateWindow(start=start, end=end)


def parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    """
    Parse an ISO datetime string into a timezone-aware datetime if possible.

    Supports:
    - 2026-01-20 (date-only) -> midnight UTC (best-effort)
    - 2026-01-20T12:34:56Z
    - 2026-01-20T12:34:56-08:00
    """
    if not value:
        return None

    s = value.strip()
    # date-only
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=timezone.utc)

    # Normalize trailing "Z" to +00:00 for fromisoformat()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"

    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None

    if dt.tzinfo is None:
        # assume UTC if no tzinfo is present
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def in_window(dt: datetime, window: DateWindow) -> bool:
    return window.start <= dt <= window.end


def require_env(name: str) -> str:
    val = env_str(name)
    if not val:
        raise SystemExit(f"Missing required environment variable: {name}")
    return val

