"""Guild audit-log event catalog and pure filters.

Event keys stay English so settings in ``data/state.json`` are stable.
Russian labels are only for chat.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass


@dataclass(frozen=True)
class AuditEventType:
    key: str
    title: str
    aliases: tuple[str, ...] = ()


EVENT_TYPES: tuple[AuditEventType, ...] = (
    AuditEventType("member_join", "Вход участника", ("вход", "join")),
    AuditEventType("member_leave", "Выход участника", ("выход",)),
    AuditEventType("member_update", "Ник и роли участника", ("участник", "member")),
    AuditEventType("member_ban", "Бан", ("бан", "ban")),
    AuditEventType("member_unban", "Разбан", ("разбан", "unban")),
    AuditEventType("message_delete", "Удаление сообщения", ("удаление", "delete")),
    AuditEventType("message_edit", "Изменение сообщения", ("правка", "edit")),
    AuditEventType("message_bulk_delete", "Массовое удаление сообщений", ("массовое", "bulk")),
    AuditEventType("channel_create", "Создание канала", ("канал_создан",)),
    AuditEventType("channel_delete", "Удаление канала", ("канал_удалён", "канал_удален")),
    AuditEventType("channel_update", "Изменение канала", ("канал_изменён", "канал_изменен")),
    AuditEventType("thread_create", "Создание ветки", ("ветка_создана",)),
    AuditEventType("thread_delete", "Удаление ветки", ("ветка_удалена",)),
    AuditEventType("thread_update", "Изменение ветки", ("ветка_изменена",)),
    AuditEventType("role_create", "Создание роли", ("роль_создана",)),
    AuditEventType("role_delete", "Удаление роли", ("роль_удалена",)),
    AuditEventType("role_update", "Изменение роли", ("роль_изменена", "role")),
    AuditEventType("voice_join", "Вход в голосовой канал", ("голос_вход",)),
    AuditEventType("voice_leave", "Выход из голосового канала", ("голос_выход",)),
    AuditEventType("voice_move", "Переход между голосовыми", ("голос_переход", "move")),
    AuditEventType("guild_update", "Изменение сервера", ("сервер", "guild")),
    AuditEventType("emoji_update", "Эмодзи и стикеры", ("эмодзи", "emoji")),
    AuditEventType("invite_create", "Создание приглашения", ("инвайт", "invite")),
    AuditEventType("invite_delete", "Удаление приглашения", ("инвайт_удалён", "инвайт_удален")),
)

KNOWN_EVENT_KEYS: frozenset[str] = frozenset(item.key for item in EVENT_TYPES)

_LOOKUP: dict[str, str] = {}
for _event in EVENT_TYPES:
    _LOOKUP[_event.key] = _event.key
    for _alias in _event.aliases:
        _LOOKUP[_alias.casefold()] = _event.key

_ALL_WORDS = frozenset({"all", "все", "*"})


def resolve_event_key(raw: str) -> str | None:
    """Map a key or alias to a canonical event key. ``None`` if unknown."""
    return _LOOKUP.get(raw.strip().casefold())


def is_all_events_word(raw: str) -> bool:
    return raw.strip().casefold() in _ALL_WORDS


def should_log(enabled: Collection[str], event_key: str) -> bool:
    """True only when this known type is explicitly enabled for the guild."""
    return event_key in KNOWN_EVENT_KEYS and event_key in enabled


def voice_event_key(before_channel_id: int | None, after_channel_id: int | None) -> str | None:
    """Join, leave, or move. Mute and deafen in the same channel are ignored."""
    if before_channel_id == after_channel_id:
        return None
    if before_channel_id is None and after_channel_id is not None:
        return "voice_join"
    if before_channel_id is not None and after_channel_id is None:
        return "voice_leave"
    if before_channel_id is not None and after_channel_id is not None:
        return "voice_move"
    return None


def member_update_summary(
    before_nick: str | None,
    after_nick: str | None,
    before_roles: Collection[str],
    after_roles: Collection[str],
) -> str | None:
    """Describe nick and role changes. ``None`` when nothing in that set changed."""
    lines: list[str] = []
    if before_nick != after_nick:
        lines.append(f"Ник: {_dash(before_nick)} → {_dash(after_nick)}")
    added = sorted(set(after_roles) - set(before_roles))
    removed = sorted(set(before_roles) - set(after_roles))
    if added:
        lines.append("Роли добавлены: " + ", ".join(added))
    if removed:
        lines.append("Роли сняты: " + ", ".join(removed))
    if not lines:
        return None
    return "\n".join(lines)


def parse_channel_id(raw: str) -> int | None:
    """Accept a numeric id or a ``<#id>`` mention."""
    text = raw.strip()
    if text.startswith("<#") and text.endswith(">") and len(text) > 3:
        text = text[2:-1]
    if text.isdigit() and int(text) > 0:
        return int(text)
    return None


def parse_user_id(raw: str) -> int | None:
    """Accept a numeric id or a ``<@id>`` / ``<@!id>`` mention."""
    text = raw.strip()
    if text.startswith("<@") and text.endswith(">") and len(text) > 3:
        text = text[2:-1]
        if text.startswith("!"):
            text = text[1:]
    if text.isdigit() and int(text) > 0:
        return int(text)
    return None


def user_is_ignored(ignored: Collection[int], user_id: int | None) -> bool:
    """True when this user is on the guild audit ignore list."""
    return user_id is not None and user_id in ignored


def initiator_line(person: str | None) -> str:
    """Who performed the logged action."""
    return f"Инициатор: {person or 'неизвестно'}"


# Event keys whose Discord audit-log action can name the moderator.
INITIATOR_AUDIT_ACTIONS: dict[str, str] = {
    "member_leave": "kick",
    "member_update": "member_update",
    "member_ban": "ban",
    "member_unban": "unban",
    "message_delete": "message_delete",
    "message_bulk_delete": "message_bulk_delete",
    "channel_create": "channel_create",
    "channel_delete": "channel_delete",
    "channel_update": "channel_update",
    "thread_create": "thread_create",
    "thread_delete": "thread_delete",
    "thread_update": "thread_update",
    "role_create": "role_create",
    "role_delete": "role_delete",
    "role_update": "role_update",
    "voice_move": "member_move",
    "guild_update": "guild_update",
    "emoji_update": "emoji_update",
    "invite_create": "invite_create",
    "invite_delete": "invite_delete",
}


def clip(text: str, limit: int = 300) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


def event_title(key: str) -> str:
    for item in EVENT_TYPES:
        if item.key == key:
            return item.title
    return key


def message_edit_summary(before: str | None, after: str | None) -> str | None:
    """Describe a content edit. ``None`` when the text did not change."""
    if before == after:
        return None
    return f"Было: {clip(before or '') or '—'}\nСтало: {clip(after or '') or '—'}"


def place_update_summary(before_name: str, after_name: str, extra_changed: bool) -> str:
    lines: list[str] = []
    if before_name != after_name:
        lines.append(f"Название: {before_name} → {after_name}")
    if extra_changed:
        lines.append("Параметры изменены")
    if not lines:
        return "Параметры изменены"
    return "\n".join(lines)


def guild_update_summary(
    before_name: str,
    after_name: str,
    *,
    icon_changed: bool,
    description_changed: bool,
) -> str:
    lines: list[str] = []
    if before_name != after_name:
        lines.append(f"Название: {before_name} → {after_name}")
    if icon_changed:
        lines.append("Иконка изменена")
    if description_changed:
        lines.append("Описание изменено")
    if not lines:
        return "Настройки сервера изменены"
    return "\n".join(lines)


def collection_change_summary(
    before: Collection[tuple[int, str]],
    after: Collection[tuple[int, str]],
) -> str | None:
    """Added, removed, and renamed items. ``None`` when the named set is unchanged."""
    before_map = dict(before)
    after_map = dict(after)
    added_ids = sorted(set(after_map) - set(before_map))
    removed_ids = sorted(set(before_map) - set(after_map))
    renamed_ids = sorted(
        item_id for item_id in set(before_map) & set(after_map) if before_map[item_id] != after_map[item_id]
    )
    lines: list[str] = []
    if added_ids:
        lines.append("Добавлены: " + ", ".join(after_map[item_id] for item_id in added_ids))
    if removed_ids:
        lines.append("Удалены: " + ", ".join(before_map[item_id] for item_id in removed_ids))
    if renamed_ids:
        lines.append(
            "Переименованы: "
            + ", ".join(f"{before_map[item_id]} → {after_map[item_id]}" for item_id in renamed_ids)
        )
    if not lines:
        return None
    return "\n".join(lines)


def _dash(value: str | None) -> str:
    if value is None or not value.strip():
        return "—"
    return value
