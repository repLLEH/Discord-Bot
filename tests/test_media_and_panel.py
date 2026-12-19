"""Media allowlist, davey pin, and settings-panel timeout cleanup."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from discord.ext.commands.view import StringView

from ebilbot.domain.media import allowlisted_page_url, lookup_failure_reason, parse_media_request, track_block_reason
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
    local = parse_media_request("http://localhost/secret")
    assert isinstance(local, str)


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


def test_youtube_bot_check_names_cookies_and_deno() -> None:
    reason = lookup_failure_reason(
        "ERROR: [youtube] abc: Sign in to confirm you’re not a bot.",
        youtube=True,
    )
    assert "не бот" in reason
    assert "YOUTUBE_COOKIES" in reason
    assert "Deno" in reason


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
