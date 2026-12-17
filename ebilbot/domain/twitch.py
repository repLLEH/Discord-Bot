"""Twitch login parsing and default alert text."""

from __future__ import annotations


def default_twitch_message(channel_name: str) -> str:
    return f"Поток {channel_name} потёк! 🔴"


def extract_channel_name(value: str) -> str:
    """Accept a login or a Twitch URL and return a lowercase login."""
    text = value.strip()
    marker = "twitch.tv/"
    lowered = text.lower()
    index = lowered.rfind(marker)
    if index >= 0:
        text = text[index + len(marker) :]
        text = text.split("?", 1)[0]
        text = text.split("/", 1)[0]
    return text.strip().lower()
