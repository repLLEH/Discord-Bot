"""Allowlisted media links and search text for voice playback.

The bot fetches only pages from these hosts. A raw stream URL is not accepted
from chat. Lavalink opens the page, including Yandex Music through LavaSrc.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

# Popular services whose pages Lavalink or LavaSrc can open.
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
        "music.yandex.ru",
        "music.yandex.com",
        "music.yandex.kz",
        "music.yandex.by",
        "music.yandex.ua",
    }
)
_HOST_SUFFIXES = (
    ".youtube.com",
    ".soundcloud.com",
    ".bandcamp.com",
    ".vimeo.com",
    ".twitch.tv",
)
_YANDEX_MUSIC_HOST = re.compile(r"^music\.yandex\.(?:ru|com|kz|by|ua)$")

MAX_QUERY_LENGTH = 200
MAX_TRACK_SECONDS = 3 * 60 * 60


@dataclass(frozen=True)
class MediaRequest:
    """Either a checked page URL or a search phrase. Exactly one is set."""

    url: str | None
    query: str | None


def parse_media_request(raw: str) -> MediaRequest | str:
    """Return a request, or a Russian reason the argument cannot be played."""

    text = raw.strip().strip("<>").strip()
    if not text:
        return "Укажите ссылку или название трека."
    if text.casefold().startswith("www."):
        text = "https://" + text
    if _looks_like_url(text):
        checked = allowlisted_page_url(text)
        if checked is None:
            return (
                "Эта ссылка не из разрешённого списка. "
                "Можно YouTube, SoundCloud, Bandcamp, Vimeo, Twitch и Яндекс Музыку."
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
    """The page Lavalink resolved must still be on the allowlist."""

    return allowlisted_page_url(page_url) is not None


def is_playlist_url(raw: str) -> bool:
    """True for an allowlisted playlist, set, album, or showcase page."""

    checked = allowlisted_page_url(raw)
    if checked is None:
        return False
    parsed = urlparse(checked)
    host = (parsed.hostname or "").rstrip(".").lower()
    path = parsed.path.casefold()
    query = parse_qs(parsed.query)
    if host == "youtu.be" or host.endswith(".youtube.com") or host in {"youtube.com", "youtube-nocookie.com", "music.youtube.com"}:
        playlist_ids = query.get("list") or []
        if any(item.strip() for item in playlist_ids):
            return True
        return path.rstrip("/").endswith("/playlist")
    if host == "soundcloud.com" or host.endswith(".soundcloud.com") or host == "snd.sc":
        return "/sets/" in path
    if host == "bandcamp.com" or host.endswith(".bandcamp.com"):
        return "/album/" in path
    if host == "vimeo.com" or host.endswith(".vimeo.com"):
        parts = [part for part in path.split("/") if part]
        return len(parts) >= 2 and parts[0] in {"album", "showcase"}
    if is_yandex_music_host(host):
        parts = [part for part in path.split("/") if part]
        if not parts:
            return False
        if parts[0] == "album" and "track" not in parts:
            return True
        if parts[0] in {"playlists", "artist"}:
            return True
        return parts[0] == "users" and "playlists" in parts
    return False


def is_yandex_music_host(host: str) -> bool:
    return _YANDEX_MUSIC_HOST.fullmatch(host.rstrip(".").lower()) is not None


def is_yandex_music_url(raw: str) -> bool:
    parsed = urlparse(raw.strip())
    host = (parsed.hostname or "").rstrip(".").lower()
    return parsed.scheme in {"http", "https"} and is_yandex_music_host(host)


def lavalink_opens_page(page_url: str) -> bool:
    """True when Lavalink can play this saved page."""

    return playback_source_allowed(page_url)


def lavalink_identifier(page_url: str, stream_url: str) -> str:
    """Play the saved page. Lavalink and LavaSrc open the stream themselves."""

    del stream_url
    return page_url


def lookup_failure_reason(
    detail: str,
    *,
    youtube: bool,
    cookies_ready: bool = False,
    cookies_configured: bool = False,
) -> str:
    """Map a lookup failure to a Russian reason. The raw text is not shown."""

    del cookies_ready, cookies_configured
    lowered = detail.casefold()
    if "not a bot" in lowered or "confirm you’re not a bot" in lowered or "confirm you're not a bot" in lowered:
        return (
            "YouTube отказал в проверке «я не бот». "
            "Проверьте плагин YouTube у Lavalink."
        )
    if "451" in lowered or "unavailable for legal reasons" in lowered:
        return "Яндекс Музыка недоступна с адреса сервера."
    if "yandex music" in lowered or "yandexmusic" in lowered:
        return "Не удалось получить трек Яндекс Музыки. Проверьте YANDEX_MUSIC_TOKEN у Lavalink."
    if "private video" in lowered or "this video is private" in lowered:
        return "Ролик закрыт, его нельзя включить."
    if "video unavailable" in lowered or "not available" in lowered:
        return "Ролик недоступен."
    if "drm protected" in lowered:
        return "Этот трек защищён DRM, его нельзя включить."
    if youtube:
        return "YouTube не отдал этот ролик. Проверьте плагин YouTube у Lavalink."
    return "Не удалось получить аудио по этому запросу."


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
    if host in _EXACT_HOSTS or is_yandex_music_host(host):
        return True
    return any(host.endswith(suffix) for suffix in _HOST_SUFFIXES)


def _http_stream_url(raw: str) -> bool:
    parsed = urlparse(raw.strip())
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    return bool(parsed.hostname)
