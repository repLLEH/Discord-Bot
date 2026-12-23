"""Starboard settings and Discord reaction identity."""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_THRESHOLD = 1000

_CUSTOM = re.compile(r"<a?:[A-Za-z0-9_]{1,32}:([1-9][0-9]{12,19})>")
# Recognise a single pictograph or sequence, including skin tones, flags,
# keycaps and joined emoji. Discord may omit the emoji presentation selector.
_PICTOGRAPH = (
    r"[©®‼⁉™ℹ↔-↙↩↪⌚-⏳⏸-⏺Ⓜ▪-➿⤴⤵⬅-⬇⬛⬜⭐⭕〰〽㊗㊙"
    r"\U0001f000-\U0001faff]\ufe0f?[\U0001f3fb-\U0001f3ff]?"
)
_UNICODE = re.compile(
    rf"{_PICTOGRAPH}(?:\u200d{_PICTOGRAPH})*"
    r"|[\U0001f1e6-\U0001f1ff]{2}|[0-9#*]\ufe0f?\u20e3"
    r"|\U0001f3f4[\U000e0061-\U000e007a]{2,6}\U000e007f"
)


def valid_emoji(value: str) -> bool:
    return len(value) <= 64 and bool(_CUSTOM.fullmatch(value) or _UNICODE.fullmatch(value))


def same_emoji(
    left_name: str | None,
    left_id: int | None,
    right_name: str | None,
    right_id: int | None,
) -> bool:
    """Compare Discord reaction identities, ignoring the emoji presentation selector."""

    if left_id is not None or right_id is not None:
        return left_id is not None and left_id == right_id
    return (left_name or "").replace("\ufe0f", "") == (right_name or "").replace("\ufe0f", "")


@dataclass(frozen=True)
class StarboardSettings:
    channel_id: int | None = None
    emoji: str = "⭐"
    threshold: int = 5
    any_reactions: bool = False

    def matches(self, name: str | None, emoji_id: int | None) -> bool:
        custom = _CUSTOM.fullmatch(self.emoji)
        if custom:
            return emoji_id == int(custom[1])
        return same_emoji(name, emoji_id, self.emoji, None)

    def accepts(self, name: str | None, emoji_id: int | None) -> bool:
        """Whether this added reaction can publish the message."""

        return self.any_reactions or self.matches(name, emoji_id)
