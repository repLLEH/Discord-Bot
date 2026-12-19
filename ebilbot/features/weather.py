"""Forecast commands."""

from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands

from ebilbot.command_guard import log_failure, safe_reply
from ebilbot.domain.weather import CITIES, format_forecast, resolve_city
from ebilbot.integrations.weather import WeatherError
from ebilbot.phrases import WEATHER_ERROR
from ebilbot.registry import registry, Feature


def _forecast_embed(title: str, hint: str = "") -> discord.Embed:
    embed = discord.Embed(title=title, url="https://open-meteo.com/", color=0x87CEEB)
    embed.set_footer(text=f"Данные предоставлены Open-Meteo{hint}")
    return embed


@registry.feature
class WeatherFeature(Feature):
    title = "🌤️ Погода"
    order = 20

    @commands.command(name="погода", aliases=["weather"], brief="прогноз на сегодня и завтра")
    async def weather(self, ctx: commands.Context[Any], *, city_name: str | None = None) -> None:
        timezone = ZoneInfo(self.services.settings.timezone)
        try:
            if city_name:
                await self._reply_city(ctx, city_name, timezone)
                return
            await self._reply_defaults(ctx, timezone)
        except Exception as exc:
            log_failure("Weather command", exc)
            await safe_reply(ctx, WEATHER_ERROR, command_name="погода")

    async def _reply_city(self, ctx: commands.Context[Any], city_name: str, timezone: ZoneInfo) -> None:
        query, display = resolve_city(city_name)
        forecast = await self.services.weather.forecast_by_city(query)
        if forecast is None:
            original = city_name.strip()
            await ctx.reply(f"❌ Не удалось найти город '{original}'. Проверьте правильность написания.")
            return
        embed = _forecast_embed(f"🌤️ Прогноз погоды для города {display}")
        embed.add_field(name=f"🌍 **{display.upper()}**", value=format_forecast(forecast, timezone), inline=False)
        await ctx.reply(embed=embed)

    async def _reply_defaults(self, ctx: commands.Context[Any], timezone: ZoneInfo) -> None:
        embed = _forecast_embed(
            "🌤️ Прогноз погоды на 2 дня",
            f" • {self.services.settings.command_prefix}погода <город> для поиска погоды в вашем городе",
        )
        for city in CITIES:
            try:
                forecast = await self.services.weather.forecast_by_coords(city.lat, city.lon)
            except WeatherError:
                continue
            embed.add_field(
                name=f"🌍 **{city.name.upper()}** {city.flag}",
                value=format_forecast(forecast, timezone),
                inline=False,
            )
        if not embed.fields:
            await ctx.reply(WEATHER_ERROR)
            return
        await ctx.reply(embed=embed)
