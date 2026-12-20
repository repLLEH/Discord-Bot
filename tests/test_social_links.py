from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest

from ebilbot.domain.social_links import SOCIAL_REPLY_PREFIX, SocialLink, first_social_link, parse_link
from ebilbot.features import social_links as feature
from ebilbot.http_client import AiohttpHttpClient
from ebilbot.integrations import social_links as videos
from tests.fakes import FakeHttp

SHORT = "https://www.youtube.com/shorts/AbCde-123_4"
WATCH = "https://www.youtube.com/watch?v=AbCde-123_4"
TIKTOK = "https://www.tiktok.com/@a.b/video/7345678901234567890"
MP4 = b"\x00\x00\x00\x18ftypisom" + bytes(12)


@pytest.mark.parametrize(("raw", "source", "embed"), [
    (TIKTOK, TIKTOK, TIKTOK.replace("www.tiktok", "vxtiktok")),
    ("http://VM.tiktok.com/ZA123abc", "https://vm.tiktok.com/ZA123abc/", "https://vm.vxtiktok.com/ZA123abc/"),
    ("https://vt.tiktok.com/ZAbcd/", "https://vt.tiktok.com/ZAbcd/", "https://vt.vxtiktok.com/ZAbcd/"),
    ("https://tiktok.com/t/ZAbcd", "https://www.tiktok.com/t/ZAbcd/", "https://vxtiktok.com/t/ZAbcd/"),
    ("https://instagram.com/reels/Abc_d-/", "https://www.instagram.com/reel/Abc_d-/", "https://ddinstagram.com/reel/Abc_d-/"),
    (SHORT.replace("www.", "m."), SHORT, WATCH),
])
def test_clean_links(raw: str, source: str, embed: str) -> None:
    link = first_social_link(f"Смотри: ({raw}?utm_source=spam&si=private#tag).")
    assert link is not None and (link.source, link.embed) == (source, embed)
    assert parse_link(source) == link


@pytest.mark.parametrize("text", [
    "https://instagram.com.evil.test/reel/abcde", "https://evil.instagram.com/reel/abcde",
    "https://user@instagram.com/reel/abcde", "https://instagram.com:443/reel/abcde",
    "https://instagram.com@evil.test/reel/abcde", "https://ınstagram.com/reel/abcde",
    "https://instagram.com/p/abcde/", "https://instagram.com/reel/abcde%2fabcd",
    "https://tiktok.com/@abc/live", "https://vm.tiktok.com/abcde/other",
    "https://vxtiktok.com/@user/video/1234", "https://ddinstagram.com/reel/abcde/",
    f"https://example.com/?url={SHORT}", WATCH, SHORT + "x", SHORT + "/more",
    f"`{SHORT}`", f"<{SHORT}>", f"||скрыто {SHORT} ||", f"```\n{SHORT}\n```",
])
def test_unsupported_or_suppressed(text: str) -> None:
    assert first_social_link(text) is None


def message() -> Any:
    channel = MagicMock(id=20)
    channel.permissions_for.return_value = discord.Permissions.all()
    return SimpleNamespace(
        guild=SimpleNamespace(id=10, me=object(), filesize_limit=12345), channel=channel,
        type=discord.MessageType.default, author=SimpleNamespace(bot=False), webhook_id=None,
        content=f"Видео {SHORT}?si=secret {TIKTOK}", reply=AsyncMock(), delete=AsyncMock(),
    )


async def test_listener_gates(harness: Any) -> None:
    cog = harness.bot.get_cog("SocialLinksFeature")
    assert cog.on_message in harness.bot.extra_events["on_message"]
    with patch.object(feature, "download_video", new_callable=AsyncMock) as download:
        for changes in (
            {"guild": None}, {"author": SimpleNamespace(bot=True)}, {"webhook_id": 4},
            {"content": f" !play {SHORT}"}, {"content": f"/play {SHORT}"}, {"content": WATCH},
            {"type": discord.MessageType.pins_add},
        ):
            msg = message()
            vars(msg).update(changes)
            await cog.on_message(msg)
            msg.reply.assert_not_called()
        msg = message()
        cog.services.store.add_channel(10, 21)
        await cog.on_message(msg)
        cog.services.store.add_channel(10, 20)
        cog.services.store.set_system_channel(10, 20)
        await cog.on_message(msg)
        msg.reply.assert_not_called()
        download.assert_not_called()


@pytest.mark.parametrize("mode", ["file", "unavailable", "no_permission", "busy", "rejected"])
async def test_reply(harness: Any, mode: str) -> None:
    cog = harness.bot.get_cog("SocialLinksFeature")
    msg = message()
    if mode == "no_permission":
        msg.channel.permissions_for.return_value.attach_files = False
    if mode == "busy":
        await cog._slots.acquire()
        await cog._slots.acquire()
    if mode == "rejected":
        msg.reply.side_effect = [discord.Forbidden(MagicMock(status=403), "no files"), None]
    with patch.object(feature, "download_video", return_value=None if mode == "unavailable" else MP4) as download:
        await cog.on_message(msg)
        if mode in {"busy", "no_permission"}:
            download.assert_not_called()
        else:
            download.assert_awaited_once_with(harness.http, SocialLink(SHORT, WATCH), 12345)
    msg.delete.assert_not_called()
    assert msg.reply.await_count == (2 if mode == "rejected" else 1)
    args, kwargs = msg.reply.await_args
    assert kwargs["mention_author"] is False and kwargs["allowed_mentions"].to_dict()["parse"] == []
    if mode == "file":
        assert args == (f"{SOCIAL_REPLY_PREFIX}<{WATCH}>",)
        assert kwargs["file"].filename == "video.mp4" and kwargs["file"].fp.read() == MP4
    else:
        assert args == (SOCIAL_REPLY_PREFIX + WATCH,) and "file" not in kwargs


@pytest.mark.parametrize("location", [TIKTOK + "?share=secret", "https://example.org/video", SHORT, "https://vt.tiktok.com/Abcde/"])
async def test_only_expand_direct_tiktok_redirect(location: str) -> None:
    link = parse_link("https://vm.tiktok.com/Za123abc/")
    assert link
    with patch.object(videos, "_download_mp4") as download:
        session = MagicMock()
        head = session.head
        head.return_value.__aenter__.return_value = SimpleNamespace(status=302, headers={"Location": location})
        await videos.download_video(AiohttpHttpClient(session), link, 100)
        assert head.call_args.args == (link.source,) and not head.call_args.kwargs["allow_redirects"]
        if location.startswith(TIKTOK):
            download.assert_awaited_once_with(TIKTOK, 100)
        else:
            download.assert_not_called()


@pytest.mark.parametrize("mode", ["ok", "oversize", "timeout", "invalid", "failed"])
async def test_download_bounds(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    process = MagicMock(returncode=None)
    process.stdout = asyncio.StreamReader()
    process.communicate = AsyncMock()
    process.wait = AsyncMock(return_value=1 if mode == "failed" else 0)
    if mode == "timeout":
        monkeypatch.setattr(videos, "DOWNLOAD_SECONDS", 0.01)
    elif mode == "oversize":
        process.stdout.feed_data(MP4 + b"x")
    else:
        process.stdout.feed_data(b"not a video" if mode == "invalid" else MP4)
        process.stdout.feed_eof()
        process.returncode = process.wait.return_value
    with patch.object(asyncio, "create_subprocess_exec", return_value=process) as spawn:
        assert await videos.download_video(FakeHttp(), SocialLink("https://example.org/", WATCH), 100) is None
        spawn.assert_not_called()
        result = await videos.download_video(FakeHttp(), SocialLink(SHORT, WATCH), len(MP4))
        args = spawn.call_args.args
        assert args[-2:] == ("--", SHORT) and "--ignore-config" in args and "--cookies" not in args
        assert args[args.index("--use-extractors") + 1] == "tiktok,instagram,youtube"
        assert args[args.index("--max-filesize") + 1] == str(len(MP4))
    assert result == (MP4 if mode == "ok" else None)
    if mode in {"timeout", "oversize"}:
        process.kill.assert_called_once()
        process.communicate.assert_awaited_once()
