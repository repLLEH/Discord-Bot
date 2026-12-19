"""Resolve an allowlisted page or a search phrase to one audio stream."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Protocol

from ebilbot.domain.media import MediaRequest, playback_source_allowed, track_block_reason

logger = logging.getLogger(__name__)

_EXTRACT_TIMEOUT_SECONDS = 30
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
)


@dataclass(frozen=True)
class ResolvedTrack:
    title: str
    stream_url: str
    headers: dict[str, str]
    page_url: str


class MediaResolver(Protocol):
    async def resolve(self, request: MediaRequest) -> ResolvedTrack | str: ...


class YtDlpResolver:
    """yt-dlp lookup. Failures become a Russian reason, not an exception."""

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

    def _resolve_sync(self, request: MediaRequest) -> ResolvedTrack | str:
        import yt_dlp  # type: ignore[import-untyped]

        targets = [request.url] if request.url is not None else [f"ytsearch1:{request.query}", f"scsearch1:{request.query}"]
        options: dict[str, Any] = {
            "format": "bestaudio/best",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "socket_timeout": 15,
            "allowed_extractors": list(_ALLOWED_EXTRACTORS),
        }
        info: object = None
        last_error: Exception | None = None
        with yt_dlp.YoutubeDL(options) as ydl:
            for target in targets:
                try:
                    info = ydl.extract_info(target, download=False)
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    logger.warning("Media lookup failed: %s", type(exc).__name__)
        if last_error is not None or not isinstance(info, dict):
            if request.url is not None and "youtube" in request.url:
                return "YouTube не отдал этот ролик. Попробуйте ссылку SoundCloud или название трека."
            return "Не удалось получить аудио по этому запросу."
        entry = _first_entry(info)
        if entry is None:
            return "По этому запросу ничего не нашлось."
        page_url = str(entry.get("webpage_url") or entry.get("original_url") or "")
        if not playback_source_allowed(page_url):
            return "Найденная страница не из разрешённого списка сервисов."
        blocked = track_block_reason(live=bool(entry.get("is_live")), duration=_duration(entry.get("duration")))
        if blocked is not None:
            return blocked
        stream_url = entry.get("url")
        if not isinstance(stream_url, str) or not stream_url.startswith(("http://", "https://")):
            return "Не удалось получить аудио по этому запросу."
        title = str(entry.get("title") or "Без названия")
        headers = _safe_headers(entry.get("http_headers"))
        return ResolvedTrack(title=title, stream_url=stream_url, headers=headers, page_url=page_url)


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


def _safe_headers(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    found: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key)
        text = str(value)
        if not name or any(char in name or char in text for char in "\r\n"):
            continue
        found[name] = text
    return found
