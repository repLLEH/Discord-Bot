"""Media allowlist, davey pin, and settings-panel timeout cleanup."""

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from discord.ext.commands.view import StringView

from ebilbot.domain.media import (
    allowlisted_page_url,
    is_playlist_url,
    lavalink_identifier,
    lookup_failure_reason,
    parse_media_request,
    track_block_reason,
)
from ebilbot.integrations.media import (
    PipedTrack,
    YtDlpResolver,
    cookie_file_ready,
    tracks_from_playlist_info,
    writable_cookie_copy,
)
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
    entries = [
        {"title": "One", "id": "aaaaaaaaaaa", "ie_key": "Youtube", "url": "aaaaaaaaaaa"},
        {"title": "[Deleted video]", "webpage_url": "https://www.youtube.com/watch?v=bbbbbbbbbbb"},
        {"title": "Offsite", "webpage_url": "https://example.com/track"},
        {"title": "Two", "webpage_url": "https://www.youtube.com/watch?v=ccccccccccc"},
    ]
    tracks, truncated = tracks_from_playlist_info(
        {"entries": [{**entries[0], "uploader": "Channel"}, *entries[1:]]}
    )
    assert [track.title for track in tracks] == ["One", "Two"]
    assert tracks[0].uploader == "Channel"
    assert tracks[0].label() == "Channel — One"
    untitled, _ = tracks_from_playlist_info(
        {"entries": [{"url": "https://soundcloud.com/artist/world-on-fire", "ie_key": "Soundcloud"}]}
    )
    assert untitled[0].title == "world on fire"
    yandex, _ = tracks_from_playlist_info(
        {"entries": [{"id": "71663565", "ie_key": "YandexMusicTrack", "title": "Track"}]}
    )
    assert yandex[0].page_url == "https://music.yandex.ru/track/71663565"
    assert tracks[0].page_url == "https://www.youtube.com/watch?v=aaaaaaaaaaa"
    assert truncated == 0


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
    assert "yt-dlp[default]" in requirements
    assert "yt-dlp[default]" in pyproject
    assert "yt-dlp-yandex-music" in requirements
    assert "yt-dlp-yandex-music" in pyproject


def test_drm_tracks_get_a_clear_reason() -> None:
    reason = lookup_failure_reason(
        "ERROR: [soundcloud] 75206121: This video is DRM protected",
        youtube=False,
    )
    assert "DRM" in reason


def test_piped_track_detail_survives_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeDownload:
        def __init__(self) -> None:
            self.stdout = io.BytesIO()

        def poll(self) -> int:
            return 1

        def kill(self) -> None:
            return None

    class FakeFFmpeg:
        def __init__(self, *args: object, **kwargs: object) -> None:
            return None

        def cleanup(self) -> None:
            return None

        def read(self) -> bytes:
            return b""

    def fake_popen(command: list[str], stdout: object, stderr: Any) -> FakeDownload:
        stderr.write(b"ERROR: [soundcloud] 75206121: This video is DRM protected\n")
        stderr.flush()
        return FakeDownload()

    monkeypatch.setattr("ebilbot.integrations.media.subprocess.Popen", fake_popen)
    monkeypatch.setattr("ebilbot.integrations.media.discord.FFmpegPCMAudio", FakeFFmpeg)

    source = PipedTrack("https://soundcloud.com/the-concept-band/world-on-fire-1", None)
    source.cleanup()
    detail = source.failure_detail()
    assert "DRM protected" in detail
    source.cleanup()
    assert source.failure_detail() == detail


def test_youtube_bot_check_names_cookies_and_deno() -> None:
    missing = lookup_failure_reason(
        "ERROR: [youtube] abc: Sign in to confirm you’re not a bot.",
        youtube=True,
    )
    assert "не бот" in missing
    assert "YOUTUBE_COOKIES" in missing
    assert "youtube-cookies.txt" in missing
    assert "чат" in missing
    configured = lookup_failure_reason(
        "ERROR: [youtube] abc: Sign in to confirm you’re not a bot.",
        youtube=True,
        cookies_configured=True,
    )
    assert "недоступен" in configured
    ready = lookup_failure_reason(
        "ERROR: [youtube] abc: Sign in to confirm you’re not a bot.",
        youtube=True,
        cookies_ready=True,
        cookies_configured=True,
    )
    assert "уже подключён" in ready
    assert "Deno" not in missing


def test_yandex_playback_uses_resolved_stream() -> None:
    page = "https://music.yandex.ru/album/1/track/2"
    stream = "https://strm.yandex.net/get-mp3/abc"
    assert lavalink_identifier(page, stream) == stream
    assert lavalink_identifier("https://youtu.be/dQw4w9WgXcQ", stream) == "https://youtu.be/dQw4w9WgXcQ"
    reason = lookup_failure_reason(
        "ERROR: [yandexmusic:track] 2: Yandex Music: failed to download track metadata: HTTP Error 451",
        youtube=False,
    )
    assert "недоступна" in reason


def test_resolver_passes_readable_cookie_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cookie = tmp_path / "youtube-cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tFALSE\t0\tA\tB\n", encoding="utf-8")
    seen: dict[str, object] = {}

    class FakeYDL:
        def __init__(self, options: dict[str, object]) -> None:
            seen.update(options)

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> dict[str, object]:
            del target, download
            return {
                "title": "Song",
                "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "url": "https://example.invalid/audio",
                "duration": 12,
            }

    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYDL)
    resolver = YtDlpResolver(cookie)
    resolved = resolver._resolve_sync(parse_media_request("https://youtu.be/dQw4w9WgXcQ"))  # type: ignore[arg-type]
    assert not isinstance(resolved, str)
    cookiefile = seen.get("cookiefile")
    assert isinstance(cookiefile, str)
    assert cookiefile != str(cookie.resolve())
    assert Path(cookiefile).name.startswith("ebilbot-yt-cookies-")
    assert not Path(cookiefile).exists()
    assert cookie.read_text(encoding="utf-8").startswith("# Netscape HTTP Cookie File")
    assert cookie_file_ready(cookie)
    assert not cookie_file_ready(tmp_path / "missing.txt")


def test_playlist_lookup_does_not_write_readonly_cookies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cookie = tmp_path / "youtube-cookies.txt"
    original = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tFALSE\t0\tA\tB\n"
    cookie.write_text(original, encoding="utf-8")
    cookie.chmod(0o444)
    seen: dict[str, object] = {}

    class FakeYDL:
        def __init__(self, options: dict[str, object]) -> None:
            seen.update(options)
            cookiefile = options.get("cookiefile")
            if isinstance(cookiefile, str):
                Path(cookiefile).write_text(original + "# dumped\n", encoding="utf-8")

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *args: object) -> None:
            cookiefile = seen.get("cookiefile")
            if isinstance(cookiefile, str):
                Path(cookiefile).write_text(original + "# closed\n", encoding="utf-8")

        def extract_info(self, target: str, download: bool = False) -> dict[str, object]:
            del target, download
            return {
                "entries": [
                    {
                        "title": "Song",
                        "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    }
                ]
            }

    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYDL)
    collected = YtDlpResolver(cookie)._collect_playlist_sync("https://www.youtube.com/playlist?list=PLabc")
    assert not isinstance(collected, str)
    assert collected.tracks[0].page_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    cookiefile = seen.get("cookiefile")
    assert isinstance(cookiefile, str)
    assert Path(cookiefile) != cookie.resolve()
    assert cookie.read_text(encoding="utf-8") == original


def test_writable_cookie_copy_lets_ytdlp_close_readonly_source(tmp_path: Path) -> None:
    import yt_dlp

    cookie = tmp_path / "youtube-cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tFALSE\t0\tA\tB\n", encoding="utf-8")
    cookie.chmod(0o444)
    with writable_cookie_copy(cookie) as copied:
        assert copied is not None
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "cookiefile": str(copied)}):
            pass
    assert cookie.read_text(encoding="utf-8").startswith("# Netscape HTTP Cookie File")


def test_resolver_reports_missing_cookies_on_youtube_bot_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeYDL:
        def __init__(self, options: dict[str, object]) -> None:
            self.options = options

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> dict[str, object]:
            del target, download
            raise RuntimeError("ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies")

    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYDL)
    missing = YtDlpResolver(None)._resolve_sync(parse_media_request("https://youtu.be/dQw4w9WgXcQ"))  # type: ignore[arg-type]
    assert isinstance(missing, str)
    assert "нет файла cookies" in missing
    absent = YtDlpResolver(tmp_path / "no-such-cookies.txt")._resolve_sync(
        parse_media_request("https://youtu.be/dQw4w9WgXcQ")  # type: ignore[arg-type]
    )
    assert isinstance(absent, str)
    assert "недоступен" in absent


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
