"""Weather city catalog and forecast formatting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

WMO_CONDITIONS = {
    0: "☀️ Ясно",
    1: "⛅ Малооблачно",
    2: "☁️ Переменная облачность",
    3: "☁️ Пасмурно",
    45: "🌫️ Туман",
    48: "🌫️ Туман с изморозью",
    51: "🌦️ Слабая морось",
    53: "🌦️ Морось",
    55: "🌦️ Сильная морось",
    56: "🌧️ Слабая ледяная морось",
    57: "🌧️ Сильная ледяная морось",
    61: "🌦️ Небольшой дождь",
    63: "🌧️ Дождь",
    65: "🌧️ Сильный дождь",
    66: "🌧️ Слабый ледяной дождь",
    67: "🌧️ Сильный ледяной дождь",
    71: "🌨️ Небольшой снег",
    73: "❄️ Снег",
    75: "❄️ Сильный снег",
    77: "❄️ Снежные зёрна",
    80: "🌦️ Небольшой ливень",
    81: "🌧️ Ливень",
    82: "🌧️ Сильный ливень",
    85: "🌨️ Небольшой снегопад",
    86: "❄️ Сильный снегопад",
    95: "⛈️ Гроза",
    96: "⛈️ Гроза с мелким градом",
    99: "⛈️ Гроза с крупным градом",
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


@dataclass(frozen=True)
class DailyForecast:
    low: float
    high: float
    code: int | None
    wind: float | None


def format_forecast(forecast: dict[date, DailyForecast], tz: ZoneInfo, today: date | None = None) -> str:
    current = today or datetime.now(tz).date()
    blocks: list[str] = []
    for label, day in (("Сегодня", current), ("Завтра", current + timedelta(days=1))):
        item = forecast.get(day)
        if item is None:
            continue
        summary = WMO_CONDITIONS.get(item.code, "Нет данных об условиях") if item.code is not None else ""
        block = f"📅 **{label}**\n🌡️ **{round(item.low)}°C** ... **{round(item.high)}°C**"
        if summary:
            block += f"  **|**  {summary}"
        if item.wind is not None:
            block += f"\n💨 Ветер: **{round(item.wind, 1)} м/с**"
        blocks.append(block)
    return "\n\n".join(blocks) if blocks else "❌ Данные недоступны"
