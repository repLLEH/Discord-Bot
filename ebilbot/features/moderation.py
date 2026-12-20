"""Administrator-only ID bans and a confirmed, single-member AFK kick."""

from __future__ import annotations

import random
import re
import time
from typing import Any

import discord
from discord.ext import commands

from ebilbot.access import has_staff_permissions
from ebilbot.command_guard import guard_interaction
from ebilbot.domain.audit import clip
from ebilbot.registry import Feature, registry
from ebilbot.store import StateStore

_CONFIRM_SECONDS = 30
_UNKNOWN_MEMBER = 10007
_PROTECTED = "Нельзя выбрать себя, владельца, бота, модератора или участника с равной или более высокой ролью."


def _access_error(guild: discord.Guild, requester_id: int, *, ban: bool) -> str | None:
    requester = guild.get_member(requester_id)
    if requester is None or requester.bot or not requester.guild_permissions.administrator:
        return "Только администратор сервера может выполнить эту команду."
    me = guild.me
    if me is None:
        return "Не удалось проверить мои права на сервере."
    if ban and not me.guild_permissions.ban_members:
        return "Мне нужно право «Банить участников»."
    if not ban and not me.guild_permissions.kick_members:
        return "Мне нужно право «Выгонять участников»."
    return None


def _eligible(guild: discord.Guild, requester_id: int, member: discord.Member) -> bool:
    requester = guild.get_member(requester_id)
    if requester is None or member.bot or member.id in (guild.owner_id, requester_id, guild.me.id):
        return False
    if has_staff_permissions(member.guild_permissions):
        return False
    return member.top_role < guild.me.top_role and (
        requester_id == guild.owner_id or member.top_role < requester.top_role
    )


def _in_afk(member: discord.Member, afk_id: int) -> bool:
    voice = member.voice
    return voice is not None and voice.channel is not None and voice.channel.id == afk_id


@registry.feature
class ModerationFeature(Feature):
    title = "🛡️ Администрирование"
    order = 72

    @commands.command(name="бан", aliases=["ban"], brief="бан по ID [причина] (админ)")
    @commands.guild_only()
    @commands.has_guild_permissions(administrator=True)
    async def ban(self, ctx: commands.Context[Any], target: str, *, reason: str = "") -> None:
        guild = ctx.guild
        assert guild is not None
        requester_id = ctx.author.id
        error = _access_error(guild, requester_id, ban=True)
        if error:
            await ctx.reply(error)
            return
        if not re.fullmatch(r"[1-9][0-9]{0,19}", target) or int(target) >= 2**64:
            await ctx.reply("Укажите числовой ID пользователя: `!бан <ID> [причина]`.")
            return
        user_id = int(target)
        if user_id in (requester_id, guild.owner_id, guild.me.id):
            await ctx.reply(_PROTECTED)
            return
        try:
            result = await self._ban(guild, requester_id, user_id, reason)
        except discord.NotFound:
            result = "Не удалось найти пользователя или сервер. Проверьте ID."
        except discord.Forbidden:
            result = "Discord отклонил бан. Проверьте права и порядок ролей."
        except discord.HTTPException:
            result = "Discord не подтвердил бан. Проверьте список банов."
        await ctx.reply(result)

    async def _ban(self, guild: discord.Guild, requester_id: int, user_id: int, reason: str) -> str:
        target: discord.Member | discord.User
        member: discord.Member | None
        try:
            member = await guild.fetch_member(user_id)
            target = member
        except discord.NotFound as exc:
            # Only Discord's explicit Unknown Member permits a non-member ban.
            if exc.code != _UNKNOWN_MEMBER:
                raise
            member = None
            target = await self.bot.fetch_user(user_id)

        error = _access_error(guild, requester_id, ban=True)
        if error:
            return error
        cached = guild.get_member(user_id)
        if target.bot or any(m is not None and not _eligible(guild, requester_id, m) for m in (member, cached)):
            return _PROTECTED
        audit_reason = clip(f"Администратор {requester_id}: {reason.strip() or 'без причины'}", 512)
        await guild.ban(target, reason=audit_reason, delete_message_seconds=0)
        return f"✅ Пользователь `{user_id}` забанен. История сообщений сохранена."

    @commands.command(
        name="кик_афк", aliases=["kick_afk"], ignore_extra=False,
        brief="случайный кик из AFK с подтверждением (админ)",
    )
    @commands.guild_only()
    @commands.has_guild_permissions(administrator=True)
    async def kick_afk(self, ctx: commands.Context[Any]) -> None:
        guild = ctx.guild
        assert guild is not None
        requester_id = ctx.author.id
        error = _access_error(guild, requester_id, ban=False)
        if error:
            await ctx.reply(error)
            return
        afk = guild.afk_channel
        if afk is None:
            await ctx.reply("Сначала назначьте голосовой AFK-канал в настройках сервера.")
            return
        candidates = [
            member for member in afk.members
            if _in_afk(member, afk.id) and _eligible(guild, requester_id, member)
        ]
        if not candidates:
            await ctx.reply("В AFK-канале нет подходящих участников.")
            return
        chosen = random.choice(candidates)
        view = _KickConfirmation(self.services.store, guild.id, ctx.channel.id, requester_id, afk.id, chosen.id)
        view.message = await ctx.reply(
            f"Исключить **с сервера** <@{chosen.id}> (ID `{chosen.id}`) из AFK-канала <#{afk.id}>?\n"
            f"Подтвердить может только автор команды в течение {_CONFIRM_SECONDS} с.",
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )


class _KickConfirmation(discord.ui.View):
    def __init__(
        self, store: StateStore, guild_id: int, channel_id: int, requester_id: int, afk_id: int, target_id: int,
    ) -> None:
        super().__init__(timeout=_CONFIRM_SECONDS)
        self.store = store
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.requester_id = requester_id
        self.afk_id = afk_id
        self.target_id = target_id
        self.deadline = time.monotonic() + _CONFIRM_SECONDS
        self.message: discord.Message | None = None

    async def on_timeout(self) -> None:
        self.stop()
        if self.message is not None:
            try:
                await self.message.edit(content="Время подтверждения истекло. Кик отменён.", view=None)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Исключить с сервера", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction[Any], button: discord.ui.Button[Any]) -> None:
        await self._finish(interaction, True)

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction[Any], button: discord.ui.Button[Any]) -> None:
        await self._finish(interaction, False)

    @guard_interaction
    async def _finish(self, interaction: discord.Interaction[Any], confirm: bool) -> None:
        guild = interaction.guild
        if (
            guild is None or guild.id != self.guild_id or interaction.channel_id != self.channel_id
            or interaction.user.id != self.requester_id
        ):
            await interaction.response.send_message("Это подтверждение для автора команды.", ephemeral=True)
            return
        if self.is_finished() or time.monotonic() >= self.deadline:
            await interaction.response.send_message("Это подтверждение устарело.", ephemeral=True)
            return
        self.stop()  # Consume the choice before any await, even on double-click.
        await interaction.response.defer()
        result = "Кик отменён."
        if confirm and not interaction.permissions.administrator:
            result = "Для подтверждения нужны права администратора. Кик отменён."
        elif confirm:
            try:
                result = await self._kick(guild)
            except discord.NotFound:
                result = "Участник уже вышел с сервера или из голосового канала. Кик отменён."
            except discord.Forbidden:
                result = "Discord отказал в доступе. Проверьте права и порядок ролей."
            except discord.HTTPException:
                result = "Discord не подтвердил исключение. Проверьте список участников."
        await interaction.edit_original_response(content=result, view=None)

    async def _kick(self, guild: discord.Guild) -> str:
        target = await guild.fetch_member(self.target_id)
        # fetch_voice was added in discord.py 2.5. Also check the live gateway
        # state immediately before the kick (the only source on 2.4).
        fetch_voice = getattr(target, "fetch_voice", None)
        if fetch_voice is not None:
            voice = await fetch_voice()
            if voice.channel is None or voice.channel.id != self.afk_id:
                return "Участник покинул AFK-канал. Кик отменён."
        error = _access_error(guild, self.requester_id, ban=False)
        if error:
            return error
        if not self.store.allows(guild.id, self.channel_id):
            return "Команды в этом канале больше не разрешены. Кик отменён."
        afk = guild.afk_channel
        if (
            afk is None or afk.id != self.afk_id or not _in_afk(target, self.afk_id)
            or not any(member.id == self.target_id for member in afk.members)
        ):
            return "AFK-канал изменился или участник вышел из него. Кик отменён."
        current = guild.get_member(self.target_id)
        if current is None or not all(_eligible(guild, self.requester_id, m) for m in (target, current)):
            return _PROTECTED
        await guild.kick(target, reason=f"AFK: исключение подтвердил администратор {self.requester_id}")
        return f"✅ Участник `{self.target_id}` исключён с сервера."
