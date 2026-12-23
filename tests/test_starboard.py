from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import discord
import pytest
from discord.ext import commands

from ebilbot.domain.starboard import StarboardSettings, same_emoji, valid_emoji
from ebilbot.store import StateStore
from tests.fakes import FakeCtx

IMAGE = "https://cdn.discordapp.com/attachments/10/11/meme.png"


@pytest.fixture
def board(harness: Any) -> Any:
    bot = harness.bot
    guild = Mock(spec=discord.Guild, id=1)
    source = Mock(spec=discord.TextChannel, guild=guild, id=10, overwrites={})
    source.is_nsfw.return_value = False
    source.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
    target = Mock(spec=discord.TextChannel, guild=guild, id=20)
    target.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
    guild.get_channel.side_effect = {10: source, 20: target}.get
    bot.get_guild = Mock(return_value=guild)
    message = SimpleNamespace(
        id=100,
        channel=source,
        webhook_id=None,
        author=SimpleNamespace(
            bot=False, display_name="Кот", name="cat", display_avatar=SimpleNamespace(url="https://example.org/cat")
        ),
        content="Мем @everyone",
        attachments=[],
        reactions=[SimpleNamespace(emoji="⭐", count=5)],
        created_at=datetime.now(timezone.utc),
        jump_url="https://discord.com/channels/1/10/100",
    )
    source.fetch_message.return_value = message
    event = SimpleNamespace(guild_id=1, channel_id=10, message_id=100, emoji=discord.PartialEmoji(name="⭐️"))
    cog = bot.get_cog("StarboardFeature")
    return SimpleNamespace(
        bot=bot, guild=guild, ctx=FakeCtx(guild), store=bot.services.store, command=cog.starboard,
        react=cog.on_raw_reaction_add, event=event, source=source, target=target, message=message,
    )


async def test_guild_admin_only(board: Any) -> None:
    assert board.bot.get_command("зал") is board.bot.get_command("starboard") is board.command
    # discord.py may reorder checks between bot instances, so isolate each failure.
    ctx = SimpleNamespace(guild=None, bot=board.bot, command=None, permissions=discord.Permissions(administrator=True))
    with pytest.raises(commands.NoPrivateMessage):
        await board.command.can_run(ctx)
    ctx.guild = board.guild
    assert await board.command.can_run(ctx)
    ctx.permissions = discord.Permissions.none()
    with pytest.raises(commands.MissingPermissions):
        await board.command.can_run(ctx)


async def test_explicit_setup_status_disable_and_reload(board: Any) -> None:
    store = board.store
    assert store.starboard_settings(1) == StarboardSettings()
    assert store.starboard_settings(1).any_reactions is True
    await board.command(board.ctx)
    assert "выключен" in board.ctx.messages[-1]["content"]
    assert "любые" in board.ctx.messages[-1]["content"]
    await board.command(board.ctx, args="порог 3")
    await board.command(board.ctx, args="эмодзи 🔥")
    await board.command(board.ctx, args="любые выключить")
    assert store.starboard_settings(1).channel_id is None
    assert store.starboard_settings(1).any_reactions is False
    await board.command(board.ctx, args="канал <#20>")
    await board.command(board.ctx, args="статус")
    assert "<#20>" in board.ctx.messages[-1]["content"]
    assert "🔥" in board.ctx.messages[-1]["content"]
    assert store.protected_message_channels(1) == {20}
    store.add_channel(1, 20)
    store.reset_channels(1)
    assert StateStore(store.path).starboard_settings(1) == StarboardSettings(20, "🔥", 3, False)
    assert store.starboard_settings(2) == StarboardSettings()
    await board.command(board.ctx, args="любые включить")
    assert StateStore(store.path).starboard_settings(1) == StarboardSettings(20, "🔥", 3, True)
    await board.command(board.ctx, args="выключить")
    assert StateStore(store.path).starboard_settings(1) == StarboardSettings(None, "🔥", 3, True)
    assert store.protected_message_channels(1) == set()


async def test_invalid_settings_do_not_enable_or_overwrite(board: Any) -> None:
    for args in (
        "канал",
        "канал 99",
        "порог 0",
        "порог 1001",
        "порог Ⅲ",
        "эмодзи текст",
        "эмодзи ⭐🔥",
        "любые",
        "любые может",
    ):
        await board.command(board.ctx, args=args)
        assert not board.ctx.messages[-1]["content"].startswith("✅")
    board.store.add_channel(1, 10)
    await board.command(board.ctx, args="канал 20")
    assert "разрешите" in board.ctx.messages[-1]["content"]
    board.store.add_channel(1, 20)
    board.target.permissions_for.return_value.embed_links = False
    await board.command(board.ctx, args="канал 20")
    assert "права" in board.ctx.messages[-1]["content"]
    assert board.store.starboard_settings(1) == StarboardSettings()


async def test_ignores_disabled_dms_other_reactions_and_destination(board: Any) -> None:
    await board.react(board.event)
    board.store.set_starboard_settings(1, StarboardSettings(20, any_reactions=False))
    board.event.guild_id = None
    await board.react(board.event)
    board.event.guild_id = 1
    board.event.channel_id = 20
    await board.react(board.event)
    board.event.channel_id = 10
    board.event.emoji = discord.PartialEmoji(name="🌟")
    await board.react(board.event)
    board.source.fetch_message.assert_not_awaited()
    board.target.fetch_message.assert_not_awaited()


async def test_threshold_quote_image_and_no_reposts_across_restart(board: Any) -> None:
    board.store.set_starboard_settings(1, StarboardSettings(20, any_reactions=False))
    board.message.reactions = [SimpleNamespace(emoji="🔥", count=9), SimpleNamespace(emoji="⭐", count=4)]
    await board.react(board.event)
    board.target.send.assert_not_awaited()
    board.message.reactions[1].count = 5
    board.message.attachments = [Mock(url=IMAGE, content_type="image/png", ephemeral=False)]
    board.message.attachments[0].is_spoiler.return_value = False
    await board.react(board.event)
    kwargs = board.target.send.await_args.kwargs
    embed = kwargs["embed"]
    assert embed.url == board.message.jump_url
    assert "Кот" in embed.author.name
    assert ">>> Мем" in embed.description and "⭐ **5**" in embed.description
    assert embed.image.url == IMAGE
    assert kwargs["allowed_mentions"].to_dict() == discord.AllowedMentions.none().to_dict()
    board.bot.services.store = StateStore(board.store.path)
    await board.react(board.event)
    board.target.send.assert_awaited_once()
    assert board.source.fetch_message.await_count == 2


async def test_concurrent_fetches_can_only_publish_once(board: Any) -> None:
    board.store.set_starboard_settings(1, StarboardSettings(20))
    barrier = asyncio.Barrier(2)

    async def fetch(message_id: int) -> Any:
        await barrier.wait()
        return board.message

    board.source.fetch_message.side_effect = fetch
    await asyncio.wait_for(asyncio.gather(board.react(board.event), board.react(board.event)), timeout=2)
    board.target.send.assert_awaited_once()


def test_legacy_starboard_json_defaults_to_any_reactions(tmp_path: Any) -> None:
    path = tmp_path / "state.json"
    path.write_text(
        '{"guilds": {"1": {"starboard": {"channel_id": 20, "emoji": "⭐", "threshold": 5}}}}\n',
        encoding="utf-8",
    )
    assert StateStore(path).starboard_settings(1) == StarboardSettings(20, "⭐", 5, True)


async def test_any_reactions_count_the_added_emoji(board: Any) -> None:
    assert same_emoji("⭐️", None, "⭐", None)
    assert not same_emoji("🔥", None, "⭐", None)
    board.store.set_starboard_settings(1, StarboardSettings(20, any_reactions=True))
    board.event.emoji = discord.PartialEmoji(name="🔥")
    board.message.reactions = [SimpleNamespace(emoji="🔥", count=4), SimpleNamespace(emoji="⭐", count=9)]
    await board.react(board.event)
    board.target.send.assert_not_awaited()
    board.message.reactions[0].count = 5
    await board.react(board.event)
    embed = board.target.send.await_args.kwargs["embed"]
    assert "🔥 **5**" in embed.description
    board.store.set_starboard_settings(1, StarboardSettings(20, any_reactions=False))
    board.event.message_id = 101
    board.message.id = 101
    board.message.reactions = [SimpleNamespace(emoji="🔥", count=5), SimpleNamespace(emoji="⭐", count=4)]
    board.target.send.reset_mock()
    await board.react(board.event)
    board.target.send.assert_not_awaited()


async def test_custom_emoji_compares_ids_not_names(board: Any) -> None:
    for emoji in ("❤️", "👩🏽‍🚀", "🇧🇾", "1️⃣"):
        assert valid_emoji(emoji)
    await board.command(board.ctx, args="emoji <a:cat:123456789012345678>")
    await board.command(board.ctx, args="любые выключить")
    await board.command(board.ctx, args="channel 20")
    board.event.emoji = discord.PartialEmoji(name="cat", id=123456789012345679)
    await board.react(board.event)
    board.source.fetch_message.assert_not_awaited()
    board.event.emoji = discord.PartialEmoji(name="renamed", id=123456789012345678)
    board.message.reactions = [SimpleNamespace(emoji=board.event.emoji, count=6)]
    await board.react(board.event)
    board.target.send.assert_awaited_once()


async def test_rejects_private_history_nsfw_threads_and_allowlist_exclusions(board: Any) -> None:
    board.store.set_starboard_settings(1, StarboardSettings(20))
    board.store.add_channel(1, 10)
    await board.react(board.event)
    board.store.remove_channel(1, 10)
    board.store.add_channel(1, 20)
    await board.react(board.event)
    board.store.reset_channels(1)
    board.source.is_nsfw.return_value = True
    await board.react(board.event)
    board.source.is_nsfw.return_value = False
    board.source.overwrites = {42: discord.PermissionOverwrite(view_channel=False)}
    await board.react(board.event)
    board.source.overwrites = {}
    board.source.permissions_for.return_value.read_message_history = False
    await board.react(board.event)
    board.source.permissions_for.return_value.read_message_history = True
    board.source.permissions_for.return_value.view_channel = False
    await board.react(board.event)
    board.guild.get_channel.side_effect = {10: Mock(spec=discord.Thread), 20: board.target}.get
    await board.react(board.event)
    board.source.fetch_message.assert_not_awaited()
    board.target.send.assert_not_awaited()


async def test_rechecks_privacy_and_settings_after_fetch(board: Any) -> None:
    board.store.set_starboard_settings(1, StarboardSettings(20))

    async def fetch(message_id: int) -> Any:
        board.source.is_nsfw.return_value = True
        return board.message

    board.source.fetch_message.side_effect = fetch
    await board.react(board.event)
    board.source.is_nsfw.return_value = False

    async def disable(message_id: int) -> Any:
        board.store.set_starboard_settings(1, StarboardSettings())
        return board.message

    board.source.fetch_message.side_effect = disable
    await board.react(board.event)
    board.target.send.assert_not_awaited()


async def test_no_bot_webhook_or_unsafe_image(board: Any) -> None:
    board.store.set_starboard_settings(1, StarboardSettings(20))
    board.message.author.bot = True
    await board.react(board.event)
    board.message.author.bot = False
    board.message.webhook_id = 3
    await board.react(board.event)
    board.target.send.assert_not_awaited()
    board.message.webhook_id = None
    board.message.content = ""
    board.message.attachments = [
        Mock(url=IMAGE, content_type="image/png", ephemeral=False),
        Mock(url="https://example.org/image.png", content_type="image/png", ephemeral=False),
        Mock(url=IMAGE, content_type="image/svg+xml", ephemeral=False),
        Mock(url=IMAGE, content_type="image/png", ephemeral=True),
    ]
    for index, item in enumerate(board.message.attachments):
        item.is_spoiler.return_value = index == 0
    await board.react(board.event)
    embed = board.target.send.await_args.kwargs["embed"]
    assert embed.image.url is None
    assert embed.url == board.message.jump_url


async def test_failed_fetch_or_send_can_retry(board: Any) -> None:
    board.store.set_starboard_settings(1, StarboardSettings(20))
    board.source.fetch_message.side_effect = discord.NotFound(Mock(status=404), "missing")
    await board.react(board.event)
    board.target.send.assert_not_awaited()
    board.source.fetch_message.side_effect = None
    board.target.send.side_effect = discord.Forbidden(Mock(status=403), "forbidden")
    await board.react(board.event)
    assert not StateStore(board.store.path).starboard_posted(1, 100)
    board.target.send.side_effect = None
    await board.react(board.event)
    assert StateStore(board.store.path).starboard_posted(1, 100)
