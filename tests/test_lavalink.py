"""Lavalink load reasons, JVM budget, and playback helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ebilbot.domain.lavalink import (
    JVM_XMX,
    LOAD_FAILED,
    SYSTEMD_MEMORY_MAX,
    first_playable,
    jvm_flags,
    load_failure_reason,
    player_volume,
)
from ebilbot.integrations.playback import voice_busy, voice_pause, voice_playing, voice_resume, voice_stop
from tests.fakes import FakeVoice

ROOT = Path(__file__).resolve().parents[1]


def test_jvm_flags_match_the_start_script() -> None:
    script = (ROOT / "deploy" / "lavalink" / "start.sh").read_text(encoding="utf-8")
    unit = (ROOT / "deploy" / "ebilbot-lavalink.service").read_text(encoding="utf-8")
    config = (ROOT / "deploy" / "lavalink" / "application.yml").read_text(encoding="utf-8")
    for flag in jvm_flags():
        assert flag in script
    assert f"-Xmx{JVM_XMX}" in script
    assert f"MemoryMax={SYSTEMD_MEMORY_MAX}" in unit
    assert "address: 127.0.0.1" in config
    assert "youtube: false" in config
    assert "http: true" in config
    assert "equalizer: true" in config
    assert "nonAllocatingFrameBuffer: true" in config
    assert "youtube-plugin:1.18.2" in config
    assert "lavasrc-plugin:4.8.3" in config
    assert "yandexmusic: true" in config
    assert "ytdlp: false" in config
    assert "allowDirectPlaylistIds: true" in config
    assert "remoteCipher:" in config
    assert "https://cipher.kikkia.dev/" in config
    assert "oauth:" not in config
    assert "youtube-cookies" not in config
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/lavalink/" in gitignore
    assert ".java/" in gitignore
    assert (ROOT / "deploy" / "lavalink" / "start.sh").is_file()
    assert "$ROOT/.java/bin/java" in script
    assert "@APP_DIR@/.java/bin" in unit
    assert "-Xss1m" in script
    ensure = (ROOT / "deploy" / "lavalink" / "ensure-running.sh").read_text(encoding="utf-8")
    assert "start.sh" in ensure
    assert "/version" in ensure


def test_load_failure_reason_hides_raw_details() -> None:
    youtube = load_failure_reason({"message": "Sign in to confirm you’re not a bot"}, youtube=True)
    assert "не бот" in youtube
    assert "cipher.kikkia.dev" in youtube
    drm = load_failure_reason({"message": "This video is DRM protected"})
    assert "DRM" in drm
    assert load_failure_reason({}) == LOAD_FAILED


def test_first_playable_and_volume() -> None:
    assert first_playable([]) == "По этому запросу ничего не нашлось."
    track = type("Track", (), {"title": "Song", "encoded": "abc"})()
    assert first_playable([track]) is track
    assert player_volume(140) == 100
    assert player_volume(-3) == 0


async def test_playback_helpers_drive_fake_voice() -> None:
    voice = FakeVoice()
    voice.play(object())
    assert voice_playing(voice) and voice_busy(voice)
    await voice_pause(voice)
    assert voice.is_paused()
    await voice_resume(voice)
    assert voice.is_playing()
    await voice_stop(voice)
    assert not voice_busy(voice)


async def test_play_uses_lavalink_audio(harness: Any) -> None:
    cog = harness.bot.get_cog("VoiceFeature")
    audio = harness.bot.services.audio
    voice = FakeVoice()
    loaded = await audio.load("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert not isinstance(loaded, str)
    await audio.play(voice, loaded, 40)
    assert voice.is_playing()
    assert voice.volume == 40
    assert cog is not None
