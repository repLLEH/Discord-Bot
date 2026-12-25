"""Guild event log with a per-type switch stored in the JSON state."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

import discord
from discord.ext import commands

from ebilbot.domain.audit import (
    EVENT_TYPES,
    INITIATOR_AUDIT_ACTIONS,
    KNOWN_EVENT_KEYS,
    clip,
    collection_change_summary,
    event_title,
    guild_update_summary,
    initiator_line,
    is_all_events_word,
    member_update_summary,
    message_edit_summary,
    parse_channel_id,
    parse_user_id,
    place_update_summary,
    resolve_event_key,
    should_log,
    user_is_ignored,
    voice_event_key,
)
from ebilbot.domain.cleanup import looks_like_command
from ebilbot.registry import Feature, registry
from ebilbot.services import Services

logger = logging.getLogger(__name__)

_DELETE_COLOR = 0xED4245
_CREATE_COLOR = 0x57F287
_UPDATE_COLOR = 0xFEE75C
_IMAGE_BYTES = 8 * 1024 * 1024
_IMAGE_COUNT = 4
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")


@registry.feature
class AuditLogFeature(Feature):
    title = "📜 Журнал сервера"
    order = 75

    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        # During deletion bursts keep sending text, without queuing image buffers.
        self._image_slots = asyncio.Semaphore(3)

    @commands.group(
        name="лог",
        aliases=["log"],
        invoke_without_command=True,
        case_insensitive=True,
        brief="подсказка по журналу сервера",
    )
    async def audit_group(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(
            "Используйте `!лог канал`, `!лог сброс`, `!лог включить`, `!лог выключить`, "
            "`!лог исключить`, `!лог вернуть` или `!лог список`"
        )

    @audit_group.command(name="канал", aliases=["channel"], brief="назначить канал журнала (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def audit_channel(self, ctx: commands.Context[Any], *, target: str | None = None) -> None:
        assert ctx.guild is not None
        if target is None:
            channel_id = ctx.channel.id
        else:
            parsed = parse_channel_id(target)
            if parsed is None:
                await ctx.reply(
                    "Укажите канал упоминанием или числовым id. Без аргумента берётся текущий канал"
                )
                return
            channel_id = parsed
        self.services.store.set_audit_channel(ctx.guild.id, channel_id)
        await ctx.reply(f"✅ Журнал сервера будет писаться в <#{channel_id}>")

    @audit_group.command(name="сброс", aliases=["reset"], brief="убрать канал журнала (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def audit_reset(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        self.services.store.set_audit_channel(ctx.guild.id, None)
        await ctx.reply("✅ Канал журнала сброшен. События больше не пишутся, пока канал не назначат снова")

    @audit_group.command(name="включить", aliases=["on"], brief="включить тип события (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def audit_on(self, ctx: commands.Context[Any], *, event_name: str) -> None:
        await self._toggle(ctx, event_name, enabled=True)

    @audit_group.command(name="выключить", aliases=["off"], brief="выключить тип события (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def audit_off(self, ctx: commands.Context[Any], *, event_name: str) -> None:
        await self._toggle(ctx, event_name, enabled=False)

    @audit_group.command(name="исключить", aliases=["ignore"], brief="не писать события пользователя (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def audit_ignore(self, ctx: commands.Context[Any], *, target: str) -> None:
        await self._set_ignored(ctx, target, ignored=True)

    @audit_group.command(name="вернуть", aliases=["unignore"], brief="снова писать события пользователя (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def audit_unignore(self, ctx: commands.Context[Any], *, target: str) -> None:
        await self._set_ignored(ctx, target, ignored=False)

    @audit_group.command(name="список", aliases=["list"], brief="показать канал журнала и типы событий")  # type: ignore[arg-type]
    @commands.guild_only()
    async def audit_list(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        settings = self.services.store.audit_settings(ctx.guild.id)
        if settings.channel_id is None:
            channel_line = "Канал: не задан. Пока канал не задан, события не отправляются."
        else:
            channel_line = f"Канал: <#{settings.channel_id}>"
        if not settings.enabled:
            channel_line += "\nВсе типы выключены."
        if settings.ignored_users:
            ignored = ", ".join(f"<@{user_id}>" for user_id in sorted(settings.ignored_users))
            channel_line += f"\nИсключения: {ignored}"
        else:
            channel_line += "\nИсключения: нет"
        lines = [channel_line, ""]
        for item in EVENT_TYPES:
            mark = "вкл" if item.key in settings.enabled else "выкл"
            lines.append(f"`{item.key}` — {item.title}: {mark}")
        embed = discord.Embed(title="📜 Журнал сервера", description="\n".join(lines), color=0x5865F2)
        await ctx.reply(embed=embed)

    async def _toggle(self, ctx: commands.Context[Any], event_name: str, *, enabled: bool) -> None:
        assert ctx.guild is not None
        if is_all_events_word(event_name):
            self.services.store.set_audit_events(ctx.guild.id, KNOWN_EVENT_KEYS if enabled else ())
            text = "Включены все типы событий" if enabled else "Все типы событий выключены"
        else:
            key = resolve_event_key(event_name)
            if key is None:
                await ctx.reply("Неизвестный тип. Список типов: `!лог список`")
                return
            self.services.store.set_audit_event(ctx.guild.id, key, enabled)
            verb = "включён" if enabled else "выключен"
            text = f"Тип `{key}` ({event_title(key)}) {verb}"
        if self.services.store.audit_settings(ctx.guild.id).channel_id is None:
            text += ". Канал журнала ещё не задан: `!лог канал`"
        await ctx.reply(text)

    async def _set_ignored(self, ctx: commands.Context[Any], target: str, *, ignored: bool) -> None:
        assert ctx.guild is not None
        user_id = parse_user_id(target)
        if user_id is None:
            await ctx.reply("Укажите пользователя упоминанием или числовым id.")
            return
        changed = self.services.store.set_audit_ignored(ctx.guild.id, user_id, ignored)
        if ignored:
            text = (
                f"✅ <@{user_id}> больше не попадает в журнал"
                if changed
                else f"<@{user_id}> уже в исключениях журнала"
            )
        else:
            text = (
                f"✅ События <@{user_id}> снова пишутся в журнал"
                if changed
                else f"<@{user_id}> не было в исключениях журнала"
            )
        await ctx.reply(text)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await self._emit(
            member.guild.id,
            "member_join",
            _person(member),
            actor_id=member.id,
            initiator=member,
            guild=member.guild,
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await self._emit(
            member.guild.id,
            "member_leave",
            _person(member),
            actor_id=member.id,
            initiator=member,
            guild=member.guild,
            target_id=member.id,
        )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        summary = member_update_summary(
            before.nick,
            after.nick,
            _role_names(before),
            _role_names(after),
        )
        if summary is None:
            return
        await self._emit(
            after.guild.id,
            "member_update",
            f"{_person(after)}\n{summary}",
            actor_id=after.id,
            initiator=after,
            guild=after.guild,
            target_id=after.id,
        )

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.abc.User) -> None:
        await self._emit(
            guild.id,
            "member_ban",
            _person(user),
            actor_id=user.id,
            guild=guild,
            target_id=user.id,
        )

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.abc.User) -> None:
        await self._emit(
            guild.id,
            "member_unban",
            _person(user),
            actor_id=user.id,
            guild=guild,
            target_id=user.id,
        )

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if payload.guild_id is None:
            return
        cached = payload.cached_message
        content = cached.content if cached is not None else None
        if self._is_command_delete(getattr(payload, "message_id", 0), content):
            return
        shown = clip(content) if content else "—"
        author = _person(cached.author) if cached is not None else "не в кэше"
        text = f"Канал: <#{payload.channel_id}>\nАвтор: {author}\nТекст: {shown}"
        guild = self.bot.get_guild(payload.guild_id)
        await self._emit(
            payload.guild_id,
            "message_delete",
            text,
            source_channel_ids=(payload.channel_id,),
            actor_id=_user_id(cached.author) if cached is not None else None,
            attachments=getattr(cached, "attachments", ()),
            initiator=None if cached is None else cached.author,
            guild=guild,
            target_id=_user_id(cached.author) if cached is not None else None,
            channel_id=payload.channel_id,
        )

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        if payload.guild_id is None:
            return
        before = payload.cached_message.content if payload.cached_message is not None else None
        raw_after = payload.data.get("content") if isinstance(payload.data, dict) else None
        after = raw_after if isinstance(raw_after, str) else before
        summary = message_edit_summary(before, after)
        if summary is None:
            return
        author = _person(payload.cached_message.author) if payload.cached_message is not None else "не в кэше"
        text = f"Канал: <#{payload.channel_id}>\nАвтор: {author}\n{summary}"
        cached_author = payload.cached_message.author if payload.cached_message is not None else None
        await self._emit(
            payload.guild_id,
            "message_edit",
            text,
            source_channel_ids=(payload.channel_id,),
            actor_id=_user_id(cached_author),
            initiator=cached_author,
            guild=self.bot.get_guild(payload.guild_id),
        )

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        if payload.guild_id is None:
            return
        cached_messages = getattr(payload, "cached_messages", ())
        if cached_messages and all(
            self._is_command_delete(getattr(item, "id", 0), getattr(item, "content", None))
            for item in cached_messages
        ):
            return
        text = f"Канал: <#{payload.channel_id}>\nУдалено сообщений: {len(payload.message_ids)}"
        await self._emit(
            payload.guild_id,
            "message_bulk_delete",
            text,
            source_channel_ids=(payload.channel_id,),
            guild=self.bot.get_guild(payload.guild_id),
            channel_id=payload.channel_id,
            count=len(payload.message_ids),
        )

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        await self._emit(
            channel.guild.id,
            "channel_create",
            _place(channel),
            guild=channel.guild,
            target_id=channel.id,
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        await self._emit(
            channel.guild.id,
            "channel_delete",
            _place(channel),
            source_channel_ids=_related_channel_ids(channel),
            guild=channel.guild,
            target_id=channel.id,
        )

    @commands.Cog.listener()
    async def on_guild_channel_update(
        self,
        before: discord.abc.GuildChannel,
        after: discord.abc.GuildChannel,
    ) -> None:
        extra = _fields_changed(before, after, ("topic", "position", "nsfw", "slowmode_delay", "bitrate", "user_limit"))
        summary = place_update_summary(before.name, after.name, extra)
        await self._emit(
            after.guild.id,
            "channel_update",
            f"{_place(after)}\n{summary}",
            source_channel_ids=_related_channel_ids(after),
            guild=after.guild,
            target_id=after.id,
        )

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread) -> None:
        await self._emit(
            thread.guild.id,
            "thread_create",
            _place(thread),
            source_channel_ids=_related_channel_ids(thread),
            guild=thread.guild,
            target_id=thread.id,
        )

    @commands.Cog.listener()
    async def on_thread_delete(self, thread: discord.Thread) -> None:
        await self._emit(
            thread.guild.id,
            "thread_delete",
            _place(thread),
            source_channel_ids=_related_channel_ids(thread),
            guild=thread.guild,
            target_id=thread.id,
        )

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread) -> None:
        extra = _fields_changed(before, after, ("archived", "locked", "slowmode_delay"))
        summary = place_update_summary(before.name, after.name, extra)
        await self._emit(
            after.guild.id,
            "thread_update",
            f"{_place(after)}\n{summary}",
            source_channel_ids=_related_channel_ids(after),
            guild=after.guild,
            target_id=after.id,
        )

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        await self._emit(role.guild.id, "role_create", _role_line(role), guild=role.guild, target_id=role.id)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        await self._emit(role.guild.id, "role_delete", _role_line(role), guild=role.guild, target_id=role.id)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        extra = _fields_changed(before, after, ("colour", "hoist", "mentionable", "permissions"))
        summary = place_update_summary(before.name, after.name, extra)
        await self._emit(
            after.guild.id,
            "role_update",
            f"{_role_line(after)}\n{summary}",
            guild=after.guild,
            target_id=after.id,
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        before_id = before.channel.id if before.channel is not None else None
        after_id = after.channel.id if after.channel is not None else None
        key = voice_event_key(before_id, after_id)
        if key is None:
            return
        if key == "voice_join":
            text = f"{_person(member)} зашёл в {_channel_name(after.channel)}"
        elif key == "voice_leave":
            text = f"{_person(member)} вышел из {_channel_name(before.channel)}"
        else:
            text = f"{_person(member)}: {_channel_name(before.channel)} → {_channel_name(after.channel)}"
        await self._emit(
            member.guild.id,
            key,
            text,
            actor_id=member.id,
            initiator=member,
            guild=member.guild,
            target_id=member.id,
        )

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild) -> None:
        summary = guild_update_summary(
            before.name,
            after.name,
            icon_changed=before.icon != after.icon,
            description_changed=before.description != after.description,
        )
        await self._emit(after.id, "guild_update", summary, guild=after, target_id=after.id)

    @commands.Cog.listener()
    async def on_guild_emojis_update(
        self,
        guild: discord.Guild,
        before: Sequence[discord.Emoji],
        after: Sequence[discord.Emoji],
    ) -> None:
        summary = collection_change_summary(
            [(item.id, item.name) for item in before],
            [(item.id, item.name) for item in after],
        )
        if summary is None:
            return
        await self._emit(guild.id, "emoji_update", f"Эмодзи\n{summary}", guild=guild)

    @commands.Cog.listener()
    async def on_guild_stickers_update(
        self,
        guild: discord.Guild,
        before: Sequence[discord.GuildSticker],
        after: Sequence[discord.GuildSticker],
    ) -> None:
        summary = collection_change_summary(
            [(item.id, item.name) for item in before],
            [(item.id, item.name) for item in after],
        )
        if summary is None:
            return
        await self._emit(guild.id, "emoji_update", f"Стикеры\n{summary}", guild=guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        await self._emit_invite(invite, "invite_create")

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        await self._emit_invite(invite, "invite_delete")

    async def _emit_invite(self, invite: discord.Invite, key: str) -> None:
        guild = invite.guild
        if guild is None:
            return
        channel = invite.channel
        channel_id = getattr(channel, "id", None)
        mention = getattr(channel, "mention", None)
        if not isinstance(mention, str) and isinstance(channel_id, int):
            mention = f"<#{channel_id}>"
        source = (channel_id,) if isinstance(channel_id, int) else ()
        inviter_id = _user_id(invite.inviter)
        await self._emit(
            guild.id,
            key,
            f"Код: `{invite.code}`\nКанал: {mention or '—'}",
            source_channel_ids=source,
            actor_id=inviter_id,
            initiator=invite.inviter,
            guild=guild,
        )

    async def _emit(
        self,
        guild_id: int | None,
        key: str,
        description: str,
        *,
        source_channel_ids: tuple[int, ...] = (),
        actor_id: int | None = None,
        attachments: Sequence[discord.Attachment] = (),
        initiator: object | None = None,
        guild: object | None = None,
        target_id: int | None = None,
        channel_id: int | None = None,
        count: int | None = None,
    ) -> None:
        if guild_id is None:
            return
        settings = self.services.store.audit_settings(guild_id)
        if settings.channel_id is None or not should_log(settings.enabled, key):
            return
        if user_is_ignored(settings.ignored_users, actor_id):
            return
        if settings.channel_id in source_channel_ids:
            return
        found = await self._lookup_initiator(
            guild,
            key,
            target_id=target_id,
            channel_id=channel_id,
            count=count,
        )
        if found is not None:
            initiator = found
        initiator_id = _user_id(initiator)
        if user_is_ignored(settings.ignored_users, initiator_id):
            return
        description = f"{description.strip()}\n{initiator_line(_person(initiator) if initiator is not None else None)}"
        channel = self.bot.get_channel(settings.channel_id)
        send = getattr(channel, "send", None)
        guild = getattr(channel, "guild", None)
        if not callable(send) or guild is None or guild.id != guild_id:
            logger.info("Audit channel %s is not sendable for guild %s", settings.channel_id, guild_id)
            return
        text = description.strip()
        if len(text) > 4000:
            text = text[:3999] + "…"
        embed = discord.Embed(title=event_title(key), description=text, color=_color(key))
        if attachments and not self._image_slots.locked():
            async with self._image_slots:
                files: list[discord.File] = []
                try:
                    files = await _cached_images(attachments)
                    if files and settings == self.services.store.audit_settings(guild_id):
                        await send(embed=embed, files=files)
                        return
                except Exception as exc:
                    # Keep the text even when the bot lacks Attach Files. Never log signed URLs.
                    logger.warning("Audit images guild=%s failed: %s", guild_id, type(exc).__name__)
                finally:
                    for file in files:
                        file.close()
                        file.fp.close()  # discord.File does not own the BytesIO from to_file.
                if settings != self.services.store.audit_settings(guild_id):
                    return
        try:
            await send(embed=embed)
        except Exception as exc:
            logger.error("Audit log guild=%s event=%s failed: %s", guild_id, key, type(exc).__name__)

    def _is_command_delete(self, message_id: int, content: str | None) -> bool:
        cleanup = self.bot.get_cog("CommandCleanupFeature")
        checker = getattr(cleanup, "is_command_message", None)
        if callable(checker) and checker(message_id, content):
            return True
        if content is None:
            return False
        return looks_like_command(content, self.services.settings.command_prefix)

    async def _lookup_initiator(
        self,
        guild: object | None,
        key: str,
        *,
        target_id: int | None,
        channel_id: int | None,
        count: int | None,
    ) -> object | None:
        action_name = INITIATOR_AUDIT_ACTIONS.get(key)
        action = None if action_name is None else getattr(discord.AuditLogAction, action_name, None)
        logs = getattr(guild, "audit_logs", None)
        if action is None or not callable(logs):
            return None
        try:
            async for entry in logs(limit=8, action=action):
                if _audit_entry_matches(entry, target_id=target_id, channel_id=channel_id, count=count):
                    return getattr(entry, "user", None)
        except Exception as exc:
            logger.info("Audit initiator lookup failed: %s", type(exc).__name__)
        return None


async def _cached_images(attachments: Sequence[discord.Attachment]) -> list[discord.File]:
    files: list[discord.File] = []
    remaining = _IMAGE_BYTES
    try:
        async with asyncio.timeout(5):
            for attachment in attachments:
                if len(files) >= _IMAGE_COUNT:
                    break
                if not 0 < attachment.size <= remaining:
                    continue
                mime = attachment.content_type
                if mime and mime.lower() not in _IMAGE_TYPES:
                    continue
                if not mime and not attachment.filename.lower().endswith(_IMAGE_SUFFIXES):
                    continue
                try:
                    file = await attachment.to_file(use_cached=True)
                except Exception:
                    # Discord's proxy may already have expired this attachment.
                    continue
                if attachment.filename.startswith("SPOILER_"):
                    file.spoiler = True
                files.append(file)
                remaining -= attachment.size
    except TimeoutError:
        pass
    return files


def _color(key: str) -> int:
    if key.endswith("_delete") or key in {"member_ban", "member_leave", "voice_leave"}:
        return _DELETE_COLOR
    if key.endswith("_create") or key in {"member_join", "member_unban", "voice_join"}:
        return _CREATE_COLOR
    return _UPDATE_COLOR


def _user_id(user: object) -> int | None:
    ident = getattr(user, "id", None)
    return ident if isinstance(ident, int) else None


def _person(user: object) -> str:
    mention = getattr(user, "mention", None)
    ident = getattr(user, "id", None)
    name = str(user)
    if isinstance(mention, str) and isinstance(ident, int):
        return f"{mention} ({name}, `{ident}`)"
    if isinstance(ident, int):
        return f"{name} (`{ident}`)"
    return name


def _role_names(member: discord.Member) -> list[str]:
    return [role.name for role in member.roles if role.name != "@everyone"]


def _place(channel: object) -> str:
    name = getattr(channel, "name", None) or "канал"
    mention = getattr(channel, "mention", None)
    ident = getattr(channel, "id", None)
    if isinstance(mention, str):
        return f"{mention} ({name})"
    if isinstance(ident, int):
        return f"<#{ident}> ({name})"
    return str(name)


def _role_line(role: discord.Role) -> str:
    return f"{role.mention} ({role.name})"


def _channel_name(channel: object | None) -> str:
    if channel is None:
        return "—"
    name = getattr(channel, "name", None)
    return str(name) if name else "—"


def _related_channel_ids(channel: object) -> tuple[int, ...]:
    found: list[int] = []
    own_id = getattr(channel, "id", None)
    if isinstance(own_id, int):
        found.append(own_id)
    parent_id = getattr(channel, "parent_id", None)
    if isinstance(parent_id, int):
        found.append(parent_id)
    return tuple(found)


def _audit_entry_matches(
    entry: object,
    *,
    target_id: int | None,
    channel_id: int | None,
    count: int | None,
) -> bool:
    if target_id is not None:
        found = _user_id(getattr(entry, "target", None))
        if found is not None and found != target_id:
            return False
    extra = getattr(entry, "extra", None)
    extra_channel = getattr(getattr(extra, "channel", None), "id", None)
    if channel_id is not None and isinstance(extra_channel, int) and extra_channel != channel_id:
        return False
    extra_count = getattr(extra, "count", None)
    if count is not None and isinstance(extra_count, int) and extra_count != count:
        return False
    return True


def _fields_changed(before: object, after: object, fields: tuple[str, ...]) -> bool:
    for field in fields:
        if getattr(before, field, None) != getattr(after, field, None):
            return True
    return False
