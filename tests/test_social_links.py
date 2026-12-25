from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from ebilbot.domain.social_links import SOCIAL_REPLY_PREFIX, first_social_link, parse_link

SHORT = "https://www.youtube.com/shorts/AbCde-123_4"
WATCH = "https://www.youtube.com/watch?v=AbCde-123_4"
TIKTOK = "https://www.tiktok.com/@a.b/video/7345678901234567890"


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


async def test_reply_sends_embed_link(harness: Any) -> None:
    cog = harness.bot.get_cog("SocialLinksFeature")
    msg = message()
    await cog.on_message(msg)
    msg.delete.assert_not_called()
    msg.reply.assert_awaited_once()
    args, kwargs = msg.reply.await_args
    assert args == (SOCIAL_REPLY_PREFIX + WATCH,)
    assert "file" not in kwargs
    assert kwargs["mention_author"] is False and kwargs["allowed_mentions"].to_dict()["parse"] == []
