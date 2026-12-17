"""Random integer command."""

from typing import Any

from discord.ext import commands

from ebilbot.domain.roll import roll
from ebilbot.registry import registry, Feature


@registry.feature
class RandomFeature(Feature):
    title = "🎲 Рандом"
    order = 40

    @commands.command(name="poll", aliases=["рандом"], brief="случайное число от 1 до указанного")
    async def poll(self, ctx: commands.Context[Any], max_number: int | None = None) -> None:
        await ctx.reply(roll(max_number))
