from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from ebilbot.config import Settings
from ebilbot.domain.radio import resolve_station
from ebilbot.domain.timefmt import format_local


def test_format_local_does_not_depend_on_process_locale() -> None:
    moment = datetime(2026, 12, 18, 21, 5, 9, tzinfo=ZoneInfo("Europe/Minsk"))
    assert format_local(moment) == "Текущее время: 18 декабря 2026, 21:05:09"


def test_settings_repr_hides_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "super-secret-token")
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "twitch-secret")
    monkeypatch.setenv("TIMEZONE", "Europe/Minsk")
    monkeypatch.setenv("YOUTUBE_COOKIES", "/opt/ebilbot/youtube-cookies.txt")
    monkeypatch.setenv("LAVALINK_PASSWORD", "lavalink-secret")
    settings = Settings.from_env()
    text = repr(settings)
    assert "super-secret-token" not in text
    assert "twitch-secret" not in text
    assert "youtube-cookies.txt" not in text
    assert "lavalink-secret" not in text
    assert settings.lavalink_password == "lavalink-secret"
    assert settings.discord_token == "super-secret-token"
    assert settings.timezone == "Europe/Minsk"
    assert settings.youtube_cookies is not None
    assert settings.youtube_cookies.name == "youtube-cookies.txt"


def test_settings_use_default_cookie_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_COOKIES", raising=False)
    monkeypatch.chdir(tmp_path)
    cookie = tmp_path / "youtube-cookies.txt"
    cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    settings = Settings.from_env()
    assert settings.youtube_cookies == Path("youtube-cookies.txt")


def test_settings_reject_unknown_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIMEZONE", "Not/AZone")
    with pytest.raises(ValueError, match="TIMEZONE"):
        Settings.from_env()


def test_radio_catalog_keys() -> None:
    assert resolve_station("DFM") is not None
    assert resolve_station("DFM").name == "DFM"
    assert resolve_station("missing") is None
