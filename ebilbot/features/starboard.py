"""Archive popular messages from public guild text channels."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

import aiohttp
import discord
from discord.ext import commands

from ebilbot.domain.audit import parse_channel_id
from ebilbot.domain.starboard import MAX_THRESHOLD, StarboardSettings, same_emoji, valid_emoji
from ebilbot.registry import Feature, registry

logger = logging.getLogger(__name__)

_DELIVERY_ERRORS = (discord.DiscordException, aiohttp.ClientError, OSError)
_USAGE = (
    "В архив попадают только сообщения из общедоступных текстовых каналов без ограничения 18+.\n"
    "`!зал канал #зал-славы` · `!зал эмодзи ⭐` · `!зал порог 5` · "
    "`!зал любые включить` · `!зал любые выключить` · "
    "`!зал выключить` · `!зал статус`"
)


@registry.feature
class StarboardFeature(Feature):
    title = "⭐ Зал славы"
    order = 74

    @commands.command(name="зал", aliases=["starboard"], brief="настройка (админ)")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def starboard(self, ctx: commands.Context[Any], *, args: str = "") -> None:
        assert ctx.guild is not None
        guild = ctx.guild
        store = self.services.store
        settings = store.starboard_settings(guild.id)
        parts = args.strip().split(maxsplit=1)
        action = parts[0].casefold() if parts else "статус"
        value = parts[1] if len(parts) > 1 else ""

        if action in {"статус", "status"} and not value:
            await ctx.reply(f"{_status(settings)}\n{_USAGE}")
            return
        if action in {"канал", "channel"}:
            channel_id = parse_channel_id(value) if value.isascii() else None
            channel = guild.get_channel(channel_id) if channel_id else None
            if not isinstance(channel, discord.TextChannel):
                await ctx.reply("Укажите текстовый канал этого сервера упоминанием или ID: `!зал канал #зал-славы`.")
                return
            if not store.allows(guild.id, channel.id):
                await ctx.reply("Сначала разрешите боту этот канал командой `!канал добавить` в нём.")
                return
            if not _can_post(channel):
                await ctx.reply("Боту нужны права видеть канал, отправлять сообщения и встраивать ссылки.")
                return
            settings = replace(settings, channel_id=channel.id)
        elif action in {"эмодзи", "реакция", "emoji"}:
            if not valid_emoji(value):
                await ctx.reply("Укажите один эмодзи, например `!зал эмодзи 🔥`, или выберите эмодзи сервера.")
                return
            settings = replace(settings, emoji=value)
        elif action in {"порог", "threshold"}:
            if not value.isdecimal() or not 1 <= int(value) <= MAX_THRESHOLD:
                await ctx.reply(f"Укажите целое число реакций от 1 до {MAX_THRESHOLD}.")
                return
            settings = replace(settings, threshold=int(value))
        elif action in {"любые", "any", "all"}:
            flag = value.casefold()
            if flag in {"включить", "вкл", "on"}:
                settings = replace(settings, any_reactions=True)
            elif flag in {"выключить", "выкл", "off"}:
                settings = replace(settings, any_reactions=False)
            else:
                await ctx.reply("Укажите `!зал любые включить` или `!зал любые выключить`.")
                return
        elif action in {"выключить", "выкл", "off"} and not value:
            settings = replace(settings, channel_id=None)
        else:
            await ctx.reply(_USAGE)
            return
        store.set_starboard_settings(guild.id, settings)
        await ctx.reply(f"✅ {_status(settings)}")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return
        store = self.services.store
        settings = store.starboard_settings(payload.guild_id)
        if (
            settings.channel_id is None
            or settings.channel_id == payload.channel_id
            or not settings.accepts(payload.emoji.name, payload.emoji.id)
            or store.starboard_posted(payload.guild_id, payload.message_id)
        ):
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        source = guild.get_channel(payload.channel_id)
        if not isinstance(source, discord.TextChannel) or self._destination(source, settings) is None:
            return
        try:
            message = await source.fetch_message(payload.message_id)
            if message.author.bot or message.webhook_id is not None:
                return
            count = _reaction_count(message, settings, payload.emoji)
            if count < settings.threshold or settings != store.starboard_settings(guild.id):
                return

            # The channel, permissions or allowlist may have changed during the fetch.
            current = guild.get_channel(payload.channel_id)
            if not isinstance(current, discord.TextChannel):
                return
            destination = self._destination(current, settings)
            if destination is None:
                return
            embed = _highlight(message, _display_emoji(settings, payload.emoji), count)
            if not store.claim_starboard_post(guild.id, message.id):
                return
            try:
                await destination.send(embed=embed, allowed_mentions=discord.AllowedMentions.none(), nonce=message.id)
            except _DELIVERY_ERRORS:
                store.release_starboard_post(guild.id, message.id)
                raise
        except _DELIVERY_ERRORS as exc:
            logger.warning("Starboard guild=%s message=%s: %s", guild.id, payload.message_id, type(exc).__name__)

    def _destination(self, source: discord.TextChannel, settings: StarboardSettings) -> discord.TextChannel | None:
        guild = source.guild
        store = self.services.store
        if settings.channel_id is None or not store.allows(guild.id, settings.channel_id):
            return None
        if not store.allows(guild.id, source.id) or not _public_source(source):
            return None
        destination = guild.get_channel(settings.channel_id)
        if isinstance(destination, discord.TextChannel) and _can_post(destination):
            return destination
        return None


def _status(settings: StarboardSettings) -> str:
    channel = f"<#{settings.channel_id}>" if settings.channel_id else "выключен"
    reaction = "любые" if settings.any_reactions else settings.emoji
    return f"Зал славы: {channel}. Реакция: {reaction}. Порог: {settings.threshold}."


def _can_post(channel: discord.TextChannel) -> bool:
    if channel.guild.me is None:
        return False
    permissions = channel.permissions_for(channel.guild.me)
    return permissions.view_channel and permissions.send_messages and permissions.embed_links


def _public_source(channel: discord.TextChannel) -> bool:
    if channel.is_nsfw():
        return False
    for target in (channel.guild.default_role, channel.guild.me):
        if target is None:
            return False
        permissions = channel.permissions_for(target)
        if not permissions.view_channel or not permissions.read_message_history:
            return False
    # A role or member can be denied access even if @everyone has it.
    return not any(
        overwrite.view_channel is False or overwrite.read_message_history is False
        for overwrite in channel.overwrites.values()
    )


def _reaction_identity(emoji: str | discord.PartialEmoji | discord.Emoji) -> tuple[str | None, int | None]:
    if isinstance(emoji, str):
        return emoji, None
    return emoji.name, emoji.id


def _reaction_count(
    message: discord.Message,
    settings: StarboardSettings,
    added: discord.PartialEmoji,
) -> int:
    added_name, added_id = added.name, added.id
    for reaction in message.reactions:
        name, emoji_id = _reaction_identity(reaction.emoji)
        if settings.any_reactions:
            matches = same_emoji(name, emoji_id, added_name, added_id)
        elif isinstance(reaction.emoji, str):
            matches = settings.matches(reaction.emoji, None)
        else:
            matches = settings.matches(reaction.emoji.name, reaction.emoji.id)
        if matches:
            return reaction.count
    return 0


def _display_emoji(settings: StarboardSettings, added: discord.PartialEmoji) -> str:
    if not settings.any_reactions:
        return settings.emoji
    return str(added) or settings.emoji


def _highlight(message: discord.Message, emoji: str, count: int) -> discord.Embed:
    text = message.content.strip()
    if len(text) > 3800:
        text = text[:3800] + "…"
    embed = discord.Embed(
        title="Перейти к оригиналу ↗",
        url=message.jump_url,
        description=f"{emoji} **{count}** · <#{message.channel.id}>\n\n>>> {text or 'См. оригинал сообщения'}",
        color=0xF1C40F,
        timestamp=message.created_at,
    )
    author = message.author
    embed.set_author(name=f"{author.display_name} (@{author.name})", icon_url=author.display_avatar.url)
    for item in message.attachments:
        if (
            not item.is_spoiler()
            and not item.ephemeral
            and item.content_type in {"image/jpeg", "image/png", "image/gif", "image/webp"}
            and item.url.startswith("https://cdn.discordapp.com/attachments/")
        ):
            embed.set_image(url=item.url)
            break
    return embed
