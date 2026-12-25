from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from ebilbot.bot import EbilBot
from ebilbot.config import Settings
from ebilbot.integrations.media import LavalinkMediaResolver
from ebilbot.services import build_services
from tests.fakes import FakeAudio, FakeHttp


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        discord_token="test-token",
        twitch_client_id="twitch-id",
        twitch_client_secret="twitch-secret",
        data_path=tmp_path / "state.json",
        timezone="Europe/Minsk",
        radio_stabilize_seconds=0,
        radio_stop_seconds=0,
        enable_background_tasks=False,
    )


@dataclass
class Harness:
    bot: EbilBot
    http: FakeHttp


@pytest.fixture
async def harness(tmp_path: Path) -> Harness:
    http = FakeHttp()
    bot = EbilBot(make_settings(tmp_path))
    bot.services = build_services(bot.settings, http)
    bot.services.audio = FakeAudio()
    bot.services.media = LavalinkMediaResolver(bot.services.audio)
    await bot.load_features()
    return Harness(bot, http)
