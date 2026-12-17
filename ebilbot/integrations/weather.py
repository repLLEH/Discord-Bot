"""OpenWeatherMap forecast client."""

from __future__ import annotations

from typing import Any

from ebilbot.http_client import HttpClient

FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
CURRENT_URL = "https://api.openweathermap.org/data/2.5/weather"


class WeatherClient:
    def __init__(self, http: HttpClient, api_key: str | None) -> None:
        self.http = http
        self.api_key = api_key

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    async def forecast_by_city(self, city: str) -> dict[str, Any] | None:
        return await self._forecast({"q": city})

    async def forecast_by_coords(self, lat: float, lon: float) -> dict[str, Any] | None:
        return await self._forecast({"lat": str(lat), "lon": str(lon)})

    async def status(self) -> str:
        if not self.api_key:
            return "missing-key"
        result = await self.http.request_json(
            "GET",
            CURRENT_URL,
            params={"q": "Moscow", "appid": self.api_key},
        )
        return "ok" if result.status == 200 else "error"

    async def _forecast(self, extra: dict[str, str]) -> dict[str, Any] | None:
        if not self.api_key:
            return None
        params = {"appid": self.api_key, "units": "metric", "lang": "ru", **extra}
        result = await self.http.request_json("GET", FORECAST_URL, params=params)
        if result.status != 200 or not isinstance(result.data, dict):
            return None
        return result.data
