"""Resolve search, pages, and playlists through Lavalink and LavaSrc."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Protocol

from ebilbot.domain.lavalink import NO_MATCHES, UNAVAILABLE
from ebilbot.domain.media import MediaRequest, playback_source_allowed, track_block_reason
from ebilbot.domain.queue import MAX_PLAYLIST_TRACKS, QueuedTrack

logger = logging.getLogger(__name__)

_LOOKUP_TIMEOUT_SECONDS = 30
_PLAYLIST_TIMEOUT_SECONDS = 45
_LOOKUP_TIMEOUT_REASON = "Поиск занял слишком много времени. Попробуйте другую ссылку или запрос."
_LOOKUP_FAILED_REASON = "Не удалось получить аудио по этому запросу."


@dataclass(frozen=True)
class ResolvedTrack:
    title: str
    stream_url: str
    page_url: str
    uploader: str = ""


@dataclass(frozen=True)
class CollectedTracks:
    """Pages accepted from one request, plus how many playlist items were cut."""

    tracks: tuple[QueuedTrack, ...]
    truncated: int = 0


class MediaResolver(Protocol):
    async def resolve(self, request: MediaRequest) -> ResolvedTrack | str: ...

    async def collect(self, request: MediaRequest) -> CollectedTracks | str: ...


class LookupEngine(Protocol):
    def ready(self) -> bool: ...

    async def lookup(self, identifier: str) -> object: ...


class LavalinkMediaResolver:
    """Ask Lavalink for titles and playlist pages. Playback uses the saved URL."""

    def __init__(self, audio: LookupEngine) -> None:
        self.audio = audio

    async def resolve(self, request: MediaRequest) -> ResolvedTrack | str:
        collected = await self.collect(request)
        if isinstance(collected, str):
            return collected
        track = collected.tracks[0]
        return ResolvedTrack(track.title, "", track.page_url, track.uploader)

    async def collect(self, request: MediaRequest) -> CollectedTracks | str:
        if not self.audio.ready():
            return UNAVAILABLE
        if request.url is not None:
            playlist = _looks_like_playlist(request.url)
            return await self._lookup(request.url, playlist=playlist, first_only=not playlist)
        youtube = await self._lookup(f"ytsearch1:{request.query}", playlist=False, first_only=True)
        if not isinstance(youtube, str):
            return youtube
        soundcloud = await self._lookup(f"scsearch1:{request.query}", playlist=False, first_only=True)
        if not isinstance(soundcloud, str):
            return soundcloud
        return youtube

    async def _lookup(self, identifier: str, *, playlist: bool, first_only: bool) -> CollectedTracks | str:
        timeout = _PLAYLIST_TIMEOUT_SECONDS if playlist else _LOOKUP_TIMEOUT_SECONDS
        try:
            found = await asyncio.wait_for(self.audio.lookup(identifier), timeout=timeout)
        except TimeoutError:
            logger.warning("Playlist lookup timed out" if playlist else "Media lookup timed out")
            return _LOOKUP_TIMEOUT_REASON
        except Exception as exc:
            logger.warning("Media lookup failed: %s", type(exc).__name__)
            return _LOOKUP_FAILED_REASON
        if isinstance(found, str):
            return found
        collected = tracks_from_lookup(found, first_only=first_only)
        if isinstance(collected, str):
            return collected
        if first_only:
            blocked = _first_block_reason(found)
            if blocked is not None:
                return blocked
        return collected


def tracks_from_lookup(found: object, *, first_only: bool) -> CollectedTracks | str:
    """Turn a Lavalink search, track, or playlist into allowlisted queue pages."""

    playables = _playables(found)
    if not playables:
        return NO_MATCHES
    tracks: list[QueuedTrack] = []
    seen: set[str] = set()
    for item in playables:
        queued = _queued_track(item)
        if queued is None or queued.page_url in seen:
            continue
        seen.add(queued.page_url)
        tracks.append(queued)
        if first_only:
            break
    if not tracks:
        return "Найденная страница не из разрешённого списка сервисов."
    truncated = 0
    if len(tracks) > MAX_PLAYLIST_TRACKS:
        truncated = len(tracks) - MAX_PLAYLIST_TRACKS
        tracks = tracks[:MAX_PLAYLIST_TRACKS]
    return CollectedTracks(tuple(tracks), truncated)


def _playables(found: object) -> list[object]:
    tracks = getattr(found, "tracks", None)
    if tracks:
        return list(tracks)
    if isinstance(found, list):
        return list(found)
    if found is None:
        return []
    return [found]


def _queued_track(playable: object) -> QueuedTrack | None:
    uri = getattr(playable, "uri", None)
    if not isinstance(uri, str) or not playback_source_allowed(uri):
        return None
    title = str(getattr(playable, "title", "") or "").strip() or "Без названия"
    author = getattr(playable, "author", None)
    uploader = author.strip() if isinstance(author, str) else ""
    return QueuedTrack(title, uri.strip(), uploader)


def _first_block_reason(found: object) -> str | None:
    playables = _playables(found)
    if not playables:
        return None
    playable = playables[0]
    live = bool(getattr(playable, "is_stream", False))
    raw_length = getattr(playable, "length", None)
    duration: float | None = None
    if isinstance(raw_length, (int, float)) and not isinstance(raw_length, bool) and raw_length > 0:
        duration = float(raw_length) / 1000.0
    return track_block_reason(live=live, duration=duration)


def _looks_like_playlist(url: str) -> bool:
    from ebilbot.domain.media import is_playlist_url

    return is_playlist_url(url)
