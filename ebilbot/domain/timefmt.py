"""Locale-independent Russian date formatting."""

from __future__ import annotations

from datetime import datetime

MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


def format_local(moment: datetime) -> str:
    """Format ``moment`` as the reference ``!время`` reply."""
    month = MONTHS[moment.month - 1]
    return f"Текущее время: {moment.day:02d} {month} {moment.year}, {moment:%H:%M:%S}"
