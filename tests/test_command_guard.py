"""Every prefix command logs a failure and answers instead of raising."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from discord.ext import commands

from ebilbot.bot import EbilBot
from ebilbot.command_guard import is_guarded, reply_or_send, safe_edit
from ebilbot.config import Settings
from ebilbot.domain.failures import command_failure_text
from ebilbot.phrases import BAD_ARGS, MISSING_ARGS, UNKNOWN, WEATHER_ERROR
from ebilbot.registry import Feature, FeatureRegistry
from ebilbot.services import build_services
from tests.conftest import make_settings
from tests.fakes import FakeChannel, FakeCtx, FakeHttp


def test_every_loaded_command_is_guarded(harness: Any) -> None:
    commands_found = list(harness.bot.walk_commands())
    assert commands_found
    bare = [command.qualified_name for command in commands_found if not is_guarded(command)]
    assert bare == []


def test_guard_keeps_play_query_parameter(harness: Any) -> None:
    play = harness.bot.get_command("play")
    weather = harness.bot.get_command("погода")
    poll = harness.bot.get_command("poll")
    assert play is not None
    assert weather is not None
    assert poll is not None
    assert list(play.params) == ["query"]
    assert play.params["query"].kind.name == "KEYWORD_ONLY"
    assert "city_name" in weather.params
    assert "max_number" in poll.params


async def test_command_exception_replies_and_logs_the_type(tmp_path: Any, caplog: Any) -> None:
    local = FeatureRegistry()

    @local.feature
    class BoomFeature(Feature):
        title = "тест"
        order = 1

        @commands.command(name="бум", brief="тест")
        async def boom(self, ctx: commands.Context[Any]) -> None:
            raise RuntimeError("clock broke")

        @commands.command(name="плохо", brief="тест")
        async def bad(self, ctx: commands.Context[Any]) -> None:
            raise commands.BadArgument()

    settings: Settings = make_settings(tmp_path)
    bot = EbilBot(settings)
    bot.services = build_services(settings, FakeHttp())
    await local.load(bot, bot.services)
    cog = bot.get_cog("BoomFeature")
    assert cog is not None
    ctx = FakeCtx()
    with caplog.at_level(logging.ERROR):
        await cog.boom(ctx)
    assert ctx.messages[0]["content"] == command_failure_text(RuntimeError("clock broke"))
    assert "clock broke" in ctx.messages[0]["content"]
    assert "Command бум failed: RuntimeError" in caplog.text
    assert settings.discord_token not in caplog.text
    assert settings.discord_token not in ctx.messages[0]["content"]

    with pytest.raises(commands.BadArgument):
        await cog.bad(FakeCtx())


async def test_failed_reply_does_not_escape(harness: Any, caplog: Any) -> None:
    cog = harness.bot.get_cog("CoreFeature")
    assert cog is not None

    class DeadCtx(FakeCtx):
        async def reply(self, content: Any = None, **kwargs: Any) -> None:
            raise OSError("socket closed")

    with caplog.at_level(logging.ERROR):
        await cog.hello(DeadCtx())
    assert "Command привет failed: OSError" in caplog.text
    assert "Command привет failed to reply: OSError" in caplog.text
    assert harness.bot.settings.discord_token not in caplog.text


async def test_unknown_command_replies_to_the_user_not_the_system_channel(harness: Any) -> None:
    from tests.fakes import FakeChannel, FakeGuild

    class NoticeChannel(FakeChannel):
        def __init__(self, channel_id: int) -> None:
            super().__init__(channel_id, "system")
            self.sent: list[str] = []

        async def send(self, content: str) -> None:
            self.sent.append(content)

    guild = FakeGuild(4)
    origin = guild.add(FakeChannel(2, "general"))
    system = guild.add(NoticeChannel(9))
    harness.bot.services.store.set_system_channel(4, 9)
    ctx = FakeCtx(guild, origin)
    ctx.bot = harness.bot
    ctx.command = None  # type: ignore[attr-defined]
    await harness.bot.on_command_error(ctx, commands.CommandNotFound())
    assert ctx.messages[0]["content"] == UNKNOWN.format(prefix="!")
    assert system.sent == []

    known = FakeCtx(guild, origin)
    known.bot = harness.bot
    known.command = harness.bot.get_command("время")  # type: ignore[attr-defined]
    await harness.bot.on_command_error(known, commands.MissingPermissions(["administrator"]))
    assert system.sent == ["❌ У вас нет прав администратора для выполнения этой команды."]
    assert known.messages[0]["content"] == "Подробности в <#9>."

    missing = FakeCtx(guild, origin)
    missing.bot = harness.bot
    missing.command = harness.bot.get_command("play")  # type: ignore[attr-defined]
    play = missing.command
    assert play is not None
    await harness.bot.on_command_error(missing, commands.MissingRequiredArgument(play.params["query"]))
    assert missing.messages[0]["content"] == MISSING_ARGS.format(prefix="!")
    assert system.sent == ["❌ У вас нет прав администратора для выполнения этой команды."]


async def test_command_error_handler_replies_without_raising(harness: Any, caplog: Any) -> None:
    ctx = FakeCtx()
    ctx.command = harness.bot.get_command("poll")  # type: ignore[attr-defined]
    with caplog.at_level(logging.INFO):
        await harness.bot.on_command_error(ctx, commands.BadArgument())
    assert ctx.messages[0]["content"] == BAD_ARGS.format(prefix="!")
    assert "Command poll rejected: BadArgument" in caplog.text

    class DeadCtx(FakeCtx):
        async def reply(self, content: Any = None, **kwargs: Any) -> None:
            raise OSError("socket closed")

    dead = DeadCtx()
    dead.command = ctx.command  # type: ignore[attr-defined]
    with caplog.at_level(logging.ERROR):
        await harness.bot.on_command_error(dead, commands.CommandInvokeError(RuntimeError("hidden")))
    assert "Command poll failed: RuntimeError" in caplog.text
    assert "Command poll failed to reply: OSError" in caplog.text
    assert dead.messages == []


async def test_weather_keeps_its_own_error_text(harness: Any, caplog: Any) -> None:
    async def boom(city: str) -> None:
        raise TimeoutError()

    harness.bot.services.weather.forecast_by_city = boom
    cog = harness.bot.get_cog("WeatherFeature")
    assert cog is not None
    ctx = FakeCtx()
    with caplog.at_level(logging.ERROR):
        await cog.weather(ctx, city_name="минск")
    assert ctx.messages[0]["content"] == WEATHER_ERROR
    assert "Weather command failed: TimeoutError" in caplog.text
    assert harness.bot.settings.discord_token not in caplog.text


async def test_panel_action_failure_replies(harness: Any, caplog: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from ebilbot.domain.panel import take_snapshot
    from ebilbot.features.settings_panel import SettingsPanel

    def explode(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("panel broke")

    monkeypatch.setattr("ebilbot.features.settings_panel.apply_control", explode)
    snapshot = take_snapshot(harness.bot.services.store, 3, "audit", None, {})
    panel = SettingsPanel(harness.bot.services, 3, snapshot, None)

    class _Permissions:
        administrator = True

    class _User:
        guild_permissions = _Permissions()

    class _Response:
        def __init__(self) -> None:
            self.done = False
            self.messages: list[str] = []

        def is_done(self) -> bool:
            return self.done

        async def send_message(self, content: str, **kwargs: Any) -> None:
            self.done = True
            self.messages.append(content)

    class _Interaction:
        def __init__(self) -> None:
            self.guild_id = 3
            self.guild = None
            self.user = _User()
            self.response = _Response()

    interaction = _Interaction()
    with caplog.at_level(logging.ERROR):
        await panel.handle(interaction, "ebil:audit:reset", ())
    assert interaction.response.messages == [command_failure_text(RuntimeError("panel broke"))]
    assert "Settings panel action guild=3 failed: RuntimeError" in caplog.text
    assert "panel broke" in interaction.response.messages[0]
    assert harness.bot.settings.discord_token not in caplog.text


class _Gone(Exception):
    code = 10008


async def test_reply_falls_back_when_the_command_message_is_gone() -> None:
    ctx = FakeCtx()

    async def missing(content: Any = None, **kwargs: Any) -> None:
        del content, kwargs
        raise _Gone("Unknown Message")

    ctx.reply = missing  # type: ignore[method-assign]
    await reply_or_send(ctx, "готово")
    assert ctx.messages[-1]["content"] == "готово"


async def test_progress_edit_falls_back_when_the_status_message_is_gone() -> None:
    channel = FakeChannel(2)

    class Status:
        def __init__(self) -> None:
            self.channel = channel
            self.sent: list[str] = []

        async def edit(self, **kwargs: Any) -> None:
            del kwargs
            raise _Gone("Unknown Message")

    async def send(content: Any = None, **kwargs: Any) -> None:
        del kwargs
        status.sent.append(str(content))

    status = Status()
    channel.send = send  # type: ignore[attr-defined]
    await safe_edit(status, content="❌ Не удалось начать ни один трек из этого запроса.")
    assert status.sent == ["❌ Не удалось начать ни один трек из этого запроса."]
