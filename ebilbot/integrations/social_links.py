"""Bounded, anonymous yt-dlp downloads from canonical provider pages only."""

from __future__ import annotations

import asyncio
import sys
from contextlib import suppress

import aiohttp

from ebilbot.domain.social_links import SocialLink, parse_link
from ebilbot.http_client import HttpClient

MAX_VIDEO_BYTES = 8 * 1024 * 1024
DOWNLOAD_SECONDS = 20


async def _expand_tiktok(http: HttpClient, link: SocialLink) -> SocialLink | None:
    # Don't give a redirector to yt-dlp. Validate the destination before any second request.
    location = await http.redirect_location(link.source)
    target = parse_link(location) if location else None
    if target and not target.short_tiktok and target.source.startswith("https://www.tiktok.com/"):
        return target
    return None


async def download_video(http: HttpClient, link: SocialLink, upload_limit: int) -> bytes | None:
    limit = min(upload_limit, MAX_VIDEO_BYTES)
    if limit <= 0 or parse_link(link.source) != link:
        return None
    try:
        async with asyncio.timeout(DOWNLOAD_SECONDS):
            source = await _expand_tiktok(http, link) if link.short_tiktok else link
            if source:
                return await _download_mp4(source.source, limit)
    except (TimeoutError, OSError, aiohttp.ClientError):
        pass
    return None


async def _download_mp4(url: str, limit: int) -> bytes | None:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-m", "yt_dlp",
        "--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-js-runtimes",
        "--use-extractors", "tiktok,instagram,youtube",
        "--no-playlist", "--playlist-end", "1",
        "--match-filters", "!is_live & duration <=? 180 & availability =? public",
        "--socket-timeout", "5", "--retries", "0", "--extractor-retries", "0",
        "--downloader", "native", "--max-filesize", str(limit),
        "-f", f"best[ext=mp4][protocol=https][filesize<=?{limit}]", "-S", "vcodec:h264,acodec:aac",
        "--quiet", "--no-progress", "-o", "-", "--", url,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        assert process.stdout is not None
        # Don't trust provider sizes. Only accept EOF within the cap and a clean exit.
        try:
            await process.stdout.readexactly(limit + 1)
        except asyncio.IncompleteReadError as eof:
            if await process.wait() == 0 and eof.partial[4:8] == b"ftyp":
                return eof.partial
        return None
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()  # Drain the stopped child's pipe before reaping.
