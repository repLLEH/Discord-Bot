"""Per-guild allowlist of channels the bot answers in."""

from typing import Any

import discord
from discord.ext import commands

from ebilbot.registry import registry, Feature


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
            "Используйте `!канал добавить`, `!канал удалить`, `!канал список` или `!канал сброс`"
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


def _here(ctx: commands.Context[Any]) -> tuple[int, int, str]:
    assert ctx.guild is not None
    mention = getattr(ctx.channel, "mention", f"<#{ctx.channel.id}>")
    return ctx.guild.id, ctx.channel.id, str(mention)
