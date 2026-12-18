"""Forecast commands."""

from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands

from ebilbot.command_guard import log_failure, safe_reply
from ebilbot.domain.weather import CITIES, format_forecast, resolve_city
from ebilbot.phrases import NO_WEATHER_KEY, WEATHER_ERROR
from ebilbot.registry import registry, Feature


@registry.feature
class WeatherFeature(Feature):
    title = "🌤️ Погода"
    order = 20

    @commands.command(name="погода", aliases=["weather"], brief="прогноз на сегодня и завтра")
    async def weather(self, ctx: commands.Context[Any], *, city_name: str | None = None) -> None:
        client = self.services.weather
        if not client.configured:
            await ctx.reply(NO_WEATHER_KEY)
            return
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
        payload = await self.services.weather.forecast_by_city(query)
        if not payload:
            original = city_name.strip()
            await ctx.reply(f"❌ Не удалось найти город '{original}'. Проверьте правильность написания.")
            return
        embed = discord.Embed(title=f"🌤️ Прогноз погоды для города {display}", color=0x87CEEB)
        embed.add_field(name=f"🌍 **{display.upper()}**", value=format_forecast(payload, timezone), inline=False)
        embed.set_footer(text="Данные предоставлены OpenWeatherMap")
        await ctx.reply(embed=embed)

    async def _reply_defaults(self, ctx: commands.Context[Any], timezone: ZoneInfo) -> None:
        embed = discord.Embed(title="🌤️ Прогноз погоды на 2 дня", color=0x87CEEB)
        for city in CITIES:
            payload = await self.services.weather.forecast_by_coords(city.lat, city.lon)
            if not payload:
                continue
            embed.add_field(
                name=f"🌍 **{city.name.upper()}** {city.flag}",
                value=format_forecast(payload, timezone),
                inline=False,
            )
        embed.set_footer(
            text="Данные предоставлены OpenWeatherMap • !погода <город> для поиска погоды в вашем городе"
        )
        await ctx.reply(embed=embed)
