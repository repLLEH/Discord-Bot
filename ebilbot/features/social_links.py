"""Reply to shared short videos without editing or deleting the original."""

from __future__ import annotations

import asyncio
import io
import logging

import discord
from discord.ext import commands

from ebilbot.domain.social_links import SOCIAL_REPLY_PREFIX, SocialLink, first_social_link
from ebilbot.integrations.social_links import download_video
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

logger = logging.getLogger(__name__)


@registry.feature
class SocialLinksFeature(Feature):
    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        self._slots = asyncio.Semaphore(2)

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

        # Keep the slot through upload; never queue downloads or hold unbounded buffers.
        if permissions.attach_files and not self._slots.locked():
            async with self._slots:
                video = await download_video(self.services.http, link, guild.filesize_limit)
                if video and await _reply_with_video(message, link, video):
                    return
        try:
            await message.reply(
                SOCIAL_REPLY_PREFIX + link.embed, allowed_mentions=discord.AllowedMentions.none(), mention_author=False,
            )
        except (discord.HTTPException, OSError):
            logger.debug("Could not send a social link reply")


async def _reply_with_video(message: discord.Message, link: SocialLink, video: bytes) -> bool:
    try:
        async with asyncio.timeout(20):
            await message.reply(
                f"{SOCIAL_REPLY_PREFIX}<{link.embed}>",  # Suppress a second player next to the file.
                file=discord.File(io.BytesIO(video), filename="video.mp4"),
                allowed_mentions=discord.AllowedMentions.none(),
                mention_author=False,
            )
        return True
    except (discord.HTTPException, OSError):
        logger.debug("Video upload failed; trying link only")
        return False
