from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from ebilbot.domain.weather import CITIES, DailyForecast, format_forecast, resolve_city
from ebilbot.http_client import HttpResult
from ebilbot.integrations.weather import FORECAST_URL, GEOCODING_URL
from ebilbot.phrases import WEATHER_ERROR
from tests.fakes import FakeCtx

TZ = ZoneInfo("Europe/Minsk")


def forecast_data() -> dict[str, Any]:
    today = datetime.now(TZ).date()
    return {
        "daily": {
            "time": [today.isoformat(), (today + timedelta(days=1)).isoformat()],
            "temperature_2m_min": [-1.2, 5.2],
            "temperature_2m_max": [3.8, 9.4],
            "weather_code": [0, 73],
            "wind_speed_10m_mean": [3, 1.38],
        }
    }


def test_shortcuts() -> None:
    assert resolve_city("спб") == ("Санкт-Петербург", "Санкт-Петербург (спб)")
    assert resolve_city(" Питер ")[0] == "Санкт-Петербург"
    assert resolve_city("екб")[0] == "Екатеринбург"
    assert resolve_city("мск")[0] == "Москва"
    assert resolve_city("нижний новгород") == ("нижний новгород", "Нижний Новгород")


def test_format_forecast_uses_dates_not_array_position() -> None:
    today = date(2026, 12, 31)
    forecast = {
        date(2026, 12, 30): DailyForecast(0, 4, 0, 2),
        date(2027, 1, 1): DailyForecast(1, 5, 61, None),
    }
    text = format_forecast(forecast, TZ, today)
    assert "Сегодня" not in text
    assert "📅 **Завтра**" in text
    assert "🌦️ Небольшой дождь" in text
    assert "Ветер" not in text
    assert format_forecast({}, TZ) == "❌ Данные недоступны"


async def test_weather_command_path(harness: Any) -> None:
    harness.http.add(
        "GET", GEOCODING_URL, 200, {"results": [{"latitude": 59.94, "longitude": 30.31}]}
    )
    harness.http.add("GET", FORECAST_URL, 200, forecast_data())
    request = AsyncMock(wraps=harness.http.request_json)
    harness.http.request_json = request
    ctx = FakeCtx()
    await harness.bot.get_cog("WeatherFeature").weather(ctx, city_name="спб")
    assert harness.http.calls == [("GET", GEOCODING_URL), ("GET", FORECAST_URL)]
    lookup, forecast = request.await_args_list
    assert lookup.kwargs["params"] == {"name": "Санкт-Петербург", "count": "1", "language": "ru"}
    assert forecast.kwargs["params"] == {
        "latitude": "59.94",
        "longitude": "30.31",
        "daily": "weather_code,temperature_2m_min,temperature_2m_max,wind_speed_10m_mean",
        "forecast_days": "2",
        "wind_speed_unit": "ms",
        "temperature_unit": "celsius",
        "timezone": "Europe/Minsk",
    }
    embed = ctx.messages[0]["embed"]
    assert embed.title == "🌤️ Прогноз погоды для города Санкт-Петербург (спб)"
    assert embed.url == "https://open-meteo.com/"
    assert "Open-Meteo" in embed.footer.text
    text = embed.fields[0].value
    assert "📅 **Сегодня**" in text
    assert "☀️ Ясно" in text
    assert "**-1°C**" in text
    assert "**4°C**" in text
    assert "**3.0 м/с**" in text
    assert "📅 **Завтра**" in text
    assert "❄️ Снег" in text
    assert "**1.4 м/с**" in text


async def test_weather_defaults_skip_only_failed_cities(harness: Any) -> None:
    ok = HttpResult(200, forecast_data())
    request = AsyncMock(side_effect=[ok, HttpResult(503, None), ok, ok])
    harness.http.request_json = request
    ctx = FakeCtx()
    await harness.bot.get_cog("WeatherFeature").weather(ctx)
    embed = ctx.messages[0]["embed"]
    assert embed.title == "🌤️ Прогноз погоды на 2 дня"
    assert "Open-Meteo • !погода <город>" in embed.footer.text
    assert len(embed.fields) == 3
    assert "МОСКВА" in embed.fields[0].name
    assert "КИЕВ" in embed.fields[1].name
    assert "ЛЬВОВ" in embed.fields[2].name
    for call, city in zip(request.await_args_list, CITIES, strict=True):
        assert call.args == ("GET", FORECAST_URL)
        assert call.kwargs["params"]["latitude"] == str(city.lat)
        assert call.kwargs["params"]["longitude"] == str(city.lon)


async def test_weather_no_matches(harness: Any) -> None:
    harness.http.add("GET", GEOCODING_URL, 200, {"generationtime_ms": 0.12})
    ctx = FakeCtx()
    await harness.bot.get_cog("WeatherFeature").weather(ctx, city_name="Негород")
    assert "Не удалось найти город 'Негород'" in ctx.messages[0]["content"]
    assert harness.http.calls == [("GET", GEOCODING_URL)]


@pytest.mark.parametrize(
    ("status", "data"),
    [(429, None), (200, {"results": [{}]}), (200, {"results": [{"latitude": 1, "longitude": 2}]})],
)
async def test_api_failure_is_not_a_missing_city(harness: Any, status: int, data: Any) -> None:
    harness.http.add("GET", GEOCODING_URL, status, data)
    harness.http.add("GET", FORECAST_URL, 200, {"daily": {}})
    ctx = FakeCtx()
    await harness.bot.get_cog("WeatherFeature").weather(ctx, city_name="Минск")
    assert ctx.messages[0]["content"] == WEATHER_ERROR


async def test_weather_defaults_all_failed(harness: Any) -> None:
    harness.http.add("GET", FORECAST_URL, 503, None)
    ctx = FakeCtx()
    await harness.bot.get_cog("WeatherFeature").weather(ctx)
    assert ctx.messages[0]["content"] == WEATHER_ERROR


async def test_partial_forecast_keeps_the_correct_day(harness: Any) -> None:
    data = forecast_data()
    data["daily"]["temperature_2m_min"][0] = None
    data["daily"]["weather_code"][1] = 999
    data["daily"]["wind_speed_10m_mean"] = [1]
    harness.http.add("GET", FORECAST_URL, 200, data)
    forecast = await harness.bot.services.weather.forecast_by_coords(0, 0)
    text = format_forecast(forecast, TZ)
    assert "Сегодня" not in text and "Завтра" in text
    assert "**5°C**" in text and "Ветер" not in text
    assert "Нет данных об условиях" in text


@pytest.mark.parametrize(("status", "expected"), [(200, "✅ Работает"), (503, "❌ Ошибка")])
async def test_weather_diagnostics(harness: Any, status: int, expected: str) -> None:
    harness.http.add("GET", FORECAST_URL, status, forecast_data())
    ctx = FakeCtx()
    await harness.bot.get_cog("DiagnosticsFeature").test_apis(ctx)
    field = ctx.messages[0]["embed"].fields[0]
    assert field.name == "🌤️ Open-Meteo"
    assert field.value == expected
