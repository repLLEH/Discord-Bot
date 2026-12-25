"""Music-player panel labels and volume rules. Discord stays outside this module."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_VOLUME = 100
MIN_VOLUME = 0
MAX_VOLUME = 100
VOLUME_STEP = 10

CONTROL_PAUSE = "ebil:player:pause"
CONTROL_RESUME = "ebil:player:resume"
CONTROL_SKIP = "ebil:player:skip"
CONTROL_STOP = "ebil:player:stop"
CONTROL_QUIETER = "ebil:player:quieter"
CONTROL_LOUDER = "ebil:player:louder"
CONTROL_QUEUE = "ebil:player:queue"
CONTROL_SHUFFLE = "ebil:player:shuffle"
CONTROL_STATION = "ebil:player:station"
CONTROL_PREVIOUS_STATION = "ebil:player:previous_station"
CONTROL_NEXT_STATION = "ebil:player:next_station"

PLAYER_CONTROLS = frozenset(
    {
        CONTROL_PAUSE,
        CONTROL_RESUME,
        CONTROL_SKIP,
        CONTROL_STOP,
        CONTROL_QUIETER,
        CONTROL_LOUDER,
        CONTROL_QUEUE,
        CONTROL_SHUFFLE,
        CONTROL_STATION,
        CONTROL_PREVIOUS_STATION,
        CONTROL_NEXT_STATION,
    }
)


@dataclass(frozen=True)
class PlayerButton:
    """One button on the music-player panel."""

    custom_id: str
    label: str
    style: str
    row: int
    emoji: str


@dataclass(frozen=True)
class PlayerSnapshot:
    """What the panel shows for one guild."""

    title: str | None
    queued: int
    volume: int
    paused: bool
    playing: bool
    radio: bool
    opus: bool = False
    uploader: str = ""


@dataclass(frozen=True)
class PlayerPanelText:
    title: str
    description: str


def clamp_volume(percent: int) -> int:
    """Keep a volume percent inside 0..100."""

    if percent < MIN_VOLUME:
        return MIN_VOLUME
    if percent > MAX_VOLUME:
        return MAX_VOLUME
    return percent


def parse_volume(raw: str) -> int | str:
    """Read a volume percent from chat. Return an error string when it is not a number."""

    text = raw.strip().removesuffix("%").strip()
    if not text or not text.lstrip("+-").isdigit():
        return "Укажите громкость числом от 0 до 100. Пример: `!громкость 40`."
    return clamp_volume(int(text))


def step_volume(current: int, delta: int) -> int:
    """Move volume by one panel step and clamp the result."""

    return clamp_volume(current + delta)


def volume_factor(percent: int) -> float:
    """discord.py PCM volume uses 1.0 for the original loudness."""

    return clamp_volume(percent) / 100.0


def player_buttons(snapshot: PlayerSnapshot) -> tuple[PlayerButton, ...]:
    """Buttons for the current playback state."""

    pause = (
        PlayerButton(CONTROL_RESUME, "Продолжить", "success", 0, "▶️")
        if snapshot.paused
        else PlayerButton(CONTROL_PAUSE, "Пауза", "primary", 0, "⏸️")
    )
    stop = PlayerButton(CONTROL_STOP, "Стоп", "danger", 0, "⏹️")
    volume = (
        PlayerButton(CONTROL_QUIETER, "Тише", "secondary", 1, "🔉"),
        PlayerButton(CONTROL_LOUDER, "Громче", "secondary", 1, "🔊"),
    )
    if snapshot.radio:
        return (
            PlayerButton(CONTROL_PREVIOUS_STATION, "Предыдущая", "secondary", 0, "⏮️"),
            pause,
            PlayerButton(CONTROL_NEXT_STATION, "Следующая", "secondary", 0, "⏭️"),
            stop,
            *(() if snapshot.opus else volume),
        )
    return (
        pause,
        PlayerButton(CONTROL_SKIP, "Дальше", "secondary", 0, "⏭️"),
        stop,
        PlayerButton(CONTROL_QUEUE, "Очередь", "secondary", 0, "📋"),
        *volume,
        PlayerButton(CONTROL_SHUFFLE, "Перемешать", "secondary", 1, "🔀"),
    )


def render_player_panel(snapshot: PlayerSnapshot, *, notice: str | None = None) -> PlayerPanelText:
    """Russian panel text for the current track, queue, and volume."""

    shown = _track_heading(snapshot.title, snapshot.uploader)
    if snapshot.paused and shown:
        status = f"Пауза: **{shown}**"
    elif snapshot.radio and shown:
        status = f"В эфире: **{shown}**"
    elif shown:
        status = f"**{shown}**"
    else:
        status = "Сейчас ничего не играет."
    lines = [
        status,
        "Выберите станцию в меню или переключайте кнопками." if snapshot.radio else f"В очереди: {snapshot.queued}.",
        "Opus: громкость задаёт станция." if snapshot.opus else f"Громкость: {clamp_volume(snapshot.volume)}%.",
        "Кнопки доступны тем, кто в голосовом канале бота.",
    ]
    if notice:
        lines.append(notice)
    title = "📻 Радио" if snapshot.radio else "🎵 Сейчас играет" if snapshot.title else "Плеер"
    return PlayerPanelText(title, "\n".join(lines)[:4096])


def volume_reply(percent: int) -> str:
    return f"🔊 Громкость: {clamp_volume(percent)}%."


def _track_heading(title: str | None, uploader: str) -> str | None:
    if not title:
        return None
    author = uploader.strip()
    if author:
        return f"{author} — {title}"
    return title
