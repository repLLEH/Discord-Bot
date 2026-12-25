"""Twitch live alerts. The module name is not ``twitch`` so it does not shadow the library."""

import logging
from typing import Any

import discord
from discord.ext import commands, tasks

from ebilbot.command_guard import log_failure
from ebilbot.domain.audit import parse_channel_id
from ebilbot.domain.twitch import default_twitch_message, extract_channel_name
from ebilbot.registry import registry, Feature
from ebilbot.services import Services
from ebilbot.store import TwitchSubscription

logger = logging.getLogger(__name__)


@registry.feature
class TwitchFeature(Feature):
    title = "🔴 Twitch мониторинг"
    order = 60

    def __init__(self, bot: commands.Bot, services: Services) -> None:
        super().__init__(bot, services)
        minutes = services.settings.twitch_poll_minutes
        self.monitor = tasks.loop(minutes=minutes)(self._monitor)
        self.monitor.before_loop(self._before_monitor)

    async def cog_load(self) -> None:
        if self.services.settings.enable_background_tasks and not self.monitor.is_running():
            self.monitor.start()

    async def cog_unload(self) -> None:
        if self.monitor.is_running():
            self.monitor.cancel()

    @commands.group(
        name="twitch",
        invoke_without_command=True,
        case_insensitive=True,
        brief="подсказка по уведомлениям о стримах",
    )
    async def twitch_group(self, ctx: commands.Context[Any]) -> None:
        await ctx.reply(
            "Используйте `!twitch добавить <канал>`, `!twitch удалить <канал>`, "
            "`!twitch список`, `!twitch сообщение <канал> <текст>` "
            "или `!twitch канал <канал> [#чат]`"
        )

    @twitch_group.command(name="добавить", aliases=["add"], brief="подписаться на стрим (админы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def twitch_add(self, ctx: commands.Context[Any], *, channel_input: str) -> None:
        assert ctx.guild is not None
        name = extract_channel_name(channel_input)
        if not name:
            await ctx.reply("❌ Не удалось определить имя канала.")
            return
        exists = await self.services.twitch.user_exists(name)
        if exists is None:
            await ctx.reply("❌ Не удалось проверить канал на Twitch. Проверьте ключи API.")
            return
        if not exists:
            await ctx.reply(f"❌ Не удалось найти канал '{name}' на Twitch.")
            return
        streams = await self.services.twitch.streams(name)
        self.services.store.add_twitch(
            ctx.guild.id,
            name,
            discord_channel_id=ctx.channel.id,
            message=default_twitch_message(name),
            is_live=bool(streams),
        )
        await ctx.reply(f"✅ Канал '{name}' добавлен для мониторинга!")

    @twitch_group.command(name="удалить", aliases=["remove"], brief="отписаться от стрима (админы)")  # type: ignore[arg-type]
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def twitch_remove(self, ctx: commands.Context[Any], *, channel_input: str) -> None:
        assert ctx.guild is not None
        name = extract_channel_name(channel_input)
        if self.services.store.remove_twitch(ctx.guild.id, name):
            await ctx.reply(f"✅ Канал '{name}' удален из мониторинга.")
            return
        await ctx.reply(f"❌ Канал '{name}' не найден в списке мониторинга.")

    @twitch_group.command(name="список", aliases=["list"], brief="показать подписки")  # type: ignore[arg-type]
    @commands.guild_only()
    async def twitch_list(self, ctx: commands.Context[Any]) -> None:
        assert ctx.guild is not None
        subscriptions = self.services.store.twitch_subscriptions(ctx.guild.id)
        if not subscriptions:
            await ctx.reply("📋 Нет отслеживаемых каналов.")
            return
        embed = discord.Embed(title="📋 Отслеживаемые Twitch каналы", color=0x9146FF)
        for subscription in subscriptions:
            status = "🔴 В эфире" if subscription.is_live else "⚫ Не в эфире"
            channel = ctx.guild.get_channel(subscription.discord_channel_id)
            mention = getattr(channel, "mention", None) if channel is not None else None
            where = mention or "Канал удален"
            embed.add_field(
                name=f"{subscription.channel_name} {status}",
                value=f"Канал: {where}\nСообщение: {subscription.message}",
                inline=False,
            )
        await ctx.reply(embed=embed)

    @twitch_group.command(  # type: ignore[arg-type]
        name="сообщение",
        aliases=["message"],
        brief="задать текст уведомления (админы)",
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def twitch_message(self, ctx: commands.Context[Any], channel_input: str, *, message: str) -> None:
        assert ctx.guild is not None
        name = extract_channel_name(channel_input)
        text = message.strip()
        if not text:
            await ctx.reply("❌ Сообщение не может быть пустым.")
            return
        if self.services.store.set_twitch_message(ctx.guild.id, name, text):
            await ctx.reply(f"✅ Сообщение для канала '{name}' обновлено!")
            return
        await ctx.reply(
            f"❌ Канал '{name}' не найден в списке мониторинга. "
            f"Сначала добавьте его командой `!twitch добавить https://twitch.tv/{name}`"
        )

    @twitch_group.command(  # type: ignore[arg-type]
        name="канал",
        aliases=["channel"],
        brief="сменить чат уведомлений (админы)",
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def twitch_channel(
        self,
        ctx: commands.Context[Any],
        channel_input: str,
        *,
        target: str | None = None,
    ) -> None:
        assert ctx.guild is not None
        name = extract_channel_name(channel_input)
        if not name:
            await ctx.reply("❌ Не удалось определить имя канала.")
            return
        if target is None:
            channel_id = ctx.channel.id
        else:
            parsed = parse_channel_id(target)
            if parsed is None:
                await ctx.reply("Укажите канал упоминанием или числовым id. Без аргумента берётся текущий канал")
                return
            channel_id = parsed
        if self.services.store.set_twitch_channel(ctx.guild.id, name, channel_id):
            await ctx.reply(f"✅ Уведомления о стримах '{name}' будут писаться в <#{channel_id}>")
            return
        await ctx.reply(
            f"❌ Канал '{name}' не найден в списке мониторинга. "
            f"Сначала добавьте его командой `!twitch добавить https://twitch.tv/{name}`"
        )

    async def _before_monitor(self) -> None:
        await self.bot.wait_until_ready()

    async def _monitor(self) -> None:
        for guild_id, subscription in self.services.store.all_twitch():
            try:
                await self._check_one(guild_id, subscription)
            except Exception as exc:
                log_failure(f"Twitch monitor {subscription.channel_name}", exc)

    async def _check_one(self, guild_id: int, subscription: TwitchSubscription) -> None:
        streams = await self.services.twitch.streams(subscription.channel_name)
        if streams is None:
            return
        live = len(streams) > 0
        if live and not subscription.is_live:
            if await self._announce(guild_id, subscription, streams[0]):
                self.services.store.set_twitch_live(guild_id, subscription.channel_name, True)
            return
        if not live and subscription.is_live:
            self.services.store.set_twitch_live(guild_id, subscription.channel_name, False)

    async def _announce(self, guild_id: int, subscription: TwitchSubscription, stream: dict[str, Any]) -> bool:
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return False
        channel = guild.get_channel(subscription.discord_channel_id)
        send = getattr(channel, "send", None)
        if send is None:
            logger.warning("Discord channel %s is missing", subscription.discord_channel_id)
            return False
        embed = discord.Embed(
            title="🔴 Стрим начался!",
            description=subscription.message,
            color=0x9146FF,
            url=f"https://twitch.tv/{subscription.channel_name}",
        )
        embed.add_field(name="Канал", value=subscription.channel_name, inline=True)
        embed.add_field(name="Игра", value=stream.get("game_name", "Не указана"), inline=True)
        embed.add_field(name="Зрители", value=str(stream.get("viewer_count", 0)), inline=True)
        embed.add_field(name="Название", value=stream.get("title", "Без названия"), inline=False)
        await send(embed=embed)
        return True
