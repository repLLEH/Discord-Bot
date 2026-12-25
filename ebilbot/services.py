"""Dependencies passed into every feature."""

from __future__ import annotations

from dataclasses import dataclass

from ebilbot.cache import TtlCache
from ebilbot.config import Settings
from ebilbot.http_client import HttpClient
from ebilbot.integrations.crypto import CryptoClient
from ebilbot.integrations.lavalink import AudioEngine, LavalinkAudio, UnavailableAudio
from ebilbot.integrations.media import LavalinkMediaResolver, MediaResolver
from ebilbot.integrations.twitch import TwitchClient
from ebilbot.integrations.weather import WeatherClient
from ebilbot.store import StateStore


@dataclass
class Services:
    settings: Settings
    http: HttpClient
    store: StateStore
    cache: TtlCache
    weather: WeatherClient
    crypto: CryptoClient
    twitch: TwitchClient
    media: MediaResolver
    audio: AudioEngine


def build_services(settings: Settings, http: HttpClient) -> Services:
    cache = TtlCache()
    audio = _audio_engine(settings)
    return Services(
        settings=settings,
        http=http,
        store=StateStore(settings.data_path),
        cache=cache,
        weather=WeatherClient(http, settings.timezone),
        crypto=CryptoClient(http, cache, quote_ttl=float(settings.crypto_cache_seconds)),
        twitch=TwitchClient(http, settings.twitch_client_id, settings.twitch_client_secret),
        audio=audio,
        media=LavalinkMediaResolver(audio),
    )


def _audio_engine(settings: Settings) -> AudioEngine:
    if not settings.enable_background_tasks:
        return UnavailableAudio()
    return LavalinkAudio(settings.lavalink_host, settings.lavalink_port, settings.lavalink_password)
