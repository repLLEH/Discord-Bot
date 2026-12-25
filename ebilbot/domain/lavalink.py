"""Lavalink load-result rules and the low-memory JVM budget. Discord stays outside."""

from __future__ import annotations

from typing import Any

from ebilbot.domain.player import clamp_volume

# One guild, a handful of listeners. Heap stays well below the 2 GiB VPS.
LAVALINK_VERSION = "4.3.0"
YOUTUBE_PLUGIN_VERSION = "1.18.2"
JVM_XMS = "64m"
JVM_XMX = "384m"
JVM_METASPACE = "128m"
JVM_DIRECT = "96m"
JVM_CODE_CACHE = "96m"
JVM_STACK = "1m"
SYSTEMD_MEMORY_MAX = "768M"
SYSTEMD_MEMORY_HIGH = "640M"
BOT_MEMORY_MAX = "384M"

UNAVAILABLE = "Аудиосервер Lavalink недоступен. Проверьте службу ebilbot-lavalink."
LOAD_FAILED = "Не удалось получить аудио по этому запросу."
NO_MATCHES = "По этому запросу ничего не нашлось."


def jvm_flags() -> tuple[str, ...]:
    """Flags that keep Lavalink inside a few hundred megabytes on a 2 GiB VPS."""

    return (
        f"-Xms{JVM_XMS}",
        f"-Xmx{JVM_XMX}",
        f"-XX:MaxMetaspaceSize={JVM_METASPACE}",
        f"-XX:MaxDirectMemorySize={JVM_DIRECT}",
        "-XX:+UseSerialGC",
        f"-XX:ReservedCodeCacheSize={JVM_CODE_CACHE}",
        f"-Xss{JVM_STACK}",
        "-XX:+ExitOnOutOfMemoryError",
    )


def player_volume(percent: int) -> int:
    """Wavelink volume uses 100 for the original loudness, same as the bot percent."""

    return clamp_volume(percent)


def load_failure_reason(payload: object, *, youtube: bool = False) -> str:
    """Turn a Lavalink load error into a short Russian reason. Raw URLs stay out."""

    data = payload if isinstance(payload, dict) else {}
    message = str(data.get("message") or data.get("cause") or "")
    lowered = message.casefold()
    if "sign in to confirm" in lowered or "not a bot" in lowered:
        return (
            "YouTube просит подтвердить, что вы не бот. "
            "Нужны Deno, пакет yt-dlp[default] и файл cookies в YOUTUBE_COOKIES."
        )
    if "drm" in lowered:
        return "Этот трек защищён DRM, его нельзя воспроизвести."
    if youtube and ("login" in lowered or "oauth" in lowered):
        return "YouTube отклонил воспроизведение. Проверьте плагин YouTube у Lavalink."
    if message.strip():
        return LOAD_FAILED
    return LOAD_FAILED


def first_playable(result: object) -> Any | str:
    """Pick one track from a Wavelink search result, or a Russian reason."""

    if result is None:
        return NO_MATCHES
    tracks = getattr(result, "tracks", None)
    if tracks:
        return tracks[0]
    if isinstance(result, list) and result:
        return result[0]
    if hasattr(result, "encoded") or hasattr(result, "uri") or hasattr(result, "title"):
        return result
    return NO_MATCHES
