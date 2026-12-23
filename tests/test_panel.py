"""Settings-panel controls. No Discord gateway: the rules talk to the JSON store."""

from __future__ import annotations

from typing import Any

from ebilbot.domain.audit import EVENT_TYPES, KNOWN_EVENT_KEYS
from ebilbot.domain.panel import (
    CONTROL_AUDIT_IGNORE,
    CONTROL_AUDIT_ALL_OFF,
    CONTROL_AUDIT_ALL_ON,
    CONTROL_AUDIT_CHANNEL,
    CONTROL_AUDIT_RESET,
    CONTROL_AUDIT_TYPES,
    CONTROL_CHANNELS_ADD,
    CONTROL_CHANNELS_REMOVE,
    CONTROL_CHANNELS_RESET,
    CONTROL_TWITCH_ADD,
    CONTROL_TWITCH_REMOVE,
    SECTION_AUDIT,
    SECTION_CHANNELS,
    SECTION_STARBOARD,
    SECTION_TWITCH,
    CONTROL_STARBOARD_ANY_OFF,
    CONTROL_STARBOARD_ANY_ON,
    CONTROL_STARBOARD_CHANNEL,
    CONTROL_STARBOARD_EMOJI,
    CONTROL_STARBOARD_OFF,
    CONTROL_STARBOARD_THRESHOLD,
    apply_control,
    apply_twitch_add,
    apply_twitch_message,
    audit_keys_from_selection,
    controls_for,
    normalize_section,
    panel_allowed,
    panel_interaction_allowed,
    render_panel,
    take_snapshot,
    twitch_add_blockers,
)
from ebilbot.domain.starboard import StarboardSettings
from ebilbot.features.settings_panel import SettingsPanel
from ebilbot.store import StateStore
from tests.fakes import FakeChannel, FakeCtx, FakeGuild


def test_audit_selection_filters_unknown_values_and_aliases() -> None:
    keys = audit_keys_from_selection(["вход", "bogus", "member_ban", "member_ban", "3"])
    assert keys == ["member_ban", "member_join"]
    assert audit_keys_from_selection(()) == []


def test_only_administrators_may_use_the_panel() -> None:
    assert panel_allowed(True)
    assert not panel_allowed(False)
    assert panel_interaction_allowed(is_administrator=True, guild_id=5, panel_guild_id=5)
    assert not panel_interaction_allowed(is_administrator=True, guild_id=9, panel_guild_id=5)
    assert not panel_interaction_allowed(is_administrator=False, guild_id=5, panel_guild_id=5)


def test_audit_controls_toggle_types_without_dropping_the_channel(tmp_path: Any) -> None:
    store = StateStore(tmp_path / "state.json")
    assert apply_control(store, 1, CONTROL_AUDIT_CHANNEL, ("15",)).ok
    assert store.audit_settings(1).channel_id == 15

    selected = apply_control(store, 1, CONTROL_AUDIT_TYPES, ("member_join", "nope", "delete"))
    assert selected.ok
    assert store.audit_settings(1).enabled == frozenset({"member_join", "message_delete"})

    assert apply_control(store, 1, CONTROL_AUDIT_ALL_ON).ok
    assert store.audit_settings(1).enabled == KNOWN_EVENT_KEYS
    assert store.audit_settings(1).channel_id == 15

    assert apply_control(store, 1, CONTROL_AUDIT_ALL_OFF).ok
    assert store.audit_settings(1).enabled == frozenset()
    assert store.audit_settings(1).channel_id == 15

    reset = apply_control(store, 1, CONTROL_AUDIT_RESET)
    assert reset.ok
    assert store.audit_settings(1).channel_id is None
    assert "сохранены" in reset.notice

    assert not apply_control(store, 1, CONTROL_AUDIT_CHANNEL, ("0", "abc")).ok
    assert store.audit_settings(1).channel_id is None
    assert not apply_control(store, 1, "ebil:nope").ok


def test_allowlist_and_twitch_controls_use_the_same_store(tmp_path: Any) -> None:
    store = StateStore(tmp_path / "state.json")
    assert apply_control(store, 4, CONTROL_CHANNELS_ADD, ("8",)).ok
    assert not apply_control(store, 4, CONTROL_CHANNELS_ADD, ("8",)).ok
    assert store.allowed_channels(4) == [8]
    assert apply_control(store, 4, CONTROL_CHANNELS_REMOVE, ("8",)).ok
    assert store.allows(4, 3)
    store.add_channel(4, 8)
    assert apply_control(store, 4, CONTROL_CHANNELS_RESET).ok
    assert store.allows(4, 99)

    blocked = twitch_add_blockers("  ", 5)
    assert blocked is not None
    assert twitch_add_blockers("gaules", None) is not None
    assert twitch_add_blockers("https://twitch.tv/Gaules", 5) is None

    added = apply_twitch_add(store, 4, "https://twitch.tv/Gaules", 5, "", is_live=True)
    assert added.ok
    saved = store.twitch_subscriptions(4)[0]
    assert saved.channel_name == "gaules"
    assert saved.discord_channel_id == 5
    assert saved.is_live is True
    assert "gaules" in saved.message

    edited = apply_twitch_message(store, 4, "gaules", "поехали")
    assert edited.ok
    assert store.twitch_subscriptions(4)[0].message == "поехали"
    assert store.twitch_subscriptions(4)[0].is_live is True
    assert not apply_twitch_message(store, 4, "gaules", "  ").ok

    assert apply_control(store, 4, CONTROL_TWITCH_REMOVE, ("Gaules",)).ok
    assert store.twitch_subscriptions(4) == []
    assert not apply_control(store, 4, CONTROL_TWITCH_ADD).ok


def test_panel_specs_use_russian_labels_and_english_ids(tmp_path: Any) -> None:
    store = StateStore(tmp_path / "state.json")
    store.set_audit_channel(2, 15)
    store.set_audit_event(2, "member_join", True)
    store.add_channel(2, 15)
    store.add_twitch(2, "gaules", discord_channel_id=15, message="привет", is_live=False)

    audit = take_snapshot(store, 2, "журнал", None, {15: "mods"})
    assert audit.section == SECTION_AUDIT
    specs = {item.custom_id: item for item in controls_for(audit)}
    assert specs["ebil:audit:channel"].kind == "channel"
    assert specs["ebil:audit:channel"].label == "Канал журнала"
    assert specs["ebil:audit:reset"].label == "Сбросить канал"
    assert specs["ebil:audit:all_on"].label == "Включить все"
    assert specs["ebil:audit:all_off"].label == "Выключить все"
    assert specs["ebil:audit:ignore"].kind == "user"
    assert specs["ebil:audit:ignore"].label == "Добавить в исключения"
    types = specs["ebil:audit:types"]
    assert types.min_values == 0
    assert [option.value for option in types.options] == [item.key for item in EVENT_TYPES]
    enabled = {option.value for option in types.options if option.default}
    assert enabled == frozenset({"member_join"})
    assert types.options[0].label == "Вход участника"
    text = render_panel(audit, notice="Канал журнала: <#15>.")
    assert "вкл" in text.description
    assert "<#15>" in text.description
    assert "Канал журнала" in text.description
    assert "Исключения: нет" in text.description
    assert apply_control(store, 2, CONTROL_AUDIT_IGNORE, ("88",)).ok
    assert store.audit_settings(2).ignored_users == frozenset({88})
    ignored_panel = take_snapshot(store, 2, "журнал", None, {15: "mods"})
    assert "<@88>" in render_panel(ignored_panel).description

    channels = take_snapshot(store, 2, SECTION_CHANNELS, None, {15: "mods"})
    channel_specs = {item.custom_id: item for item in controls_for(channels)}
    assert channel_specs["ebil:channels:add"].label == "Добавить канал"
    assert channel_specs["ebil:channels:reset"].label == "Сбросить список"
    assert channel_specs["ebil:channels:remove"].options[0].value == "15"
    assert "mods" in render_panel(channels).description

    twitch = take_snapshot(store, 2, SECTION_TWITCH, 15, {15: "mods"})
    twitch_specs = controls_for(twitch)
    labels = {item.custom_id: item.label for item in twitch_specs}
    assert labels["ebil:twitch:destination"] == "Канал для уведомлений"
    assert labels["ebil:twitch:add"] == "Добавить подписку"
    assert labels["ebil:twitch:remove"] == "Удалить подписку"
    assert labels["ebil:twitch:message"] == "Изменить сообщение"
    assert "gaules" in render_panel(twitch).description
    assert normalize_section("неизвестно") == SECTION_AUDIT


async def test_panel_command_opens_the_audit_view(harness: Any) -> None:
    cog = harness.bot.get_cog("SettingsPanelFeature")
    assert cog is not None
    harness.bot.services.store.set_audit_event(3, "voice_move", True)
    guild = FakeGuild(3)
    ctx = FakeCtx(guild, guild.add(FakeChannel(9, "mods")))
    await cog.panel(ctx)
    view = ctx.messages[0]["view"]
    assert isinstance(view, SettingsPanel)
    custom_ids = [item.custom_id for item in view.children]
    assert "ebil:audit:types" in custom_ids
    assert "ebil:audit:all_on" in custom_ids
    assert "ebil:audit:ignore" in custom_ids
    labels = [getattr(item, "label", None) or getattr(item, "placeholder", None) for item in view.children]
    assert "Включить все" in labels
    assert "Выключить все" in labels
    assert "Сбросить канал" in labels
    embed = ctx.messages[0]["embed"]
    assert "voice_move" in embed.description
    assert "вкл" in embed.description
    assert "администратор" in embed.footer.text.lower()


def test_starboard_panel_controls_write_the_same_store(tmp_path: Any) -> None:
    store = StateStore(tmp_path / "state.json")
    snapshot = take_snapshot(store, 7, "зал", None)
    assert snapshot.section == SECTION_STARBOARD
    assert snapshot.starboard == StarboardSettings()
    labels = {item.custom_id: item.label for item in controls_for(snapshot)}
    assert labels[CONTROL_STARBOARD_CHANNEL] == "Канал зала славы"
    assert labels[CONTROL_STARBOARD_OFF] == "Выключить зал"
    assert labels[CONTROL_STARBOARD_ANY_ON] == "Любые вкл"
    assert labels[CONTROL_STARBOARD_ANY_OFF] == "Любые выкл"
    assert labels[CONTROL_STARBOARD_THRESHOLD] == "Задать порог"
    assert labels[CONTROL_STARBOARD_EMOJI] == "Задать реакцию"
    text = render_panel(snapshot)
    assert "выключен" in text.description
    assert "Любые реакции: вкл" in text.description

    store.add_channel(7, 10)
    blocked = apply_control(store, 7, CONTROL_STARBOARD_CHANNEL, ("20",))
    assert not blocked.ok
    store.add_channel(7, 20)
    assert apply_control(store, 7, CONTROL_STARBOARD_CHANNEL, ("20",)).ok
    assert apply_control(store, 7, CONTROL_STARBOARD_THRESHOLD, ("7",)).ok
    assert apply_control(store, 7, CONTROL_STARBOARD_EMOJI, ("🔥",)).ok
    assert apply_control(store, 7, CONTROL_STARBOARD_ANY_OFF).ok
    assert store.starboard_settings(7) == StarboardSettings(20, "🔥", 7, False)
    enabled = take_snapshot(store, 7, SECTION_STARBOARD, None)
    assert "<#20>" in render_panel(enabled).description
    assert "🔥" in render_panel(enabled).description
    assert apply_control(store, 7, CONTROL_STARBOARD_ANY_ON).ok
    assert store.starboard_settings(7).any_reactions is True
    assert not apply_control(store, 7, CONTROL_STARBOARD_THRESHOLD, ("0",)).ok
    assert not apply_control(store, 7, CONTROL_STARBOARD_EMOJI, ("текст",)).ok
    assert apply_control(store, 7, CONTROL_STARBOARD_OFF).ok
    assert store.starboard_settings(7) == StarboardSettings(None, "🔥", 7, True)
    assert normalize_section("starboard") == SECTION_STARBOARD


async def test_panel_command_opens_the_starboard_view(harness: Any) -> None:
    cog = harness.bot.get_cog("SettingsPanelFeature")
    assert cog is not None
    guild = FakeGuild(3)
    ctx = FakeCtx(guild, guild.add(FakeChannel(9, "mods")))
    await cog.panel(ctx, section="зал")
    view = ctx.messages[0]["view"]
    assert isinstance(view, SettingsPanel)
    custom_ids = [item.custom_id for item in view.children]
    assert CONTROL_STARBOARD_CHANNEL in custom_ids
    assert CONTROL_STARBOARD_THRESHOLD in custom_ids
    assert CONTROL_STARBOARD_EMOJI in custom_ids
    embed = ctx.messages[0]["embed"]
    assert embed.title == "⭐ Зал славы"
    assert "Любые реакции: вкл" in embed.description
