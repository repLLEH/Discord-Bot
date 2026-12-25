"""Radio station catalog and FFmpeg presets."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Station:
    key: str
    name: str
    url: str
    description: str
    emoji: str = "📻"


# stream/air.radiorecord.ru:8102 currently times out from the VPS.
RECORD_STREAM_URL = "http://radiorecord.hostingradio.ru/rr_main96.aacp"

ROTATION: tuple[Station, ...] = (
    Station("dfm", "DFM", "http://dfm.hostingradio.ru/dfm96.aacp", "Танцевальная музыка", "💃"),
    Station(
        "europa",
        "Europa Plus",
        "http://ep256.hostingradio.ru:8052/europaplus256.mp3",
        "Популярная музыка",
        "🌟",
    ),
    Station("record", "Radio Record", RECORD_STREAM_URL, "Электронная музыка", "🔥"),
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
    Station(
        "powerplay",
        "J-Pop Powerplay",
        "https://kathy.torontocast.com/powerplay",
        "Новинки японской поп-музыки",
        "🎧",
    ),
    Station(
        "asiadream",
        "Asia DREAM Radio",
        "https://quincy.torontocast.com/JapanHits",
        "Japan Hits — популярная музыка Японии",
        "🇯🇵",
    ),
    Station(
        "sakura",
        "J-Pop Sakura",
        "https://quincy.torontocast.com/SakuraN",
        "Классика J-Pop",
        "🌸",
    ),
    Station(
        "kday",
        "93.5 KDAY",
        "https://playerservices.streamtheworld.com/api/livestream-redirect/KDAYFMAAC_SC",
        "Хип-хоп Западного побережья США",
        "🌴",
    ),
    Station(
        "generations",
        "Generations (Rap FR)",
        "https://generationfm-rap.ice.infomaniak.ch/generationfm-rap-high.mp3",
        "Французский рэп",
        "🇫🇷",
    ),
    Station(
        "181fm",
        "181.FM (Old School Hip-Hop / R&B)",
        "https://listen.181fm.com/181-oldschool_128k.mp3",
        "Олдскульный хип-хоп и R&B",
        "📼",
    ),
    Station(
        "wefunk",
        "WEFUNK Radio",
        "https://s-09.wefunkradio.com:8443/wefunk64.mp3",
        "Фанк, бум-бэп и андеграундный хип-хоп",
        "🎷",
    ),
    Station(
        "urban",
        "Urbanradio.com",
        "https://hydra.cdnstream.com/1536_128",
        "Hip Hop & R&B из Атланты",
        "🏙️",
    ),
    Station(
        "jamfm",
        "JAM FM",
        "https://stream.jam.fm/jamfm-live/mp3-128/",
        "Хип-хоп и R&B из Берлина",
        "🎛️",
    ),
    Station(
        "defjay",
        "DEFJAY",
        "https://icepool.silvacast.com/DEFJAY.mp3",
        "Современный R&B",
        "🎶",
    ),
)

STATION_INDEX: dict[str, Station] = {station.key: station for station in SELECTABLE}
_ALIASES = {
    "asiadreamradiojapanhits": "asiadream",
    "japanhits": "asiadream",
    "urbanradio": "urban",
    "urbanradiocomhiphoprb": "urban",
    "jam": "jamfm",
    "rapfr": "generations",
    "oldschool": "181fm",
}

DFM = STATION_INDEX["dfm"]

OPUS_RECORD = Station(
    "record-opus",
    "Radio Record",
    RECORD_STREAM_URL,
    "Электронная музыка",
    "🔥",
)

TEST_STATIONS: tuple[Station, ...] = (
    Station("t1", "Test Stream 1", RECORD_STREAM_URL, ""),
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

DEBUG_STREAM_URL = RECORD_STREAM_URL
DEBUG_WAIT_SECONDS = 5.0
TEST_WAIT_SECONDS = 3.0


def _normalized(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def resolve_station(name: str) -> Station | None:
    """Match only catalog keys and station names, ignoring punctuation and case."""
    key = _normalized(name)
    return STATION_INDEX.get(_ALIASES.get(key, key)) or next(
        (station for station in SELECTABLE if _normalized(station.name) == key), None
    )


def adjacent_station(current: Station, step: int) -> Station:
    """Move through the catalog, treating the Opus preset as Radio Record."""
    index = SELECTABLE.index(STATION_INDEX["record"] if current == OPUS_RECORD else current)
    return SELECTABLE[(index + step) % len(SELECTABLE)]
