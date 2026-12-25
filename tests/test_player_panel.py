"""Music-player panel text, volume rules, and player commands."""

from __future__ import annotations

from typing import Any

from ebilbot.domain.player import (
    CONTROL_LOUDER,
    CONTROL_PAUSE,
    CONTROL_RESUME,
    PlayerSnapshot,
    clamp_volume,
    parse_volume,
    player_buttons,
    render_player_panel,
    step_volume,
    volume_factor,
)
from ebilbot.domain.queue import QueuedTrack
from ebilbot.features.player_panel import snapshot_for
from ebilbot.store import StateStore
from tests.fakes import FakeCtx, FakeGuild, FakeVoice


def test_volume_parse_clamp_and_step() -> None:
    assert clamp_volume(-4) == 0
    assert clamp_volume(140) == 100
    assert parse_volume("40") == 40
    assert parse_volume("40%") == 40
    assert isinstance(parse_volume("громко"), str)
    assert step_volume(100, 10) == 100
    assert step_volume(0, -10) == 0
    assert step_volume(40, -10) == 30
    assert volume_factor(40) == 0.4


def test_player_panel_shows_track_volume_and_pause_button() -> None:
    playing = PlayerSnapshot("Трек", 2, 70, False, True, False, uploader="Автор")
    text = render_player_panel(playing)
    assert "Автор — Трек" in text.description
    assert "70%" in text.description
    assert "В очереди: 2" in text.description
    labels = [button.label for button in player_buttons(playing)]
    assert labels[0] == "Пауза"
    assert CONTROL_PAUSE in {button.custom_id for button in player_buttons(playing)}
    paused = PlayerSnapshot("Трек", 0, 70, True, False, False)
    assert player_buttons(paused)[0].custom_id == CONTROL_RESUME
    assert CONTROL_LOUDER in {button.custom_id for button in player_buttons(paused)}


def test_player_volume_persists(tmp_path: Any) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path)
    assert store.player_volume(3) == 100
    assert store.set_player_volume(3, 40) == 40
    loaded = StateStore(path)
    assert loaded.player_volume(3) == 40
    loaded.set_player_volume(3, 100)
    assert StateStore(path).player_volume(3) == 100


async def test_volume_command_sets_and_shows_level(harness: Any) -> None:
    cog = harness.bot.get_cog("PlayerPanelFeature")
    volume = harness.bot.get_command("громкость")
    assert cog is not None and volume is not None
    guild = FakeGuild(11)
    ctx = FakeCtx(guild)
    await volume.callback(cog, ctx, level=None)
    assert "100%" in ctx.messages[0]["content"]
    await volume.callback(cog, ctx, level="35")
    assert harness.bot.services.store.player_volume(11) == 35
    assert "35%" in ctx.messages[1]["content"]
    await volume.callback(cog, ctx, level="нет")
    assert "числом" in ctx.messages[2]["content"]


async def test_player_and_now_playing_share_controls(harness: Any) -> None:
    cog = harness.bot.get_cog("PlayerPanelFeature")
    player = harness.bot.get_command("плеер")
    voice_cog = harness.bot.get_cog("VoiceFeature")
    assert cog is not None and player is not None and voice_cog is not None
    guild = FakeGuild(12)
    voice = FakeVoice()
    voice.play(object())
    guild.voice_client = voice
    ctx = FakeCtx(guild)
    ctx.voice_client = voice
    session = voice_cog.session_for(12)
    session.queue.start(QueuedTrack("Песня", "https://youtu.be/song", "Исполнитель"))
    session.queue.enqueue([QueuedTrack("Дальше", "https://youtu.be/next")])
    await player.callback(cog, ctx)
    embed = ctx.messages[0]["embed"]
    assert embed.title == "🎵 Сейчас играет"
    assert "Исполнитель — Песня" in embed.description
    assert "100%" in embed.description
    view = ctx.messages[0]["view"]
    labels = [item.label for item in view.children]
    assert "Пауза" in labels
    assert "Тише" in labels
    assert "Громче" in labels
    snapshot = snapshot_for(harness.bot.services.store, voice_cog, guild)
    assert snapshot.title == "Песня"
    assert snapshot.queued == 1
    assert all(item.emoji for item in view.children)
    assert view.timeout is None
    first = ctx.sent_message
    voice.pause()
    await voice_cog.now_playing(ctx)
    assert first and first.deleted
    assert "Пауза" in ctx.messages[-1]["embed"].description
    panel = ctx.messages[-1]["view"]
    assert panel.timeout is None
    voice.stop()
    session.queue.current = None
    await voice_cog.refresh_player_panel(guild.id)
    assert panel.timeout is None
    await voice_cog.leave(ctx)
    assert session.panel is None and panel.is_finished()
    assert [item.title for item in session.queue.upcoming] == ["Дальше"]
