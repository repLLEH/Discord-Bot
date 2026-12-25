from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from discord.ext import commands

from ebilbot.bot import EbilBot
from ebilbot.config import Settings
from ebilbot.helptext import render_help
from ebilbot.registry import Feature, FeatureRegistry, registry
from ebilbot.services import build_services
from tests.conftest import make_settings
from tests.fakes import FakeCtx, FakeHttp

EXPECTED = {
    "помощь",
    "время",
    "привет",
    "пока",
    "poll",
    "погода",
    "крипта",
    "join",
    "leave",
    "stop",
    "play",
    "очередь",
    "пропустить",
    "убрать",
    "очистить",
    "перемешать",
    "сейчас",
    "пауза",
    "продолжить",
    "плеер",
    "громкость",
    "radio",
    "radio_simple",
    "radio_select",
    "radio_fix",
    "radio_debug",
    "radio_test",
    "twitch",
    "twitch добавить",
    "twitch удалить",
    "twitch список",
    "twitch сообщение",
    "twitch канал",
    "канал",
    "канал добавить",
    "канал удалить",
    "канал список",
    "канал сброс",
    "канал система",
    "канал радио",
    "канал очистка",
    "лог",
    "лог канал",
    "лог сброс",
    "лог включить",
    "лог выключить",
    "лог исключить",
    "лог вернуть",
    "лог список",
    "панель",
    "бан",
    "кик_афк",
    "зал",
    "тест",
    "кэш",
    "обновить",
}


async def test_registry_loads_reference_commands(harness: Any) -> None:
    names = {command.qualified_name for command in harness.bot.walk_commands()}
    assert names == EXPECTED
    assert harness.bot.tree.get_command("votemute") is not None


async def test_startup_syncs_slash_commands_after_loading_features(tmp_path: Any, monkeypatch: Any) -> None:
    bot = EbilBot(make_settings(tmp_path))

    async def check_commands() -> None:
        assert bot.tree.get_command("votemute") is not None

    sync = AsyncMock(side_effect=check_commands)
    monkeypatch.setattr(bot.tree, "sync", sync)
    async with bot:
        await bot.setup_hook()
        sync.assert_awaited_once_with()


async def test_aliases_resolve(harness: Any) -> None:
    bot = harness.bot
    assert bot.get_command("time") is bot.get_command("время")
    assert bot.get_command("рандом") is bot.get_command("poll")
    assert bot.get_command("weather") is bot.get_command("погода")
    assert bot.get_command("подключиться") is bot.get_command("join")
    assert bot.get_command("queue") is bot.get_command("очередь")
    assert bot.get_command("skip") is bot.get_command("пропустить")
    assert bot.get_command("скип") is bot.get_command("пропустить")
    assert bot.get_command("twitch add") is bot.get_command("twitch добавить")
    assert bot.get_command("channel сброс") is bot.get_command("канал сброс")
    assert bot.get_command("log on") is bot.get_command("лог включить")
    assert bot.get_command("log ignore") is bot.get_command("лог исключить")
    assert bot.get_command("лог unignore") is bot.get_command("лог вернуть")
    assert bot.get_command("player") is bot.get_command("плеер")
    assert bot.get_command("volume") is bot.get_command("громкость")
    assert bot.get_command("panel") is bot.get_command("панель")
    assert bot.get_command("настройки") is bot.get_command("панель")
    assert bot.get_command("лог list") is bot.get_command("лог список")
    assert bot.get_command("POLL") is bot.get_command("poll")
    assert bot.get_command("help") is not None


async def test_help_mentions_every_command_and_fits_embed(harness: Any) -> None:
    description = render_help(harness.bot)
    assert len(description) <= 4096
    for command in harness.bot.walk_commands():
        assert isinstance(command.cog, Feature)
        blob = "\n".join(command.cog.help_lines())
        assert command.name in blob
    assert "!poll" in description
    assert "погода" in description
    assert "/votemute" in description


async def test_help_command_path(harness: Any) -> None:
    cog = harness.bot.get_cog("CoreFeature")
    assert cog is not None
    ctx = FakeCtx()
    await cog.help_command(ctx)
    embed = ctx.messages[0]["embed"]
    assert "poll" in embed.description
    assert embed.title == "🤖 Справка по командам"


async def test_new_feature_registers_without_editing_core(tmp_path: Any) -> None:
    local = FeatureRegistry()

    @local.feature
    class PingFeature(Feature):
        title = "🏓 Проверка"
        order = 1

        @commands.command(name="пинг", brief="ответить понг")
        async def ping(self, ctx: commands.Context[Any]) -> None:
            await ctx.reply("понг")

    settings: Settings = make_settings(tmp_path)
    bot = EbilBot(settings)
    bot.services = build_services(settings, FakeHttp())
    await local.load(bot, bot.services)

    assert bot.get_command("пинг") is not None
    assert all(cls.__name__ != "PingFeature" for cls in registry.features)
    cog = bot.get_cog("PingFeature")
    assert cog is not None
    ctx = FakeCtx()
    await cog.ping(ctx)
    assert ctx.messages[0]["content"] == "понг"
    assert "пинг" in "\n".join(cog.help_lines())
