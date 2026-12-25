"""Radio playback guards, system channel, and bot-message cleanup."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from ebilbot.domain.cleanup import should_cleanup_bot_message
from ebilbot.domain.panel import (
    CONTROL_CLEANUP_OFF,
    CONTROL_RADIO_BACKUPS,
    CONTROL_RADIO_CHANNEL,
    CONTROL_RADIO_DEFAULTS,
    CONTROL_RADIO_PRIMARY,
    CONTROL_SYSTEM_CHANNEL,
    SECTION_BOT,
    SECTION_RADIO,
    apply_control,
    controls_for,
    render_panel,
    take_snapshot,
)
from ebilbot.domain.player import (
    CONTROL_LOUDER,
    CONTROL_NEXT_STATION,
    CONTROL_PAUSE,
    CONTROL_PREVIOUS_STATION,
    CONTROL_QUIETER,
    CONTROL_RESUME,
    CONTROL_STATION,
    CONTROL_STOP,
)
from ebilbot.domain.lavalink import JVM_XMX, SYSTEMD_MEMORY_MAX, jvm_flags
from ebilbot.domain.radio import (
    DEBUG_STREAM_URL,
    OPUS_RECORD,
    RECORD_STREAM_URL,
    ROTATION,
    SELECTABLE,
    STATION_INDEX,
    TEST_STATIONS,
    adjacent_station,
    resolve_station,
)
from ebilbot.store import StateStore
from tests.fakes import FakeChannel, FakeCtx, FakeGuild, FakeVoice


def test_radio_record_uses_the_reachable_stream() -> None:
    assert "radiorecord.ru:8102" not in RECORD_STREAM_URL
    assert STATION_INDEX["record"].url == RECORD_STREAM_URL
    assert OPUS_RECORD.url == RECORD_STREAM_URL
    assert DEBUG_STREAM_URL == RECORD_STREAM_URL
    assert TEST_STATIONS[0].url == RECORD_STREAM_URL


def test_cleanup_skips_panels_and_protected_channels() -> None:
    assert should_cleanup_bot_message(
        enabled=True,
        channel_id=2,
        protected_channel_ids={9},
        has_components=False,
    )
    assert not should_cleanup_bot_message(
        enabled=True,
        channel_id=9,
        protected_channel_ids={9},
        has_components=False,
    )
    assert not should_cleanup_bot_message(
        enabled=True,
        channel_id=2,
        protected_channel_ids=set(),
        has_components=True,
    )
    assert not should_cleanup_bot_message(
        enabled=False,
        channel_id=2,
        protected_channel_ids=set(),
        has_components=False,
    )


def test_channel_settings_persist(tmp_path: Any) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path)
    assert store.cleanup_settings(1).enabled
    store.set_system_channel(1, 4)
    store.set_radio_channel(1, 5)
    store.set_cleanup(1, enabled=False, seconds=15)
    store.set_audit_channel(1, 6)
    store.add_twitch(1, "gaules", discord_channel_id=7, message="привет", is_live=False)
    loaded = StateStore(path)
    assert loaded.system_channel(1) == 4
    assert loaded.radio_channel(1) == 5
    assert loaded.cleanup_settings(1).seconds == 15
    assert not loaded.cleanup_settings(1).enabled
    assert loaded.protected_message_channels(1) == {4, 6, 7}


def test_lavalink_jvm_budget_stays_low() -> None:
    flags = " ".join(jvm_flags())
    assert f"-Xmx{JVM_XMX}" in flags
    assert JVM_XMX == "384m"
    assert SYSTEMD_MEMORY_MAX == "768M"
    assert "-XX:+UseSerialGC" in flags


def test_catalog_keys_full_names_and_wraparound() -> None:
    expected = {
        "powerplay": "J-Pop Powerplay",
        "asiadream": "Asia DREAM Radio",
        "sakura": "J-Pop Sakura",
        "kday": "93.5 KDAY",
        "generations": "Generations (Rap FR)",
        "181fm": "181.FM (Old School Hip-Hop / R&B)",
        "wefunk": "WEFUNK Radio",
        "urban": "Urbanradio.com",
        "jamfm": "JAM FM",
        "defjay": "DEFJAY",
    }
    for key, name in expected.items():
        station = resolve_station(key)
        assert station and station.name == name and station.url.startswith("https://")
        assert resolve_station(name.swapcase()) == station
    assert len({station.url for station in SELECTABLE}) == len(SELECTABLE) <= 25
    assert adjacent_station(SELECTABLE[0], -1) == SELECTABLE[-1]
    assert adjacent_station(SELECTABLE[-1], 1) == SELECTABLE[0]
    assert resolve_station("https://example.org/audio") is None


def test_radio_settings_persist_and_reset_per_guild(tmp_path: Any) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path)
    assert apply_control(store, 1, CONTROL_RADIO_PRIMARY, ("sakura",)).ok
    assert apply_control(store, 1, CONTROL_RADIO_BACKUPS, ("defjay", "wefunk")).ok
    assert not apply_control(store, 1, CONTROL_RADIO_PRIMARY, ("unknown",)).ok
    assert not apply_control(store, 1, CONTROL_RADIO_BACKUPS, ("sakura",)).ok
    store.set_radio_channel(1, None)
    store = StateStore(path)
    assert [s.key for s in store.radio_rotation(1)] == ["sakura", "wefunk", "defjay"]
    assert store.radio_rotation(2) == ROTATION
    assert apply_control(store, 1, CONTROL_RADIO_PRIMARY, ("wefunk",)).ok
    assert [s.key for s in store.radio_rotation(1)] == ["wefunk", "defjay"]
    assert apply_control(store, 1, CONTROL_RADIO_BACKUPS, ()).ok
    assert StateStore(path).radio_rotation(1) == (STATION_INDEX["wefunk"],)
    store.set_radio_channel(1, 5)
    assert apply_control(store, 1, CONTROL_RADIO_DEFAULTS).ok
    assert StateStore(path).radio_rotation(1) == ROTATION
    assert store.radio_channel(1) == 5


async def test_radio_settings_panel_and_admin_gate(harness: Any) -> None:
    guild = FakeGuild(3)
    ctx = FakeCtx(guild)
    await harness.bot.get_command("панель")(ctx, section="радио")
    view = ctx.messages[0]["view"]
    assert view.section == SECTION_RADIO
    assert "DFM" in ctx.messages[0]["embed"].description
    items = {item.custom_id: item for item in view.children}
    assert len(items[CONTROL_RADIO_PRIMARY].options) == len(SELECTABLE)
    assert items[CONTROL_RADIO_BACKUPS].min_values == 0
    assert [item.value for item in items[CONTROL_RADIO_BACKUPS].options if item.default] == ["europa", "record"]
    interaction = _interaction(guild, ctx.channel, None)
    await view.handle(interaction, CONTROL_RADIO_PRIMARY, ("sakura",))
    interaction.response.send_message.assert_awaited_once()
    assert harness.bot.services.store.radio_rotation(3) == ROTATION
    interaction.user.guild_permissions.administrator = True
    await view.handle(interaction, CONTROL_RADIO_PRIMARY, ("sakura",))
    assert harness.bot.services.store.radio_rotation(3)[0].key == "sakura"
    assert "J-Pop Sakura" in interaction.response.edit_message.await_args.kwargs["embed"].description


def _interaction(guild: FakeGuild, channel: FakeChannel, voice_channel: FakeChannel | None) -> Any:
    response = SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), defer=AsyncMock())
    response.is_done = lambda: response.defer.await_count > 0
    user = SimpleNamespace(
        voice=SimpleNamespace(channel=voice_channel),
        guild_permissions=SimpleNamespace(administrator=False),
    )
    return SimpleNamespace(
        user=user, channel=channel, guild=guild, guild_id=guild.id, response=response, message=None,
        edit_original_response=AsyncMock(), followup=SimpleNamespace(send=AsyncMock()),
    )


@pytest.fixture
def radio_ctx(harness: Any, monkeypatch: pytest.MonkeyPatch) -> FakeCtx:
    guild = FakeGuild(7)
    voice = FakeVoice()
    voice.channel = FakeChannel(10, "music")
    voice.guild = guild
    guild.voice_client = voice
    ctx = FakeCtx(guild)
    ctx.voice_client = voice
    monkeypatch.setattr(harness.bot, "get_guild", lambda guild_id: guild)
    monkeypatch.setattr(harness.bot.get_cog("VoiceFeature"), "_ensure_voice", AsyncMock(return_value=voice))
    return ctx


async def test_radio_commands_use_backups_and_allow_one_off_selection(harness: Any, radio_ctx: Any) -> None:
    store = harness.bot.services.store
    cog = harness.bot.get_cog("VoiceFeature")
    apply_control(store, 7, CONTROL_RADIO_PRIMARY, ("sakura",))
    apply_control(store, 7, CONTROL_RADIO_BACKUPS, ("kday",))
    store.set_player_volume(7, 50)
    cog._play_once = AsyncMock(side_effect=[False, True, True])
    await cog.radio(radio_ctx)
    assert [call.args[1] for call in cog._play_once.await_args_list] == [
        STATION_INDEX["sakura"].url, STATION_INDEX["kday"].url,
    ]
    assert "93.5 KDAY" in radio_ctx.messages[-1]["embed"].description
    await cog.radio_select(radio_ctx, station_name="Asia DREAM Radio")
    assert cog.session_for(7).radio == STATION_INDEX["asiadream"]
    assert store.radio_rotation(7)[0].key == "sakura"
    await cog.radio(radio_ctx, station_name="https://example.org/audio")
    assert cog._play_once.await_count == 3
    assert "не найдена" in radio_ctx.messages[-1]["content"]
    await cog.radio_select(radio_ctx)
    assert len(radio_ctx.messages[-1]["embed"].fields) == len(SELECTABLE)


async def test_radio_panel_controls_and_access(harness: Any, radio_ctx: Any) -> None:
    voice = radio_ctx.voice_client
    cog = harness.bot.get_cog("VoiceFeature")
    await harness.bot.get_command("радио")(radio_ctx, station_name="J-Pop Sakura")
    view = radio_ctx.messages[-1]["view"]
    items = {item.custom_id: item for item in view.children}
    assert len(items[CONTROL_STATION].options) == len(SELECTABLE)
    assert [item.value for item in items[CONTROL_STATION].options if item.default] == ["sakura"]
    assert voice.is_playing() and voice.volume == 100
    outsider = _interaction(radio_ctx.guild, radio_ctx.channel, FakeChannel(11))
    await view.handle(outsider, CONTROL_NEXT_STATION)
    outsider.response.send_message.assert_awaited_once()
    assert cog.session_for(7).radio.key == "sakura"
    interaction = _interaction(radio_ctx.guild, radio_ctx.channel, voice.channel)
    await items[CONTROL_PAUSE].callback(interaction)
    assert voice.is_paused()
    await view.handle(interaction, CONTROL_RESUME)
    assert voice.is_playing()
    await view.handle(interaction, CONTROL_QUIETER)
    assert voice.volume == 90
    await view.handle(interaction, CONTROL_NEXT_STATION)
    assert cog.session_for(7).radio.key == "kday" and voice.volume == 90
    await view.handle(interaction, CONTROL_PREVIOUS_STATION)
    assert cog.session_for(7).radio.key == "sakura"
    await view.handle(interaction, CONTROL_STATION, "wefunk")
    assert cog.session_for(7).radio.key == "wefunk"
    assert "WEFUNK Radio" in interaction.edit_original_response.await_args.kwargs["embed"].description
    await view.handle(interaction, CONTROL_LOUDER)
    assert voice.volume == 100
    harness.bot.services.store.set_radio_channel(7, 999)
    await view.handle(interaction, CONTROL_STOP)
    assert voice.is_playing()
    harness.bot.services.store.set_radio_channel(7, None)
    await view.handle(interaction, CONTROL_STOP)
    assert not voice.is_playing() and cog.session_for(7).radio is None
    assert CONTROL_STATION not in {item.custom_id for item in view.children}
    await cog.cog_unload()


async def test_only_current_stream_end_releases_player(harness: Any, radio_ctx: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    await cog.radio(radio_ctx, station_name="wefunk")
    session = cog.session_for(7)
    panel = session.panel
    await cog._on_radio_end(7, session.generation)
    assert session.radio and panel.timeout is None
    radio_ctx.voice_client.stop()
    await cog._on_radio_end(7, session.generation - 1)
    assert session.radio and panel.timeout is None
    await cog._on_radio_end(7, session.generation)
    assert session.radio is None and panel.timeout is not None
    await cog.cog_unload()


async def test_stop_during_radio_start_cancels_backups(harness: Any, radio_ctx: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")

    async def stop_on_first(*args: Any, **kwargs: Any) -> bool:
        await cog.stop_current(7, radio_ctx.voice_client)
        return False

    cog._play_once = AsyncMock(side_effect=stop_on_first)
    await cog.radio(radio_ctx)
    cog._play_once.assert_awaited_once()
    assert cog.session_for(7).radio is None
    assert "отменено" in radio_ctx.messages[-1]["content"]
    await cog.cog_unload()


async def test_failed_station_switch_restores_audio_and_controls(harness: Any, radio_ctx: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    await cog.radio(radio_ctx, station_name="wefunk")
    view = radio_ctx.messages[-1]["view"]
    interaction = _interaction(radio_ctx.guild, radio_ctx.channel, radio_ctx.voice_client.channel)
    original = cog._play_once

    async def fail_kday(voice: Any, url: str, *args: Any, **kwargs: Any) -> bool:
        if url == STATION_INDEX["kday"].url:
            return False
        return await original(voice, url, *args, **kwargs)

    cog._play_once = fail_kday
    await view.handle(interaction, CONTROL_STATION, "kday")
    assert cog.session_for(7).radio.key == "wefunk"
    assert radio_ctx.voice_client.is_playing()
    assert "Вернулся к WEFUNK Radio" in interaction.edit_original_response.await_args.kwargs["embed"].description


async def test_reopened_opus_panel_rejects_stale_controls(harness: Any, radio_ctx: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    await cog.radio_fix(radio_ctx)
    old = radio_ctx.messages[-1]["view"]
    assert CONTROL_QUIETER in {item.custom_id for item in old.children}
    await harness.bot.get_command("плеер")(radio_ctx)
    new = radio_ctx.messages[-1]["view"]
    interaction = _interaction(radio_ctx.guild, radio_ctx.channel, radio_ctx.voice_client.channel)
    await old.handle(interaction, CONTROL_STOP)
    assert "устарела" in interaction.response.send_message.await_args.args[0]
    await old.on_timeout()
    await new.handle(interaction, CONTROL_NEXT_STATION)
    assert cog.session_for(7).radio.key == "bluford"
    assert CONTROL_QUIETER in {item.custom_id for item in new.children}


def test_panel_sets_system_and_radio_channels(tmp_path: Any) -> None:
    store = StateStore(tmp_path / "state.json")
    assert apply_control(store, 1, CONTROL_SYSTEM_CHANNEL, ("12",)).ok
    assert apply_control(store, 1, CONTROL_RADIO_CHANNEL, ("13",)).ok
    assert store.system_channel(1) == 12
    assert store.radio_channel(1) == 13
    assert apply_control(store, 1, CONTROL_CLEANUP_OFF).ok
    assert not store.cleanup_settings(1).enabled
    snapshot = take_snapshot(store, 1, "бот", None, {12: "ops", 13: "music"})
    assert snapshot.section == SECTION_BOT
    labels = {item.custom_id: item.label for item in controls_for(snapshot)}
    assert labels["ebil:bot:system"] == "Канал системных сообщений"
    assert labels["ebil:bot:radio"] == "Канал радио"
    text = render_panel(snapshot)
    assert "<#12>" in text.description
    assert "<#13>" in text.description
    assert "выключена" in text.description


async def test_radio_commands_stay_in_the_chosen_channel(harness: Any) -> None:
    harness.bot.services.store.set_radio_channel(3, 9)
    cog = harness.bot.get_cog("VoiceFeature")
    assert cog is not None
    guild = FakeGuild(3)
    wrong = FakeCtx(guild, guild.add(FakeChannel(4, "general")))
    assert await cog.cog_check(wrong) is False
    assert "<#9>" in wrong.messages[0]["content"]
    right = FakeCtx(guild, guild.add(FakeChannel(9, "music")))
    assert await cog.cog_check(right) is True


async def test_channel_commands_save_system_radio_and_cleanup(harness: Any) -> None:
    cog = harness.bot.get_cog("ChannelFeature")
    assert cog is not None
    guild = FakeGuild(8)
    ctx = FakeCtx(guild, guild.add(FakeChannel(4, "ops")))
    await cog.channel_system(ctx)
    await cog.channel_radio(ctx, target="<#15>")
    await cog.channel_cleanup(ctx, target="20")
    store = harness.bot.services.store
    assert store.system_channel(8) == 4
    assert store.radio_channel(8) == 15
    assert store.cleanup_settings(8).enabled
    assert store.cleanup_settings(8).seconds == 20
    await cog.channel_system(ctx, target="сброс")
    assert store.system_channel(8) is None


async def test_command_error_goes_to_the_system_channel(harness: Any) -> None:
    from ebilbot.command_guard import safe_reply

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
    await safe_reply(ctx, "Произошла ошибка при выполнении команды.", command_name="время")
    assert system.sent == ["Произошла ошибка при выполнении команды."]
    assert ctx.messages[0]["content"] == "Подробности в <#9>."
