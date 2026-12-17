from pathlib import Path

import discord

from ebilbot.access import command_allowed
from ebilbot.domain.twitch import extract_channel_name
from ebilbot.store import StateStore
from tests.fakes import FakeChannel, FakeCtx, FakeGuild


def test_extract_channel_name() -> None:
    assert extract_channel_name("https://twitch.tv/Gaules") == "gaules"
    assert extract_channel_name("https://www.twitch.tv/Gaules/") == "gaules"
    assert extract_channel_name("https://twitch.tv/Gaules?lang=ru") == "gaules"
    assert extract_channel_name("https://www.twitch.tv/Foo/about") == "foo"
    assert extract_channel_name("  Shroud  ") == "shroud"
    assert extract_channel_name("https://twitch.tv/") == ""


def test_allowlist_and_persistence(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path)
    assert store.allows(1, 9)
    assert store.add_channel(1, 9) is True
    assert store.add_channel(1, 9) is False
    assert store.allows(1, 9)
    assert not store.allows(1, 3)
    store.add_twitch(1, "gaules", discord_channel_id=9, message="привет", is_live=False)
    reloaded = StateStore(path)
    assert reloaded.twitch_subscriptions(1)[0].message == "привет"
    assert reloaded.remove_channel(1, 9) is True
    assert reloaded.allows(1, 3)
    assert StateStore(path).allows(1, 3)


def test_command_gate_lets_admins_reset_a_lockout(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.json")
    store.add_channel(5, 10)
    assert command_allowed(store, guild_id=None, channel_id=None, command_root="крипта", is_administrator=False)
    assert command_allowed(store, guild_id=5, channel_id=10, command_root="крипта", is_administrator=False)
    assert not command_allowed(store, guild_id=5, channel_id=11, command_root="крипта", is_administrator=True)
    assert command_allowed(store, guild_id=5, channel_id=11, command_root="канал", is_administrator=True)
    assert not command_allowed(store, guild_id=5, channel_id=11, command_root="канал", is_administrator=False)
    assert not command_allowed(store, guild_id=5, channel_id=11, command_root=None, is_administrator=False)


async def test_channel_add_command_path(harness) -> None:
    cog = harness.bot.get_cog("ChannelFeature")
    assert cog is not None
    guild = FakeGuild(42)
    channel = guild.add(FakeChannel(7, "radio"))
    ctx = FakeCtx(guild, channel)
    await cog.channel_add(ctx)
    assert harness.bot.services.store.allows(42, 7)
    assert not harness.bot.services.store.allows(42, 8)
    assert ctx.messages[0]["content"] == "✅ Канал <#7> добавлен в список разрешенных"

    await cog.channel_add(ctx)
    assert "уже в списке" in ctx.messages[1]["content"]

    empty = FakeCtx(guild, channel)
    await cog.channel_list(empty)
    assert "<#7>" in empty.messages[0]["embed"].description


def test_permissions_object_used_by_gate() -> None:
    assert discord.Permissions(administrator=True).administrator
