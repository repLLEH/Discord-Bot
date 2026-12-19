"""Radio station catalog and FFmpeg presets from the reference bot."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Station:
    key: str
    name: str
    url: str
    description: str
    emoji: str = "📻"


ROTATION: tuple[Station, ...] = (
    Station("dfm", "DFM", "http://dfm.hostingradio.ru/dfm96.aacp", "Танцевальная музыка", "💃"),
    Station(
        "europa",
        "Europa Plus",
        "http://ep256.hostingradio.ru:8052/europaplus256.mp3",
        "Популярная музыка",
        "🌟",
    ),
    Station("record", "Radio Record", "http://air.radiorecord.ru:8102/rr_320", "Электронная музыка", "🔥"),
)

SELECTABLE: tuple[Station, ...] = ROTATION + (
    Station(
        "bluford",
        "Bluford Radio",
        "https://radio.bluford.info/listen/bluford_radio/radio.mp3",
        "Авторское радио",
        "🎙️",
    ),
    Station(
        "mayak",
        "Mayak FM",
        "http://icecast.vgtrk.cdnvideo.ru/mayakfm_mp3_192kbps",
        "Новости и музыка",
        "📡",
    ),
)

STATION_INDEX: dict[str, Station] = {station.key: station for station in SELECTABLE}

DFM = STATION_INDEX["dfm"]

OPUS_RECORD = Station(
    "record-opus",
    "Radio Record",
    "http://stream.radiorecord.ru:8102/rr_320",
    "Электронная музыка",
    "🔥",
)

TEST_STATIONS: tuple[Station, ...] = (
    Station("t1", "Test Stream 1", "http://stream.radiorecord.ru:8102/rr_320", ""),
    Station("t2", "Test Stream 2", "http://icecast.vgtrk.cdnvideo.ru/mayakfm_mp3_192kbps", ""),
    Station("t3", "Test Stream 3", "http://pub0202.101.ru:8000/stream/air/aac/64/102", ""),
)

# discord.py already asks ffmpeg for 48 kHz stereo. Extra codec flags and
# -bufsize fought that output and could leave the voice client silent.
# -rw_timeout is microseconds: a dead station fails in 10 seconds, not minutes.
STABLE_FFMPEG: dict[str, str] = {
    "before_options": (
        "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 "
        "-rw_timeout 10000000 -nostdin -hide_banner"
    ),
    "options": "-vn",
}

OPUS_FFMPEG: dict[str, str] = {
    "before_options": (
        "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 "
        "-rw_timeout 10000000 -nostdin -hide_banner"
    ),
    "options": "-vn",
}

DEBUG_VARIANTS: tuple[tuple[str, dict[str, str]], ...] = (
    (
        "Стандартные настройки",
        {
            "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin",
            "options": "-vn",
        },
    ),
    (
        "PCM 48kHz",
        {
            "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin",
            "options": "-vn -acodec pcm_s16le -ar 48000 -ac 2",
        },
    ),
    (
        "Opus кодек",
        {
            "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin",
            "options": "-vn -acodec libopus -ar 48000 -ac 2 -b:a 128k",
        },
    ),
    (
        "Простой MP3",
        {
            "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin",
            "options": "-vn -ar 48000 -ac 2 -b:a 128k",
        },
    ),
)

DEBUG_STREAM_URL = "http://stream.radiorecord.ru:8102/rr_320"
DEBUG_WAIT_SECONDS = 5.0
TEST_WAIT_SECONDS = 3.0


def resolve_station(name: str) -> Station | None:
    return STATION_INDEX.get(name.strip().lower())
