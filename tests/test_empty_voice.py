from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from ebilbot.domain.queue import QueuedTrack
from tests.fakes import FakeGuild, FakeVoice


def _person(guild: FakeGuild, *, bot: bool = False) -> Any:
    return SimpleNamespace(bot=bot, guild=guild)


@pytest.fixture
def setup(harness: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr("ebilbot.features.voice.ALONE_DISCONNECT_SECONDS", 0.01)
    guild = FakeGuild(5)
    voice = FakeVoice()
    listener = _person(guild)
    voice.channel = SimpleNamespace(members=[_person(guild, bot=True), listener])
    guild.voice_client = voice
    cog = harness.bot.get_cog("VoiceFeature")
    session = cog.session_for(guild.id)
    session.queue.start(QueuedTrack("Трек", "https://youtu.be/track"))
    session.queue.enqueue([QueuedTrack("Ещё", "https://youtu.be/more")])
    voice.play(object())
    return SimpleNamespace(cog=cog, guild=guild, voice=voice, listener=listener, session=session)


async def _update(s: Any) -> None:
    await s.cog.on_voice_state_update(s.listener, None, None)


async def test_leaves_when_only_bots_remain(setup: Any) -> None:
    await _update(setup)
    assert setup.session.alone_task is None
    setup.voice.channel.members = [m for m in setup.voice.channel.members if m.bot]
    await _update(setup)
    await asyncio.sleep(0.05)
    assert setup.voice.disconnected
    assert setup.session.queue.current is not None
    assert [item.title for item in setup.session.queue.upcoming] == ["Ещё"]
    assert setup.session.alone_task is None


async def test_returning_listener_cancels_disconnect(setup: Any) -> None:
    members = setup.voice.channel.members
    setup.voice.channel.members = [m for m in members if m.bot]
    await _update(setup)
    setup.voice.channel.members = members
    await _update(setup)
    await asyncio.sleep(0.05)
    assert not setup.voice.disconnected and setup.voice.is_playing()
    assert setup.session.queue.current is not None


async def test_listener_returning_during_grace_is_rechecked(setup: Any) -> None:
    members = setup.voice.channel.members
    setup.voice.channel.members = [m for m in members if m.bot]
    await _update(setup)
    setup.voice.channel.members = members
    await asyncio.sleep(0.05)
    assert not setup.voice.disconnected
