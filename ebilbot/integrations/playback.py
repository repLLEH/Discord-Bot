"""Duck-typed voice operations for FakeVoice tests and a Wavelink player."""

from __future__ import annotations

import inspect
from typing import Any


def voice_playing(voice: Any) -> bool:
    playing = getattr(voice, "playing", None)
    if isinstance(playing, bool):
        return playing
    checker = getattr(voice, "is_playing", None)
    return bool(checker()) if callable(checker) else False


def voice_paused(voice: Any) -> bool:
    paused = getattr(voice, "paused", None)
    if isinstance(paused, bool):
        return paused
    checker = getattr(voice, "is_paused", None)
    return bool(checker()) if callable(checker) else False


def voice_connected(voice: Any) -> bool:
    connected = getattr(voice, "connected", None)
    if isinstance(connected, bool):
        return connected
    checker = getattr(voice, "is_connected", None)
    return bool(checker()) if callable(checker) else False


def voice_busy(voice: Any) -> bool:
    return voice_playing(voice) or voice_paused(voice)


async def _maybe_await(result: Any) -> Any:
    if inspect.isawaitable(result):
        return await result
    return result


async def voice_pause(voice: Any) -> None:
    pause = getattr(voice, "pause")
    try:
        result = pause(True)
    except TypeError:
        result = pause()
    await _maybe_await(result)


async def voice_resume(voice: Any) -> None:
    pause = getattr(voice, "pause", None)
    resume = getattr(voice, "resume", None)
    if callable(resume):
        await _maybe_await(resume())
        return
    if callable(pause):
        await _maybe_await(pause(False))


async def voice_stop(voice: Any) -> None:
    stop = getattr(voice, "stop")
    try:
        result = stop()
    except TypeError:
        result = stop(force=True)
    await _maybe_await(result)


async def voice_disconnect(voice: Any) -> None:
    disconnect = getattr(voice, "disconnect")
    try:
        result = disconnect(force=False)
    except TypeError:
        result = disconnect()
    await _maybe_await(result)


async def voice_move(voice: Any, channel: Any) -> None:
    move = getattr(voice, "move_to")
    await _maybe_await(move(channel))


async def voice_set_volume(voice: Any, percent: int) -> None:
    setter = getattr(voice, "set_volume", None)
    if callable(setter):
        await _maybe_await(setter(percent))
        return
    if hasattr(voice, "volume"):
        voice.volume = percent
