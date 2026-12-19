"""Open-Meteo geocoding and two-day forecasts."""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from ebilbot.domain.weather import CITIES, DailyForecast
from ebilbot.http_client import HttpClient

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


class WeatherError(Exception):
    """Open-Meteo could not return usable data."""


class WeatherClient:
    def __init__(self, http: HttpClient, timezone: str) -> None:
        self.http = http
        self.timezone = timezone

    async def forecast_by_city(self, city: str) -> dict[date, DailyForecast] | None:
        data = await self._get(GEOCODING_URL, {"name": city, "count": "1", "language": "ru"})
        # Open-Meteo omits "results" when there are no matches.
        results = data.get("results", [])
        if not isinstance(results, list):
            raise WeatherError("Invalid geocoding results")
        if not results:
            return None
        place = results[0]
        if not isinstance(place, dict):
            raise WeatherError("Invalid geocoding result")
        lat = _number(place.get("latitude"))
        lon = _number(place.get("longitude"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise WeatherError("Invalid coordinates")
        return await self.forecast_by_coords(lat, lon)

    async def forecast_by_coords(self, lat: float, lon: float) -> dict[date, DailyForecast]:
        data = await self._get(
            FORECAST_URL,
            {
                "latitude": str(lat),
                "longitude": str(lon),
                "daily": "weather_code,temperature_2m_min,temperature_2m_max,wind_speed_10m_mean",
                "forecast_days": "2",
                "wind_speed_unit": "ms",
                "temperature_unit": "celsius",
                "timezone": self.timezone,
            },
        )
        return _parse_daily(data.get("daily"))

    async def status(self) -> str:
        city = CITIES[0]
        try:
            await self.forecast_by_coords(city.lat, city.lon)
        except WeatherError:
            return "error"
        return "ok"

    async def _get(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        result = await self.http.request_json("GET", url, params=params)
        if result.status != 200 or not isinstance(result.data, dict) or result.data.get("error"):
            raise WeatherError("Open-Meteo request failed")
        return result.data


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _parse_daily(daily: Any) -> dict[date, DailyForecast]:
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
        raise WeatherError("Missing forecast dates")

    def value(key: str, index: int) -> float | None:
        values = daily.get(key)
        if not isinstance(values, list) or index >= len(values):
            return None
        return _number(values[index])

    forecast = {}
    for i, raw_date in enumerate(daily["time"]):
        try:
            day = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            continue
        low = value("temperature_2m_min", i)
        high = value("temperature_2m_max", i)
        if low is None or high is None:
            continue
        code = value("weather_code", i)
        forecast[day] = DailyForecast(
            low=low,
            high=high,
            code=int(code) if code is not None and code.is_integer() else None,
            wind=value("wind_speed_10m_mean", i),
        )
    if not forecast:
        raise WeatherError("No usable forecast")
    return forecast
