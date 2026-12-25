"""Process settings loaded from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _optional(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def _required_text(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    if not value:
        raise ValueError(f"{name} must not be empty")
    return value


def _int(name: str, default: int, minimum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _float(name: str, default: float, minimum: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


@dataclass(frozen=True)
class Settings:
    """Runtime configuration. Secrets stay out of ``repr``."""

    discord_token: str
    twitch_client_id: str | None = None
    twitch_client_secret: str | None = None
    command_prefix: str = "!"
    timezone: str = "Europe/Minsk"
    data_path: Path = field(default_factory=lambda: Path("data/state.json"))
    twitch_poll_minutes: int = 2
    crypto_cache_seconds: int = 60
    radio_stabilize_seconds: float = 4.0
    radio_stop_seconds: float = 2.0
    youtube_cookies: Path | None = None
    lavalink_host: str = "127.0.0.1"
    lavalink_port: int = 2333
    lavalink_password: str = ""
    enable_background_tasks: bool = True

    def __repr__(self) -> str:
        return (
            "Settings("
            f"prefix={self.command_prefix!r}, "
            f"timezone={self.timezone!r}, "
            f"data_path={str(self.data_path)!r}, "
            f"youtube_cookies={self.youtube_cookies is not None!r}, "
            f"lavalink_host={self.lavalink_host!r}, "
            f"lavalink_port={self.lavalink_port!r}, "
            "secrets=hidden)"
        )

    @classmethod
    def from_env(cls) -> Settings:
        timezone = _required_text("TIMEZONE", "Europe/Minsk")
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            raise ValueError(f"Unknown TIMEZONE: {timezone}") from exc
        return cls(
            discord_token=os.getenv("DISCORD_TOKEN", "").strip(),
            twitch_client_id=_optional("TWITCH_CLIENT_ID"),
            twitch_client_secret=_optional("TWITCH_CLIENT_SECRET"),
            command_prefix=_required_text("COMMAND_PREFIX", "!"),
            timezone=timezone,
            data_path=Path(_required_text("DATA_PATH", "data/state.json")),
            twitch_poll_minutes=_int("TWITCH_POLL_MINUTES", 2, 1),
            crypto_cache_seconds=_int("CRYPTO_CACHE_SECONDS", 60, 1),
            radio_stabilize_seconds=_float("RADIO_STABILIZE_SECONDS", 4.0, 0.0),
            radio_stop_seconds=_float("RADIO_STOP_SECONDS", 2.0, 0.0),
            youtube_cookies=_cookie_path(),
            lavalink_host=_required_text("LAVALINK_HOST", "127.0.0.1"),
            lavalink_port=_int("LAVALINK_PORT", 2333, 1),
            lavalink_password=os.getenv("LAVALINK_PASSWORD", "").strip(),
        )


_DEFAULT_COOKIES = Path("youtube-cookies.txt")


def _cookie_path() -> Path | None:
    raw = _optional("YOUTUBE_COOKIES")
    if raw is not None:
        return Path(raw).expanduser()
    if _DEFAULT_COOKIES.is_file():
        return _DEFAULT_COOKIES
    return None
