"""Test doubles for Discord contexts and HTTP."""

from __future__ import annotations

from typing import Any

from ebilbot.http_client import HttpResult


class FakeHttp:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], HttpResult] = {}
        self.calls: list[tuple[str, str]] = []

    def add(self, method: str, url: str, status: int, data: Any) -> None:
        self.routes[(method.upper(), url)] = HttpResult(status, data)

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResult:
        del params, headers
        self.calls.append((method.upper(), url))
        return self.routes.get((method.upper(), url), HttpResult(404, None))

    async def close(self) -> None:
        return None


class FakeChannel:
    def __init__(self, channel_id: int, name: str = "general") -> None:
        self.id = channel_id
        self.name = name
        self.mention = f"<#{channel_id}>"


class FakeGuild:
    def __init__(self, guild_id: int) -> None:
        self.id = guild_id
        self._channels: dict[int, FakeChannel] = {}

    def add(self, channel: FakeChannel) -> FakeChannel:
        self._channels[channel.id] = channel
        return channel

    def get_channel(self, channel_id: int) -> FakeChannel | None:
        return self._channels.get(channel_id)


class FakeSentMessage:
    def __init__(self) -> None:
        self.deleted = False

    async def delete(self) -> None:
        self.deleted = True


class FakeCtx:
    def __init__(self, guild: FakeGuild | None = None, channel: FakeChannel | None = None, author: Any = None) -> None:
        self.guild = guild
        self.channel = channel or FakeChannel(1)
        self.author = author
        self.voice_client = None
        self.messages: list[dict[str, Any]] = []
        self.sent_message: FakeSentMessage | None = None

    async def reply(self, content: Any = None, **kwargs: Any) -> FakeSentMessage:
        self.messages.append({"content": content, **kwargs})
        sent = FakeSentMessage()
        self.sent_message = sent
        return sent

    async def send(self, content: Any = None, **kwargs: Any) -> FakeCtx:
        self.messages.append({"content": content, **kwargs})
        return self

    async def edit(self, **kwargs: Any) -> None:
        self.messages.append({"edit": True, **kwargs})
