"""Dependencies passed into every feature."""

from __future__ import annotations

from dataclasses import dataclass

from ebilbot.cache import TtlCache
from ebilbot.config import Settings
from ebilbot.http_client import HttpClient
from ebilbot.integrations.crypto import CryptoClient
from ebilbot.integrations.media import MediaResolver, YtDlpResolver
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


def build_services(settings: Settings, http: HttpClient) -> Services:
    cache = TtlCache()
    return Services(
        settings=settings,
        http=http,
        store=StateStore(settings.data_path),
        cache=cache,
        weather=WeatherClient(http, settings.openweather_api_key),
        crypto=CryptoClient(http, cache, quote_ttl=float(settings.crypto_cache_seconds)),
        twitch=TwitchClient(http, settings.twitch_client_id, settings.twitch_client_secret),
        media=YtDlpResolver(settings.youtube_cookies),
    )
