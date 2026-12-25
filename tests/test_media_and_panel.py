"""Media allowlist, davey pin, and settings-panel timeout cleanup."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from discord.ext.commands.view import StringView

from ebilbot.domain.media import (
    allowlisted_page_url,
    is_playlist_url,
    lavalink_identifier,
    lookup_failure_reason,
    parse_media_request,
    track_block_reason,
)
from ebilbot.domain.media import MediaRequest
from ebilbot.integrations.media import LavalinkMediaResolver, tracks_from_lookup
from tests.fakes import FakeAudio
from ebilbot.features.settings_panel import SettingsPanel
from tests.fakes import FakeChannel, FakeCtx, FakeGuild

ROOT = Path(__file__).resolve().parents[1]


def test_media_request_accepts_known_hosts_and_search_text() -> None:
    youtube = parse_media_request("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert not isinstance(youtube, str)
    assert youtube.url is not None
    soundcloud = parse_media_request("https://soundcloud.com/artist/track")
    assert not isinstance(soundcloud, str)
    bandcamp = parse_media_request("https://artist.bandcamp.com/track/song")
    assert not isinstance(bandcamp, str)
    yandex = parse_media_request("https://music.yandex.ru/album/13886032/track/71663565")
    assert not isinstance(yandex, str)
    assert yandex.url == "https://music.yandex.ru/album/13886032/track/71663565"
    yandex_short = parse_media_request("https://music.yandex.com/track/71663565")
    assert not isinstance(yandex_short, str)
    search = parse_media_request("кино группа крови")
    assert not isinstance(search, str)
    assert search.query == "кино группа крови"
    assert search.url is None
    wrapped = parse_media_request("<https://youtu.be/dQw4w9WgXcQ>")
    assert not isinstance(wrapped, str)
    assert wrapped.url == "https://youtu.be/dQw4w9WgXcQ"
    bare = parse_media_request("www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert not isinstance(bare, str)
    assert bare.url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_media_request_rejects_unknown_and_unsafe_urls() -> None:
    assert allowlisted_page_url("https://example.com/track.mp3") is None
    assert allowlisted_page_url("file:///etc/passwd") is None
    assert allowlisted_page_url("https://user:pass@youtube.com/watch?v=1") is None
    assert allowlisted_page_url("https://127.0.0.1/watch") is None
    rejected = parse_media_request("https://open.spotify.com/track/abc")
    assert isinstance(rejected, str)
    assert "списка" in rejected
    assert "Яндекс Музыку" in rejected
    assert allowlisted_page_url("https://yandex.ru/video") is None
    assert allowlisted_page_url("https://music.yandex.ru.example/track/1") is None
    local = parse_media_request("http://localhost/secret")
    assert isinstance(local, str)


def test_playlist_links_stay_on_the_allowlist() -> None:
    assert is_playlist_url("https://www.youtube.com/playlist?list=PLabc")
    assert is_playlist_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabc")
    assert is_playlist_url("https://soundcloud.com/artist/sets/demo")
    assert is_playlist_url("https://artist.bandcamp.com/album/demo")
    assert is_playlist_url("https://vimeo.com/album/123")
    assert is_playlist_url("https://vimeo.com/showcase/123")
    assert is_playlist_url("https://music.yandex.ru/album/13886032")
    assert is_playlist_url("https://music.yandex.ru/playlists/e1bb61b5-360d-e3c5-124c-ef58d981ca7d")
    assert is_playlist_url("https://music.yandex.ru/users/yamusic-bestsongs/playlists/701626")
    assert not is_playlist_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert not is_playlist_url("https://soundcloud.com/artist/track")
    assert not is_playlist_url("https://music.yandex.ru/album/13886032/track/71663565")
    assert not is_playlist_url("https://music.yandex.ru/track/71663565")
    parsed = parse_media_request("https://www.youtube.com/playlist?list=PLabc")
    assert not isinstance(parsed, str)
    rejected = parse_media_request("https://open.spotify.com/playlist/abc")
    assert isinstance(rejected, str)


def test_playlist_extract_keeps_allowlisted_pages_and_caps_length() -> None:
    found = [
        type("Track", (), {"title": "One", "author": "Channel", "uri": "https://www.youtube.com/watch?v=aaaaaaaaaaa"})(),
        type("Track", (), {"title": "Offsite", "author": "", "uri": "https://example.com/track"})(),
        type("Track", (), {"title": "Two", "author": "", "uri": "https://www.youtube.com/watch?v=ccccccccccc"})(),
        type("Track", (), {"title": "Track", "author": "", "uri": "https://music.yandex.ru/track/71663565"})(),
    ]
    collected = tracks_from_lookup(found, first_only=False)
    assert not isinstance(collected, str)
    tracks = collected.tracks
    assert [track.title for track in tracks] == ["One", "Two", "Track"]
    assert tracks[0].uploader == "Channel"
    assert tracks[0].label() == "Channel — One"
    assert tracks[2].page_url == "https://music.yandex.ru/track/71663565"
    assert tracks[0].page_url == "https://www.youtube.com/watch?v=aaaaaaaaaaa"
    assert collected.truncated == 0


def test_live_and_long_tracks_are_blocked() -> None:
    assert track_block_reason(live=True, duration=10) is not None
    assert track_block_reason(live=False, duration=3 * 60 * 60 + 1) is not None
    assert track_block_reason(live=False, duration=120) is None


def test_davey_is_pinned_below_0_2() -> None:
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "davey>=0.1.7,<0.2" in requirements
    assert "davey>=0.1.7,<0.2" in pyproject
    assert "davey>=0.2" not in requirements
    assert "yt-dlp" not in requirements
    assert "yt-dlp" not in pyproject
    assert "yt-dlp-yandex-music" not in requirements
    assert "yt-dlp-yandex-music" not in pyproject


def test_drm_tracks_get_a_clear_reason() -> None:
    reason = lookup_failure_reason(
        "ERROR: [soundcloud] 75206121: This video is DRM protected",
        youtube=False,
    )
    assert "DRM" in reason


def test_youtube_bot_check_points_to_lavalink() -> None:
    missing = lookup_failure_reason(
        "ERROR: [youtube] abc: Sign in to confirm you’re not a bot.",
        youtube=True,
    )
    assert "не бот" in missing
    assert "Lavalink" in missing
    assert "YOUTUBE_COOKIES" not in missing
    assert "Deno" not in missing


def test_yandex_playback_uses_saved_page() -> None:
    page = "https://music.yandex.ru/album/1/track/2"
    stream = "https://strm.yandex.net/get-mp3/abc"
    assert lavalink_identifier(page, stream) == page
    assert lavalink_identifier("https://youtu.be/dQw4w9WgXcQ", stream) == "https://youtu.be/dQw4w9WgXcQ"
    reason = lookup_failure_reason(
        "ERROR: [yandexmusic:track] 2: Yandex Music: failed to download track metadata: HTTP Error 451",
        youtube=False,
    )
    assert "недоступна" in reason


async def test_lavalink_resolver_searches_without_ytdlp() -> None:
    audio = FakeAudio()
    resolver = LavalinkMediaResolver(audio)
    collected = await resolver.collect(MediaRequest(None, "кино группа крови"))
    assert not isinstance(collected, str)
    assert collected.tracks[0].page_url == "https://www.youtube.com/watch?v=searchresult1"
    assert audio.loaded == ["ytsearch1:кино группа крови"]
    page = await resolver.collect(MediaRequest("https://music.yandex.ru/track/71663565", None))
    assert not isinstance(page, str)
    assert page.tracks[0].page_url == "https://music.yandex.ru/track/71663565"


async def test_expired_panel_message_is_deleted(harness: Any) -> None:
    cog = harness.bot.get_cog("SettingsPanelFeature")
    assert cog is not None
    guild = FakeGuild(3)
    ctx = FakeCtx(guild, guild.add(FakeChannel(9, "mods")))
    await cog.panel(ctx)
    view = ctx.messages[0]["view"]
    assert isinstance(view, SettingsPanel)
    assert ctx.sent_message is not None
    await view.on_timeout()
    assert ctx.sent_message.deleted


async def test_play_without_voice_asks_to_join(harness: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    command = harness.bot.get_command("play")
    assert cog is not None
    assert command is not None
    ctx = FakeCtx()
    await command.callback(cog, ctx, query="https://example.com/a.mp3")
    assert "списка" in ctx.messages[0]["content"]
    ctx = FakeCtx()
    await command.callback(cog, ctx, query="https://youtu.be/dQw4w9WgXcQ")
    assert "голосов" in ctx.messages[0]["content"]
    ctx = FakeCtx()
    await command.callback(cog, ctx, query="кино группа крови")
    assert "голосов" in ctx.messages[0]["content"]


async def test_play_invoke_passes_query_from_message_text(harness: Any) -> None:
    command = harness.bot.get_command("play")
    assert command is not None
    ctx = FakeCtx()
    ctx.bot = harness.bot
    ctx.command = command
    ctx.message = SimpleNamespace(attachments=[])
    ctx.view = StringView("never gonna give you up")
    ctx.current_parameter = None
    await command._parse_arguments(ctx)
    assert ctx.kwargs == {"query": "never gonna give you up"}
    await command.callback(*ctx.args, **ctx.kwargs)
    assert "голосов" in ctx.messages[0]["content"]
    assert "missing 1 required keyword-only argument" not in ctx.messages[0]["content"]
