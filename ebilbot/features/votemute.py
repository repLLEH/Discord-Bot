"""Guild-only, short-lived community votes for a Discord timeout."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from ebilbot.access import has_staff_permissions
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

logger = logging.getLogger(__name__)

VOTES_REQUIRED = 5
VOTE_SECONDS = 120
MUTE_DURATION = timedelta(minutes=10)
STAFF_WINDOW = timedelta(minutes=5)
START_COOLDOWN = 300
CHECK_SECONDS = 15
NO_MENTIONS = discord.AllowedMentions.none()
Channel = discord.TextChannel | discord.Thread

STAFF_ACTIVE = "В чате активен модератор. Обратитесь к нему."
CHECK_FAILED = "Не удалось проверить участников или историю канала. Голосование отменено."
EXPIRED = "Время вышло. Голосов недостаточно."


def _staff(member: discord.Member, channel: Channel) -> bool:
    return (
        member.id == channel.guild.owner_id
        or has_staff_permissions(member.guild_permissions)
        or has_staff_permissions(channel.permissions_for(member))
    )


def _can_write(member: discord.Member, channel: Channel) -> bool:
    perms = channel.permissions_for(member)
    send = perms.send_messages_in_threads if isinstance(channel, discord.Thread) else perms.send_messages
    return perms.view_channel and send and not member.is_timed_out()


def _target_error(channel: Channel, target: discord.Member) -> str | None:
    me = channel.guild.me
    if me is None or not me.guild_permissions.moderate_members:
        return "Боту нужно право выдавать таймауты."
    if not _can_write(me, channel) or not channel.permissions_for(me).read_message_history:
        return "Боту нужны права видеть канал, читать историю и отправлять сообщения."
    if target.bot or _staff(target, channel) or target.top_role >= me.top_role:
        return "Нельзя голосовать против ботов, администрации и участников с ролью не ниже роли бота."
    if target.is_timed_out():
        return "У участника уже есть таймаут."
    if not channel.permissions_for(target).view_channel:
        return "Участник не видит этот канал."
    return None


async def _history_error(channel: Channel, app_permissions: discord.Permissions) -> str | None:
    # Discord can return an empty page instead of an error if read access was revoked.
    if not app_permissions.view_channel or not app_permissions.read_message_history:
        return CHECK_FAILED
    after = discord.utils.utcnow() - STAFF_WINDOW
    checked: set[int] = set()
    # Check the whole window, not just one page. Abort if the scan can't keep up.
    async with asyncio.timeout(CHECK_SECONDS):
        async for message in channel.history(after=after, limit=None):
            author = message.author
            if author.bot or author.id in checked:
                continue
            member = channel.guild.get_member(author.id) or await channel.guild.fetch_member(author.id)
            if _staff(member, channel):
                return STAFF_ACTIVE
            checked.add(author.id)
    return None


@registry.feature
class VoteMuteFeature(Feature):
    title = "⚖️ Народный суд"

    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        self.active: dict[int, VoteMuteView] = {}
        self._next_start: dict[int, float] = {}

    def help_lines(self) -> list[str]:
        return ["`/votemute @участник` — таймаут за спам без модератора: 5 голосов за 2 минуты"]

    async def cog_unload(self) -> None:
        for view in list(self.active.values()):
            view.close()

    @app_commands.command(name="votemute", description="Народный суд: проголосовать за таймаут за спам")
    @app_commands.guild_only()
    @app_commands.describe(user="Участник, который спамит в этом канале")
    async def votemute(self, interaction: discord.Interaction[Any], user: discord.Member) -> None:
        guild, channel, author = interaction.guild, interaction.channel, interaction.user
        if guild is None or not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message("Нужен текстовый канал сервера.", ephemeral=True)
            return
        error: str | None
        if not self.services.store.allows(guild.id, channel.id):
            error = "Команды в этом канале отключены."
        elif not isinstance(author, discord.Member) or author.bot or not _can_write(author, channel):
            error = "Голосовать могут только участники, которые могут писать в этот канал."
        elif author.id == user.id:
            error = "Нельзя открыть голосование против себя."
        elif _staff(author, channel):
            error = STAFF_ACTIVE
        elif guild.id in self.active:
            error = "На сервере уже идёт голосование."
        elif asyncio.get_running_loop().time() < self._next_start.get(guild.id, 0):
            error = "Слишком часто. Попробуйте запустить голосование позже."
        else:
            error = _target_error(channel, user)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        # Reserve the whole guild before yielding, including while history is loading.
        view = VoteMuteView(self, channel, user.id)
        self.active[guild.id] = view
        self._next_start[guild.id] = asyncio.get_running_loop().time() + CHECK_SECONDS
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                error = await _history_error(channel, interaction.app_permissions)
                if not error and self.services.store.allows(guild.id, channel.id) and not view.is_finished():
                    await view.publish()
                    self._next_start[guild.id] = asyncio.get_running_loop().time() + START_COOLDOWN
                elif not error:
                    error = CHECK_FAILED
            except Exception as exc:
                logger.warning("Vote start failed guild=%s: %s", guild.id, type(exc).__name__)
                error = CHECK_FAILED
        finally:
            if view.message is None:
                view.close()
        await interaction.edit_original_response(
            content=error or "Голосование открыто. Нажмите «За», чтобы проголосовать."
        )


class VoteMuteView(discord.ui.View):
    def __init__(self, feature: VoteMuteFeature, channel: Channel, target_id: int) -> None:
        # A normal View timeout restarts on every click, including duplicate votes.
        super().__init__(timeout=None)
        self.feature = feature
        self.channel = channel
        self.target_id = target_id
        self.voters: set[int] = set()
        self.message: discord.Message | None = None
        self.deadline = 0.0
        self._expiry: asyncio.TimerHandle | None = None
        self._edits = asyncio.Lock()

    async def publish(self) -> None:
        loop = asyncio.get_running_loop()
        self.deadline = loop.time() + VOTE_SECONDS
        self.ends_at = int(discord.utils.utcnow().timestamp()) + VOTE_SECONDS
        self.message = await self.channel.send(self._text(), view=self, allowed_mentions=NO_MENTIONS)
        self._expiry = loop.call_at(self.deadline, lambda: asyncio.create_task(self.on_timeout()))

    def close(self) -> None:
        self.stop()
        if self._expiry:
            self._expiry.cancel()
        guild_id = self.channel.guild.id
        if self.feature.active.get(guild_id) is self:
            del self.feature.active[guild_id]

    def _text(self, result: str | None = None) -> str:
        status = result or f"Конец голосования <t:{self.ends_at}:R>. Нажмите «За»."
        return (
            f"⚖️ **Народный суд** · <@{self.target_id}> · таймаут за спам на 10 минут\n"
            f"За: **{len(self.voters)}/{VOTES_REQUIRED}** · {status}"
        )

    async def _update(self, result: str | None = None) -> None:
        async with self._edits:
            if self.message is None or (result is None and self.is_finished()):
                return
            try:
                if result is None:
                    await self.message.edit(content=self._text(), allowed_mentions=NO_MENTIONS)
                else:
                    await self.message.edit(content=self._text(result), view=None, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException as exc:
                logger.warning("Vote edit failed message=%s: %s", self.message.id, type(exc).__name__)

    async def on_timeout(self) -> None:
        if not self.is_finished():
            self.close()
            await self._update(EXPIRED)

    @discord.ui.button(label="За", style=discord.ButtonStyle.success)
    async def vote(self, interaction: discord.Interaction[Any], button: discord.ui.Button[Any]) -> None:
        guild = self.channel.guild
        member = interaction.user
        if self.is_finished() or asyncio.get_running_loop().time() >= self.deadline:
            error = "Голосование завершено."
        elif interaction.guild_id != guild.id or interaction.channel_id != self.channel.id:
            error = "Это голосование из другого канала."
        elif not self.feature.services.store.allows(guild.id, self.channel.id):
            error = "Команды в этом канале отключены."
        elif not isinstance(member, discord.Member) or member.bot or not _can_write(member, self.channel):
            error = "Голосовать могут только участники, которые могут писать в этот канал."
        elif member.id == self.target_id:
            error = "Нельзя голосовать против себя."
        elif member.id in self.voters:
            error = "Ваш голос уже учтён."
        else:
            staff_active = _staff(member, self.channel)
            error = None
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        # Claim the deciding vote before any await; simultaneous clicks cannot act twice.
        if not staff_active:
            self.voters.add(member.id)
        deciding = staff_active or len(self.voters) == VOTES_REQUIRED
        if deciding:
            self.stop()
        try:
            try:
                await interaction.response.defer()
            except discord.HTTPException:
                logger.info("Could not acknowledge vote guild=%s", guild.id)
            if not deciding:
                await self._update()
                return
            result = STAFF_ACTIVE if staff_active else await self._apply(interaction.app_permissions)
        finally:
            if deciding:
                self.close()
        await self._update(result)

    async def _apply(self, app_permissions: discord.Permissions) -> str:
        guild = self.channel.guild
        try:
            error = await _history_error(self.channel, app_permissions)
            if error:
                return error
            target = await guild.fetch_member(self.target_id)
            error = _target_error(self.channel, target)
            if error:
                return error
            if self.feature.active.get(guild.id) is not self:
                return CHECK_FAILED
            if not self.feature.services.store.allows(guild.id, self.channel.id):
                return "Команды в этом канале отключены."
        except Exception as exc:
            logger.warning("Vote checks failed guild=%s: %s", guild.id, type(exc).__name__)
            return CHECK_FAILED
        try:
            await target.timeout(MUTE_DURATION, reason=f"Народный суд: 5 голосов за таймаут, канал {self.channel.id}")
        except Exception as exc:
            logger.warning("Vote timeout failed guild=%s target=%s: %s", guild.id, target.id, type(exc).__name__)
            return "Не удалось выдать таймаут. Обратитесь к модератору."
        return "Участнику выдан таймаут на 10 минут."
