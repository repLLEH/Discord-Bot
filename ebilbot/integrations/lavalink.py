"""Lavalink node connection and track loading. Failures become Russian reasons."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

from ebilbot.domain.lavalink import LOAD_FAILED, NO_MATCHES, UNAVAILABLE, first_playable, load_failure_reason, player_volume
from ebilbot.integrations.playback import voice_set_volume

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoadedTrack:
    """One Lavalink track ready to play."""

    title: str
    identifier: str
    playable: Any


class AudioEngine(Protocol):
    def ready(self) -> bool: ...

    async def lookup(self, identifier: str) -> object: ...

    async def load(self, identifier: str) -> LoadedTrack | str: ...

    async def play(self, voice: Any, loaded: LoadedTrack, volume: int) -> None: ...

    async def close(self) -> None: ...


class LavalinkAudio:
    """Wavelink-backed engine. Tests replace this with a fake."""

    def __init__(self, host: str, port: int, password: str) -> None:
        self.host = host
        self.port = port
        self.password = password
        self._connected = False

    def uri(self) -> str:
        return f"http://{self.host}:{self.port}"

    def ready(self) -> bool:
        if not self._connected:
            return False
        try:
            import wavelink
        except ImportError:
            return False
        nodes = getattr(wavelink.Pool, "nodes", {})
        if not nodes:
            return False
        connected = getattr(getattr(wavelink, "NodeStatus", None), "CONNECTED", None)
        for node in nodes.values():
            status = getattr(node, "status", None)
            if connected is None or status == connected:
                return True
        return False

    async def connect(self, client: Any) -> None:
        import wavelink

        if self.ready():
            return
        if self._connected:
            reconnect = getattr(wavelink.Pool, "reconnect", None)
            if callable(reconnect):
                await reconnect()
                if self.ready():
                    logger.info("Reconnected to Lavalink at %s", self.uri())
                    return
        node = wavelink.Node(uri=self.uri(), password=self.password)
        await wavelink.Pool.connect(nodes=[node], client=client, cache_capacity=32)
        self._connected = True
        if not self.ready():
            self._connected = False
            raise RuntimeError("Lavalink node is not connected")
        logger.info("Connected to Lavalink at %s", self.uri())

    async def lookup(self, identifier: str) -> object:
        if not self.ready():
            return UNAVAILABLE
        import wavelink

        youtube = "youtu" in identifier or identifier.startswith("ytsearch")
        try:
            found = await wavelink.Playable.search(identifier, source=None)
        except Exception as exc:
            logger.warning("Lavalink lookup failed: %s", type(exc).__name__)
            return load_failure_reason({"message": str(exc)}, youtube=youtube)
        if found is None:
            return NO_MATCHES
        return found

    async def load(self, identifier: str) -> LoadedTrack | str:
        found = await self.lookup(identifier)
        if isinstance(found, str):
            return found
        picked = first_playable(found)
        if isinstance(picked, str):
            return picked
        title = str(getattr(picked, "title", "") or "Без названия")
        return LoadedTrack(title=title, identifier=identifier, playable=picked)

    async def play(self, voice: Any, loaded: LoadedTrack, volume: int) -> None:
        play = getattr(voice, "play")
        level = player_volume(volume)
        try:
            result = play(loaded.playable, volume=level)
        except TypeError:
            result = play(loaded.playable)
        if hasattr(result, "__await__"):
            await result
        await voice_set_volume(voice, level)

    async def close(self) -> None:
        if not self._connected:
            return
        try:
            import wavelink

            closer = getattr(wavelink.Pool, "close", None) or getattr(wavelink.Pool, "disconnect", None)
            if callable(closer):
                result = closer()
                if hasattr(result, "__await__"):
                    await result
        except Exception as exc:
            logger.warning("Lavalink pool close failed: %s", type(exc).__name__)
        self._connected = False


class UnavailableAudio:
    """Used when the process should not open a Lavalink socket."""

    def ready(self) -> bool:
        return False

    async def lookup(self, identifier: str) -> object:
        del identifier
        return UNAVAILABLE

    async def load(self, identifier: str) -> LoadedTrack | str:
        del identifier
        return UNAVAILABLE

    async def play(self, voice: Any, loaded: LoadedTrack, volume: int) -> None:
        del voice, loaded, volume
        raise RuntimeError(LOAD_FAILED)

    async def close(self) -> None:
        return None
