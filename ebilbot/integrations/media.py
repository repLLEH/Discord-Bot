"""Resolve an allowlisted page, a playlist, or a search phrase to audio pages."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from ebilbot.domain.media import (
    MediaRequest,
    is_playlist_url,
    is_yandex_music_url,
    lavalink_identifier,
    lookup_failure_reason,
    playback_source_allowed,
    track_block_reason,
)
from ebilbot.domain.queue import MAX_PLAYLIST_TRACKS, QueuedTrack

logger = logging.getLogger(__name__)

_EXTRACT_TIMEOUT_SECONDS = 30
_PLAYLIST_TIMEOUT_SECONDS = 45
_ALLOWED_EXTRACTORS = (
    "youtube",
    "youtube:clip",
    "youtube:search",
    "youtube:shorts:pivot:audio",
    "soundcloud",
    "soundcloud:search",
    "Bandcamp",
    "Bandcamp:album",
    "vimeo",
    "twitch:clips",
    "twitch:vod",
    "yandexmusic:track",
)
_PLAYLIST_EXTRACTORS = _ALLOWED_EXTRACTORS + (
    "youtube:tab",
    "youtube:playlist",
    "soundcloud:set",
    "vimeo:album",
    "yandexmusic:album",
    "yandexmusic:playlist",
    "yandexmusic:artist:tracks",
    "yandexmusic:artist:albums",
    "yandexmusicv2:playlist",
    "yandexmusicv2:liked",
    "yandexmusicv2:artist",
)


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


class YtDlpResolver:
    """yt-dlp lookup. Failures become a Russian reason, not an exception."""

    def __init__(self, cookies: Path | None = None) -> None:
        self.cookies = cookies
        ready = cookie_file_ready(cookies)
        if ready:
            logger.info("YouTube cookies file is ready")
        elif cookies is not None:
            logger.warning("YouTube cookies path is set but the file is missing or unreadable")
        else:
            logger.info("YouTube cookies are not configured")

    async def resolve(self, request: MediaRequest) -> ResolvedTrack | str:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._resolve_sync, request),
                timeout=_EXTRACT_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            logger.warning("Media lookup timed out")
            return "Поиск занял слишком много времени. Попробуйте другую ссылку или запрос."
        except Exception as exc:
            logger.warning("Media lookup failed: %s", type(exc).__name__)
            return "Не удалось получить аудио по этому запросу."

    async def collect(self, request: MediaRequest) -> CollectedTracks | str:
        if request.url is not None and is_playlist_url(request.url):
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(self._collect_playlist_sync, request.url),
                    timeout=_PLAYLIST_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                logger.warning("Playlist lookup timed out")
                return "Поиск занял слишком много времени. Попробуйте другую ссылку или запрос."
            except Exception as exc:
                logger.warning("Playlist lookup failed: %s", type(exc).__name__)
                return "Не удалось получить аудио по этому запросу."
        resolved = await self.resolve(request)
        if isinstance(resolved, str):
            return resolved
        return CollectedTracks((QueuedTrack(resolved.title, resolved.page_url, resolved.uploader),))

    def _resolve_sync(self, request: MediaRequest) -> ResolvedTrack | str:
        import yt_dlp  # type: ignore[import-untyped]

        targets = [request.url] if request.url is not None else [f"ytsearch1:{request.query}", f"scsearch1:{request.query}"]
        cookies = cookie_file_ready(self.cookies)
        info: object = None
        last_error: Exception | None = None
        youtube_error: Exception | None = None
        with writable_cookie_copy(self.cookies if cookies else None) as cookie_copy:
            options = _ydl_options(cookie_copy)
            with yt_dlp.YoutubeDL(options) as ydl:
                for target in targets:
                    try:
                        info = ydl.extract_info(target, download=False)
                        last_error = None
                        break
                    except Exception as exc:
                        last_error = exc
                        if target.startswith("ytsearch") or (request.url is not None and "youtu" in request.url):
                            youtube_error = exc
                        logger.warning("Media lookup failed: %s", type(exc).__name__)
        if last_error is not None or not isinstance(info, dict):
            chosen = youtube_error or last_error
            detail = "" if chosen is None else str(chosen)
            youtube = youtube_error is not None or (request.url is not None and "youtu" in request.url)
            return lookup_failure_reason(
                detail,
                youtube=youtube,
                cookies_ready=cookies,
                cookies_configured=self.cookies is not None,
            )
        entry = _first_entry(info)
        if entry is None:
            return "По этому запросу ничего не нашлось."
        page_url = str(entry.get("webpage_url") or entry.get("original_url") or "")
        if not playback_source_allowed(page_url):
            return "Найденная страница не из разрешённого списка сервисов."
        blocked = track_block_reason(live=bool(entry.get("is_live")), duration=_duration(entry.get("duration")))
        if blocked is not None:
            return blocked
        title = str(entry.get("title") or "Без названия")
        stream_url = entry.get("url")
        if not isinstance(stream_url, str):
            stream_url = ""
        if is_yandex_music_url(page_url) and lavalink_identifier(page_url, stream_url) == page_url:
            return "Яндекс Музыка не отдала поток для этого трека."
        return ResolvedTrack(
            title=title,
            stream_url=stream_url,
            page_url=page_url,
            uploader=_entry_uploader(entry),
        )

    def _collect_playlist_sync(self, url: str) -> CollectedTracks | str:
        import yt_dlp

        cookies = cookie_file_ready(self.cookies)
        try:
            with writable_cookie_copy(self.cookies if cookies else None) as cookie_copy:
                options = _ydl_options(cookie_copy, playlist=True)
                with yt_dlp.YoutubeDL(options) as ydl:
                    info = ydl.extract_info(url, download=False)
        except Exception as exc:
            logger.warning("Playlist lookup failed: %s", type(exc).__name__)
            youtube = "youtu" in url
            return lookup_failure_reason(
                str(exc),
                youtube=youtube,
                cookies_ready=cookies,
                cookies_configured=self.cookies is not None,
            )
        if not isinstance(info, dict):
            return "По этому запросу ничего не нашлось."
        tracks, truncated = tracks_from_playlist_info(info)
        if not tracks:
            return "В этом плейлисте нет доступных треков из разрешённых сервисов."
        return CollectedTracks(tuple(tracks), truncated)


def _ydl_options(cookies: Path | None, *, playlist: bool = False) -> dict[str, Any]:
    options: dict[str, Any] = {
        "format": "bestaudio/best",
        "noplaylist": not playlist,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 15,
        "allowed_extractors": list(_PLAYLIST_EXTRACTORS if playlist else _ALLOWED_EXTRACTORS),
        "js_runtimes": _js_runtimes(),
    }
    if playlist:
        options["extract_flat"] = "in_playlist"
        options["playlistend"] = MAX_PLAYLIST_TRACKS + 1
    if cookies is not None:
        options["cookiefile"] = str(cookies.resolve())
    return options


def cookie_file_ready(path: Path | None) -> bool:
    """True when the configured Netscape cookies file can be read by this process."""

    if path is None:
        return False
    try:
        return path.is_file() and os.access(path, os.R_OK) and path.stat().st_size > 0
    except OSError:
        return False


@contextmanager
def writable_cookie_copy(path: Path | None) -> Iterator[Path | None]:
    """Give yt-dlp a writable cookies copy.

    YoutubeDL.close() dumps cookies back to cookiefile. The bot unit mounts the
    app directory read-only, so the original file cannot be that dump target.
    """

    if path is None or not cookie_file_ready(path):
        yield None
        return
    fd, raw = tempfile.mkstemp(prefix="ebilbot-yt-cookies-", suffix=".txt")
    copied = Path(raw)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(path.read_bytes())
        os.chmod(copied, 0o600)
        yield copied
    finally:
        copied.unlink(missing_ok=True)


def _runtime_path(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    local = Path(".deno/bin") / name if name == "deno" else None
    if local is not None and local.is_file():
        return str(local.resolve())
    return None


@lru_cache(maxsize=1)
def _js_runtime_paths() -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    deno = _runtime_path("deno")
    if deno is not None:
        found.append(("deno", deno))
    node = _runtime_path("node")
    if node is not None:
        found.append(("node", node))
    return tuple(found)


def _js_runtimes() -> dict[str, dict[str, str]]:
    return {name: {"path": path} for name, path in _js_runtime_paths()}


def tracks_from_playlist_info(info: dict[str, Any]) -> tuple[list[QueuedTrack], int]:
    """Turn a flat playlist extract into allowlisted pages."""

    raw_entries = info.get("entries")
    entries: list[object]
    if isinstance(raw_entries, list):
        entries = list(raw_entries)
    elif raw_entries is None:
        entries = [info]
    else:
        entries = list(raw_entries)
    found: list[QueuedTrack] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        page_url = _entry_page_url(item)
        if page_url is None or page_url in seen:
            continue
        title = _entry_title(item, page_url)
        if title.casefold() in {"[deleted video]", "[private video]"}:
            continue
        seen.add(page_url)
        found.append(QueuedTrack(title, page_url, _entry_uploader(item)))
    truncated = 0
    if len(found) > MAX_PLAYLIST_TRACKS:
        truncated = len(found) - MAX_PLAYLIST_TRACKS
        found = found[:MAX_PLAYLIST_TRACKS]
    return found, truncated


def _entry_uploader(entry: dict[str, Any]) -> str:
    for key in ("artist", "uploader", "channel", "creator", "album_artist"):
        raw = entry.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    artists = entry.get("artists")
    if isinstance(artists, list):
        names = [item.strip() for item in artists if isinstance(item, str) and item.strip()]
        if names:
            return ", ".join(names)
    return ""


def _entry_title(entry: dict[str, Any], page_url: str) -> str:
    for key in ("title", "track", "fulltitle"):
        raw = entry.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    slug = page_url.rstrip("/").rsplit("/", 1)[-1]
    cleaned = slug.replace("-", " ").replace("_", " ").strip()
    return cleaned or "Без названия"


def _entry_page_url(entry: dict[str, Any]) -> str | None:
    for key in ("webpage_url", "original_url", "url"):
        raw = entry.get(key)
        if isinstance(raw, str) and playback_source_allowed(raw):
            checked = raw.strip()
            if is_playlist_url(checked):
                continue
            return checked
    video_id = entry.get("id")
    extractor = str(entry.get("ie_key") or entry.get("extractor") or entry.get("extractor_key") or "")
    if isinstance(video_id, str) and video_id and "youtube" in extractor.casefold():
        built = f"https://www.youtube.com/watch?v={video_id}"
        if playback_source_allowed(built):
            return built
    if isinstance(video_id, str) and video_id.isdigit() and "vimeo" in extractor.casefold():
        built = f"https://vimeo.com/{video_id}"
        if playback_source_allowed(built):
            return built
    if isinstance(video_id, str) and video_id.isdigit() and "yandexmusic" in extractor.casefold():
        built = f"https://music.yandex.ru/track/{video_id}"
        if playback_source_allowed(built):
            return built
    return None


def _first_entry(info: dict[str, Any]) -> dict[str, Any] | None:
    entries = info.get("entries")
    if isinstance(entries, list):
        for item in entries:
            if isinstance(item, dict):
                return item
        return None
    return info


def _duration(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if raw < 0:
        return None
    return float(raw)
