"""Admin checks for external APIs and the quote cache."""

from typing import Any

import discord
from discord.ext import commands

from ebilbot.registry import registry, Feature

_STATUS = {
    "ok": "✅ Работает",
    "error": "❌ Ошибка",
    "missing-key": "❌ Нет ключа",
}


@registry.feature
class DiagnosticsFeature(Feature):
    title = "🔧 Диагностика (только администраторы)"
    order = 80

    @commands.command(name="тест", brief="проверить OpenWeather, CoinPaprika и Twitch (администраторы)")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def test_apis(self, ctx: commands.Context[Any]) -> None:
        weather = await self.services.weather.status()
        crypto = await self.services.crypto.status()
        twitch = await self.services.twitch.status()
        twitch_label = "❌ Нет ключей" if twitch == "missing-key" else _STATUS[twitch]
        embed = discord.Embed(title="🔧 Тест API", color=0x00FF00)
        embed.add_field(name="🌤️ OpenWeatherMap", value=_STATUS[weather], inline=True)
        embed.add_field(name="💰 CoinPaprika", value=_STATUS[crypto], inline=True)
        embed.add_field(name="🔴 Twitch", value=twitch_label, inline=True)
        await ctx.reply(embed=embed)

    @commands.command(name="кэш", brief="показать число записей в кэше (администраторы)")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def cache_info(self, ctx: commands.Context[Any]) -> None:
        embed = discord.Embed(title="📊 Статистика кэша", color=0x0099FF)
        embed.add_field(name="Записей в кэше", value=str(len(self.services.cache)), inline=True)
        await ctx.reply(embed=embed)

    @commands.command(name="обновить", brief="очистить кэш котировок (администраторы)")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def refresh_cache(self, ctx: commands.Context[Any]) -> None:
        removed = self.services.cache.clear()
        await ctx.reply(f"🔄 Кэш очищен! Удалено {removed} записей.")
