"""JSON persistence for per-guild channel allowlists and Twitch alerts."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ebilbot.domain.twitch import default_twitch_message

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TwitchSubscription:
    channel_name: str
    discord_channel_id: int
    message: str
    is_live: bool


class StateStore:
    """Guild state saved atomically so a crash cannot leave a half-written file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._guilds: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self._guilds = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.exception("State file is unreadable, starting empty: %s", self.path)
            self._guilds = {}
            return
        guilds = raw.get("guilds", {}) if isinstance(raw, dict) else {}
        self._guilds = guilds if isinstance(guilds, dict) else {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"guilds": self._guilds}, ensure_ascii=False, indent=2)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(payload + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def allows(self, guild_id: int, channel_id: int) -> bool:
        allowed = self.allowed_channels(guild_id)
        if not allowed:
            return True
        return channel_id in allowed

    def allowed_channels(self, guild_id: int) -> list[int]:
        raw = self._read(guild_id).get("allowed_channels", [])
        if not isinstance(raw, list):
            return []
        return [item for item in raw if isinstance(item, int)]

    def add_channel(self, guild_id: int, channel_id: int) -> bool:
        allowed = self.allowed_channels(guild_id)
        if channel_id in allowed:
            return False
        guild = self._edit(guild_id)
        guild["allowed_channels"] = [*allowed, channel_id]
        self.save()
        return True

    def remove_channel(self, guild_id: int, channel_id: int) -> bool:
        allowed = self.allowed_channels(guild_id)
        if channel_id not in allowed:
            return False
        guild = self._edit(guild_id)
        guild["allowed_channels"] = [item for item in allowed if item != channel_id]
        self._drop_if_empty(guild_id)
        self.save()
        return True

    def reset_channels(self, guild_id: int) -> None:
        if "allowed_channels" not in self._read(guild_id):
            return
        guild = self._edit(guild_id)
        guild.pop("allowed_channels", None)
        self._drop_if_empty(guild_id)
        self.save()

    def twitch_subscriptions(self, guild_id: int) -> list[TwitchSubscription]:
        raw = self._read(guild_id).get("twitch", {})
        if not isinstance(raw, dict):
            return []
        found: list[TwitchSubscription] = []
        for name, record in raw.items():
            parsed = _parse_subscription(str(name), record)
            if parsed is not None:
                found.append(parsed)
        return found

    def all_twitch(self) -> list[tuple[int, TwitchSubscription]]:
        found: list[tuple[int, TwitchSubscription]] = []
        for key in list(self._guilds):
            if not str(key).isdigit():
                continue
            guild_id = int(key)
            for subscription in self.twitch_subscriptions(guild_id):
                found.append((guild_id, subscription))
        return found

    def add_twitch(
        self,
        guild_id: int,
        channel_name: str,
        *,
        discord_channel_id: int,
        message: str,
        is_live: bool,
    ) -> None:
        guild = self._edit(guild_id)
        twitch = guild.get("twitch")
        if not isinstance(twitch, dict):
            twitch = {}
            guild["twitch"] = twitch
        twitch[channel_name] = {
            "discord_channel_id": discord_channel_id,
            "message": message,
            "is_live": is_live,
        }
        self.save()

    def remove_twitch(self, guild_id: int, channel_name: str) -> bool:
        twitch = self._read(guild_id).get("twitch")
        if not isinstance(twitch, dict) or channel_name not in twitch:
            return False
        guild = self._edit(guild_id)
        current = guild.get("twitch")
        if isinstance(current, dict):
            current.pop(channel_name, None)
            if not current:
                guild.pop("twitch", None)
        self._drop_if_empty(guild_id)
        self.save()
        return True

    def set_twitch_message(self, guild_id: int, channel_name: str, message: str) -> bool:
        record = self._twitch_record(guild_id, channel_name)
        if record is None:
            return False
        record["message"] = message
        self.save()
        return True

    def set_twitch_live(self, guild_id: int, channel_name: str, is_live: bool) -> None:
        record = self._twitch_record(guild_id, channel_name)
        if record is None:
            return
        record["is_live"] = is_live
        self.save()

    def _twitch_record(self, guild_id: int, channel_name: str) -> dict[str, Any] | None:
        twitch = self._read(guild_id).get("twitch")
        if not isinstance(twitch, dict) or channel_name not in twitch:
            return None
        record = self._edit(guild_id).get("twitch", {}).get(channel_name)
        return record if isinstance(record, dict) else None

    def _read(self, guild_id: int) -> dict[str, Any]:
        raw = self._guilds.get(str(guild_id), {})
        return raw if isinstance(raw, dict) else {}

    def _edit(self, guild_id: int) -> dict[str, Any]:
        key = str(guild_id)
        raw = self._guilds.get(key)
        if not isinstance(raw, dict):
            raw = {}
            self._guilds[key] = raw
        return raw

    def _drop_if_empty(self, guild_id: int) -> None:
        guild = self._read(guild_id)
        if not guild.get("allowed_channels") and not guild.get("twitch"):
            self._guilds.pop(str(guild_id), None)


def _parse_subscription(name: str, raw: object) -> TwitchSubscription | None:
    if not isinstance(raw, dict):
        return None
    channel_id = raw.get("discord_channel_id")
    if not isinstance(channel_id, int):
        return None
    message = raw.get("message")
    if not isinstance(message, str) or not message:
        message = default_twitch_message(name)
    return TwitchSubscription(
        channel_name=name,
        discord_channel_id=channel_id,
        message=message,
        is_live=bool(raw.get("is_live", False)),
    )
