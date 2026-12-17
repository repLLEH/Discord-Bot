from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ebilbot.domain.weather import format_forecast, resolve_city, weather_emoji
from ebilbot.integrations.weather import FORECAST_URL, WeatherClient
from tests.fakes import FakeCtx, FakeHttp


def test_shortcuts_and_emoji() -> None:
    assert resolve_city("спб") == ("Санкт-Петербург", "Санкт-Петербург (спб)")
    assert resolve_city("екб")[0] == "Екатеринбург"
    assert resolve_city("мск")[0] == "Москва"
    assert weather_emoji("небольшой дождь") == "🌦️"
    assert weather_emoji("сильный снег") == "❄️"


def test_format_forecast_groups_today_and_tomorrow() -> None:
    tz = ZoneInfo("Europe/Minsk")
    today = datetime(2026, 12, 18, 15, tzinfo=tz)
    tomorrow = today + timedelta(days=1)

    def item(moment: datetime, low: float, high: float, description: str, wind: float) -> dict[str, Any]:
        return {
            "dt": int(moment.timestamp()),
            "main": {"temp_min": low, "temp_max": high},
            "weather": [{"description": description}],
            "wind": {"speed": wind},
        }

    text = format_forecast(
        {
            "list": [
                item(today, -1.2, 3.4, "ясно", 2),
                item(today.replace(hour=18), 0, 4, "ясно", 4),
                item(tomorrow, 5.2, 9.4, "снег", 1),
            ]
        },
        tz,
        today.date(),
    )
    assert "📅 **Сегодня**" in text
    assert "☀️ Ясно" in text
    assert "**-1°C**" in text
    assert "**4°C**" in text
    assert "**3.0 м/с**" in text
    assert "📅 **Завтра**" in text
    assert "❄️ Снег" in text
    assert format_forecast({}, tz) == "❌ Данные недоступны"


async def test_weather_command_path(harness: Any) -> None:
    tz = ZoneInfo("Europe/Minsk")
    moment = datetime.now(tz)
    harness.http.add(
        "GET",
        FORECAST_URL,
        200,
        {
            "list": [
                {
                    "dt": int(moment.timestamp()),
                    "main": {"temp_min": 1, "temp_max": 5},
                    "weather": [{"description": "облачно"}],
                    "wind": {"speed": 2},
                }
            ]
        },
    )
    cog = harness.bot.get_cog("WeatherFeature")
    assert cog is not None
    ctx = FakeCtx()
    await cog.weather(ctx, city_name="спб")
    embed = ctx.messages[0]["embed"]
    assert embed.title == "🌤️ Прогноз погоды для города Санкт-Петербург (спб)"
    assert "Облачно" in embed.fields[0].value
    assert harness.http.calls[0][1] == FORECAST_URL

    missing = WeatherClient(FakeHttp(), None)
    harness.bot.services.weather = missing
    ctx = FakeCtx()
    await cog.weather(ctx, city_name="Минск")
    assert ctx.messages[0]["content"] == "API ключ OpenWeatherMap не настроен."
