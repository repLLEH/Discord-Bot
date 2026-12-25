"""Playback queue rules and voice-command queue behavior."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from ebilbot.domain.media import MediaRequest
from ebilbot.domain.queue import MAX_QUEUE_TRACKS, QueuedTrack, TrackQueue
from ebilbot.integrations.media import CollectedTracks, ResolvedTrack, tracks_from_playlist_info
from tests.fakes import FakeCtx, FakeGuild, FakeVoice


def test_queue_enqueue_skip_remove_and_cap() -> None:
    queue = TrackQueue()
    first = QueuedTrack("A", "https://youtu.be/a")
    second = QueuedTrack("B", "https://youtu.be/b")
    third = QueuedTrack("C", "https://youtu.be/c")
    added, dropped = queue.enqueue([first, second, third])
    assert (added, dropped) == (3, 0)
    assert queue.pop_next() == first
    assert queue.current == first
    assert queue.remove_upcoming(1) == second
    assert queue.upcoming == [third]
    queue.shuffle_upcoming()
    assert queue.clear_upcoming() == 1
    assert queue.pop_next() is None
    assert queue.is_idle()

    overflow = TrackQueue()
    many = [QueuedTrack(str(index), f"https://youtu.be/{index}") for index in range(MAX_QUEUE_TRACKS + 3)]
    added, dropped = overflow.enqueue(many)
    assert added == MAX_QUEUE_TRACKS
    assert dropped == 3


async def test_large_playlist_queue_pages(harness: Any) -> None:
    entries = [{"title": str(i), "webpage_url": f"https://soundcloud.com/music/track-{i}"} for i in range(1001)]
    tracks, dropped = tracks_from_playlist_info({"entries": entries})
    assert len(tracks) == MAX_QUEUE_TRACKS == 1000
    assert dropped == 1
    cog = harness.bot.get_cog("VoiceFeature")
    ctx = FakeCtx(FakeGuild(7))
    queue = cog._session(ctx).queue
    assert queue.enqueue(tracks) == (1000, 0)
    assert queue.pop_next() == tracks[0]
    assert queue.enqueue(tracks[:1]) == (0, 1)
    await cog.show_queue(ctx, 67)
    assert "999. 999" in ctx.messages[-1]["content"]
    await cog.show_queue(ctx, 68)
    assert "от 1 до 67" in ctx.messages[-1]["content"]


class FakeMedia:
    def __init__(self, tracks: list[QueuedTrack]) -> None:
        self.tracks = tracks

    async def collect(self, request: MediaRequest) -> CollectedTracks | str:
        del request
        return CollectedTracks(tuple(self.tracks))

    async def resolve(self, request: MediaRequest) -> ResolvedTrack | str:
        url = request.url or ""
        for track in self.tracks:
            if track.page_url == url:
                return ResolvedTrack(track.title, "", {}, track.page_url, track.uploader)
        return "Не удалось получить аудио по этому запросу."


async def _ready_voice(voice: FakeVoice) -> Any:
    async def _ensure(ctx: Any) -> FakeVoice:
        ctx.voice_client = voice
        return voice

    return _ensure


async def test_play_starts_then_queues_the_next_track(harness: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    play = harness.bot.get_command("play")
    assert cog is not None and play is not None
    tracks = [
        QueuedTrack("Первый", "https://www.youtube.com/watch?v=oneoneoneone"),
        QueuedTrack("Второй", "https://www.youtube.com/watch?v=twotwotwotwo"),
    ]
    harness.bot.services.media = FakeMedia(tracks)
    voice = FakeVoice()
    monkeypatch.setattr(cog, "_ensure_voice", await _ready_voice(voice))

    async def started(voice_client: Any, track: ResolvedTrack, guild_id: int, session: Any) -> None:
        del guild_id, session
        voice_client.play(object())
        return None

    monkeypatch.setattr(cog, "_play_resolved", started)
    guild = FakeGuild(7)
    guild.voice_client = voice
    monkeypatch.setattr(harness.bot, "get_guild", lambda guild_id: guild)
    ctx = FakeCtx(guild)
    ctx.voice_client = voice
    await play.callback(cog, ctx, query="плейлист")
    session = cog._session(ctx)
    assert session.queue.current is not None
    assert session.queue.current.title == "Первый"
    assert [item.title for item in session.queue.upcoming] == ["Второй"]
    assert ctx.messages[-1]["embed"].title == "🎵 Сейчас играет"
    first = ctx.messages[-1]["view"]
    assert ctx.progress_deleted and first.timeout is None
    assert all(button.emoji for button in first.children)
    await first.on_timeout()
    assert ctx.sent_message and not ctx.sent_message.deleted

    ctx2 = FakeCtx(guild)
    ctx2.voice_client = voice
    harness.bot.services.media = FakeMedia([QueuedTrack("Третий", "https://www.youtube.com/watch?v=threethree")])
    await play.callback(cog, ctx2, query="ещё")
    assert "добавил в очередь" in ctx2.messages[-1]["embed"].description.casefold()
    assert ctx2.progress_deleted and ctx.sent_message.deleted and first.is_finished()
    view = ctx2.messages[-1]["view"]
    assert view is session.panel and view.timeout is None
    assert [item.title for item in session.queue.upcoming] == ["Второй", "Третий"]
    harness.bot.services.media = FakeMedia(tracks + list(session.queue.upcoming))
    await cog._on_music_end(guild.id, session.generation)
    assert ctx2.sent_message and not ctx2.sent_message.deleted
    assert ctx2.sent_message.edits[-1]["view"] is view
    assert "Второй" in ctx2.sent_message.edits[-1]["embed"].description
    panel_message = ctx2.sent_message
    await cog.stop(ctx2)
    assert view.timeout is not None
    await view.on_timeout()
    assert panel_message.deleted
    assert session.panel is None
    await cog.cog_unload()


async def test_stop_during_lookup_cannot_restart_queue(harness: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    session = cog.session_for(7)
    voice = FakeVoice()
    track = QueuedTrack("Стоп", "https://www.youtube.com/watch?v=abc123def45")
    session.queue.enqueue([track])
    media = FakeMedia([track])

    async def resolve(request: Any) -> Any:
        await cog.stop_current(7, voice)
        return await media.resolve(request)

    harness.bot.services.media.resolve = resolve
    assert await cog._advance_locked(7, voice, session) == "Запуск отменён."
    assert session.queue.is_idle() and not voice.is_playing()
    await cog.cog_unload()


async def test_queue_commands_remove_clear_and_show(harness: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    assert cog is not None
    guild = FakeGuild(8)
    ctx = FakeCtx(guild)
    session = cog._session(ctx)
    session.queue.start(QueuedTrack("Сейчас", "https://youtu.be/now"))
    session.queue.enqueue(
        [
            QueuedTrack("Дальше", "https://youtu.be/next"),
            QueuedTrack("Потом", "https://youtu.be/later"),
        ]
    )
    await cog.show_queue(ctx)
    assert "Сейчас" in ctx.messages[0]["content"]
    assert "1. Дальше" in ctx.messages[0]["content"]
    await cog.remove_queued(ctx, 1)
    assert "Дальше" in ctx.messages[1]["content"]
    await cog.clear_queue(ctx)
    assert session.queue.upcoming == []
    assert session.queue.current is not None


async def test_stop_clears_queue_and_idle_disconnects(harness: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    stop = harness.bot.get_command("stop")
    assert cog is not None and stop is not None
    monkeypatch.setattr("ebilbot.features.voice.IDLE_DISCONNECT_SECONDS", 0.01)
    guild = FakeGuild(9)
    voice = FakeVoice()
    voice.play(object())
    ctx = FakeCtx(guild)
    ctx.voice_client = voice
    session = cog._session(ctx)
    session.queue.start(QueuedTrack("Трек", "https://youtu.be/track"))
    session.queue.enqueue([QueuedTrack("Ещё", "https://youtu.be/more")])
    await stop.callback(cog, ctx)
    assert session.queue.is_idle()
    assert "очередь очищена" in ctx.messages[0]["content"]
    await asyncio.sleep(0.05)
    assert voice.disconnected


async def test_leave_and_reload_keep_the_track_queue(harness: Any) -> None:
    from ebilbot.store import StateStore

    cog = harness.bot.get_cog("VoiceFeature")
    guild = FakeGuild(21)
    voice = FakeVoice()
    ctx = FakeCtx(guild)
    ctx.voice_client = voice
    session = cog._session(ctx)
    session.queue.start(QueuedTrack("Сейчас", "https://youtu.be/now", "Автор"))
    session.queue.enqueue([QueuedTrack("Дальше", "https://youtu.be/next", "Другой")])
    cog._persist_queue(21, session)
    await cog.leave(ctx)
    assert session.queue.current is not None
    assert session.queue.current.label() == "Автор — Сейчас"
    loaded = StateStore(harness.bot.services.store.path)
    current, upcoming = loaded.playback_queue(21)
    assert current is not None and current.title == "Сейчас"
    assert upcoming[0].uploader == "Другой"
    cog._sessions.clear()
    restored = cog.session_for(21)
    assert restored.queue.current is not None
    assert restored.queue.upcoming[0].title == "Дальше"
