"""Per-guild allowlist of channels the bot answers in."""

from typing import Any

import discord
from discord.ext import commands

from ebilbot.domain.audit import parse_channel_id
from ebilbot.registry import registry, Feature
from ebilbot.store import DEFAULT_CLEANUP_SECONDS


@registry.feature
class ChannelFeature(Feature):
    title = "⚙️ Управление каналами (только администраторы)"
    order = 70

    @commands.group(
        name="канал",
        aliases=["channel"],
        invoke_without_command=True,
        case_insensitive=True,
        brief="подсказка по разрешённым каналам",
    )
    async def channel_group(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(
            "Используйте `!канал добавить`, `!канал удалить`, `!канал список`, `!канал сброс`, "
            "`!канал система`, `!канал радио` или `!канал очистка`"
        )

    @channel_group.command(name="добавить", aliases=["add"], brief="разрешить бота в этом канале (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def channel_add(self, ctx: commands.Context[Any]) -> None:
        guild_id, channel_id, mention = _here(ctx)
        if self.services.store.add_channel(guild_id, channel_id):
            await ctx.reply(f"✅ Канал {mention} добавлен в список разрешенных")
            return
        await ctx.reply(f"❌ Канал {mention} уже в списке разрешенных")

    @channel_group.command(name="удалить", aliases=["remove"], brief="убрать этот канал из списка (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def channel_remove(self, ctx: commands.Context[Any]) -> None:
        guild_id, channel_id, mention = _here(ctx)
        if self.services.store.remove_channel(guild_id, channel_id):
            await ctx.reply(f"✅ Канал {mention} удален из списка разрешенных")
            return
        await ctx.reply(f"❌ Канал {mention} не найден в списке разрешенных")

    @channel_group.command(name="список", aliases=["list"], brief="показать разрешённые каналы")  # type: ignore[arg-type]
    @commands.guild_only()
    async def channel_list(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        allowed = self.services.store.allowed_channels(ctx.guild.id)
        if not allowed:
            await ctx.reply("📋 Все каналы разрешены (список пуст)")
            return
        lines: list[str] = []
        for channel_id in allowed:
            channel = ctx.guild.get_channel(channel_id)
            mention = getattr(channel, "mention", None) if channel is not None else None
            lines.append(mention or f"Удаленный канал (ID: {channel_id})")
        embed = discord.Embed(title="📋 Разрешенные каналы", description="\n".join(lines), color=0x00FF00)
        await ctx.reply(embed=embed)

    @channel_group.command(name="сброс", aliases=["reset"], brief="снова отвечать во всех каналах (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def channel_reset(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        self.services.store.reset_channels(ctx.guild.id)
        await ctx.reply("✅ Список разрешенных каналов очищен. Бот теперь работает во всех каналах")

    @channel_group.command(name="система", aliases=["system"], brief="канал системных сообщений (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def channel_system(self, ctx: commands.Context[Any], *, target: str | None = None) -> None:
        await self._set_named_channel(ctx, target, kind="system")

    @channel_group.command(name="радио", aliases=["radio"], brief="канал команд радио (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def channel_radio(self, ctx: commands.Context[Any], *, target: str | None = None) -> None:
        await self._set_named_channel(ctx, target, kind="radio")

    @channel_group.command(name="очистка", aliases=["cleanup"], brief="удалять ответы бота в каналах (администраторы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def channel_cleanup(self, ctx: commands.Context[Any], *, target: str | None = None) -> None:
        assert ctx.guild is not None
        store = self.services.store
        word = (target or "").strip().casefold()
        if not word:
            current = store.cleanup_settings(ctx.guild.id)
            if current.enabled:
                await ctx.reply(f"Очистка включена: ответы бота удаляются через {current.seconds} с.")
            else:
                await ctx.reply("Очистка выключена. Ответы бота остаются в каналах.")
            return
        if word in {"выключить", "off", "выкл"}:
            store.set_cleanup(ctx.guild.id, enabled=False)
            await ctx.reply("Очистка выключена.")
            return
        if word in {"включить", "on", "вкл"}:
            store.set_cleanup(ctx.guild.id, enabled=True)
            seconds = store.cleanup_settings(ctx.guild.id).seconds
            await ctx.reply(f"Очистка включена: ответы бота удаляются через {seconds} с.")
            return
        if word.isdigit() and int(word) > 0:
            store.set_cleanup(ctx.guild.id, enabled=True, seconds=int(word))
            await ctx.reply(f"Очистка включена: ответы бота удаляются через {int(word)} с.")
            return
        await ctx.reply(
            "Укажите `включить`, `выключить` или число секунд. "
            f"По умолчанию {DEFAULT_CLEANUP_SECONDS}."
        )

    async def _set_named_channel(self, ctx: commands.Context[Any], target: str | None, *, kind: str) -> None:
        assert ctx.guild is not None
        store = self.services.store
        word = (target or "").strip().casefold()
        if word in {"сброс", "reset"}:
            if kind == "system":
                store.set_system_channel(ctx.guild.id, None)
                await ctx.reply("Канал системных сообщений сброшен. Ошибки снова пишутся в канал команды.")
            else:
                store.set_radio_channel(ctx.guild.id, None)
                await ctx.reply("Канал радио сброшен. Команды радио снова работают везде, где бот отвечает.")
            return
        if target is None:
            channel_id = ctx.channel.id
        else:
            parsed = parse_channel_id(target)
            if parsed is None:
                await ctx.reply("Укажите канал упоминанием или числовым id. Без аргумента берётся текущий канал.")
                return
            channel_id = parsed
        if kind == "system":
            store.set_system_channel(ctx.guild.id, channel_id)
            await ctx.reply(f"Системные сообщения будут писаться в <#{channel_id}>.")
            return
        store.set_radio_channel(ctx.guild.id, channel_id)
        await ctx.reply(f"Команды радио доступны в <#{channel_id}>.")


def _here(ctx: commands.Context[Any]) -> tuple[int, int, str]:
    assert ctx.guild is not None
    mention = getattr(ctx.channel, "mention", f"<#{ctx.channel.id}>")
    return ctx.guild.id, ctx.channel.id, str(mention)
