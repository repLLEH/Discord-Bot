"""Help, time, and greeting commands."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands

from ebilbot.domain.timefmt import format_local
from ebilbot.helptext import render_help
from ebilbot.phrases import GOODBYE, HELLO
from ebilbot.registry import registry, Feature


@registry.feature
class CoreFeature(Feature):
    title = "📋 Основные команды"
    order = 10

    @commands.command(name="помощь", aliases=["help"], brief="показать эту справку")
    async def help_command(self, ctx: commands.Context[Any]) -> None:
        embed = discord.Embed(
            title="🤖 Справка по командам",
            description=render_help(self.bot),
            color=0x00FF00,
        )
        await ctx.reply(embed=embed)

    @commands.command(name="время", aliases=["time"], brief="показать текущее время")
    async def current_time(self, ctx: commands.Context[Any]) -> None:
        moment = datetime.now(ZoneInfo(self.services.settings.timezone))
        await ctx.reply(format_local(moment))

    @commands.command(name="привет", aliases=["hello"], brief="поздороваться")
    async def hello(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(HELLO)

    @commands.command(name="пока", aliases=["bye"], brief="попрощаться")
    async def goodbye(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(GOODBYE)
