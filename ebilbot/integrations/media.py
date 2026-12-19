"""Resolve an allowlisted page or a search phrase to one audio stream."""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from io import BufferedIOBase
from pathlib import Path
from typing import Any, Protocol, cast

import discord

from ebilbot.domain.media import MediaRequest, lookup_failure_reason, playback_source_allowed, track_block_reason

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

    def __init__(self, cookies: Path | None = None) -> None:
        self.cookies = cookies if cookies is not None and cookies.is_file() else None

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
        options = _ydl_options(self.cookies, download=False)
        info: object = None
        last_error: Exception | None = None
        youtube_error: Exception | None = None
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
            return lookup_failure_reason(detail, youtube=youtube)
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
        headers = _safe_headers(entry.get("http_headers"))
        return ResolvedTrack(title=title, stream_url=stream_url, headers=headers, page_url=page_url)


def _ydl_options(cookies: Path | None, *, download: bool) -> dict[str, Any]:
    options: dict[str, Any] = {
        "format": "bestaudio/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "skip_download": not download,
        "socket_timeout": 15,
        "allowed_extractors": list(_ALLOWED_EXTRACTORS),
        "js_runtimes": _js_runtimes(),
    }
    if cookies is not None:
        options["cookiefile"] = str(cookies)
    return options


def _runtime_path(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    local = Path(".deno/bin") / name if name == "deno" else None
    if local is not None and local.is_file():
        return str(local.resolve())
    return None


def _js_runtimes() -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    deno = _runtime_path("deno")
    if deno is not None:
        found["deno"] = {"path": deno}
    node = _runtime_path("node")
    if node is not None:
        found["node"] = {"path": node}
    return found


class PipedTrack(discord.AudioSource):
    """Play a resolved page by piping yt-dlp into ffmpeg.

    ffmpeg opening the CDN URL directly gets 403 from YouTube. yt-dlp already
    holds the session that is allowed to download the format.
    """

    def __init__(self, page_url: str, cookies: Path | None) -> None:
        if not playback_source_allowed(page_url):
            raise RuntimeError("Resolved page is not on the media allowlist")
        command = [
            sys.executable,
            "-u",
            "-m",
            "yt_dlp",
            "-f",
            "bestaudio/best",
            "-o",
            "-",
            "--no-playlist",
            "--quiet",
            "--no-warnings",
            "--no-progress",
        ]
        if cookies is not None and cookies.is_file():
            command.extend(["--cookies", str(cookies)])
        deno = _runtime_path("deno")
        node = _runtime_path("node")
        if deno is not None:
            command.extend(["--js-runtimes", f"deno:{deno}"])
        elif node is not None:
            command.extend(["--js-runtimes", f"node:{node}"])
        command.extend(["--", page_url])
        self._closed = False
        self._stderr = tempfile.TemporaryFile()
        self._download = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
        )
        if self._download.stdout is None:
            self._download.kill()
            self._stderr.close()
            raise RuntimeError("yt-dlp did not open an audio pipe")
        try:
            self._inner = discord.FFmpegPCMAudio(
                cast(BufferedIOBase, self._download.stdout),
                pipe=True,
                before_options="-probesize 32 -analyzeduration 0",
            )
        except Exception:
            self._download.kill()
            self._stderr.close()
            raise

    def failure_detail(self) -> str:
        self._stderr.seek(0)
        raw = self._stderr.read()
        return raw.decode("utf-8", "replace")

    def read(self) -> bytes:
        return self._inner.read()

    def is_opus(self) -> bool:
        return False

    def cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._download.poll() is None:
            self._download.kill()
        if self._download.stdout is not None:
            self._download.stdout.close()
        try:
            self._inner.cleanup()
        except Exception:
            logger.warning("Media ffmpeg cleanup failed")
        if not self._stderr.closed:
            self._stderr.close()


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
