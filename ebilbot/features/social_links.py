"""Reply to shared short videos without editing or deleting the original."""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

from ebilbot.domain.social_links import SOCIAL_REPLY_PREFIX, first_social_link
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

logger = logging.getLogger(__name__)


@registry.feature
class SocialLinksFeature(Feature):
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        guild, channel = message.guild, message.channel
        if guild is None or guild.me is None or message.author.bot or message.webhook_id is not None:
            return
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        if message.content.lstrip().startswith((self.services.settings.command_prefix, "/")):
            return
        link = first_social_link(message.content)
        if link is None:
            return
        store = self.services.store
        protected = store.protected_message_channels(guild.id)
        if not store.allows(guild.id, channel.id) or channel.id in protected:
            return
        permissions = channel.permissions_for(guild.me)
        if isinstance(channel, discord.Thread):
            if channel.parent_id in protected:
                return
            can_send = permissions.send_messages_in_threads
        else:
            can_send = permissions.send_messages
        if not can_send or not permissions.read_message_history:
            return
        try:
            await message.reply(
                SOCIAL_REPLY_PREFIX + link.embed, allowed_mentions=discord.AllowedMentions.none(), mention_author=False,
            )
        except (discord.HTTPException, OSError):
            logger.debug("Could not send a social link reply")
