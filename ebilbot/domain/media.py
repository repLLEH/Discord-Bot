"""Allowlisted media links and search text for voice playback.

The bot fetches only pages from these hosts. A raw stream URL is not accepted
from chat: yt-dlp resolves the page after this check.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

# Popular services whose pages yt-dlp can turn into an audio stream.
# Spotify is absent: its audio is DRM-protected and is not played from a link.
_EXACT_HOSTS = frozenset(
    {
        "youtube.com",
        "youtu.be",
        "youtube-nocookie.com",
        "soundcloud.com",
        "snd.sc",
        "bandcamp.com",
        "vimeo.com",
        "twitch.tv",
        "music.youtube.com",
    }
)
_HOST_SUFFIXES = (
    ".youtube.com",
    ".soundcloud.com",
    ".bandcamp.com",
    ".vimeo.com",
    ".twitch.tv",
)

MAX_QUERY_LENGTH = 200
MAX_TRACK_SECONDS = 3 * 60 * 60


@dataclass(frozen=True)
class MediaRequest:
    """Either a checked page URL or a search phrase. Exactly one is set."""

    url: str | None
    query: str | None


def parse_media_request(raw: str) -> MediaRequest | str:
    """Return a request, or a Russian reason the argument cannot be played."""

    text = raw.strip()
    if not text:
        return "Укажите ссылку или название трека."
    if _looks_like_url(text):
        checked = allowlisted_page_url(text)
        if checked is None:
            return (
                "Эта ссылка не из разрешённого списка. "
                "Можно YouTube, SoundCloud, Bandcamp, Vimeo и Twitch."
            )
        return MediaRequest(checked, None)
    if len(text) > MAX_QUERY_LENGTH:
        return f"Запрос длиннее {MAX_QUERY_LENGTH} символов."
    return MediaRequest(None, text)


def allowlisted_page_url(raw: str) -> str | None:
    """Keep an http(s) URL whose host is a known media site."""

    parsed = urlparse(raw.strip())
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or not _host_allowed(host):
        return None
    if parsed.port not in {None, 80, 443}:
        return None
    return raw.strip()


def playback_source_allowed(page_url: str) -> bool:
    """The page yt-dlp actually resolved must still be on the allowlist."""

    return allowlisted_page_url(page_url) is not None


def track_block_reason(*, live: bool, duration: float | None) -> str | None:
    if live:
        return "Прямые эфиры через эту команду не запускаются. Для радио есть `!радио`."
    if duration is not None and duration > MAX_TRACK_SECONDS:
        return "Ролик длиннее трёх часов, его не запускаю."
    return None


def _looks_like_url(text: str) -> bool:
    lowered = text.casefold()
    return "://" in lowered or lowered.startswith("www.")


def _host_allowed(host: str) -> bool:
    if host in _EXACT_HOSTS:
        return True
    return any(host.endswith(suffix) for suffix in _HOST_SUFFIXES)
