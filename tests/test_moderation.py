"""Exercise moderation through registered commands and the actual confirmation buttons."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import discord
import pytest
from discord.ext import commands

from tests.fakes import FakeCtx


def _member(user_id: int, role: int = 1, *, bot: bool = False, **permissions: bool) -> Any:
    return SimpleNamespace(
        id=user_id, bot=bot, top_role=role, guild_permissions=discord.Permissions(**permissions),
        voice=None, fetch_voice=AsyncMock(),
    )


def _ctx() -> Any:
    author = _member(1, 7, administrator=True)
    bot = _member(2, 8, bot=True, kick_members=True, ban_members=True)
    target = _member(3)
    afk = SimpleNamespace(id=17, members=[target])
    target.voice = SimpleNamespace(channel=afk)
    target.fetch_voice.return_value = target.voice
    members = {m.id: m for m in (author, bot, target)}
    guild: Any = SimpleNamespace(
        id=42, owner_id=99, me=bot, afk_channel=afk, get_member=members.get,
        fetch_member=AsyncMock(return_value=target), ban=AsyncMock(), kick=AsyncMock(),
    )
    return FakeCtx(guild, author=author)


def _click(ctx: Any) -> Any:
    return SimpleNamespace(
        guild=ctx.guild, channel_id=ctx.channel.id, user=ctx.author,
        permissions=ctx.author.guild_permissions, response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        edit_original_response=AsyncMock(),
    )


def _not_found(code: int) -> discord.NotFound:
    response: Any = SimpleNamespace(status=404, reason="Not Found")
    return discord.NotFound(response, {"code": code, "message": "Not Found"})


@pytest.mark.parametrize(("name", "alias"), [("бан", "ban"), ("кик_афк", "kick_afk")])
async def test_moderation_requires_guild_admin(harness: Any, name: str, alias: str) -> None:
    command = harness.bot.get_command(name)
    assert command is not None and command is harness.bot.get_command(alias)
    ctx = _ctx()
    assert await discord.utils.async_all(check(ctx) for check in command.checks)
    ctx.author.guild_permissions.administrator = False
    with pytest.raises(commands.MissingPermissions):
        await discord.utils.async_all(check(ctx) for check in command.checks)
    ctx.guild = None
    with pytest.raises(commands.NoPrivateMessage):
        await discord.utils.async_all(check(ctx) for check in command.checks)


@pytest.mark.parametrize("target", ["0", "-3", "<@3>", "3.0", "3_5", "abc", str(2**64), "1", "2", "99"])
async def test_ban_refuses_invalid_and_protected_ids_without_lookup(harness: Any, target: str) -> None:
    ctx = _ctx()
    await harness.bot.get_command("бан")(ctx, target)
    assert ctx.messages
    ctx.guild.fetch_member.assert_not_awaited()
    ctx.guild.ban.assert_not_awaited()


async def test_member_ban_keeps_messages_and_attributes_reason(harness: Any) -> None:
    ctx = _ctx()
    await harness.bot.get_command("бан")(ctx, "3", reason="повторный спам " + "x" * 520)
    ctx.guild.fetch_member.assert_awaited_once_with(3)
    ctx.guild.ban.assert_awaited_once()
    call = ctx.guild.ban.await_args
    assert call.args == (ctx.guild.get_member(3),)
    assert call.kwargs["delete_message_seconds"] == 0
    assert call.kwargs["reason"].startswith("Администратор 1: повторный спам")
    assert len(call.kwargs["reason"]) <= 512


@pytest.mark.parametrize("bot", [True, False])
async def test_only_unknown_member_can_be_banned_as_external_user(harness: Any, bot: bool) -> None:
    ctx = _ctx()
    user = SimpleNamespace(id=4, bot=bot)
    ctx.guild.fetch_member.side_effect = _not_found(10007)
    harness.bot.fetch_user = AsyncMock(return_value=user)
    await harness.bot.get_command("ban")(ctx, "4")
    ctx.guild.fetch_member.assert_awaited_once_with(4)
    harness.bot.fetch_user.assert_awaited_once_with(4)
    if bot:
        ctx.guild.ban.assert_not_awaited()
    else:
        ctx.guild.ban.assert_awaited_once_with(user, reason="Администратор 1: без причины", delete_message_seconds=0)


async def test_other_lookups_cannot_fall_through_to_ban(harness: Any) -> None:
    ctx = _ctx()
    harness.bot.fetch_user = AsyncMock()
    response: Any = SimpleNamespace(status=403, reason="Forbidden")
    for error in (_not_found(10004), discord.Forbidden(response, "no access"), discord.HTTPException(response, "busy")):
        ctx.guild.fetch_member.side_effect = error
        await harness.bot.get_command("бан")(ctx, "4")
    harness.bot.fetch_user.assert_not_awaited()
    ctx.guild.ban.assert_not_awaited()


async def test_ban_checks_fetched_roles_even_without_cached_member(harness: Any) -> None:
    ctx = _ctx()
    for member in (_member(4, 7), _member(4, bot=True), _member(4, manage_messages=True), _member(4, administrator=True)):
        ctx.guild.fetch_member.return_value = member
        await harness.bot.get_command("бан")(ctx, "4")
    ctx.guild.me.top_role = 5
    ctx.guild.fetch_member.return_value = _member(4, 5)
    await harness.bot.get_command("бан")(ctx, "4")
    ctx.guild.ban.assert_not_awaited()


async def test_no_action_without_bot_permissions_or_configured_afk(harness: Any) -> None:
    ctx = _ctx()
    ctx.guild.me.guild_permissions = discord.Permissions.none()
    await harness.bot.get_command("бан")(ctx, "3")
    await harness.bot.get_command("кик_афк")(ctx)
    ctx.guild.me.guild_permissions.kick_members = True
    ctx.guild.afk_channel = None
    await harness.bot.get_command("кик_афк")(ctx)
    ctx.guild.afk_channel = SimpleNamespace(id=18, members=[])
    await harness.bot.get_command("кик_афк")(ctx)
    assert len(ctx.messages) == 4
    assert all("view" not in reply for reply in ctx.messages)
    ctx.guild.fetch_member.assert_not_awaited()
    ctx.guild.kick.assert_not_awaited()
    ctx.guild.ban.assert_not_awaited()


async def test_kick_only_chooses_eligible_afk_and_requires_one_confirmation(harness: Any) -> None:
    ctx = _ctx()
    afk = ctx.guild.afk_channel
    chosen = ctx.guild.get_member(3)
    other = _member(4)
    afk.members.extend([
        ctx.author, ctx.guild.me, _member(99), _member(5, bot=True), _member(6, moderate_members=True),
        _member(7, administrator=True), _member(8, 7), other,
    ])
    for member in afk.members:
        member.voice = chosen.voice
    afk.members.append(_member(9))  # No longer connected.
    with patch("ebilbot.features.moderation.random.choice", return_value=chosen) as choose:
        await harness.bot.get_command("кик_афк")(ctx)
        choose.assert_called_once_with([chosen, other])
    ctx.guild.kick.assert_not_awaited()
    reply = ctx.messages[0]
    assert "<@3>" in reply["content"] and "с сервера" in reply["content"]
    assert reply["allowed_mentions"].users is False
    view = reply["view"]
    assert view.timeout == 30
    first, second = _click(ctx), _click(ctx)
    await asyncio.gather(view.confirm.callback(first), view.confirm.callback(second))
    ctx.guild.fetch_member.assert_awaited_once_with(3)
    chosen.fetch_voice.assert_awaited_once()
    ctx.guild.kick.assert_awaited_once()
    assert ctx.guild.kick.await_args.args == (chosen,)
    assert first.edit_original_response.await_args.kwargs["view"] is None
    second.response.send_message.assert_awaited_once()


@pytest.mark.parametrize("case", ["other_admin", "wrong_channel", "wrong_guild", "expired", "cancel", "timeout"])
async def test_kick_confirmation_bound_to_requester_and_context(harness: Any, case: str) -> None:
    ctx = _ctx()
    await harness.bot.get_command("кик_афк")(ctx)
    view = ctx.messages[0]["view"]
    click = _click(ctx)
    if case == "other_admin":
        click.user = _member(4, administrator=True)
    elif case == "wrong_channel":
        click.channel_id = 12
    elif case == "wrong_guild":
        click.guild = SimpleNamespace(id=43)
    elif case == "expired":
        view.deadline = 0
    elif case == "cancel":
        await view.cancel.callback(click)
    else:
        await view.on_timeout()
        assert ctx.sent_message.edits[0]["view"] is None
    await view.confirm.callback(click)
    click.response.send_message.assert_awaited_once()
    ctx.guild.fetch_member.assert_not_awaited()
    ctx.guild.kick.assert_not_awaited()


@pytest.mark.parametrize("case", [
    "demoted", "permissions", "allowlist", "moved", "new_afk", "left", "promoted", "bot_role", "voice_api",
])
async def test_kick_revalidates_at_execution_and_never_substitutes(harness: Any, case: str) -> None:
    ctx = _ctx()
    guild = ctx.guild
    await harness.bot.get_command("kick_afk")(ctx)
    view = ctx.messages[0]["view"]
    target = guild.get_member(3)
    click = _click(ctx)
    if case == "demoted":
        ctx.author.guild_permissions.administrator = False
    elif case == "permissions":
        guild.me.guild_permissions.kick_members = False
    elif case == "allowlist":
        harness.bot.services.store.add_channel(guild.id, 12)
    elif case == "moved":
        target.voice = SimpleNamespace(channel=SimpleNamespace(id=18))
    elif case == "new_afk":
        guild.afk_channel = SimpleNamespace(id=18, members=[target])
    elif case == "left":
        guild.fetch_member.side_effect = _not_found(10007)
    elif case == "promoted":
        target.guild_permissions.kick_members = True
    elif case == "bot_role":
        guild.me.top_role = target.top_role
    else:
        target.fetch_voice.return_value = SimpleNamespace(channel=SimpleNamespace(id=18))
    await view.confirm.callback(click)
    guild.kick.assert_not_awaited()
    assert click.edit_original_response.await_args.kwargs["view"] is None
