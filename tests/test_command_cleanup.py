from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import discord

from ebilbot.domain.social_links import SOCIAL_REPLY_PREFIX


async def test_commands_swept_without_scanning_history(harness: Any, monkeypatch: Any) -> None:
    bot = harness.bot
    cog = bot.get_cog("CommandCleanupFeature")
    assert cog.sweep.minutes == 30
    channel = Mock(spec=discord.TextChannel, id=2)
    guild = Mock(id=1)
    guild.get_channel_or_thread.return_value = channel
    monkeypatch.setattr(bot, "get_guild", lambda _: guild)
    messages = {
        i: SimpleNamespace(id=i, author=SimpleNamespace(bot=False), content="!время",
                           pinned=i == 5, edited_at=123 if i == 6 else None, delete=AsyncMock())
        for i in range(3, 8)
    }
    channel.fetch_message.side_effect = messages.__getitem__
    for message in messages.values():
        ctx = SimpleNamespace(guild=guild, interaction=None, author=message.author, channel=channel,
                              command=None if message.id == 7 else bot.get_command("время"), message=message)
        await cog.on_command_completion(ctx)
    assert len(cog.pending) == 4
    await cog.sweep()
    assert not cog.pending
    for i, message in messages.items():
        assert message.delete.await_count == int(i in (3, 4))
    channel.history.assert_not_called()


async def test_unknown_prefix_commands_are_queued_for_deletion(harness: Any) -> None:
    cog = harness.bot.get_cog("CommandCleanupFeature")
    guild = Mock(id=1)
    channel = Mock(id=2)
    message = SimpleNamespace(
        id=11,
        guild=guild,
        channel=channel,
        author=SimpleNamespace(bot=False),
        content="!неттакой",
    )
    await cog.on_message(message)
    assert (1, 2, 11) in cog.pending
    assert cog.is_command_message(11, "!неттакой")
    ignored = SimpleNamespace(
        id=12,
        guild=guild,
        channel=channel,
        author=SimpleNamespace(bot=False),
        content="просто текст",
    )
    await cog.on_message(ignored)
    assert (1, 2, 12) not in cog.pending


async def test_sweep_respects_settings_and_permissions_at_deletion(harness: Any, monkeypatch: Any) -> None:
    bot = harness.bot
    cog = bot.get_cog("CommandCleanupFeature")
    store = bot.services.store
    channel = Mock(spec=discord.TextChannel, id=2)
    guild = Mock(id=1)
    guild.get_channel_or_thread.return_value = channel
    monkeypatch.setattr(bot, "get_guild", lambda _: guild)
    cog.pending.add((1, 2, 3))
    store.set_cleanup(1, enabled=False)
    await cog.sweep()
    store.set_cleanup(1, enabled=True)
    channel.permissions_for.return_value.manage_messages = False
    cog.pending.add((1, 2, 3))
    await cog.sweep()
    channel.permissions_for.return_value.manage_messages = True
    store.set_system_channel(1, 2)
    cog.pending.add((1, 2, 3))
    await cog.sweep()
    channel.fetch_message.assert_not_awaited()


async def test_sweep_keeps_a_command_that_is_still_running(harness: Any, monkeypatch: Any) -> None:
    bot = harness.bot
    cog = bot.get_cog("CommandCleanupFeature")
    channel = Mock(spec=discord.TextChannel, id=2)
    guild = Mock(id=1)
    guild.get_channel_or_thread.return_value = channel
    monkeypatch.setattr(bot, "get_guild", lambda _: guild)
    message = SimpleNamespace(
        id=21, author=SimpleNamespace(bot=False), content="!radio_debug",
        pinned=False, edited_at=None, delete=AsyncMock(),
    )
    channel.fetch_message.return_value = message
    ctx = SimpleNamespace(guild=guild, interaction=None, message=message)
    await cog.on_command(ctx)
    cog.pending.add((1, 2, 21))
    await cog.sweep()
    message.delete.assert_not_awaited()
    assert (1, 2, 21) in cog.pending
    await cog.on_command_completion(
        SimpleNamespace(
            guild=guild, interaction=None, author=message.author, channel=channel,
            command=bot.get_command("radio_debug"), message=message,
        )
    )
    await cog.sweep()
    message.delete.assert_awaited_once()


async def test_player_and_video_bypass_reply_cleanup(harness: Any) -> None:
    bot = harness.bot
    reply = SimpleNamespace(guild=Mock(id=1), channel=Mock(id=2), components=[object()], content="")
    bot._schedule_cleanup(reply)
    reply.components = []
    reply.content = SOCIAL_REPLY_PREFIX + "https://vxtiktok.com/@example/video/123"
    bot._schedule_cleanup(reply)
    assert not bot._cleanup_tasks
    reply.content = "Обычный ответ"
    bot._schedule_cleanup(reply)
    assert len(bot._cleanup_tasks) == 1
    held = SimpleNamespace(id=44, guild=Mock(id=1), channel=Mock(id=2), components=[], content="🔄 Ищу аудио...")
    bot.hold_cleanup(held)
    bot._schedule_cleanup(held)
    assert len(bot._cleanup_tasks) == 1
    await bot.close()
    assert not bot._cleanup_tasks
