"""Test doubles for Discord contexts and HTTP."""

from __future__ import annotations

from typing import Any

from ebilbot.http_client import HttpResult


class FakeAudio:
    """In-process stand-in for Lavalink. Tests never open a Java node."""

    def __init__(self) -> None:
        self.loaded: list[str] = []
        self.fail_next = False

    def ready(self) -> bool:
        return True

    async def lookup(self, identifier: str) -> Any:
        self.loaded.append(identifier)
        if self.fail_next:
            self.fail_next = False
            return "Не удалось получить аудио по этому запросу."
        page = identifier
        if identifier.startswith("ytsearch") or identifier.startswith("scsearch"):
            page = "https://www.youtube.com/watch?v=searchresult1"
        track = type(
            "Track",
            (),
            {
                "title": page,
                "author": "",
                "uri": page,
                "length": 120000,
                "is_stream": False,
                "encoded": "abc",
            },
        )()
        return [track]

    async def load(self, identifier: str) -> Any:
        from ebilbot.integrations.lavalink import LoadedTrack

        found = await self.lookup(identifier)
        if isinstance(found, str):
            return found
        picked = found[0]
        return LoadedTrack(str(picked.title), identifier, picked)

    async def play(self, voice: Any, loaded: Any, volume: int) -> None:
        voice.play(loaded, volume=volume)
        setter = getattr(voice, "set_volume", None)
        if callable(setter):
            setter(volume)

    async def close(self) -> None:
        return None


class FakeHttp:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], HttpResult] = {}
        self.calls: list[tuple[str, str]] = []

    def add(self, method: str, url: str, status: int, data: Any) -> None:
        self.routes[(method.upper(), url)] = HttpResult(status, data)

    async def redirect_location(self, url: str) -> str | None:
        response = await self.request_json("HEAD", url)
        return response.data if response.status in {301, 302, 303, 307, 308} else None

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
        self.voice_client: Any = None
        self._channels: dict[int, FakeChannel] = {}

    def add(self, channel: FakeChannel) -> FakeChannel:
        self._channels[channel.id] = channel
        return channel

    def get_channel(self, channel_id: int) -> FakeChannel | None:
        return self._channels.get(channel_id)


class FakeVoice:
    def __init__(self) -> None:
        self.channel = None
        self._playing = False
        self._paused = False
        self.connected = True
        self.disconnected = False
        self.source: Any = None
        self.volume = 100

    def is_playing(self) -> bool:
        return self._playing

    def is_paused(self) -> bool:
        return self._paused

    def is_connected(self) -> bool:
        return self.connected and not self.disconnected

    def play(self, source: Any, after: Any = None, volume: int | None = None) -> None:
        del after
        self.source = source
        self._playing = True
        self._paused = False
        if volume is not None:
            self.volume = volume

    def stop(self) -> None:
        self._playing = False
        self._paused = False

    def pause(self, value: bool | None = None) -> None:
        if value is False:
            self.resume()
            return
        if self._playing:
            self._playing = False
            self._paused = True

    def resume(self) -> None:
        if self._paused:
            self._paused = False
            self._playing = True

    def set_volume(self, percent: int) -> None:
        self.volume = percent

    async def disconnect(self, force: bool = False) -> None:
        del force
        self.connected = False
        self.disconnected = True
        self._playing = False
        self._paused = False

    async def move_to(self, channel: Any) -> None:
        self.channel = channel


class FakeSentMessage:
    def __init__(self) -> None:
        self.deleted = False
        self.edits: list[dict[str, Any]] = []

    async def delete(self) -> None:
        self.deleted = True

    async def edit(self, **kwargs: Any) -> None:
        self.edits.append(kwargs)


class FakeCtx:
    def __init__(self, guild: FakeGuild | None = None, channel: FakeChannel | None = None, author: Any = None) -> None:
        self.guild = guild
        self.channel = channel or FakeChannel(1)
        self.author = author
        self.voice_client = None
        self.messages: list[dict[str, Any]] = []
        self.sent_message: FakeSentMessage | None = None
        self.progress_deleted = False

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

    async def delete(self) -> None:
        self.progress_deleted = True
