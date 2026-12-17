"""Weather city catalog and forecast formatting."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

WEATHER_EMOJIS: dict[str, str] = {
    "ясно": "☀️",
    "малооблачно": "⛅",
    "переменная облачность": "☁️",
    "облачно": "☁️",
    "пасмурно": "☁️",
    "небольшой дождь": "🌦️",
    "дождь": "🌧️",
    "сильный дождь": "🌧️",
    "ливень": "🌧️",
    "небольшой снег": "🌨️",
    "снег": "❄️",
    "сильный снег": "❄️",
    "туман": "🌫️",
    "гроза": "⛈️",
    "морось": "🌦️",
}


@dataclass(frozen=True)
class City:
    name: str
    lat: float
    lon: float
    flag: str


CITIES: tuple[City, ...] = (
    City("Москва", 55.7558, 37.6176, "🇷🇺"),
    City("Краснодар", 45.0355, 38.9753, "🇷🇺"),
    City("Киев", 50.4501, 30.5234, "🇺🇦"),
    City("Львов", 49.838, 24.023, "🇺🇦"),
)

SHORTCUTS: dict[str, str] = {
    "спб": "Санкт-Петербург",
    "питер": "Санкт-Петербург",
    "екб": "Екатеринбург",
    "мск": "Москва",
}


def resolve_city(raw: str) -> tuple[str, str]:
    """Return the API query and the label shown to the user."""
    original = raw.strip()
    mapped = SHORTCUTS.get(original.lower())
    if mapped:
        return mapped, f"{mapped} ({original})"
    return original, original.title()


def weather_emoji(description: str) -> str:
    lowered = description.lower()
    for key, emoji in WEATHER_EMOJIS.items():
        if key in lowered:
            return emoji
    return ""


def format_forecast(payload: dict[str, Any], tz: ZoneInfo, today: date | None = None) -> str:
    items = payload.get("list")
    if not isinstance(items, list):
        return "❌ Данные недоступны"
    current = today or datetime.now(tz).date()
    blocks: list[str] = []
    for label, day in (("Сегодня", current), ("Завтра", current + timedelta(days=1))):
        block = _day_block([item for item in items if isinstance(item, dict)], day, tz, label)
        if block:
            blocks.append(block)
    return "\n\n".join(blocks) if blocks else "❌ Данные недоступны"


def _item_date(item: dict[str, Any], tz: ZoneInfo) -> date | None:
    raw = item.get("dt")
    if not isinstance(raw, (int, float)):
        return None
    return datetime.fromtimestamp(raw, tz).date()


def _day_block(items: list[dict[str, Any]], day: date, tz: ZoneInfo, label: str) -> str | None:
    forecasts = [item for item in items if _item_date(item, tz) == day]
    if not forecasts:
        return None
    minimums: list[int] = []
    maximums: list[int] = []
    descriptions: list[str] = []
    speeds: list[float] = []
    for item in forecasts:
        main = item.get("main")
        if isinstance(main, dict):
            low = main.get("temp_min")
            high = main.get("temp_max")
            if isinstance(low, (int, float)):
                minimums.append(round(float(low)))
            if isinstance(high, (int, float)):
                maximums.append(round(float(high)))
        weather = item.get("weather")
        if isinstance(weather, list) and weather and isinstance(weather[0], dict):
            description = weather[0].get("description")
            if isinstance(description, str) and description:
                descriptions.append(description)
        wind = item.get("wind")
        if isinstance(wind, dict) and isinstance(wind.get("speed"), (int, float)):
            speeds.append(float(wind["speed"]))
    if not minimums or not maximums or not descriptions:
        return None
    common = Counter(descriptions).most_common(1)[0][0]
    emoji = weather_emoji(common)
    summary = f"{emoji} {common.capitalize()}".strip()
    average_wind = round(sum(speeds) / len(speeds), 1) if speeds else 0.0
    return (
        f"📅 **{label}**\n"
        f"🌡️ **{min(minimums)}°C** ... **{max(maximums)}°C**  **|**  {summary}\n"
        f"💨 Ветер: **{average_wind} м/с**"
    )
