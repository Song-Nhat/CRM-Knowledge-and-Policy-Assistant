"""Shared Vietnam (Asia/Ho_Chi_Minh) business timezone and effective-window helpers."""

from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

from src.config import settings
from src.shared.dto import PassageSummary


@lru_cache(maxsize=4)
def _cached_zoneinfo(tz_name: str) -> ZoneInfo:
    return ZoneInfo(tz_name)


def get_tz(tz_name: str = "") -> ZoneInfo:
    """Return cached ZoneInfo for the given timezone or configured APP_TIMEZONE."""
    return _cached_zoneinfo(tz_name or settings.APP_TIMEZONE)


def today_vn(tz_name: str | None = None) -> date:
    """Return today's calendar date in the Vietnam (Asia/Ho_Chi_Minh) business timezone."""
    return datetime.now(get_tz(tz_name or settings.APP_TIMEZONE)).date()


def to_vn_date(dt: datetime | date, tz: ZoneInfo | None = None) -> date:
    """Convert datetime/date to VN calendar date, localizing naive datetimes to VN TZ."""
    if isinstance(dt, datetime):
        resolved_tz = tz or get_tz(settings.APP_TIMEZONE)
        localized = (
            dt.astimezone(resolved_tz) if dt.tzinfo is not None else dt.replace(tzinfo=resolved_tz)
        )
        return localized.date()
    return dt


def within_effective_window(
    passage: PassageSummary,
    target_date: date,
    tz: ZoneInfo | None = None,
) -> bool:
    """Return True when target_date falls inside [effective_from, effective_to] in VN TZ."""
    resolved_tz = tz or get_tz(settings.APP_TIMEZONE)
    if target_date < to_vn_date(passage.effective_from, resolved_tz):
        return False
    if passage.effective_to is not None and target_date > to_vn_date(
        passage.effective_to, resolved_tz
    ):
        return False
    return True


__all__ = ["get_tz", "to_vn_date", "today_vn", "within_effective_window"]
