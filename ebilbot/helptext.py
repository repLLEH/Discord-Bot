"""Build the ``!помощь`` embed body from loaded features."""

from __future__ import annotations

from discord.ext import commands

from ebilbot.registry import Feature


def render_help(bot: commands.Bot) -> str:
    features = [cog for cog in bot.cogs.values() if isinstance(cog, Feature)]
    features.sort(key=lambda item: (item.order, item.title))
    blocks = ["🤖 **Что я умею:**"]
    for feature in features:
        lines = feature.help_lines()
        if not lines:
            continue
        body = "\n".join(f"• {line}" for line in lines)
        blocks.append(f"**{feature.title}**\n{body}")
    return "\n\n".join(blocks)
