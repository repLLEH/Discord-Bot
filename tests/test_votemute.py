from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from ebilbot.features.votemute import CHECK_FAILED, EXPIRED, STAFF_ACTIVE, VoteMuteView
from tests.fakes import FakeSentMessage


def member(uid: int, **permissions: bool) -> Any:
    perms = discord.Permissions(view_channel=True, send_messages=True, read_message_history=True)
    perms.update(**permissions)
    user = Mock(spec=discord.Member, id=uid, bot=False, guild_permissions=perms, top_role=1)
    user.is_timed_out.return_value = False
    return user


class Court:
    def __init__(self, bot: Any) -> None:
        self.command = bot.tree.get_command("votemute")
        self.feature = self.command.binding
        self.author = member(1)
        self.target = member(20)
        self.me = member(30, moderate_members=True)
        self.me.bot = True
        self.me.top_role = 5
        self.app_permissions = discord.Permissions.all()
        self.members = {user.id: user for user in (self.author, self.target, self.me)}
        self.guild = SimpleNamespace(
            id=100, owner_id=99, me=self.me,
            get_member=self.members.get, fetch_member=AsyncMock(side_effect=self.members.__getitem__),
        )
        self.message = FakeSentMessage()
        self.channel = Mock(spec=discord.TextChannel, id=10, guild=self.guild)
        self.channel.permissions_for.side_effect = lambda user: user.guild_permissions
        self.channel.send.return_value = self.message
        self.channel.history.side_effect = self.history
        self.messages: list[tuple[Any, int]] = []
        self.history_fails = False

    async def history(self, *, after: datetime, limit: int | None) -> AsyncIterator[Any]:
        if self.history_fails:
            raise OSError("history unavailable")
        now = discord.utils.utcnow()
        assert timedelta(seconds=299) < now - after < timedelta(seconds=301)
        for user, age in self.messages[:limit]:
            if now - timedelta(seconds=age) > after:
                yield SimpleNamespace(author=user)

    def interaction(self, user: Any) -> Any:
        return SimpleNamespace(
            guild=self.guild, guild_id=self.guild.id, channel=self.channel, channel_id=self.channel.id,
            user=user, response=AsyncMock(), edit_original_response=AsyncMock(), app_permissions=self.app_permissions,
        )

    async def start(self) -> Any:
        interaction = self.interaction(self.author)
        await self.command.callback(self.feature, interaction, self.target)
        return interaction

    @property
    def view(self) -> Any:
        return self.channel.send.call_args.kwargs["view"]

    async def click(self, user: Any) -> Any:
        interaction = self.interaction(user)
        await self.view.vote.callback(interaction)
        return interaction

    async def quorum(self) -> None:
        for uid in range(1, 6):
            await self.click(member(uid))


@pytest.fixture
def court(harness: Any) -> Court:
    return Court(harness.bot)


async def test_slash_command_and_simultaneous_votes(court: Court) -> None:
    assert court.command.guild_only and court.command.parameters[0].type == discord.AppCommandOptionType.user
    court.messages = [(court.me, 10), (court.author, 30), (member(99), 301)]
    started = await court.start()
    assert started.response.defer.call_args.kwargs["ephemeral"]
    assert isinstance(court.view, VoteMuteView) and court.view.vote.label == "За"
    no_mentions = discord.AllowedMentions.none().to_dict()
    assert court.channel.send.call_args.kwargs["allowed_mentions"].to_dict() == no_mentions
    assert not court.view.voters  # The slash invocation is not a vote.
    await court.click(court.author)
    duplicate = await court.click(member(1))
    assert duplicate.response.send_message.call_args.kwargs["ephemeral"]
    await court.click(court.target)
    await court.click(court.me)
    await court.click(member(7, send_messages=False))
    await court.click(member(2))
    await court.click(member(3))
    await court.click(member(4))
    assert court.view.voters == {1, 2, 3, 4}
    court.target.timeout.assert_not_awaited()

    async def slow_fetch(uid: int) -> Any:
        await asyncio.sleep(0)
        return court.members[uid]

    court.guild.fetch_member.side_effect = slow_fetch
    await asyncio.gather(court.click(member(5)), court.click(member(5)), court.click(member(6)))
    court.target.timeout.assert_awaited_once()
    assert court.target.timeout.call_args.args == (timedelta(minutes=10),)
    assert court.channel.history.call_count == 2
    assert len(court.view.voters) == 5 and court.view.is_finished()
    assert not court.feature.active
    assert court.message.edits[-1]["view"] is None
    assert "выдан таймаут" in court.message.edits[-1]["content"]
    assert all(edit["allowed_mentions"].to_dict() == no_mentions for edit in court.message.edits)


async def test_fixed_deadline_and_cooldown(court: Court) -> None:
    loop = asyncio.get_running_loop()
    before = loop.time()
    await court.start()
    deadline = court.view.deadline
    assert before + 120 <= deadline <= loop.time() + 120
    await court.click(court.author)
    await court.click(court.author)
    assert court.view.deadline == deadline
    court.view.deadline = loop.time()  # Even if the expiry callback hasn't run yet.
    await court.quorum()
    assert court.view.voters == {1}
    await court.view.on_timeout()
    assert EXPIRED in court.message.edits[-1]["content"]
    assert court.message.edits[-1]["view"] is None
    assert not court.feature.active
    await court.start()
    court.channel.send.assert_awaited_once()
    court.target.timeout.assert_not_awaited()


async def test_expires_without_clicks(court: Court, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ebilbot.features.votemute.VOTE_SECONDS", 0)
    await court.start()
    await asyncio.wait_for(court.view.wait(), timeout=1)
    assert EXPIRED in court.message.edits[-1]["content"]
    assert not court.feature.active


async def test_moderator_click_ends_vote(court: Court) -> None:
    await court.start()
    await court.click(member(12, manage_messages=True))
    assert STAFF_ACTIVE in court.message.edits[-1]["content"]
    assert not court.view.voters and not court.feature.active
    court.target.timeout.assert_not_awaited()


async def test_concurrent_launch_reserves_guild_while_checking(court: Court) -> None:
    async def slow_history(**kwargs: Any) -> AsyncIterator[Any]:
        await asyncio.sleep(0)
        yield SimpleNamespace(author=court.author)

    court.channel.history.side_effect = slow_history
    await asyncio.gather(court.start(), court.start())
    court.channel.history.assert_called_once()
    court.channel.send.assert_awaited_once()
    await court.feature.cog_unload()
    assert court.view.is_finished() and not court.feature.active


@pytest.mark.parametrize("stage", ["launch", "action"])
@pytest.mark.parametrize("problem", ["moderator", "unknown", "history", "missing_access"])
async def test_history_must_exclude_active_staff(court: Court, stage: str, problem: str) -> None:
    if stage == "action":
        await court.start()
    if problem == "moderator":
        moderator = member(51, manage_messages=True)
        court.members[51] = moderator
        court.messages = [(court.target, 5)] * 110 + [(moderator, 290)]
    elif problem == "unknown":
        court.messages = [(member(55), 10)]
    elif problem == "missing_access":
        court.app_permissions.read_message_history = False
    else:
        court.history_fails = True

    if stage == "launch":
        response = await court.start()
        court.channel.send.assert_not_awaited()
        result = response.edit_original_response.call_args.kwargs["content"]
    else:
        await court.quorum()
        result = court.message.edits[-1]["content"]
    assert (STAFF_ACTIVE if problem == "moderator" else CHECK_FAILED) in result
    assert not court.feature.active
    court.target.timeout.assert_not_awaited()


@pytest.mark.parametrize("stage", ["launch", "action"])
@pytest.mark.parametrize("problem", ["owner", "staff", "role", "bot", "timeout", "permission", "history"])
async def test_target_and_bot_checks(court: Court, stage: str, problem: str) -> None:
    if stage == "action":
        await court.start()
        # The slash command's original Member object can be stale.
        court.members[20] = member(20)
    target = court.members[20]
    if problem == "owner":
        court.guild.owner_id = target.id
    elif problem == "staff":
        target.guild_permissions.moderate_members = True
    elif problem == "role":
        target.top_role = court.me.top_role
    elif problem == "bot":
        target.bot = True
    elif problem == "timeout":
        target.is_timed_out.return_value = True
    elif problem == "permission":
        court.me.guild_permissions.moderate_members = False
    else:
        court.me.guild_permissions.read_message_history = False
    if stage == "launch":
        response = await court.start()
        court.channel.send.assert_not_awaited()
        assert response.response.send_message.call_args.kwargs["ephemeral"]
    else:
        await court.quorum()
        assert court.message.edits[-1]["view"] is None
    target.timeout.assert_not_awaited()
    court.target.timeout.assert_not_awaited()
    assert not court.feature.active


async def test_allowlist_and_self_target(court: Court) -> None:
    court.author = court.target
    await court.start()
    court.author = member(1)
    store = court.feature.services.store
    store.add_channel(court.guild.id, 90)
    await court.start()
    court.channel.send.assert_not_awaited()
    store.reset_channels(court.guild.id)
    await court.start()
    store.add_channel(court.guild.id, 90)
    await court.quorum()
    assert not court.view.voters
    court.target.timeout.assert_not_awaited()
    await court.view.on_timeout()


async def test_discord_error_closes_without_retry(court: Court) -> None:
    await court.start()
    court.target.timeout.side_effect = discord.Forbidden(Mock(status=403, reason="Forbidden"), "details")
    await court.quorum()
    await court.click(member(6))
    court.target.timeout.assert_awaited_once()
    assert "Не удалось выдать таймаут" in court.message.edits[-1]["content"]
    assert "details" not in court.message.edits[-1]["content"]
    assert court.view.is_finished() and not court.feature.active
