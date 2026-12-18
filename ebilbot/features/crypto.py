"""Cryptocurrency and index commands."""

from typing import Any

import discord
from discord.ext import commands

from ebilbot.command_guard import log_failure, safe_reply
from ebilbot.domain.crypto import DEFAULT_SYMBOLS, Quote, quote_text
from ebilbot.registry import registry, Feature

FIELD_LIMIT = 24


@registry.feature
class CryptoFeature(Feature):
    title = "💰 Криптовалюты"
    order = 30

    @commands.command(name="крипта", aliases=["crypto"], brief="курсы, BTC.D и ссылка на NASDAQ")
    async def crypto(self, ctx: commands.Context[Any], *symbols: str) -> None:
        requested = list(symbols) or list(DEFAULT_SYMBOLS)
        try:
            quotes = await self.services.crypto.quotes(requested)
            if not quotes:
                await ctx.reply("❌ Не удалось получить данные о криптовалютах")
                return
            await ctx.reply(embed=_embed(quotes))
        except Exception as exc:
            log_failure("Crypto command", exc)
            await safe_reply(ctx, "❌ Ошибка при получении данных о криптовалютах", command_name="крипта")


def _embed(quotes: list[Quote]) -> discord.Embed:
    embed = discord.Embed(title="💰 Криптовалюты", color=0xFFD700)
    shown = quotes[:FIELD_LIMIT]
    for quote in shown:
        embed.add_field(name=quote.symbol.upper(), value=quote_text(quote)[:1024], inline=True)
    footer = "Данные предоставлены CoinPaprika • TradingView"
    if len(quotes) > FIELD_LIMIT:
        footer = f"Показаны первые {FIELD_LIMIT} позиций • {footer}"
    embed.set_footer(text=footer)
    return embed
