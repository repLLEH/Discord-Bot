"""Periodically remove completed user commands, never arbitrary channel history."""

from __future__ import annotations

import logging
from typing import Any

import discord
from discord.ext import commands, tasks

from ebilbot.domain.cleanup import SWEEP_MINUTES
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

logger = logging.getLogger(__name__)


@registry.feature
class CommandCleanupFeature(Feature):
    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        self.pending: set[tuple[int, int, int]] = set()

    async def cog_load(self) -> None:
        if self.services.settings.enable_background_tasks:
            self.sweep.start()

    async def cog_unload(self) -> None:
        self.sweep.cancel()

    def _enabled(self, guild_id: int, channel_id: int) -> bool:
        store = self.services.store
        return (
            store.cleanup_settings(guild_id).enabled
            and store.allows(guild_id, channel_id)
            and channel_id not in store.protected_message_channels(guild_id)
        )

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context[Any]) -> None:
        if ctx.guild is None or ctx.interaction is not None or ctx.author.bot or ctx.command is None:
            return
        if self._enabled(ctx.guild.id, ctx.channel.id):
            self.pending.add((ctx.guild.id, ctx.channel.id, ctx.message.id))

    @tasks.loop(minutes=SWEEP_MINUTES)
    async def sweep(self) -> None:
        pending, self.pending = self.pending, set()
        for guild_id, channel_id, message_id in pending:
            if not self._enabled(guild_id, channel_id):
                continue
            guild = self.bot.get_guild(guild_id)
            if guild is None or guild.me is None:
                continue
            channel = guild.get_channel_or_thread(channel_id)
            if not isinstance(channel, discord.abc.Messageable):
                continue
            permissions = channel.permissions_for(guild.me)
            if not (permissions.manage_messages and permissions.read_message_history):
                continue
            try:
                # Never delete a later edit, a pin, or a message that was not a command.
                message = await channel.fetch_message(message_id)
                if (
                    not message.pinned and message.edited_at is None and not message.author.bot
                    and message.content.startswith(self.services.settings.command_prefix)
                ):
                    await message.delete()
            except discord.NotFound:
                continue
            except (discord.HTTPException, OSError) as exc:
                logger.warning("Command cleanup failed guild=%s: %s", guild_id, type(exc).__name__)

    @sweep.before_loop
    async def before_sweep(self) -> None:
        await self.bot.wait_until_ready()
