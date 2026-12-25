"""Audit-log type filter, JSON settings, and the command path."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import discord
import pytest

from ebilbot.domain.audit import (
    KNOWN_EVENT_KEYS,
    collection_change_summary,
    is_all_events_word,
    member_update_summary,
    message_edit_summary,
    parse_channel_id,
    parse_user_id,
    resolve_event_key,
    should_log,
    user_is_ignored,
    voice_event_key,
)
from ebilbot.store import StateStore
from tests.fakes import FakeChannel, FakeCtx, FakeGuild


def test_should_log_requires_a_known_enabled_type() -> None:
    assert not should_log((), "member_join")
    assert not should_log({"member_join"}, "voice_move")
    assert not should_log({"not_a_type", "member_join"}, "not_a_type")
    assert should_log({"member_join"}, "member_join")
    assert "member_ban" in KNOWN_EVENT_KEYS
    assert "voice_join" in KNOWN_EVENT_KEYS
    assert "voice_leave" in KNOWN_EVENT_KEYS
    assert "voice_move" in KNOWN_EVENT_KEYS


def test_resolve_event_key_accepts_aliases_and_all() -> None:
    assert resolve_event_key("Вход") == "member_join"
    assert resolve_event_key("delete") == "message_delete"
    assert resolve_event_key("member_ban") == "member_ban"
    assert resolve_event_key("nope") is None
    assert is_all_events_word("ВСЕ")
    assert is_all_events_word("all")
    assert not is_all_events_word("member_join")


def test_voice_filter_ignores_mute_in_the_same_channel() -> None:
    assert voice_event_key(10, 10) is None
    assert voice_event_key(None, None) is None
    assert voice_event_key(None, 10) == "voice_join"
    assert voice_event_key(10, None) == "voice_leave"
    assert voice_event_key(10, 11) == "voice_move"


def test_member_and_message_filters() -> None:
    assert member_update_summary("Ann", "Ann", ["@everyone"], ["@everyone"]) is None
    text = member_update_summary("Ann", "Bob", ["Mod"], ["Mod", "DJ"])
    assert text is not None
    assert "Ann" in text and "Bob" in text and "DJ" in text
    assert message_edit_summary("то же", "то же") is None
    edited = message_edit_summary("было", "стало")
    assert edited is not None and "стало" in edited
    assert parse_channel_id("<#15>") == 15
    assert parse_channel_id("15") == 15
    assert parse_channel_id("0") is None
    assert parse_channel_id("общий") is None
    assert parse_user_id("<@15>") == 15
    assert parse_user_id("<@!16>") == 16
    assert parse_user_id("17") == 17
    assert parse_user_id("ник") is None
    assert user_is_ignored({15}, 15)
    assert not user_is_ignored({15}, 16)
    assert not user_is_ignored({15}, None)
    assert collection_change_summary([(1, "a")], [(1, "a")]) is None
    renamed = collection_change_summary([(1, "a")], [(1, "b"), (2, "c")])
    assert renamed is not None and "c" in renamed and "a → b" in renamed


def test_audit_settings_persist_and_ignore_unknown_keys(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path)
    assert store.audit_settings(7).channel_id is None
    assert store.audit_settings(7).enabled == frozenset()

    store.set_audit_channel(7, 42)
    store.set_audit_event(7, "member_join", True)
    store.set_audit_event(7, "not_a_type", True)
    store.set_audit_event(7, "voice_move", True)
    store.add_twitch(7, "gaules", discord_channel_id=42, message="привет", is_live=False)

    reloaded = StateStore(path)
    settings = reloaded.audit_settings(7)
    assert settings.channel_id == 42
    assert settings.enabled == frozenset({"member_join", "voice_move"})
    assert reloaded.twitch_subscriptions(7)[0].channel_name == "gaules"

    reloaded.set_audit_event(7, "member_join", False)
    reloaded.set_audit_channel(7, None)
    assert reloaded.audit_settings(7).enabled == frozenset({"voice_move"})
    assert reloaded.audit_settings(7).channel_id is None
    assert StateStore(path).twitch_subscriptions(7)

    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["guilds"]["7"]["audit"] = {"channel_id": 9, "enabled": ["message_edit", "bogus", 3]}
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = StateStore(path)
    assert loaded.audit_settings(7).channel_id == 9
    assert loaded.audit_settings(7).enabled == frozenset({"message_edit"})

    loaded.set_audit_events(7, KNOWN_EVENT_KEYS)
    assert loaded.audit_settings(7).enabled == KNOWN_EVENT_KEYS
    loaded.set_audit_events(7, ())
    loaded.set_audit_channel(7, None)
    assert loaded.audit_settings(7).enabled == frozenset()
    assert "audit" not in json.loads(path.read_text(encoding="utf-8"))["guilds"]["7"]

    loaded.set_audit_ignored(7, 55, True)
    loaded.set_audit_ignored(7, 55, True)
    assert loaded.audit_settings(7).ignored_users == frozenset({55})
    assert StateStore(path).audit_settings(7).ignored_users == frozenset({55})
    loaded.set_audit_ignored(7, 55, False)
    assert loaded.audit_settings(7).ignored_users == frozenset()
    assert "audit" not in json.loads(path.read_text(encoding="utf-8"))["guilds"]["7"]


class _Sink:
    def __init__(self) -> None:
        self.guild = SimpleNamespace(id=42)
        self.sent: list[dict[str, Any]] = []

    async def send(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)


class _Person:
    def __init__(self, name: str, nick: str | None = None, roles: list[Any] | None = None) -> None:
        self.id = 3
        self.mention = "<@3>"
        self.name = name
        self.nick = nick
        self.roles = roles or []
        self.guild = SimpleNamespace(id=42)

    def __str__(self) -> str:
        return self.name


def _cog(harness: Any) -> Any:
    cog = harness.bot.get_cog("AuditLogFeature")
    assert cog is not None
    return cog


def _arm(harness: Any, *keys: str, channel_id: int = 9) -> _Sink:
    store = harness.bot.services.store
    store.set_audit_channel(42, channel_id)
    store.set_audit_events(42, keys)
    sink = _Sink()
    cog = _cog(harness)
    cog.bot.get_channel = lambda requested: sink if requested == channel_id else None
    return sink


async def test_log_commands_toggle_types_and_channel(harness: Any) -> None:
    cog = _cog(harness)
    guild = FakeGuild(42)
    channel = guild.add(FakeChannel(7, "mods"))
    ctx = FakeCtx(guild, channel)

    await cog.audit_on(ctx, event_name="вход")
    assert harness.bot.services.store.audit_settings(42).enabled == frozenset({"member_join"})
    assert "Канал журнала ещё не задан" in ctx.messages[0]["content"]

    await cog.audit_channel(ctx)
    assert harness.bot.services.store.audit_settings(42).channel_id == 7

    await cog.audit_channel(ctx, target="<#15>")
    assert harness.bot.services.store.audit_settings(42).channel_id == 15

    bad = FakeCtx(guild, channel)
    await cog.audit_channel(bad, target="общий")
    assert "числовым id" in bad.messages[0]["content"]
    assert harness.bot.services.store.audit_settings(42).channel_id == 15

    await cog.audit_on(ctx, event_name="все")
    assert harness.bot.services.store.audit_settings(42).enabled == KNOWN_EVENT_KEYS

    await cog.audit_off(ctx, event_name="delete")
    assert "message_delete" not in harness.bot.services.store.audit_settings(42).enabled

    unknown = FakeCtx(guild, channel)
    await cog.audit_on(unknown, event_name="nope")
    assert "Неизвестный тип" in unknown.messages[0]["content"]

    listed = FakeCtx(guild, channel)
    await cog.audit_list(listed)
    description = listed.messages[0]["embed"].description
    assert "<#15>" in description
    assert "`message_delete`" in description
    assert "выкл" in description
    assert "`member_join`" in description

    await cog.audit_reset(ctx)
    assert harness.bot.services.store.audit_settings(42).channel_id is None

    ignored = FakeCtx(guild, channel)
    await cog.audit_ignore(ignored, target="<@3>")
    assert harness.bot.services.store.audit_settings(42).ignored_users == frozenset({3})
    await cog.audit_ignore(ignored, target="3")
    assert "уже в исключениях" in ignored.messages[-1]["content"]
    listed_ignored = FakeCtx(guild, channel)
    await cog.audit_list(listed_ignored)
    assert "<@3>" in listed_ignored.messages[0]["embed"].description
    await cog.audit_unignore(ignored, target="<@!3>")
    assert harness.bot.services.store.audit_settings(42).ignored_users == frozenset()
    bad_user = FakeCtx(guild, channel)
    await cog.audit_ignore(bad_user, target="ник")
    assert "упоминанием" in bad_user.messages[0]["content"]


async def test_listeners_honor_type_filter_and_skip_the_log_channel(harness: Any) -> None:
    cog = _cog(harness)
    sink = _arm(harness, "message_delete", "voice_move", "member_update")

    await cog.on_raw_message_delete(SimpleNamespace(guild_id=42, channel_id=9, cached_message=None))
    assert sink.sent == []

    await cog.on_raw_message_delete(SimpleNamespace(guild_id=42, channel_id=5, cached_message=None))
    assert sink.sent[0]["embed"].title == "Удаление сообщения"
    assert "не в кэше" in sink.sent[0]["embed"].description
    assert "Инициатор:" in sink.sent[0]["embed"].description

    person = _Person("Ann")
    room = SimpleNamespace(id=10, name="лобби")
    await cog.on_voice_state_update(
        person,
        SimpleNamespace(channel=room),
        SimpleNamespace(channel=room),
    )
    assert len(sink.sent) == 1

    other = SimpleNamespace(id=11, name="сцена")
    await cog.on_voice_state_update(
        person,
        SimpleNamespace(channel=room),
        SimpleNamespace(channel=other),
    )
    assert sink.sent[-1]["embed"].title == "Переход между голосовыми"
    assert "лобби" in sink.sent[-1]["embed"].description

    same = _Person("Ann", nick="Ann", roles=[SimpleNamespace(name="@everyone")])
    await cog.on_member_update(same, same)
    assert len(sink.sent) == 2

    renamed = _Person("Ann", nick="Bob", roles=[SimpleNamespace(name="@everyone")])
    await cog.on_member_update(same, renamed)
    assert "Ник:" in sink.sent[-1]["embed"].description

    await cog.on_member_join(person)
    assert len(sink.sent) == 3

    harness.bot.services.store.set_audit_ignored(42, 3, True)
    await cog.on_voice_state_update(
        person,
        SimpleNamespace(channel=other),
        SimpleNamespace(channel=room),
    )
    assert len(sink.sent) == 3
    other_person = _Person("Bob")
    other_person.id = 4
    other_person.mention = "<@4>"
    await cog.on_voice_state_update(
        other_person,
        SimpleNamespace(channel=other),
        SimpleNamespace(channel=room),
    )
    assert len(sink.sent) == 4
    assert "Инициатор:" in sink.sent[-1]["embed"].description


def _image(name: str = "photo.jpg", mime: str | None = "image/jpeg", size: int = 10) -> SimpleNamespace:
    return SimpleNamespace(
        filename=name,
        content_type=mime,
        size=size,
        to_file=AsyncMock(return_value=discord.File(BytesIO(b"image"), filename=name)),
    )


def _deleted(*attachments: SimpleNamespace) -> SimpleNamespace:
    cached = SimpleNamespace(content="текст фото", author=_Person("Ann"), attachments=attachments)
    return SimpleNamespace(guild_id=42, channel_id=5, cached_message=cached)


async def test_delete_filters_apply_before_any_image_download(harness: Any) -> None:
    cog = _cog(harness)
    image = _image()
    payload = _deleted(image)
    sink = _arm(harness, "message_edit")
    await cog.on_raw_message_delete(payload)
    store = harness.bot.services.store
    store.set_audit_event(42, "message_delete", True)
    store.set_audit_ignored(42, 3, True)
    await cog.on_raw_message_delete(payload)
    store.set_audit_ignored(42, 3, False)
    payload.channel_id = 9
    await cog.on_raw_message_delete(payload)
    payload.channel_id = 5
    sink.guild.id = 99
    await cog.on_raw_message_delete(payload)
    image.to_file.assert_not_awaited()
    assert not sink.sent


async def test_delete_uses_proxy_and_limits_total_image_bytes(harness: Any) -> None:
    sink = _arm(harness, "message_delete")
    not_image = _image("fake.jpg", "video/mp4")
    huge = _image(size=9 * 1024**2)
    photo = _image(size=6 * 1024**2)
    over_budget = _image(size=3 * 1024**2)
    png = _image("photo.PNG", None)
    await _cog(harness).on_raw_message_delete(_deleted(not_image, huge, photo, over_budget, png))
    assert len(sink.sent) == 1
    assert "текст фото" in sink.sent[0]["embed"].description
    assert [f.filename for f in sink.sent[0]["files"]] == ["photo.jpg", "photo.PNG"]
    for image in (photo, png):
        image.to_file.assert_awaited_once_with(use_cached=True)
    for skipped in (not_image, huge, over_budget):
        skipped.to_file.assert_not_awaited()
    assert not harness.http.calls


async def test_delete_image_count_is_bounded(harness: Any) -> None:
    sink = _arm(harness, "message_delete")
    images = [_image(f"{i}.jpg") for i in range(6)]
    await _cog(harness).on_raw_message_delete(_deleted(*images))
    assert len(sink.sent[0]["files"]) == 4
    images[4].to_file.assert_not_awaited()


async def test_delete_keeps_text_on_proxy_or_upload_failure(harness: Any, caplog: pytest.LogCaptureFixture) -> None:
    sink = _arm(harness, "message_delete")
    expired = _image()
    expired.to_file.side_effect = RuntimeError("https://invalid/?token=secret")
    await _cog(harness).on_raw_message_delete(_deleted(expired))
    assert "files" not in sink.sent[0]
    assert "текст фото" in sink.sent[0]["embed"].description

    async def send(**kwargs: Any) -> None:
        if "files" in kwargs:
            raise RuntimeError("https://invalid/?token=secret")
        sink.sent.append(kwargs)

    sender = AsyncMock(side_effect=send)
    _cog(harness).bot.get_channel = lambda _: SimpleNamespace(guild=sink.guild, send=sender)
    await _cog(harness).on_raw_message_delete(_deleted(expired, _image()))
    assert sender.await_count == 2
    assert "текст фото" in sink.sent[-1]["embed"].description
    assert "secret" not in caplog.text


async def test_delete_respects_ignore_added_during_download(harness: Any) -> None:
    sink = _arm(harness, "message_delete")
    image = _image()

    async def download(*, use_cached: bool) -> discord.File:
        harness.bot.services.store.set_audit_ignored(42, 3, True)
        return discord.File(BytesIO(b"image"), filename="picture.jpg")

    image.to_file.side_effect = download
    await _cog(harness).on_raw_message_delete(_deleted(image))
    assert not sink.sent


async def test_command_deletes_are_not_logged(harness: Any) -> None:
    sink = _arm(harness, "message_delete")
    cleanup = harness.bot.get_cog("CommandCleanupFeature")
    cleanup.remember_command(77)
    cached = SimpleNamespace(id=77, content="!время", author=_Person("Ann"), attachments=())
    await _cog(harness).on_raw_message_delete(
        SimpleNamespace(guild_id=42, channel_id=5, message_id=77, cached_message=cached)
    )
    await _cog(harness).on_raw_message_delete(
        SimpleNamespace(
            guild_id=42,
            channel_id=5,
            message_id=78,
            cached_message=SimpleNamespace(id=78, content="!неттакой", author=_Person("Ann"), attachments=()),
        )
    )
    assert sink.sent == []
    await _cog(harness).on_raw_message_delete(_deleted())
    assert len(sink.sent) == 1
    assert "Инициатор:" in sink.sent[0]["embed"].description


async def test_audit_log_records_the_moderator_from_discord(harness: Any) -> None:
    sink = _arm(harness, "member_ban")
    moderator = _Person("Mod")
    moderator.id = 9
    moderator.mention = "<@9>"

    class _Logs:
        def __aiter__(self) -> Any:
            return self

        async def __anext__(self) -> Any:
            if getattr(self, "done", False):
                raise StopAsyncIteration
            self.done = True
            return SimpleNamespace(user=moderator, target=SimpleNamespace(id=3), extra=None)

    guild = SimpleNamespace(id=42, audit_logs=lambda **kwargs: _Logs())
    banned = _Person("Ann")
    banned.guild = guild
    await _cog(harness).on_member_ban(guild, banned)
    assert "Инициатор: <@9>" in sink.sent[0]["embed"].description
