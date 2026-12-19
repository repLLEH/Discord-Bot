"""Radio playback guards, system channel, and bot-message cleanup."""

from typing import Any

from ebilbot.domain.cleanup import should_cleanup_bot_message
from ebilbot.domain.panel import (
    CONTROL_CLEANUP_OFF,
    CONTROL_RADIO_CHANNEL,
    CONTROL_SYSTEM_CHANNEL,
    SECTION_BOT,
    apply_control,
    controls_for,
    render_panel,
    take_snapshot,
)
from ebilbot.domain.radio import STABLE_FFMPEG
from ebilbot.store import StateStore
from tests.fakes import FakeChannel, FakeCtx, FakeGuild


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


def test_radio_ffmpeg_does_not_override_pcm_layout() -> None:
    options = f"{STABLE_FFMPEG['before_options']} {STABLE_FFMPEG['options']}"
    assert "-bufsize" not in options
    assert "pcm_s16le" not in options
    assert "-rw_timeout" in options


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
