"""JSON persistence for guild settings, subscriptions and starboard history."""

from __future__ import annotations

import json
import logging
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ebilbot.domain.audit import KNOWN_EVENT_KEYS
from ebilbot.domain.media import playback_source_allowed
from ebilbot.domain.player import DEFAULT_VOLUME, clamp_volume
from ebilbot.domain.queue import MAX_QUEUE_TRACKS, QueuedTrack
from ebilbot.domain.radio import ROTATION, STATION_INDEX, Station
from ebilbot.domain.starboard import MAX_THRESHOLD, StarboardSettings, valid_emoji
from ebilbot.domain.twitch import default_twitch_message

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TwitchSubscription:
    channel_name: str
    discord_channel_id: int
    message: str
    is_live: bool


@dataclass(frozen=True)
class AuditSettings:
    """Per-guild audit log. Missing channel or an empty set means nothing is posted."""

    channel_id: int | None
    enabled: frozenset[str]
    ignored_users: frozenset[int] = frozenset()


@dataclass(frozen=True)
class CleanupSettings:
    """Delete the bot's own messages in ordinary channels after ``seconds``."""

    enabled: bool
    seconds: int


DEFAULT_CLEANUP_SECONDS = 60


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

    def set_twitch_channel(self, guild_id: int, channel_name: str, discord_channel_id: int) -> bool:
        if discord_channel_id <= 0:
            return False
        record = self._twitch_record(guild_id, channel_name)
        if record is None:
            return False
        record["discord_channel_id"] = discord_channel_id
        self.save()
        return True

    def audit_settings(self, guild_id: int) -> AuditSettings:
        raw = self._read(guild_id).get("audit")
        if not isinstance(raw, dict):
            return AuditSettings(None, frozenset())
        channel = raw.get("channel_id")
        channel_id = channel if isinstance(channel, int) and channel > 0 else None
        enabled_raw = raw.get("enabled")
        enabled: set[str] = set()
        if isinstance(enabled_raw, list):
            for item in enabled_raw:
                if isinstance(item, str) and item in KNOWN_EVENT_KEYS:
                    enabled.add(item)
        ignored_raw = raw.get("ignored")
        ignored: set[int] = set()
        if isinstance(ignored_raw, list):
            for item in ignored_raw:
                if isinstance(item, int) and item > 0:
                    ignored.add(item)
        return AuditSettings(channel_id, frozenset(enabled), frozenset(ignored))

    def set_audit_channel(self, guild_id: int, channel_id: int | None) -> None:
        audit = self._audit_edit(guild_id)
        if channel_id is None:
            audit.pop("channel_id", None)
        else:
            audit["channel_id"] = channel_id
        self._compact_audit(guild_id)
        self.save()

    def set_audit_event(self, guild_id: int, key: str, enabled: bool) -> None:
        if key not in KNOWN_EVENT_KEYS:
            return
        current = set(self.audit_settings(guild_id).enabled)
        if enabled:
            current.add(key)
        else:
            current.discard(key)
        self.set_audit_events(guild_id, current)

    def set_audit_events(self, guild_id: int, keys: Collection[str]) -> None:
        audit = self._audit_edit(guild_id)
        cleaned = sorted(key for key in keys if key in KNOWN_EVENT_KEYS)
        if cleaned:
            audit["enabled"] = cleaned
        else:
            audit.pop("enabled", None)
        self._compact_audit(guild_id)
        self.save()

    def set_audit_ignored(self, guild_id: int, user_id: int, ignored: bool) -> bool:
        """Add or remove one user. Return False when the list did not change."""

        if user_id <= 0:
            return False
        current = set(self.audit_settings(guild_id).ignored_users)
        if ignored:
            if user_id in current:
                return False
            current.add(user_id)
        else:
            if user_id not in current:
                return False
            current.discard(user_id)
        audit = self._audit_edit(guild_id)
        if current:
            audit["ignored"] = sorted(current)
        else:
            audit.pop("ignored", None)
        self._compact_audit(guild_id)
        self.save()
        return True

    def starboard_settings(self, guild_id: int) -> StarboardSettings:
        raw = self._read(guild_id).get("starboard")
        if not isinstance(raw, dict):
            return StarboardSettings()
        channel = raw.get("channel_id")
        emoji = raw.get("emoji")
        threshold = raw.get("threshold")
        any_reactions = raw.get("any_reactions", True)
        if (
            (channel is not None and (type(channel) is not int or channel <= 0))
            or not isinstance(emoji, str)
            or not valid_emoji(emoji)
            or type(threshold) is not int
            or not 1 <= threshold <= MAX_THRESHOLD
            or type(any_reactions) is not bool
        ):
            return StarboardSettings()
        return StarboardSettings(channel, emoji, threshold, any_reactions)

    def set_starboard_settings(self, guild_id: int, settings: StarboardSettings) -> None:
        self._edit(guild_id)["starboard"] = {
            "channel_id": settings.channel_id,
            "emoji": settings.emoji,
            "threshold": settings.threshold,
            "any_reactions": settings.any_reactions,
        }
        self.save()

    def starboard_posted(self, guild_id: int, message_id: int) -> bool:
        posts = self._read(guild_id).get("starboard_posts")
        return isinstance(posts, dict) and str(message_id) in posts

    def claim_starboard_post(self, guild_id: int, message_id: int) -> bool:
        """Reserve before awaiting Discord so concurrent events and restarts cannot repost."""
        guild = self._edit(guild_id)
        posts = guild.setdefault("starboard_posts", {})
        key = str(message_id)
        if not isinstance(posts, dict) or key in posts:
            return False
        posts[key] = True
        try:
            self.save()
        except OSError:
            del posts[key]
            raise
        return True

    def release_starboard_post(self, guild_id: int, message_id: int) -> None:
        posts = self._read(guild_id).get("starboard_posts")
        if isinstance(posts, dict) and posts.pop(str(message_id), None):
            self.save()

    def system_channel(self, guild_id: int) -> int | None:
        return _positive_id(self._read(guild_id).get("system_channel_id"))

    def set_system_channel(self, guild_id: int, channel_id: int | None) -> None:
        guild = self._edit(guild_id)
        if channel_id is None:
            guild.pop("system_channel_id", None)
        else:
            guild["system_channel_id"] = channel_id
        self._drop_if_empty(guild_id)
        self.save()

    def player_volume(self, guild_id: int) -> int:
        raw = self._read(guild_id).get("player_volume")
        if isinstance(raw, int):
            return clamp_volume(raw)
        return DEFAULT_VOLUME

    def set_player_volume(self, guild_id: int, percent: int) -> int:
        saved = clamp_volume(percent)
        guild = self._edit(guild_id)
        if saved == DEFAULT_VOLUME:
            guild.pop("player_volume", None)
        else:
            guild["player_volume"] = saved
        self._drop_if_empty(guild_id)
        self.save()
        return saved

    def radio_channel(self, guild_id: int) -> int | None:
        return _positive_id(self._read(guild_id).get("radio_channel_id"))

    def set_radio_channel(self, guild_id: int, channel_id: int | None) -> None:
        guild = self._edit(guild_id)
        if channel_id is None:
            guild.pop("radio_channel_id", None)
        else:
            guild["radio_channel_id"] = channel_id
        self._drop_if_empty(guild_id)
        self.save()

    def radio_rotation(self, guild_id: int) -> tuple[Station, ...]:
        """First station, then backups. Never read stream URLs from saved state."""
        raw = self._read(guild_id).get("radio_rotation")
        if not isinstance(raw, list):
            return ROTATION
        keys = dict.fromkeys(key for key in raw if isinstance(key, str) and key in STATION_INDEX)
        return tuple(STATION_INDEX[key] for key in keys) or ROTATION

    def set_radio_rotation(self, guild_id: int, stations: tuple[Station, ...]) -> None:
        guild = self._edit(guild_id)
        if not stations or stations == ROTATION:
            guild.pop("radio_rotation", None)
        else:
            guild["radio_rotation"] = [station.key for station in stations]
        self._drop_if_empty(guild_id)
        self.save()

    def cleanup_settings(self, guild_id: int) -> CleanupSettings:
        raw = self._read(guild_id).get("cleanup")
        if not isinstance(raw, dict):
            return CleanupSettings(True, DEFAULT_CLEANUP_SECONDS)
        enabled = raw.get("enabled")
        seconds = raw.get("seconds")
        delay = seconds if isinstance(seconds, int) and seconds > 0 else DEFAULT_CLEANUP_SECONDS
        return CleanupSettings(False if enabled is False else True, delay)

    def set_cleanup(self, guild_id: int, *, enabled: bool, seconds: int | None = None) -> None:
        current = self.cleanup_settings(guild_id)
        delay = current.seconds if seconds is None else seconds
        guild = self._edit(guild_id)
        guild["cleanup"] = {"enabled": enabled, "seconds": delay}
        self.save()

    def protected_message_channels(self, guild_id: int) -> set[int]:
        found: set[int] = set()
        system = self.system_channel(guild_id)
        if system is not None:
            found.add(system)
        audit = self.audit_settings(guild_id).channel_id
        if audit is not None:
            found.add(audit)
        starboard = self.starboard_settings(guild_id).channel_id
        if starboard is not None:
            found.add(starboard)
        for subscription in self.twitch_subscriptions(guild_id):
            found.add(subscription.discord_channel_id)
        return found

    def playback_queue(self, guild_id: int) -> tuple[QueuedTrack | None, list[QueuedTrack]]:
        raw = self._read(guild_id).get("playback_queue")
        if not isinstance(raw, dict):
            return None, []
        current = _parse_queued_track(raw.get("current"))
        upcoming_raw = raw.get("upcoming")
        upcoming: list[QueuedTrack] = []
        if isinstance(upcoming_raw, list):
            for item in upcoming_raw:
                track = _parse_queued_track(item)
                if track is not None:
                    upcoming.append(track)
                if (0 if current is None else 1) + len(upcoming) >= MAX_QUEUE_TRACKS:
                    break
        return current, upcoming

    def set_playback_queue(
        self,
        guild_id: int,
        current: QueuedTrack | None,
        upcoming: Collection[QueuedTrack],
    ) -> None:
        guild = self._edit(guild_id)
        saved_upcoming = [_queued_track_payload(track) for track in upcoming]
        if current is None and not saved_upcoming:
            guild.pop("playback_queue", None)
        else:
            payload: dict[str, Any] = {"upcoming": saved_upcoming}
            if current is not None:
                payload["current"] = _queued_track_payload(current)
            guild["playback_queue"] = payload
        self._drop_if_empty(guild_id)
        self.save()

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

    def _audit_edit(self, guild_id: int) -> dict[str, Any]:
        guild = self._edit(guild_id)
        audit = guild.get("audit")
        if not isinstance(audit, dict):
            audit = {}
            guild["audit"] = audit
        return audit

    def _compact_audit(self, guild_id: int) -> None:
        guild = self._edit(guild_id)
        audit = guild.get("audit")
        if not isinstance(audit, dict):
            return
        if not audit.get("channel_id") and not audit.get("enabled") and not audit.get("ignored"):
            guild.pop("audit", None)
        self._drop_if_empty(guild_id)

    def _drop_if_empty(self, guild_id: int) -> None:
        guild = self._read(guild_id)
        if (
            not guild.get("allowed_channels")
            and not guild.get("twitch")
            and not guild.get("audit")
            and not guild.get("starboard")
            and not guild.get("starboard_posts")
            and not guild.get("system_channel_id")
            and not guild.get("radio_channel_id")
            and not guild.get("radio_rotation")
            and not guild.get("cleanup")
            and guild.get("player_volume") is None
            and not guild.get("playback_queue")
        ):
            self._guilds.pop(str(guild_id), None)


def _positive_id(raw: object) -> int | None:
    if isinstance(raw, int) and raw > 0:
        return raw
    return None


def _queued_track_payload(track: QueuedTrack) -> dict[str, str]:
    payload = {"title": track.title, "page_url": track.page_url}
    if track.uploader.strip():
        payload["uploader"] = track.uploader.strip()
    return payload


def _parse_queued_track(raw: object) -> QueuedTrack | None:
    if not isinstance(raw, dict):
        return None
    title = raw.get("title")
    page_url = raw.get("page_url")
    uploader = raw.get("uploader")
    if not isinstance(title, str) or not title.strip():
        return None
    if not isinstance(page_url, str) or not playback_source_allowed(page_url):
        return None
    author = uploader.strip() if isinstance(uploader, str) else ""
    return QueuedTrack(title.strip(), page_url, author)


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
